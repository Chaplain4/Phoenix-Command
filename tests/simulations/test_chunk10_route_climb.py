"""Chunk 10 BUG-04: route preview includes climb +2 AC from the simulated pose."""

from __future__ import annotations

from phoenix_command.models.character import Character
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoMaterialRef,
    MapState,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.simulations import map_route
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from tests.geometry.builders import default_grid, layer_with_geometry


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


def _table_at(grid, q: int, r: int, *, z_high: float = 0.75, half_m: float = 0.45):
    cx, cy = axial_to_pixel(q, r, grid)
    mpp = meters_per_px(grid)
    hw = half_m / mpp
    return GeoBody(
        id="tbl",
        polygon=[
            (cx - hw, cy - hw),
            (cx + hw, cy - hw),
            (cx + hw, cy + hw),
            (cx - hw, cy + hw),
        ],
        mat=GeoMaterialRef(
            material="common_furniture", thickness=1.0, z_low=0.0, z_high=z_high
        ),
        climbable=True,
        blocks_movement=True,
    )


def _engine(
    layer,
    grid,
    *,
    rules=None,
    ac=20.0,
    q=2,
    r=2,
    ox=0.0,
    oy=0.0,
    facing=0,
    stance="standing",
):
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
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=ac, stance=stance)
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    engine = ImpulseCombatEngine(ic, tokens, ms, {"Fighter": _fighter()})
    engine._set_house_rules(rules or {"hr.body_footprint": "on"})
    return engine, tok


def _hex_cost(engine) -> float:
    rt = engine.get_runtime("t1")
    return sum(
        float(step.get("cost", 0.0))
        for step in rt.route_steps[rt.route_cursor :]
        if step.get("kind") == "hex"
    )


def test_chain_through_center_table_matches_spend() -> None:
    grid = default_grid()
    layer = layer_with_geometry(bodies={"tbl": _table_at(grid, 2, 2)})
    engine, _tok = _engine(layer, grid)
    planned = engine.apply_action(
        "t1", "plan_route_chain", {"target_q": 3, "target_r": 2}
    )
    assert planned.success, planned.message
    preview = _hex_cost(engine)
    est = map_route.estimate_route(
        engine.get_runtime("t1"), _fighter(), current_impulse=0
    )
    assert abs(preview - 2.5) < 1e-6
    assert abs(est.remaining_ac - preview) < 1e-6 or est.remaining_ac >= preview
    before = engine.get_runtime("t1").ac_remaining
    walked = engine.apply_action("t1", "continue_route", {})
    assert walked.success, walked.message
    spent = before - engine.get_runtime("t1").ac_remaining
    assert abs(spent - preview) < 1e-6


def test_pathfind_detours_when_climb_is_dearer() -> None:
    grid = default_grid()
    layer = layer_with_geometry(bodies={"tbl": _table_at(grid, 3, 2)})
    engine, _tok = _engine(layer, grid, q=2, r=2)
    result = engine.apply_action(
        "t1", "plan_route_pathfind", {"target_q": 4, "target_r": 2}
    )
    assert result.success, result.message
    hexes = [
        (int(step["q"]), int(step["r"]))
        for step in engine.get_runtime("t1").route_steps
        if step.get("kind") == "hex"
    ]
    assert (4, 2) in hexes
    assert (3, 2) not in hexes


def test_footprint_off_route_has_no_climb_surcharge() -> None:
    grid = default_grid()
    layer = layer_with_geometry(bodies={"tbl": _table_at(grid, 2, 2)})
    engine, _tok = _engine(layer, grid, rules={"hr.body_footprint": "off"})
    open_engine, _ = _engine(
        layer_with_geometry(), grid, rules={"hr.body_footprint": "off"}
    )
    engine.apply_action("t1", "plan_route_chain", {"target_q": 3, "target_r": 2})
    open_engine.apply_action("t1", "plan_route_chain", {"target_q": 3, "target_r": 2})
    assert abs(_hex_cost(engine) - _hex_cost(open_engine)) < 1e-6


def test_prone_and_facing_route_matches_spend() -> None:
    grid = default_grid()
    layer = layer_with_geometry(bodies={"tbl": _table_at(grid, 2, 2, z_high=0.4)})
    engine, _tok = _engine(layer, grid, stance="prone", facing=3)
    planned = engine.apply_action(
        "t1", "plan_route_chain", {"target_q": 3, "target_r": 2}
    )
    assert planned.success, planned.message
    preview = _hex_cost(engine)
    before = engine.get_runtime("t1").ac_remaining
    walked = engine.apply_action("t1", "continue_route", {})
    assert walked.success, walked.message
    spent = before - engine.get_runtime("t1").ac_remaining
    assert abs(spent - preview) < 1e-6


def test_partial_table_edge_route_matches_spend() -> None:
    grid = default_grid()
    body = _table_at(grid, 2, 2, half_m=0.2)
    cx, cy = axial_to_pixel(2, 2, grid)
    # Shift the small table toward the east edge so the step clips it.
    dx = 0.35 / meters_per_px(grid)
    body.polygon = [(x + dx, y) for x, y in body.polygon]
    layer = layer_with_geometry(bodies={"tbl": body})
    engine, _tok = _engine(layer, grid)
    planned = engine.apply_action(
        "t1", "plan_route_chain", {"target_q": 3, "target_r": 2}
    )
    assert planned.success, planned.message
    preview = _hex_cost(engine)
    before = engine.get_runtime("t1").ac_remaining
    walked = engine.apply_action("t1", "continue_route", {})
    assert walked.success, walked.message
    spent = before - engine.get_runtime("t1").ac_remaining
    assert abs(spent - preview) < 1e-6
    assert preview > 0.5


def test_nonzero_start_offset_route_matches_spend() -> None:
    grid = default_grid()
    layer = layer_with_geometry(bodies={"tbl": _table_at(grid, 2, 2)})
    engine, tok = _engine(layer, grid, ox=0.12, oy=-0.08)
    assert abs(tok.offset_x) + abs(tok.offset_y) > 0.05
    planned = engine.apply_action(
        "t1", "plan_route_chain", {"target_q": 3, "target_r": 2}
    )
    assert planned.success, planned.message
    preview = _hex_cost(engine)
    before = engine.get_runtime("t1").ac_remaining
    walked = engine.apply_action("t1", "continue_route", {})
    assert walked.success, walked.message
    spent = before - engine.get_runtime("t1").ac_remaining
    assert abs(spent - preview) < 1e-6


def test_climbable_z_high_blocks_above_one_meter() -> None:
    grid = default_grid()
    low = layer_with_geometry(bodies={"tbl": _table_at(grid, 3, 2, z_high=1.0)})
    engine, _tok = _engine(low, grid)
    ok = engine.apply_action("t1", "plan_route_chain", {"target_q": 3, "target_r": 2})
    assert ok.success, ok.message
    assert _hex_cost(engine) >= 2.4

    high = layer_with_geometry(bodies={"tbl": _table_at(grid, 3, 2, z_high=1.01)})
    blocked, _ = _engine(high, grid)
    refused = blocked.apply_action(
        "t1", "plan_route_chain", {"target_q": 3, "target_r": 2}
    )
    assert refused.success is False


def test_estimate_refreshes_after_furniture_or_rules_change() -> None:
    grid = default_grid()
    layer = layer_with_geometry(bodies={"tbl": _table_at(grid, 2, 2)})
    engine, _tok = _engine(layer, grid)
    engine.apply_action("t1", "plan_route_chain", {"target_q": 3, "target_r": 2})
    assert _hex_cost(engine) >= 2.4
    layer.geometry["bodies"].pop("tbl")
    map_route.bump_passability_revision()
    engine.refresh_planned_routes()
    cleared = map_route.estimate_route(
        engine.get_runtime("t1"), _fighter(), current_impulse=0
    )
    assert _hex_cost(engine) < 1.0
    assert cleared.remaining_ac < 1.5

    layer.geometry["bodies"]["tbl"] = _table_at(grid, 2, 2)
    engine._set_house_rules({"hr.body_footprint": "off"})
    off = map_route.estimate_route(
        engine.get_runtime("t1"), _fighter(), current_impulse=0
    )
    assert _hex_cost(engine) < 1.0
    assert off.remaining_ac < 1.5
