"""Chunk 10: geo windows, furniture collision, climb +2 AC."""

from __future__ import annotations

from phoenix_command.geometry.placement import why_not_stand
from phoenix_command.geometry.weapon import muzzle_blocked
from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.geometry.world import GeoWorld, meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.models.character import Character
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    MapState,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_doors import geo_climb_landing, geo_token_side
from tests.geometry.builders import default_grid, layer_with_geometry
import phoenix_command.item_database.weapons as wm


def _fighter() -> Character:
    return Character(
        name="Fighter",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )


def _m4():
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if getattr(obj, "name", None) == "M4A1":
            return obj
    raise AssertionError("M4A1")


def _engine(layer, grid, *, rules=None, ac=12.0, q=2, r=2, ox=0.0, oy=0.0, facing=0):
    ic = ImpulseCombatState(map_mode="combat", impulse=0)
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1",
        character_name="Fighter",
        q=q,
        r=r,
        facing=facing,
        layer_id="ground",
        offset_x=ox,
        offset_y=oy,
    )
    tokens.placements["t1"] = tok
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=ac, stance="standing")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    engine = ImpulseCombatEngine(ic, tokens, ms, {"Fighter": _fighter()})
    engine._set_house_rules(rules or {})
    return engine, tok, ms


def _window_layer(grid, *, state="closed"):
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    wall = GeoWall(
        id="gw",
        points=[(cx + 0.2 / mpp, cy - 1.2 / mpp), (cx + 0.2 / mpp, cy + 1.2 / mpp)],
        openings=[
            GeoOpening(kind="window", s0=0.35, s1=0.65, state=state, sill_height=0.9)
        ],
        width_m=0.15,
    )
    return layer_with_geometry(walls={"gw": wall}), wall


def _table_layer(grid, *, climbable: bool, z_high: float = 0.75, z_low: float = 0.0):
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    hw = 0.45 / mpp
    body = GeoBody(
        id="tbl",
        polygon=[
            (cx - hw, cy - hw),
            (cx + hw, cy - hw),
            (cx + hw, cy + hw),
            (cx - hw, cy + hw),
        ],
        mat=GeoMaterialRef(
            material="common_furniture", thickness=1.0, z_low=z_low, z_high=z_high
        ),
        climbable=climbable,
        blocks_movement=True,
    )
    return layer_with_geometry(bodies={"tbl": body})


def test_geo_climb_opens_closed_window() -> None:
    grid = default_grid()
    layer, wall = _window_layer(grid, state="closed")
    engine, tok, _ms = _engine(layer, grid)
    ids = {aid for aid, _l, _c in engine.available_actions("t1")}
    assert "climb_through_window" in ids
    result = engine.apply_action("t1", "climb_through_window", {})
    assert result.success, result.message
    assert wall.openings[0].state == "open"
    assert (tok.q, tok.r) != (2, 2) or abs(tok.offset_x) + abs(tok.offset_y) > 0.05


def test_geo_climb_out_of_bounds_keeps_ac() -> None:
    grid = default_grid(cols=3, rows=3)
    cx, cy = axial_to_pixel(0, 0, grid)
    mpp = meters_per_px(grid)
    wall = GeoWall(
        id="edge",
        points=[(cx - 0.2 / mpp, cy - 1.0 / mpp), (cx - 0.2 / mpp, cy + 1.0 / mpp)],
        openings=[GeoOpening(kind="window", s0=0.3, s1=0.7, state="open")],
    )
    layer = layer_with_geometry(walls={"edge": wall})
    engine, tok, _ms = _engine(layer, grid, q=0, r=0, ac=8.0)
    ac = engine.get_runtime("t1").ac_remaining
    result = engine.apply_action("t1", "climb_through_window", {})
    assert result.success is False
    assert engine.get_runtime("t1").ac_remaining == ac
    assert tok.q == 0 and tok.r == 0


def test_geo_climb_same_hex_sets_offset() -> None:
    grid = default_grid()
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    # Short wall wholly inside the hex.
    wall = GeoWall(
        id="inhex",
        points=[(cx + 0.05 / mpp, cy - 0.25 / mpp), (cx + 0.05 / mpp, cy + 0.25 / mpp)],
        openings=[GeoOpening(kind="window", s0=0.2, s1=0.8, state="closed")],
        width_m=0.1,
    )
    layer = layer_with_geometry(walls={"inhex": wall})
    engine, tok, ms = _engine(layer, grid, ox=-0.15)
    landed = geo_climb_landing(wall, wall.openings[0], ms, tok)
    assert landed is not None
    result = engine.apply_action("t1", "climb_through_window", {})
    assert result.success, result.message
    assert tok.q == 2 and tok.r == 2
    assert abs(tok.offset_x) + abs(tok.offset_y) > 0.02


def test_geo_climb_occupied_landing_keeps_window() -> None:
    grid = default_grid()
    layer, wall = _window_layer(grid, state="closed")
    engine, tok, ms = _engine(
        layer, grid, rules={"hr.hex_capacity": "geometric", "hr.body_footprint": "off"}
    )
    landed = geo_climb_landing(wall, wall.openings[0], ms, tok)
    assert landed is not None
    nq, nr, ox, oy = landed
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=nq,
        r=nr,
        layer_id="ground",
        offset_x=ox,
        offset_y=oy,
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    ac = engine.get_runtime("t1").ac_remaining
    result = engine.apply_action("t1", "climb_through_window", {})
    assert result.success is False
    assert result.reason_code == "no_room_in_hex"
    assert engine.get_runtime("t1").ac_remaining == ac
    assert wall.openings[0].state == "closed"


def test_token_on_wall_line_lands_against_facing() -> None:
    grid = default_grid()
    layer, wall = _window_layer(grid, state="open")
    # Token exactly on the wall line; facing east (+x), landing is opposite.
    ox = 0.2
    _engine_obj, tok, ms = _engine(layer, grid, ox=ox, facing=0)
    side = geo_token_side(wall, wall.openings[0], ms, tok)
    assert side in (-1, 1)
    landed = geo_climb_landing(wall, wall.openings[0], ms, tok)
    assert landed is not None
    _q, _r, land_ox, _land_oy = landed
    assert land_ox < ox


def test_furniture_off_does_not_block() -> None:
    grid = default_grid()
    layer = _table_layer(grid, climbable=False)
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    tok = TokenPlacement(token_id="t1", q=2, r=2, layer_id="ground")
    hit = why_not_stand(tok, ms, stance="standing", rules={"hr.body_footprint": "off"})
    assert hit.ok is True


def test_furniture_on_blocks_or_climbs() -> None:
    grid = default_grid()
    rules = {"hr.body_footprint": "on"}
    blocked_layer = _table_layer(grid, climbable=False)
    ms = MapState(grid=grid, layers=[blocked_layer], active_layer_id="ground")
    tok = TokenPlacement(token_id="t1", q=2, r=2, layer_id="ground")
    stand = why_not_stand(tok, ms, stance="standing", rules=rules, revision=1)
    prone = why_not_stand(tok, ms, stance="prone", rules=rules, revision=1)
    assert stand.ok is False and stand.reason_code == "body_blocked"
    assert prone.ok is False
    high = _table_layer(grid, climbable=False, z_low=2.0, z_high=2.4)
    ms_high = MapState(grid=grid, layers=[high], active_layer_id="ground")
    free = why_not_stand(tok, ms_high, stance="standing", rules=rules, revision=2)
    assert free.ok is True

    climb_layer = _table_layer(grid, climbable=True)
    engine, _tok, _ms = _engine(climb_layer, grid, rules=rules, ac=8.0)
    before = engine.get_runtime("t1").ac_remaining
    moved = engine.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert moved.success, moved.message
    spent = before - engine.get_runtime("t1").ac_remaining
    engine2, _t2, _m2 = _engine(
        layer_with_geometry(), grid, rules=rules, ac=8.0
    )
    before2 = engine2.get_runtime("t1").ac_remaining
    moved2 = engine2.apply_action("t1", "move", {"target_q": 3, "target_r": 2})
    assert moved2.success
    spent2 = before2 - engine2.get_runtime("t1").ac_remaining
    assert spent >= spent2 + 1.9


def test_muzzle_standing_clears_table_prone_hits() -> None:
    grid = default_grid()
    layer = _table_layer(grid, climbable=False)
    world = GeoWorld.from_layer(layer, grid, revision=3)
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    from phoenix_command.geometry.primitives import Vec2

    center = Vec2((cx - grid.origin_x) * mpp, (cy - grid.origin_y) * mpp)
    stand = muzzle_blocked(
        center, 0.0, _m4(), WeaponReady.SHOULDERED, world, "standing", layer=layer
    )
    prone = muzzle_blocked(
        center, 0.0, _m4(), WeaponReady.SHOULDERED, world, "prone", layer=layer
    )
    assert stand.blocked is False
    assert prone.blocked is True
