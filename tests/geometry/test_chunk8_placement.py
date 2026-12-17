"""Chunk 8: placement can_stand / can_rotate and mixed house-rule modes."""

from __future__ import annotations

from phoenix_command.geometry.placement import (
    can_rotate,
    can_stand,
    pick_offset,
    why_not_rotate,
    why_not_stand,
)
from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    MapLayer,
    MapState,
    WallSegment,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from tests.geometry.builders import default_grid, layer_with_geometry, map_with_layer

Q0, R0 = 2, 2


def _map_empty() -> MapState:
    layer = MapLayer(id="ground", name="Ground")
    return map_with_layer(layer, default_grid())


def _tok(tid: str, **kwargs) -> TokenPlacement:
    data = dict(token_id=tid, layer_id="ground", q=Q0, r=R0, facing=0)
    data.update(kwargs)
    return TokenPlacement(**data)


def _corridor_map(*, along_x: bool = True) -> MapState:
    """Two parallel geo walls 1.0 m apart around hex (2,2)."""
    grid = default_grid()
    cx, cy = axial_to_pixel(Q0, R0, grid)
    mpp = meters_per_px(grid)
    half = 0.5
    span = 3.0
    if along_x:
        y1 = cy - half / mpp
        y2 = cy + half / mpp
        x0 = cx - span / mpp
        x1 = cx + span / mpp
        walls = {
            "w_n": GeoWall(
                id="w_n",
                points=[(x0, y1), (x1, y1)],
                mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            ),
            "w_s": GeoWall(
                id="w_s",
                points=[(x0, y2), (x1, y2)],
                mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            ),
        }
    else:
        x1 = cx - half / mpp
        x2 = cx + half / mpp
        y0 = cy - span / mpp
        y1 = cy + span / mpp
        walls = {
            "w_w": GeoWall(id="w_w", points=[(x1, y0), (x1, y1)]),
            "w_e": GeoWall(id="w_e", points=[(x2, y0), (x2, y1)]),
        }
    layer = layer_with_geometry(walls=walls)
    return map_with_layer(layer, grid)


def test_defaults_off_and_lateral_still_last() -> None:
    assert HOUSE_RULE_DEFAULTS["hr.body_footprint"] == "off"
    assert HOUSE_RULE_DEFAULTS["hr.hex_capacity"] == "off"
    keys = list(HOUSE_RULE_DEFAULTS)
    assert keys[-1] == "hr.lateral_occlusion"
    assert keys.index("hr.body_footprint") < keys.index("hr.lateral_occlusion")
    assert keys.index("hr.hex_capacity") < keys.index("hr.lateral_occlusion")
    assert keys.index("hr.door_swing") < keys.index("hr.lateral_occlusion")


def test_both_off_ignores_walls_and_overlap() -> None:
    ms = _corridor_map()
    a = _tok("a")
    b = _tok("b")
    rules = {"hr.body_footprint": "off", "hr.hex_capacity": "off"}
    assert can_stand(
        a, ms, stance="prone", tokens={"a": a, "b": b}, rules=rules
    )


def test_footprint_on_capacity_off_prone_across_blocked() -> None:
    ms = _corridor_map(along_x=True)
    tok = _tok("a", facing=3)  # 90 deg: along +Y, across the 1 m corridor
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    hit = why_not_stand(tok, ms, stance="prone", rules=rules)
    assert hit.ok is False
    assert hit.reason_code == "blocked_by_wall"


def test_footprint_on_prone_along_corridor_ok() -> None:
    ms = _corridor_map(along_x=True)
    tok = _tok("a", facing=0)  # east, along corridor
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    assert can_stand(tok, ms, stance="prone", rules=rules)


def test_invalid_start_pose_may_rotate_into_valid_pose() -> None:
    grid = default_grid()
    mpp = meters_per_px(grid)
    cx, cy = axial_to_pixel(Q0, R0, grid)
    wall = GeoWall(
        id="nub",
        points=[(cx + 0.8 / mpp, cy - 0.12 / mpp), (cx + 0.8 / mpp, cy + 0.12 / mpp)],
        mat=GeoMaterialRef(),
    )
    ms = map_with_layer(layer_with_geometry(walls={"nub": wall}), grid)
    tok = _tok("a", facing=0)
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    assert why_not_stand(tok, ms, stance="prone", facing=0, rules=rules).ok is False
    dest = None
    for face in range(1, 12):
        if why_not_stand(tok, ms, stance="prone", facing=face, rules=rules).ok:
            trial = why_not_rotate(tok, ms, new_facing=face, stance="prone", rules=rules)
            if trial.ok:
                dest = face
                break
    assert dest is not None
    assert why_not_rotate(tok, ms, new_facing=0, stance="prone", rules=rules).ok is False


def test_rotate_from_along_to_across_blocked() -> None:
    ms = _corridor_map(along_x=True)
    tok = _tok("a", facing=0)
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    assert can_stand(tok, ms, stance="prone", rules=rules)
    hit = why_not_rotate(
        tok, ms, new_facing=3, stance="prone", rules=rules
    )
    assert hit.ok is False
    assert hit.reason_code == "body_rotate_blocked"
    assert can_rotate(tok, ms, new_facing=3, stance="prone", rules=rules) is False


def test_capacity_geometric_footprint_off_overlap() -> None:
    ms = _map_empty()
    a = _tok("a")
    b = _tok("b")
    rules = {"hr.body_footprint": "off", "hr.hex_capacity": "geometric"}
    hit = why_not_stand(
        b, ms, stance="standing", tokens={"a": a, "b": b}, rules=rules
    )
    assert hit.ok is False
    assert hit.reason_code == "no_room_in_hex"


def test_capacity_off_allows_two_standing_centers() -> None:
    ms = _map_empty()
    a = _tok("a")
    b = _tok("b")
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    assert can_stand(
        b, ms, stance="standing", tokens={"a": a, "b": b}, rules=rules
    )


def test_pick_offset_deterministic_and_repeatable() -> None:
    ms = _map_empty()
    a = _tok("a")
    b = _tok("b")
    rules = {"hr.body_footprint": "off", "hr.hex_capacity": "geometric"}
    first = pick_offset(
        b, ms, stance="standing", tokens={"a": a, "b": b}, rules=rules
    )
    second = pick_offset(
        b, ms, stance="standing", tokens={"a": a, "b": b}, rules=rules
    )
    assert first == second


def test_closed_geo_door_blocks_open_cut_along_length() -> None:
    grid = default_grid()
    cx, cy = axial_to_pixel(Q0, R0, grid)
    mpp = meters_per_px(grid)
    # Wall through hex center along Y; door covers the middle.
    wall = GeoWall(
        id="doorwall",
        points=[(cx, cy - 2.0 / mpp), (cx, cy + 2.0 / mpp)],
        openings=[GeoOpening(kind="door", s0=0.35, s1=0.65, state="closed")],
    )
    layer = layer_with_geometry(walls={"doorwall": wall})
    ms = map_with_layer(layer, grid)
    tok = _tok("a")
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    closed = why_not_stand(tok, ms, stance="standing", rules=rules)
    assert closed.ok is False
    wall.openings[0].state = "open"
    opened = why_not_stand(tok, ms, stance="standing", rules=rules)
    assert opened.ok is True


def test_closed_hex_door_blocks_capsule() -> None:
    layer = MapLayer(id="ground", name="Ground")
    layer.walls[f"{Q0},{R0}:0"] = WallSegment(
        openings=[],
    )
    from phoenix_command.session.domains.map_state import Opening

    layer.walls[f"{Q0},{R0}:0"] = WallSegment(
        openings=[Opening(kind="door", state="closed")]
    )
    grid = default_grid()
    ms = map_with_layer(layer, grid)
    from phoenix_command.gui.utils.hex_geometry import edge_midpoint

    mx, my = edge_midpoint(Q0, R0, 0, grid)
    cx, cy = axial_to_pixel(Q0, R0, grid)
    mpp = meters_per_px(grid)
    # Shift toward the SE edge so the standing circle meets the closed door.
    tok = _tok(
        "a",
        offset_x=(mx - cx) * mpp * 0.56,
        offset_y=(my - cy) * mpp * 0.56,
    )
    rules = {"hr.body_footprint": "on", "hr.hex_capacity": "off"}
    hit = why_not_stand(tok, ms, stance="standing", rules=rules)
    # Shift 0.28 m toward the edge so the standing polygon overlaps the door.
    assert hit.ok is False
    assert hit.reason_code == "blocked_by_wall"
    layer.walls[f"{Q0},{R0}:0"].openings[0].state = "open"
    assert can_stand(tok, ms, stance="standing", rules=rules)


def test_old_session_missing_keys_stay_off() -> None:
    from phoenix_command.session.domains.house_rules import house_rules_from_dict

    rules = house_rules_from_dict({})
    assert rules["hr.body_footprint"] == "off"
    assert rules["hr.hex_capacity"] == "off"
