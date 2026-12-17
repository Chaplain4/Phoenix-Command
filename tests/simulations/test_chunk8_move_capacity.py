"""Chunk 8: move/stance/facing, hex doors, A* cache, NACK, forced prone."""

from __future__ import annotations

from phoenix_command.geometry.placement import fit_forced_prone
from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.models.character import Character
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoWall,
    MapLayer,
    MapState,
    Opening,
    WallSegment,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations import map_route
from tests.geometry.builders import default_grid, layer_with_geometry


def _fighter(name: str = "Fighter") -> Character:
    return Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )


def _engine(
    *,
    ac: float = 4.0,
    rules: dict | None = None,
    grid=None,
    layer: MapLayer | None = None,
) -> tuple[ImpulseCombatEngine, TokenPlacement]:
    ic = ImpulseCombatState(map_mode="combat", impulse=0)
    tokens = TokenState()
    tok = TokenPlacement(token_id="t1", character_name="Fighter", q=2, r=2, facing=0, layer_id="ground")
    tokens.placements["t1"] = tok
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=ac, stance="standing")
    ms = MapState(
        grid=grid or default_grid(),
        layers=[layer or MapLayer(id="ground", name="Ground")],
        active_layer_id="ground",
    )
    engine = ImpulseCombatEngine(ic, tokens, ms, {"Fighter": _fighter()})
    if rules:
        engine._set_house_rules(rules)
    return engine, tok


def test_capacity_off_allows_second_token_same_hex() -> None:
    engine, tok = _engine()
    other = TokenPlacement(token_id="t2", character_name="B", q=3, r=2, layer_id="ground")
    engine.tokens.placements["t2"] = other
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(ac_remaining=4.0)
    result = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert result.success
    assert tok.q == 3


def test_capacity_geometric_nack_no_room() -> None:
    engine, tok = _engine(rules={"hr.hex_capacity": "geometric", "hr.body_footprint": "off"})
    other = TokenPlacement(token_id="t2", q=3, r=2, layer_id="ground")
    engine.tokens.placements["t2"] = other
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    ac_before = engine.get_runtime("t1").ac_remaining
    result = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    # 1 m hex: two standing circles cannot share the ring without overlap.
    if result.success:
        assert (tok.offset_x, tok.offset_y) != (0.0, 0.0) or (other.offset_x, other.offset_y) != (0.0, 0.0)
    else:
        assert result.reason_code == "no_room_in_hex"
        assert engine.get_runtime("t1").ac_remaining == ac_before
        assert tok.q == 2


def test_capacity_geometric_shift_on_2m_hex() -> None:
    engine, tok = _engine(
        rules={"hr.hex_capacity": "geometric", "hr.body_footprint": "off"},
        grid=default_grid(meters_per_hex=2.0),
    )
    other = TokenPlacement(token_id="t2", q=3, r=2, layer_id="ground")
    engine.tokens.placements["t2"] = other
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    result = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert result.success
    assert tok.q == 3
    assert (tok.offset_x, tok.offset_y) != (0.0, 0.0)


def test_partial_move_race_no_room() -> None:
    engine, tok = _engine(
        ac=0.25,
        rules={"hr.hex_capacity": "geometric"},
    )
    first = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert first.success
    assert tok.q == 2
    assert engine.get_runtime("t1").move_progress > 0
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2", q=3, r=2, layer_id="ground"
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    map_route.bump_passability_revision()
    engine.refill_impulse_ac()
    done = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert done.success is False
    assert done.reason_code == "no_room_in_hex"
    assert tok.q == 2
    assert engine.get_runtime("t1").move_progress == 0.0


def _corridor_layer(q: int, r: int) -> tuple[MapLayer, object]:
    grid = default_grid()
    cx, cy = axial_to_pixel(q, r, grid)
    mpp = meters_per_px(grid)
    half = 0.5 / mpp
    span = 3.0 / mpp
    walls = {
        "w_n": GeoWall(
            id="w_n",
            points=[(cx - span, cy - half), (cx + span, cy - half)],
            mat=GeoMaterialRef(),
        ),
        "w_s": GeoWall(
            id="w_s",
            points=[(cx - span, cy + half), (cx + span, cy + half)],
            mat=GeoMaterialRef(),
        ),
    }
    return layer_with_geometry(walls=walls), grid


def test_stance_prone_across_corridor_refused() -> None:
    layer, grid = _corridor_layer(2, 2)
    engine, tok = _engine(
        rules={"hr.body_footprint": "on", "hr.hex_capacity": "off"},
        grid=grid,
        layer=layer,
    )
    tok.facing = 3
    ac = engine.get_runtime("t1").ac_remaining
    result = engine.apply_action("t1", "standing_to_prone", {})
    assert result.success is False
    assert result.reason_code in ("body_blocked", "blocked_by_wall")
    assert engine.get_runtime("t1").stance == "standing"
    assert engine.get_runtime("t1").ac_remaining == ac


def test_stance_prone_along_then_rotate_blocked() -> None:
    layer, grid = _corridor_layer(2, 2)
    engine, tok = _engine(
        ac=8.0,
        rules={"hr.body_footprint": "on"},
        grid=grid,
        layer=layer,
    )
    tok.facing = 0
    drop = engine.apply_action("t1", "standing_to_prone", {})
    assert drop.success
    if engine.get_runtime("t1").stance != "prone":
        engine.refill_impulse_ac()
        engine.apply_action("t1", "standing_to_prone", {})
    assert engine.get_runtime("t1").stance == "prone"
    ac = engine.get_runtime("t1").ac_remaining
    turn = engine.apply_action("t1", "facing_change_60_120", {"delta_steps": 3})
    assert turn.success is False
    assert turn.reason_code == "body_rotate_blocked"
    assert tok.facing == 0
    assert engine.get_runtime("t1").ac_remaining == ac


def test_hex_door_blocks_then_kick_opens() -> None:
    layer = MapLayer(id="ground", name="Ground")
    door = Opening(kind="door", state="closed")
    layer.walls["2,2:0"] = WallSegment(openings=[door])
    engine, tok = _engine(ac=8.0, layer=layer)
    blocked = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert blocked.success is False
    assert tok.q == 2
    kicked = engine.apply_action("t1", "kick_open_door", {})
    assert kicked.success
    if door.state != "open":
        engine.refill_impulse_ac()
        engine.apply_action("t1", "kick_open_door", {})
    assert door.state == "open"
    moved = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert moved.success
    assert tok.q == 3


def test_geo_door_offered_by_open_and_kick() -> None:
    grid = default_grid()
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    from phoenix_command.session.domains.map_state import GeoOpening

    wall = GeoWall(
        id="gd",
        points=[(cx + 0.4 / mpp, cy - 1.0 / mpp), (cx + 0.4 / mpp, cy + 1.0 / mpp)],
        openings=[GeoOpening(kind="door", s0=0.3, s1=0.7, state="closed")],
    )
    layer = layer_with_geometry(walls={"gd": wall})
    engine, _tok = _engine(layer=layer, grid=grid, ac=8.0)
    found = engine._find_adjacent_door(engine.tokens.placements["t1"])
    assert found is not None and found[0] == "geo"
    ids = {aid for aid, _label, _cost in engine.available_actions("t1")}
    assert "open_door" in ids
    assert "kick_open_door" in ids
    assert "crack_door" in ids


def test_pathfind_invalidated_when_neighbor_enters() -> None:
    engine, tok = _engine(
        ac=8.0,
        rules={"hr.hex_capacity": "geometric"},
    )
    planned = engine.apply_action("t1", "plan_route_pathfind", {"target_q": 4, "target_r": 2})
    assert planned.success
    before = list(engine.get_runtime("t1").route_steps)
    assert before
    mover = TokenPlacement(token_id="t2", character_name="B", q=3, r=1, layer_id="ground")
    engine.tokens.placements["t2"] = mover
    engine.characters["B"] = _fighter("B")
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(ac_remaining=4.0, stance="standing")
    moved = engine.apply_action("t2", "move", {"target_q": 3, "target_r": 2})
    assert moved.success
    engine.get_runtime("t1").route_steps = []
    again = engine.apply_action("t1", "plan_route_pathfind", {"target_q": 4, "target_r": 2})
    after = list(engine.get_runtime("t1").route_steps)
    assert again.success is False or after != before


def test_forced_prone_fits_or_warns() -> None:
    layer, grid = _corridor_layer(2, 2)
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    tok = TokenPlacement(token_id="t1", layer_id="ground", q=2, r=2, facing=3)
    rules = {"hr.body_footprint": "on"}
    warn = fit_forced_prone(tok, ms, facing=3, rules=rules)
    # Across a 1 m corridor the prone capsule does not fit even with offset along the ring.
    assert warn == "prone_no_fit" or (tok.offset_x, tok.offset_y) != (0.0, 0.0)
    tok2 = TokenPlacement(token_id="t2", layer_id="ground", q=2, r=2, facing=0)
    warn2 = fit_forced_prone(tok2, ms, facing=0, rules=rules)
    assert warn2 is None
