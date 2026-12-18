"""Chunk 10: geo door leaf, Z8 swing, Z9 passage, 30 degree crack."""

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
    GeoOpening,
    GeoWall,
    MapState,
    Opening,
    WallSegment,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_cover import gather_barrier_crossings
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


def _door_layer(grid, *, angle: float = 0.0, state: str = "closed"):
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    from phoenix_command.session.domains.map_state import GeoDoorLeaf

    opening = GeoOpening(
        kind="door",
        s0=0.35,
        s1=0.65,
        state=state,
        door=GeoDoorLeaf(hinge_at="s0", swing=1, angle_deg=angle),
    )
    wall = GeoWall(
        id="gd",
        points=[(cx + 0.15 / mpp, cy - 1.2 / mpp), (cx + 0.15 / mpp, cy + 1.2 / mpp)],
        openings=[opening],
    )
    return layer_with_geometry(walls={"gd": wall}), opening


def _engine(layer, grid, *, rules=None, ac=8.0):
    ic = ImpulseCombatState(map_mode="combat", impulse=0)
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1", character_name="Fighter", q=2, r=2, facing=0, layer_id="ground"
    )
    tokens.placements["t1"] = tok
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=ac, stance="standing")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    engine = ImpulseCombatEngine(ic, tokens, ms, {"Fighter": _fighter()})
    engine._set_house_rules(rules or {})
    return engine, tok, ms


def _m4():
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if getattr(obj, "name", None) == "M4A1":
            return obj
    raise AssertionError("M4A1")


def test_closed_geo_door_pf_is_door_not_wall() -> None:
    grid = default_grid()
    layer, _opening = _door_layer(grid)
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    shooter = TokenPlacement(token_id="s", q=1, r=2, layer_id="ground")
    target = TokenPlacement(token_id="tgt", q=3, r=2, layer_id="ground")
    from phoenix_command.simulations.los_context import LosContext

    ctx = LosContext.build({"geometry.los": "on"}, revision=1)
    crossings = gather_barrier_crossings(ms, shooter, target, ctx=ctx)
    door_hits = [c for c in crossings if ":leaf:" in c.label]
    assert len(door_hits) == 1, crossings
    assert door_hits[0].pf in (0.3, 2.0)
    assert not any(c.label.startswith("Geo (gd)") for c in crossings)


def test_crack_leaf_blocks_move_and_muzzle() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid, angle=30.0)
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    tok = TokenPlacement(token_id="t1", q=2, r=2, layer_id="ground")
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    stand = why_not_stand(tok, ms, stance="standing", rules=rules, revision=1)
    # Token at hex center may or may not sit on the leaf; probe a point on the leaf.
    world = GeoWorld.from_layer(layer, grid, revision=2)
    leaves = [s for s in world.segments if s.kind == "door_leaf"]
    assert leaves
    leaf = leaves[0]
    from phoenix_command.geometry.placement import movement_wall_segments
    from phoenix_command.geometry.primitives import Vec2

    segs = movement_wall_segments(ms, layer, revision=3)
    assert any(":leaf:" in eid for eid, _seg in segs)
    mid = leaf.segment.a + (leaf.segment.b - leaf.segment.a) * 0.5
    # Shoulder just on the swing side of the leaf, facing across it.
    center = Vec2(mid.x - 0.15, mid.y)
    res = muzzle_blocked(
        center,
        0.0,
        _m4(),
        WeaponReady.SHOULDERED,
        world,
        "standing",
        layer=layer,
    )
    assert res.blocked is True
    assert any(":leaf:" in bid for bid in res.blocked_by)
    _ = stand, opening


def test_z8_refuse_does_not_materialize_legacy_door() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid)
    opening.door = None
    engine, _tok, _ms = _engine(
        layer, grid, rules={"hr.door_swing": "block", "hr.body_footprint": "on"}
    )
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.35,
        offset_y=0.15,
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    ac = engine.get_runtime("t1").ac_remaining
    blocked = engine.apply_action("t1", "open_door", {})
    assert blocked.success is False
    assert blocked.reason_code == "door_swing_blocked"
    assert engine.get_runtime("t1").ac_remaining == ac
    assert opening.door is None


def test_z8_block_warn_off() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid)
    engine, tok, ms = _engine(
        layer, grid, rules={"hr.door_swing": "block", "hr.body_footprint": "on"}
    )
    # Ally in the swing sector: just inside the door, offset toward the swing.
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.35,
        offset_y=0.15,
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    ac = engine.get_runtime("t1").ac_remaining
    blocked = engine.apply_action("t1", "open_door", {})
    assert blocked.success is False
    assert blocked.reason_code == "door_swing_blocked"
    assert engine.get_runtime("t1").ac_remaining == ac
    assert opening.state == "closed"
    assert opening.door is not None and opening.door.angle_deg == 0.0

    engine._set_house_rules({"hr.door_swing": "off"})
    opened = engine.apply_action("t1", "open_door", {})
    assert opened.success
    assert opening.state == "open"


def test_z9_closed_geo_door_blocks_until_open() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid)
    engine, tok, ms = _engine(
        layer, grid, rules={"hr.body_footprint": "on", "hr.door_swing": "off"}
    )
    closed = why_not_stand(tok, ms, stance="standing", rules=engine._house_rules())
    assert closed.ok is False
    engine.apply_action("t1", "open_door", {})
    if opening.state != "open":
        engine.refill_impulse_ac()
        engine.apply_action("t1", "open_door", {})
    assert opening.state == "open"
    opened = why_not_stand(tok, ms, stance="standing", rules=engine._house_rules())
    assert opened.ok is True


def test_geo_door_beats_hex_door() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid)
    layer.walls["2,2:0"] = WallSegment(openings=[Opening(kind="door", state="closed")])
    engine, _tok, _ms = _engine(layer, grid, rules={"hr.door_swing": "off"})
    found = engine._find_adjacent_door(engine.tokens.placements["t1"])
    assert found is not None and found[0] == "geo"
    engine.apply_action("t1", "crack_door", {})
    assert opening.door is not None
    assert abs(opening.door.angle_deg - 30.0) < 1e-6
    assert opening.state == "closed"
    engine.refill_impulse_ac()
    engine.apply_action("t1", "open_door", {})
    if opening.state != "open":
        engine.refill_impulse_ac()
        engine.apply_action("t1", "open_door", {})
    assert opening.state == "open"


def test_crack_available_to_dazed() -> None:
    from phoenix_command.simulations.map_wounds import can_perform_action

    rt = TokenCombatRuntime(incap_effect="Dazed", stance="standing", ac_remaining=4)
    assert can_perform_action(rt, "crack_door") is None


def test_menu_offers_geo_open_kick_crack() -> None:
    grid = default_grid()
    layer, _opening = _door_layer(grid)
    engine, _tok, _ms = _engine(layer, grid)
    ids = {aid for aid, _label, _cost in engine.available_actions("t1")}
    assert {"open_door", "kick_open_door", "crack_door"} <= ids


def test_z8_warn_opens_with_warning() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid)
    engine, _tok, _ms = _engine(
        layer, grid, rules={"hr.door_swing": "warn", "hr.body_footprint": "on"}
    )
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.35,
        offset_y=0.15,
    )
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    opened = engine.apply_action("t1", "open_door", {})
    assert opened.success
    assert opened.warnings
    assert opening.state == "open"


def test_crack_from_thirty_refuses() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid, angle=30.0)
    engine, _tok, _ms = _engine(layer, grid, rules={"hr.door_swing": "off"})
    ac = engine.get_runtime("t1").ac_remaining
    refused = engine.apply_action("t1", "crack_door", {})
    assert refused.success is False
    assert engine.get_runtime("t1").ac_remaining == ac
    assert opening.door is not None
    assert abs(opening.door.angle_deg - 30.0) < 1e-6


def test_thirty_degree_los_gap_and_leaf() -> None:
    from phoenix_command.geometry.los import crossings_between
    from phoenix_command.geometry.primitives import Vec2
    from phoenix_command.simulations.map_doors import leaf_segment_m, point_on_wall_m

    grid = default_grid()
    layer, opening = _door_layer(grid, angle=30.0)
    wall = layer.geometry["walls"]["gd"]
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    world = GeoWorld.from_layer(layer, grid, revision=9)
    leaf = leaf_segment_m(wall, opening, ms)
    assert leaf is not None
    mid_leaf = leaf.a + (leaf.b - leaf.a) * 0.5
    gap = point_on_wall_m(wall, ms, 0.62)
    assert gap is not None
    # Ray through the swung leaf.
    hit_leaf = crossings_between(
        world,
        Vec2(mid_leaf.x - 0.4, mid_leaf.y),
        1.2,
        Vec2(mid_leaf.x + 0.4, mid_leaf.y),
        1.2,
        layer=layer,
    )
    assert any(":leaf:" in c.element_id for c in hit_leaf)
    assert all(c.element_id != "gd" or ":leaf:" in c.element_id for c in hit_leaf)
    assert all(seg.element_id != "gd" for seg in world.segments if seg.kind == "door_leaf")
    # Ray through the wall gap away from the leaf.
    hit_gap = crossings_between(
        world,
        Vec2(gap.x - 0.35, gap.y),
        1.2,
        Vec2(gap.x + 0.35, gap.y),
        1.2,
        layer=layer,
    )
    assert not any(":leaf:" in c.element_id for c in hit_gap)


def test_thirty_degree_move_hits_leaf() -> None:
    grid = default_grid()
    layer, opening = _door_layer(grid, angle=30.0)
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    world = GeoWorld.from_layer(layer, grid, revision=11)
    leaves = [s for s in world.segments if s.kind == "door_leaf"]
    assert leaves
    mid = leaves[0].segment.a + (leaves[0].segment.b - leaves[0].segment.a) * 0.5
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, pixel_to_axial

    mpp = meters_per_px(grid)
    px = float(grid.origin_x) + mid.x / mpp
    py = float(grid.origin_y) + mid.y / mpp
    q, r = pixel_to_axial(px, py, grid)
    cx, cy = axial_to_pixel(int(q), int(r), grid)
    tok = TokenPlacement(
        token_id="t1",
        q=int(q),
        r=int(r),
        layer_id="ground",
        offset_x=(px - cx) * mpp,
        offset_y=(py - cy) * mpp,
    )
    hit = why_not_stand(
        tok,
        ms,
        stance="standing",
        rules={"hr.body_footprint": "on"},
        revision=11,
    )
    assert hit.ok is False
    _ = opening


def _wall_door(grid, dist_m: float, *, swing: int = 1, hinge: str = "s0", angle: float = 0.0):
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    from phoenix_command.session.domains.map_state import GeoDoorLeaf

    opening = GeoOpening(
        kind="door",
        s0=0.35,
        s1=0.65,
        state="closed",
        door=GeoDoorLeaf(hinge_at=hinge, swing=swing, angle_deg=angle),
    )
    wall = GeoWall(
        id="gd",
        points=[
            (cx + dist_m / mpp, cy - 1.2 / mpp),
            (cx + dist_m / mpp, cy + 1.2 / mpp),
        ],
        openings=[opening],
    )
    return layer_with_geometry(walls={"gd": wall}), opening


def _crack_engine(layer, grid, *, rules, ac=8.0, ox=0.0, facing=0, stance="standing"):
    engine, tok, ms = _engine(layer, grid, rules=rules, ac=ac)
    tok.offset_x = ox
    tok.facing = facing
    engine.impulse_combat.token_runtime["t1"].stance = stance
    return engine, tok, ms


def test_crack_refuses_when_leaf_hits_opener() -> None:
    grid = default_grid()
    rules_off = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    rules_block = {"hr.body_footprint": "on", "hr.door_swing": "block"}
    for rules in (rules_off, rules_block):
        layer, opening = _wall_door(grid, 0.5, swing=1)
        engine, tok, ms = _crack_engine(layer, grid, rules=rules)
        ac = engine.get_runtime("t1").ac_remaining
        angle = float(opening.door.angle_deg)
        refused = engine.apply_action("t1", "crack_door", {})
        assert refused.success is False
        assert refused.reason_code == "door_swing_blocked"
        assert engine.get_runtime("t1").ac_remaining == ac
        assert abs(float(opening.door.angle_deg) - angle) < 1e-9
        stand = why_not_stand(tok, ms, stance="standing", rules=rules)
        assert stand.ok


def test_crack_ok_when_opener_clear() -> None:
    from phoenix_command.simulations import map_route

    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    for dist, swing in ((0.5, -1), (0.6, 1)):
        layer, opening = _wall_door(grid, dist, swing=swing)
        engine, tok, ms = _crack_engine(layer, grid, rules=rules)
        done = engine.apply_action("t1", "crack_door", {})
        assert done.success, done.message
        map_route.bump_passability_revision()
        stand = why_not_stand(tok, ms, stance="standing", rules=rules)
        assert stand.ok
        assert abs(float(opening.door.angle_deg) - 30.0) < 1e-6


def test_crack_edges_hinge_stance_offset_and_walls() -> None:
    from phoenix_command.simulations import map_route

    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    cases = [
        (0.45, 1, "s0", 0.0, 0, "standing", False),
        (0.45, -1, "s0", 0.0, 0, "standing", True),
        (0.5, 1, "s1", 0.0, 0, "standing", True),
        (0.5, -1, "s1", 0.0, 0, "standing", False),
        (0.5, 1, "s0", -0.2, 0, "standing", True),
        (0.5, 1, "s0", 0.0, 3, "prone", False),
        (0.5, 1, "s0", 0.0, 0, "kneeling", False),
        (0.6, 1, "s0", 0.0, 0, "standing", True),
    ]
    for dist, swing, hinge, ox, facing, stance, expect_ok in cases:
        layer, opening = _wall_door(grid, dist, swing=swing, hinge=hinge)
        engine, tok, ms = _crack_engine(
            layer, grid, rules=rules, ox=ox, facing=facing, stance=stance
        )
        ac = engine.get_runtime("t1").ac_remaining
        angle = float(opening.door.angle_deg)
        res = engine.apply_action("t1", "crack_door", {})
        if expect_ok:
            assert res.success, (dist, swing, hinge, ox, stance, res.message)
            map_route.bump_passability_revision()
            assert why_not_stand(tok, ms, stance=stance, rules=rules).ok
        else:
            assert res.success is False
            assert res.reason_code == "door_swing_blocked"
            assert engine.get_runtime("t1").ac_remaining == ac
            assert abs(float(opening.door.angle_deg) - angle) < 1e-9


def test_successful_door_actions_keep_opener_standable() -> None:
    from phoenix_command.simulations import map_route

    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    for action in ("crack_door", "open_door", "kick_open_door"):
        layer, opening = _wall_door(grid, 0.6, swing=1)
        engine, tok, ms = _crack_engine(layer, grid, rules=rules, ac=12.0)
        res = engine.apply_action("t1", action, {})
        assert res.success, (action, res.message)
        if action != "crack_door" and opening.state != "open":
            engine.refill_impulse_ac()
            res = engine.apply_action("t1", action, {})
            assert res.success, (action, res.message)
        map_route.bump_passability_revision()
        assert why_not_stand(tok, ms, stance="standing", rules=rules).ok


def test_open_kick_from_thirty_ignore_opener_leaf() -> None:
    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    for action in ("open_door", "kick_open_door"):
        layer, opening = _wall_door(grid, 0.5, swing=1, angle=30.0)
        engine, tok, ms = _crack_engine(layer, grid, rules=rules, ac=12.0)
        # Force the 30 deg leaf onto the opener, then finish the door.
        opening.door.angle_deg = 30.0
        res = engine.apply_action("t1", action, {})
        assert res.success, (action, res.message)
        if opening.state != "open":
            engine.refill_impulse_ac()
            res = engine.apply_action("t1", action, {})
            assert res.success, (action, res.message)
        assert opening.state == "open"


def test_crack_footprint_off_keeps_old_behavior() -> None:
    grid = default_grid()
    layer, opening = _wall_door(grid, 0.5, swing=1)
    engine, _tok, _ms = _crack_engine(
        layer, grid, rules={"hr.body_footprint": "off", "hr.door_swing": "off"}
    )
    res = engine.apply_action("t1", "crack_door", {})
    assert res.success
    assert abs(float(opening.door.angle_deg) - 30.0) < 1e-6


def test_crack_blocked_by_lists_opener_and_ally() -> None:
    grid = default_grid()
    layer, opening = _wall_door(grid, 0.5, swing=1)
    engine, _tok, _ms = _crack_engine(
        layer, grid, rules={"hr.body_footprint": "on", "hr.door_swing": "block"}
    )
    engine.tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.35,
        offset_y=0.15,
    )
    engine.characters["Ally"] = _fighter()
    engine.impulse_combat.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    engine.tokens.placements["t3"] = TokenPlacement(
        token_id="t3",
        character_name="Ally2",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.32,
        offset_y=-0.18,
    )
    engine.characters["Ally2"] = _fighter()
    engine.impulse_combat.token_runtime["t3"] = TokenCombatRuntime(stance="standing")
    res = engine.apply_action("t1", "crack_door", {})
    assert res.success is False
    assert res.reason_code == "door_swing_blocked"
    assert "t1" in res.blocked_by
    assert "t2" in res.blocked_by
    assert "t3" in res.blocked_by
    assert abs(float(opening.door.angle_deg)) < 1e-9


def test_pending_crack_rechecks_and_refunds_progress() -> None:
    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    layer, opening = _wall_door(grid, 0.5, swing=1)
    engine, tok, _ms = _crack_engine(layer, grid, rules=rules, ac=0.5, ox=-0.2)
    first = engine.apply_action("t1", "crack_door", {})
    assert first.success
    rt = engine.get_runtime("t1")
    assert rt.pending_action_id == "crack_door"
    progress = float(rt.pending_progress_ac)
    assert progress > 0
    tok.offset_x = 0.0
    engine.refill_impulse_ac()
    ac_before = float(rt.ac_remaining)
    done = engine.apply_action("t1", "crack_door", {})
    assert done.success is False
    assert done.reason_code == "door_swing_blocked"
    assert abs(float(opening.door.angle_deg)) < 1e-9
    # Refund only the AC already sitting in pending_progress_ac.
    assert abs(float(rt.ac_remaining) - (ac_before + progress)) < 1e-6
    assert rt.pending_action_id is None


def test_crack_complete_recheck_refunds_current_progress(monkeypatch) -> None:
    from phoenix_command.simulations import map_doors

    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    layer, opening = _wall_door(grid, 0.5, swing=1)
    engine, tok, _ms = _crack_engine(layer, grid, rules=rules, ac=8.0, ox=-0.2)
    calls = {"n": 0}
    real = map_doors.leaf_hits_placement

    def _flip(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return False
        return True

    monkeypatch.setattr(map_doors, "leaf_hits_placement", _flip)
    rt = engine.get_runtime("t1")
    ac = float(rt.ac_remaining)
    spent0 = float(rt.ac_spent_this_impulse)
    done = engine.apply_action("t1", "crack_door", {})
    assert done.success is False
    assert done.reason_code == "door_swing_blocked"
    assert abs(float(opening.door.angle_deg)) < 1e-9
    assert abs(float(rt.ac_remaining) - ac) < 1e-6
    assert abs(float(rt.ac_spent_this_impulse) - spent0) < 1e-6
    assert rt.pending_action_id is None
    _ = tok, real


def test_leaf_stuck_pose_can_step_clear() -> None:
    from phoenix_command.geometry.placement import why_not_enter
    from phoenix_command.simulations import map_route
    from phoenix_command.simulations.hex_frame import axial_neighbors

    grid = default_grid()
    rules = {"hr.body_footprint": "on", "hr.door_swing": "off"}
    layer, opening = _wall_door(grid, 0.5, swing=1)
    engine, tok, ms = _crack_engine(
        layer,
        grid,
        rules={"hr.body_footprint": "off", "hr.door_swing": "off"},
    )
    cracked = engine.apply_action("t1", "crack_door", {})
    assert cracked.success
    engine._set_house_rules(rules)
    map_route.bump_passability_revision()
    stuck = why_not_stand(tok, ms, stance="standing", rules=rules)
    assert stuck.ok is False
    cleared = False
    for nq, nr, _edge in axial_neighbors(2, 2, "flat"):
        step = why_not_enter(
            tok,
            ms,
            dest_q=nq,
            dest_r=nr,
            dest_offset_x=0.0,
            dest_offset_y=0.0,
            stance="standing",
            rules=rules,
            revision=map_route.passability_revision(),
        )
        if step.ok:
            cleared = True
            break
    assert cleared
    # A solid wall on the far side still blocks.
    layer2, _op2 = _wall_door(grid, 0.5, swing=1, angle=30.0)
    engine2, tok2, ms2 = _crack_engine(layer2, grid, rules=rules)
    into_wall = why_not_enter(
        tok2,
        ms2,
        dest_q=3,
        dest_r=2,
        dest_offset_x=0.0,
        dest_offset_y=0.0,
        stance="standing",
        rules=rules,
        revision=map_route.passability_revision(),
    )
    assert into_wall.ok is False
    _ = opening
