"""Chunk 8 checklist Z6, Z7, Z9, Z10 and same-hex sweep skip."""

from __future__ import annotations

from phoenix_command.geometry.placement import token_world_position_m
from phoenix_command.session.domains.house_rules import house_rules_from_dict
from phoenix_command.simulations.map_cover import _token_center_m
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.simulations.weapon_sweep import check_facing_sweep
from tests.geometry.builders import default_grid
from tests.simulations.test_chunk4_token_obstacles import _two_token_engine
from tests.simulations.test_chunk8_move_capacity import _corridor_layer, _engine
from phoenix_command.session.domains.map_state import Opening, WallSegment
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime


def test_z6_second_token_shifts_or_refuses() -> None:
    engine, tok = _engine(
        rules={"hr.hex_capacity": "geometric", "hr.body_footprint": "off"},
        grid=default_grid(meters_per_hex=2.0),
    )
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2", q=3, r=2, layer_id="ground"
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    result = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    if result.success:
        assert tok.q == 3
        assert (tok.offset_x, tok.offset_y) != (0.0, 0.0)
    else:
        assert result.reason_code == "no_room_in_hex"
        assert tok.q == 2


def test_z7_prone_across_corridor_refused() -> None:
    layer, grid = _corridor_layer(2, 2)
    engine, tok = _engine(
        rules={"hr.body_footprint": "on", "hr.hex_capacity": "off"},
        grid=grid,
        layer=layer,
    )
    tok.facing = 3
    result = engine.apply_action("t1", "standing_to_prone", {})
    assert result.success is False
    assert engine.get_runtime("t1").stance == "standing"


def test_z9_closed_hex_door_blocks_kick_opens() -> None:
    from phoenix_command.session.domains.map_state import MapLayer

    layer = MapLayer(id="ground", name="Ground")
    door = Opening(kind="door", state="closed")
    layer.walls["2,2:0"] = WallSegment(openings=[door])
    engine, tok = _engine(ac=8.0, layer=layer)
    blocked = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert blocked.success is False
    kicked = engine.apply_action("t1", "kick_open_door", {})
    assert kicked.success or door.state == "open"
    if door.state != "open":
        engine.refill_impulse_ac()
        engine.apply_action("t1", "kick_open_door", {})
    moved = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert moved.success
    assert tok.q == 3


def test_z10_guest_style_move_nacks_no_room() -> None:
    engine, tok = _engine(rules={"hr.hex_capacity": "geometric"})
    tok.controlled_by = "guest"
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2", q=3, r=2, layer_id="ground"
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    ac = engine.get_runtime("t1").ac_remaining
    result = engine.apply_action(
        "t1", "move", {"target_q": 3, "target_r": 2}, player_id="guest", is_host=False
    )
    assert result.success is False
    assert result.reason_code == "no_room_in_hex"
    assert engine.get_runtime("t1").ac_remaining == ac
    assert tok.q == 2


def test_old_session_defaults_keep_same_hex_skip() -> None:
    rules = house_rules_from_dict({})
    assert rules["hr.hex_capacity"] == "off"
    engine, shooter, _o, rt_a, _b, gun, delta = _two_token_engine(same_hex=True)
    engine._set_house_rules(rules)
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert gate.allowed is True


def test_capacity_same_hex_offset_pair_can_block_barrel() -> None:
    engine, shooter, other, rt_a, rt_b, gun, delta = _two_token_engine(same_hex=True)
    shooter.offset_x = 0.0
    other.offset_x = 0.20
    rt_b.weapon_ready = "holstered"
    engine._set_house_rules({"hr.hex_capacity": "geometric", "hr.token_obstacles": "all"})
    gate = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    # Offset pair is no longer skipped; holstered neighbor remains an obstacle.
    assert gate.blocked is True
    other.offset_x = 0.0
    coincident = check_facing_sweep(
        shooter,
        rt_a,
        gun,
        engine.map_state,
        delta,
        rules=engine._house_rules(),
        **engine._token_sweep_kwargs(),
    )
    assert coincident.allowed is True


def test_nonzero_offset_shifts_los_center() -> None:
    engine, tok = _engine()
    layer = engine.map_state.get_active_layer()
    world = GeoWorld.from_layer(layer, engine.map_state.grid, revision=0)
    base = _token_center_m(engine.map_state, tok, world)
    tok.offset_x = 0.25
    shifted = token_world_position_m(tok, engine.map_state)
    assert abs(shifted.x - base.x - 0.25) < 1e-9
    assert abs(_token_center_m(engine.map_state, tok, world).x - shifted.x) < 1e-9
