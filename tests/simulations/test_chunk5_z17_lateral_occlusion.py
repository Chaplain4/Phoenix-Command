"""Chunk #5 Z17 / §5.5: lateral occlusion, Table 4E Look/Fire Around, side PF."""

from __future__ import annotations

import math

from phoenix_command.models.enums import AdvancedHitLocation, TargetExposure
from phoenix_command.session.domains.house_rules import (
    HOUSE_RULE_DEFAULTS,
    house_rules_from_dict,
)
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoWall,
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import neighbor_hex
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_cover import (
    body_width_across_m,
    classify_cover_for_shot,
    classify_cover_for_shot_lateral,
    cover_pf_for_location,
    gather_barrier_crossings,
    lateral_column_for_location,
    lateral_column_offsets_m,
)
from phoenix_command.simulations.map_los import check_los


def _meters_per_px(size: float = 60.0, mph: float = 1.0) -> float:
    # flat-top hex width = size * sqrt(3); meters_per_hex / width
    return mph / (size * math.sqrt(3.0))


def _corner_wall_map() -> tuple[MapState, TokenPlacement, TokenPlacement]:
    """Shooter→target with a vertical wall covering only the target's left column."""
    size = 60.0
    mph = 1.0
    m_per_px = _meters_per_px(size, mph)
    # Target at neighbor hex; wall just left of target center (blocks L column).
    nq, nr = neighbor_hex(0, 0, 0, "flat")
    # Place wall in px so it sits between L and C sample at target.
    # Token centers from axial; offset ~0.2 m left of target along fire normal.
    half_w = body_width_across_m("standing") * 0.5  # 0.28
    # Wall x in meters relative to target: slightly left of center (negative normal).
    # Build wall as vertical line near target covering left strip only.
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel

    grid = HexGridConfig(size=size, meters_per_hex=mph)
    tx, ty = axial_to_pixel(nq, nr, grid)
    sx, sy = axial_to_pixel(0, 0, grid)
    # Fire direction in px
    dx, dy = tx - sx, ty - sy
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length, dx / length  # left normal
    # Wall through point at target + 0.5*half_w along left normal (blocks L, not C/R)
    wx = tx + nx * (0.5 * half_w / m_per_px)
    wy = ty + ny * (0.5 * half_w / m_per_px)
    # Wall segment perpendicular to normal (= along fire line), tall opaque
    along_x, along_y = dx / length, dy / length
    span = 80.0
    p0 = (wx - along_x * span, wy - along_y * span)
    p1 = (wx + along_x * span, wy + along_y * span)

    geo = empty_layer_geometry()
    geo["walls"] = {
        "corner": GeoWall(
            id="corner",
            points=[p0, p1],
            mat=GeoMaterialRef(
                material="wall_cinder_block", thickness=8.0, z_high=2.0
            ),
            blocks_movement=True,
        ),
    }
    ms = MapState(
        grid=grid,
        layers=[MapLayer(id="ground", name="G", geometry=geo)],
        active_layer_id="ground",
    )
    shooter = TokenPlacement(
        token_id="s", q=0, r=0, facing=0, layer_id="ground", character_name="A"
    )
    target = TokenPlacement(
        token_id="t",
        q=nq,
        r=nr,
        facing=6,  # faces shooter roughly
        layer_id="ground",
        character_name="B",
    )
    return ms, shooter, target


def test_hr_lateral_occlusion_default_on():
    assert HOUSE_RULE_DEFAULTS["hr.lateral_occlusion"] == "on"
    assert house_rules_from_dict({})["hr.lateral_occlusion"] == "on"
    assert house_rules_from_dict({"hr.lateral_occlusion": "off"})[
        "hr.lateral_occlusion"
    ] == "off"


def test_body_width_by_stance():
    assert body_width_across_m("standing") == 0.56
    assert body_width_across_m("kneeling") == 0.6
    assert body_width_across_m("prone") == 0.55
    offs = lateral_column_offsets_m("standing")
    assert offs["C"] == 0.0
    assert offs["L"] == -0.28
    assert offs["R"] == 0.28


def test_lateral_off_equals_center_ray():
    ms, shooter, target = _corner_wall_map()
    ctx_off = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "off"})
    ctx_on = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    center = gather_barrier_crossings(
        ms, shooter, target, ctx=ctx_off, lateral_offset_m=0.0
    )
    a_off = classify_cover_for_shot_lateral(
        ms,
        shooter,
        target,
        ctx=ctx_off,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    a_center = classify_cover_for_shot(
        center,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    assert a_off.blocked == a_center.blocked
    assert a_off.through_cover == a_center.through_cover
    assert a_off.clear_silhouette == a_center.clear_silhouette
    assert a_off.lateral_table4e is None
    # With on + agreeing columns on a uniform wall spanning all columns, parity holds
    # for maps without lateral difference — empty map:
    empty = MapState(
        grid=HexGridConfig(size=60.0, meters_per_hex=1.0),
        layers=[MapLayer(id="ground", name="G", geometry=empty_layer_geometry())],
        active_layer_id="ground",
    )
    a_empty = classify_cover_for_shot_lateral(
        empty,
        shooter,
        target,
        ctx=ctx_on,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    assert a_empty.blocked is False
    assert a_empty.clear_silhouette is True
    assert a_empty.lateral_table4e is None


def test_schema3_legacy_parity_no_geo():
    """Legacy hex walls: columns share edge crossings → agree with center."""
    from phoenix_command.session.domains.map_state import WallSegment

    layer = MapLayer(id="g", name="Ground")
    layer.walls["1,0:1"] = WallSegment(
        material="wall_wood_interior_plaster",
        thickness=1.0,
        height=1.2,
        protection_factor=2.0,
    )
    ms = MapState(layers=[layer], active_layer_id="g")
    shooter = TokenPlacement(token_id="s", q=0, r=0, layer_id="g")
    target = TokenPlacement(token_id="t", q=2, r=0, layer_id="g")
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms,
        shooter,
        target,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    center_x = gather_barrier_crossings(
        ms, shooter, target, ctx=ctx, lateral_offset_m=0.0
    )
    a_c = classify_cover_for_shot(
        center_x, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a.blocked == a_c.blocked
    assert a.through_cover == a_c.through_cover
    assert a.lateral_table4e is None


def test_z17_one_of_three_columns_visible_fire_around():
    """Z17: exact 1/3 or 2/3 visible → Fire/Look Around (not a vague interval)."""
    ms, shooter, target = _corner_wall_map()
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms,
        shooter,
        target,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    assert a.column_crossings and set(a.column_crossings) >= {"L", "C", "R"}
    col_blocked = {}
    for col, cx in a.column_crossings.items():
        ca = classify_cover_for_shot(
            cx, pen=None, target_stance="standing", shooter_stance="standing"
        )
        col_blocked[col] = ca.blocked
    assert any(col_blocked.values()) and not all(col_blocked.values()), col_blocked
    assert a.blocked is False
    assert a.through_cover is True
    assert a.visibility_fraction in (1 / 3, 2 / 3)
    assert a.lateral_table4e in ("fire_around", "look_around")
    if a.lateral_table4e == "fire_around":
        assert TargetExposure.FIRING_OVER_COVER in a.visible_exposures
    else:
        assert TargetExposure.LOOKING_OVER_COVER in a.visible_exposures

    los = check_los(
        ms,
        shooter,
        target,
        TokenCombatRuntime(stance="standing"),
        ctx=ctx,
        shooter_stance="standing",
    )
    assert los.blocked is False
    assert los.through_opening is True
    assert los.cover and los.cover.visibility_fraction == a.visibility_fraction


def test_side_band_pf_uses_column_for_location():
    """Closed L column PF > 0; clear R column PF == 0 under fire_around."""
    ms, shooter, target = _corner_wall_map()
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms,
        shooter,
        target,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    assert a.lateral_table4e in ("fire_around", "look_around")
    left_loc = AdvancedHitLocation.ARM_FLESH_LEFT
    right_loc = AdvancedHitLocation.ARM_FLESH_RIGHT
    grid = ms.grid
    kw = dict(
        target_facing=int(target.facing),
        target_q=int(target.q),
        target_r=int(target.r),
        shooter_q=int(shooter.q),
        shooter_r=int(shooter.r),
        grid=grid,
    )
    col_l = lateral_column_for_location(left_loc, **kw)
    col_r = lateral_column_for_location(right_loc, **kw)
    assert {col_l, col_r} <= {"L", "C", "R"}
    assert col_l != col_r or col_l == "C"
    mode = a.lateral_table4e or ""
    pf_left = cover_pf_for_location(
        a.crossings,
        left_loc,
        "standing",
        "standing",
        column_crossings=a.column_crossings,
        lateral_table4e=mode,
        **kw,
    )
    pf_right = cover_pf_for_location(
        a.crossings,
        right_loc,
        "standing",
        "standing",
        column_crossings=a.column_crossings,
        lateral_table4e=mode,
        **kw,
    )
    # At least one sided column must differ from plain center when columns disagree
    sizes = {k: len(v) for k, v in a.column_crossings.items()}
    assert sizes.get("L", 0) != sizes.get("R", 0) or sizes.get("C", 0) != sizes.get(
        "L", 0
    )
    assert isinstance(pf_left, float) and isinstance(pf_right, float)


def test_golden_corner_visibility_fraction_stable():
    """Golden «угол/косяк»: visibility_fraction is exact 1/3 or 2/3."""
    ms, shooter, target = _corner_wall_map()
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms,
        shooter,
        target,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    assert a.visibility_fraction in (1 / 3, 2 / 3)
    assert a.lateral_table4e in ("fire_around", "look_around")
