"""Chunk #5 FAIL→green: BUG-2026-12-15-03..07 (Z17 lateral occlusion)."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.models.enums import AdvancedHitLocation, TargetExposure
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.models.hit_result_advanced import ShotParameters
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    GeoMaterialRef,
    GeoWall,
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import relative_orientation
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_cover import (
    BarrierCrossing,
    classify_cover_for_shot,
    classify_cover_for_shot_lateral,
    cover_pf_for_location,
    gather_barrier_crossings,
    lateral_column_for_location,
)
from phoenix_command.simulations.map_fire_dispatch import _params_for_target
from phoenix_command.simulations.map_los import check_los
from phoenix_command.models.enums import (
    SituationStanceModifier4B,
    VisibilityModifier4C,
)


SIZE = 60.0
MPX = 1.0 / (SIZE * math.sqrt(3.0))
TQ, TR = 4, 0


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _grid(orientation: str = "flat") -> HexGridConfig:
    return HexGridConfig(size=SIZE, meters_per_hex=1.0, orientation=orientation)


def _axis(grid: HexGridConfig):
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel

    sx, sy = axial_to_pixel(0, 0, grid)
    tx, ty = axial_to_pixel(TQ, TR, grid)
    dx, dy = tx - sx, ty - sy
    Lpx = math.hypot(dx, dy) or 1.0
    ux, uy = dx / Lpx, dy / Lpx
    nx, ny = -uy, ux
    return sx, sy, dx, dy, nx, ny


def _wall(grid, wid, t, a_m, b_m, mat="wall_cinder_block", th=8.0, zh=2.0):
    sx, sy, dx, dy, nx, ny = _axis(grid)
    cx, cy = sx + dx * t, sy + dy * t
    p0 = (cx + nx * a_m / MPX, cy + ny * a_m / MPX)
    p1 = (cx + nx * b_m / MPX, cy + ny * b_m / MPX)
    return wid, GeoWall(
        id=wid,
        points=[p0, p1],
        mat=GeoMaterialRef(material=mat, thickness=th, z_high=zh),
        blocks_movement=True,
    )


def _mk(walls, *, tfacing: int | None = None, orientation: str = "flat"):
    grid = _grid(orientation)
    if tfacing is None:
        ori_by_f = {
            f: relative_orientation(f, TQ, TR, 0, 0, grid) for f in range(12)
        }
        tfacing = next(f for f, o in ori_by_f.items() if o == "front")
    geo = empty_layer_geometry()
    geo["walls"] = dict(walls)
    ms = MapState(
        grid=grid,
        layers=[MapLayer(id="g", name="G", geometry=geo)],
        active_layer_id="g",
    )
    s = TokenPlacement(
        token_id="s", q=0, r=0, facing=0, layer_id="g", character_name="S"
    )
    t = TokenPlacement(
        token_id="t",
        q=TQ,
        r=TR,
        facing=tfacing,
        layer_id="g",
        character_name="T",
    )
    return ms, s, t, grid


def _front_facing(grid: HexGridConfig) -> int:
    return next(
        f
        for f in range(12)
        if relative_orientation(f, TQ, TR, 0, 0, grid) == "front"
    )


def _rear_facing(grid: HexGridConfig) -> int:
    return next(
        f
        for f in range(12)
        if relative_orientation(f, TQ, TR, 0, 0, grid) == "rear"
    )


def _verdicts(a, pen=None, st="standing"):
    out = {}
    for c, cx in a.column_crossings.items():
        v = classify_cover_for_shot(
            cx, pen=pen, target_stance=st, shooter_stance="standing"
        )
        out[c] = (
            "blocked"
            if v.blocked
            else "nonblocking"
            if v.nonblocking
            else "through"
            if v.through_cover
            else "clear"
        )
    return out


# ── BUG-03 ──────────────────────────────────────────────────────────────


def test_z17_mixed_nonblocking_and_blocked_columns_not_blocked():
    """P5: plaster full-width + opaque L jamb; pen between PFs → not blocked."""
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [
            _wall(
                grid,
                "plaster",
                0.5,
                -3.0,
                3.0,
                mat="wall_wood_interior_plaster",
                th=1.0,
            ),
            _wall(grid, "jambL", 0.6, -3.0, -0.07),
        ],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a0 = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    allpf = sorted({c.pf for v in a0.column_crossings.values() for c in v})
    assert len(allpf) > 1
    pen = (allpf[0] + allpf[-1]) / 2.0
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=pen, target_stance="standing", shooter_stance="standing"
    )
    vd = _verdicts(a, pen=pen)
    assert vd.get("L") == "blocked"
    assert vd.get("C") == "nonblocking" or vd.get("R") == "nonblocking"
    assert a.blocked is False
    assert a.nonblocking is True
    assert a.lateral_table4e is None
    assert "all lateral columns" not in " ".join(a.notes)


def test_z17_check_los_on_matches_off_for_penetrable_center():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [
            _wall(
                grid,
                "plaster",
                0.5,
                -3.0,
                3.0,
                mat="wall_wood_interior_plaster",
                th=1.0,
            ),
            _wall(grid, "jambL", 0.6, -3.0, -0.07),
        ],
        tfacing=front,
    )
    on = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    off = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "off"})
    cx = gather_barrier_crossings(ms, s, t, ctx=off)
    allpf = sorted({c.pf for c in cx})
    pen = (allpf[0] + allpf[-1]) / 2.0 if len(allpf) > 1 else 2.0
    rt = TokenCombatRuntime(stance="standing")
    los_on = check_los(ms, s, t, rt, ctx=on, shooter_stance="standing", pen=pen)
    los_off = check_los(ms, s, t, rt, ctx=off, shooter_stance="standing", pen=pen)
    assert los_on.blocked == los_off.blocked
    assert los_on.blocked is False


def test_z17_all_columns_blocked_still_blocked():
    grid = _grid()
    front = _front_facing(grid)
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    # Uniform full wall (columns agree → center-ray blocked).
    ms, s, t, _ = _mk(
        [_wall(grid, "full", 0.5, -3.0, 3.0)],
        tfacing=front,
    )
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a.blocked is True
    assert a.lateral_table4e is None
    # Different PF per side but all optically blocked → still blocked.
    ms2, s2, t2, _ = _mk(
        [
            _wall(grid, "L", 0.5, -3.0, 0.07),
            _wall(
                grid,
                "R",
                0.55,
                0.07,
                3.0,
                mat="wall_wood_interior_plaster",
                th=8.0,
            ),
        ],
        tfacing=front,
    )
    a2 = classify_cover_for_shot_lateral(
        ms2,
        s2,
        t2,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
    )
    assert a2.blocked is True
    assert a2.lateral_table4e is None
    assert all(v == "blocked" for v in _verdicts(a2).values())
    assert any("all lateral columns" in n for n in a2.notes)


def test_z17_center_blocked_sides_nonblocking_not_blocked():
    """C blocked + L/R nonblocking → not blocked."""
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [
            _wall(
                grid,
                "plaster",
                0.5,
                -3.0,
                3.0,
                mat="wall_wood_interior_plaster",
                th=1.0,
            ),
            _wall(grid, "jambC", 0.55, -0.1, 0.1),
        ],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a0 = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    allpf = sorted({c.pf for v in a0.column_crossings.values() for c in v})
    if len(allpf) < 2:
        pytest.skip("geometry did not produce distinct PF bands")
    pen = (allpf[0] + allpf[-1]) / 2.0
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=pen, target_stance="standing", shooter_stance="standing"
    )
    vd = _verdicts(a, pen=pen)
    if vd.get("C") != "blocked":
        pytest.skip(f"center not blocked under pen: {vd}")
    assert a.blocked is False


# ── BUG-04 ──────────────────────────────────────────────────────────────


def test_side_band_pf_open_side_zero_closed_side_positive():
    """P1 jamb: open column PF 0, closed column PF > 0 (front + rear)."""
    grid = _grid()
    front = _front_facing(grid)
    rear = _rear_facing(grid)
    ms, s, t, _ = _mk(
        [_wall(grid, "jamb", 0.5, -3.0, 0.07)],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a.lateral_table4e == "fire_around"
    assert abs(a.visibility_fraction - 1 / 3) < 1e-6

    def _pf(loc, facing):
        return cover_pf_for_location(
            a.crossings,
            loc,
            "standing",
            "standing",
            column_crossings=a.column_crossings,
            lateral_table4e="fire_around",
            target_facing=facing,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )

    # Front: closed columns are L/C → anatomical side that maps to L has PF>0
    left = AdvancedHitLocation.ARM_FLESH_LEFT
    right = AdvancedHitLocation.ARM_FLESH_RIGHT
    col_l = lateral_column_for_location(
        left,
        target_facing=front,
        target_q=TQ,
        target_r=TR,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    closed_loc = left if col_l == "L" else right
    open_loc = right if closed_loc is left else left
    assert _pf(closed_loc, front) > 0
    assert _pf(open_loc, front) == 0.0

    # Rear flips which anatomical side hits L
    t.facing = rear
    a2 = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a2.lateral_table4e == "fire_around"
    col_l_rear = lateral_column_for_location(
        left,
        target_facing=rear,
        target_q=TQ,
        target_r=TR,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    closed_r = left if col_l_rear == "L" else right
    open_r = right if closed_r is left else left

    def _pf2(loc):
        return cover_pf_for_location(
            a2.crossings,
            loc,
            "standing",
            "standing",
            column_crossings=a2.column_crossings,
            lateral_table4e="fire_around",
            target_facing=rear,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )

    assert _pf2(closed_r) > 0
    assert _pf2(open_r) == 0.0


def test_side_band_pf_empty_column_no_center_fallback():
    wallc = BarrierCrossing(
        pf=10.0, z_low=0.0, z_high=2.5, label="w", blocks_vision=True, path_t=0.5
    )
    cols = {"L": [], "C": [wallc], "R": [wallc]}
    grid = _grid()
    rear = _rear_facing(grid)
    loc = AdvancedHitLocation.ARM_FLESH_LEFT
    # Pick the location that maps to column L under rear
    if (
        lateral_column_for_location(
            loc,
            target_facing=rear,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
        != "L"
    ):
        loc = AdvancedHitLocation.ARM_FLESH_RIGHT
    pf = cover_pf_for_location(
        [wallc],
        loc,
        "standing",
        "standing",
        column_crossings=cols,
        lateral_table4e="fire_around",
        target_facing=rear,
        target_q=TQ,
        target_r=TR,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    assert pf == 0.0


def test_combat_utils_uses_column_crossings_for_hit_location():
    """process_hit must honor column_crossings (kills C11)."""
    from unittest.mock import patch

    from phoenix_command.models.character import Character
    from phoenix_command.models.enums import TargetOrientation
    from phoenix_command.models.gear import AmmoType, BallisticData
    from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils

    wallc = BarrierCrossing(
        pf=20.0, z_low=0.0, z_high=2.5, label="w", blocks_vision=True, path_t=1.0
    )
    cols = {"L": [wallc], "C": [wallc], "R": []}
    grid = _grid()
    front = _front_facing(grid)
    open_loc = AdvancedHitLocation.ARM_FLESH_RIGHT
    if (
        lateral_column_for_location(
            open_loc,
            target_facing=front,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
        != "R"
    ):
        open_loc = AdvancedHitLocation.ARM_FLESH_LEFT
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[VisibilityModifier4C.GOOD_VISIBILITY],
        target_orientation=TargetOrientation.FRONT_REAR,
        intervening_barriers=[wallc],
        cover_column_crossings=cols,
        cover_lateral_table4e="fire_around",
        cover_target_facing=front,
        cover_target_q=TQ,
        cover_target_r=TR,
        cover_shooter_q=0,
        cover_shooter_r=0,
        cover_grid=grid,
        shooter_stance="standing",
        target_stance="standing",
    )
    ammo = AmmoType(
        name="TestPen10",
        weight=0.1,
        ballistic_data=[
            BallisticData(range_hexes=10, penetration=10.0, damage_class=2),
            BallisticData(range_hexes=100, penetration=10.0, damage_class=2),
        ],
    )
    target = Character(
        name="T",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )
    log: list[str] = []
    with patch(
        "phoenix_command.simulations.combat_simulator_utils."
        "Table1AdvancedDamageHitLocation.get_hit_location",
        return_value=open_loc,
    ):
        dmg, *_rest = CombatSimulatorUtils.process_hit(
            target,
            ammo,
            10,
            TargetExposure.STANDING_EXPOSED,
            params,
            True,
            log,
        )
    # Open column PF 0 → round not stopped by center PF=20 (PEN 10).
    assert not any("Round stopped by intervening cover" in line for line in log)
    assert not any("Intervening cover PF" in line for line in log)


def test_dispatch_params_carry_column_crossings_and_orientation():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [_wall(grid, "jamb", 0.5, -3.0, 0.07)],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    gun = _find("M4A1")
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        aim_time_ac=1,
    )
    # Holstered: keep P1 column geometry (shouldered muzzle parallax can occlude R).
    rt = {
        "s": TokenCombatRuntime(
            stance="standing",
            weapon_ready=WeaponReady.HOLSTERED.value,
            held_weapon_name=gun.name,
        ),
        "t": TokenCombatRuntime(stance="standing"),
    }
    params = _params_for_target(
        preview,
        None,
        map_state=ms,
        shooter_tok=s,
        target_tok=t,
        token_runtime=rt,
        weapon=gun,
        ctx=ctx,
    )
    assert params.cover_column_crossings is not None
    assert set(params.cover_column_crossings) >= {"L", "C", "R"}
    assert params.cover_lateral_table4e == "fire_around"
    assert params.cover_orientation is not None
    assert params.cover_grid is not None


def test_agreed_columns_pf_equals_center_ray():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [_wall(grid, "full", 0.5, -3.0, 3.0, mat="wall_wood_interior_plaster", th=1.0)],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a.lateral_table4e is None
    loc = AdvancedHitLocation.ARM_FLESH_LEFT
    pf_side = cover_pf_for_location(
        a.crossings,
        loc,
        "standing",
        "standing",
        column_crossings=a.column_crossings,
        lateral_table4e="",
        target_facing=front,
        target_q=TQ,
        target_r=TR,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    pf_center = cover_pf_for_location(a.crossings, loc, "standing", "standing")
    assert pf_side == pf_center


# ── BUG-05 ──────────────────────────────────────────────────────────────


def _front_like(f: int, grid: HexGridConfig) -> bool:
    """True when anatomical left maps like front (L→R), False when rear-like (L→L)."""
    from phoenix_command.simulations.hex_frame import bearing, facing_to_radians

    fire = bearing(0, 0, TQ, TR, grid)
    # Same proj formula as product for anatomical left
    nx, ny = -math.sin(fire), math.cos(fire)
    left_ang = facing_to_radians(f) + math.pi / 2.0
    lx, ly = math.cos(left_ang), math.sin(left_ang)
    proj = lx * nx + ly * ny
    return proj < -0.38  # left→R under front


@pytest.mark.parametrize("orientation", ["flat", "pointy"])
def test_lateral_column_for_location_all_12_facings(orientation):
    grid = _grid(orientation)
    head = AdvancedHitLocation.FOREHEAD
    assert (
        lateral_column_for_location(
            head,
            target_facing=0,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
        == "C"
    )
    # Same hex → C
    assert (
        lateral_column_for_location(
            AdvancedHitLocation.ARM_FLESH_LEFT,
            target_facing=0,
            target_q=0,
            target_r=0,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
        == "C"
    )
    for f in range(12):
        ori = relative_orientation(f, TQ, TR, 0, 0, grid)
        c_l = lateral_column_for_location(
            AdvancedHitLocation.ARM_FLESH_LEFT,
            target_facing=f,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
        c_r = lateral_column_for_location(
            AdvancedHitLocation.ARM_FLESH_RIGHT,
            target_facing=f,
            target_q=TQ,
            target_r=TR,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
        if ori in ("left_side", "right_side"):
            assert c_l == "C" and c_r == "C", (orientation, f, ori, c_l, c_r)
        elif ori == "front":
            assert c_l == "R" and c_r == "L", (orientation, f, ori)
        elif ori == "rear":
            assert c_l == "L" and c_r == "R", (orientation, f, ori)
        else:
            # Oblique: rear-oblique like rear, front-oblique like front
            assert {c_l, c_r} == {"L", "R"}, (orientation, f, ori, c_l, c_r)
            if _front_like(f, grid):
                assert c_l == "R" and c_r == "L", (orientation, f, ori)
            else:
                assert c_l == "L" and c_r == "R", (orientation, f, ori)


# ── BUG-06 ──────────────────────────────────────────────────────────────


def _muzzle_corner_map():
    """Wall just ahead of hex center; shouldered muzzle tip starts past it."""
    grid = _grid()
    front = _front_facing(grid)
    # Thin opaque strip very close to shooter (t≈0.08), full lateral span
    ms, s, t, _ = _mk(
        [_wall(grid, "near", 0.08, -2.0, 2.0)],
        tfacing=front,
    )
    # Face shooter toward target so reach extends along fire line
    s.facing = 0  # flat: facing 0 ≈ +x toward TQ=4
    gun = _find("M4A1")
    return ms, s, t, gun


def test_lateral_ray_origin_uses_muzzle_with_ready():
    ms, s, t, gun = _muzzle_corner_map()
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a_hol = classify_cover_for_shot_lateral(
        ms,
        s,
        t,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.HOLSTERED.value,
        shooter_weapon=gun,
    )
    a_sh = classify_cover_for_shot_lateral(
        ms,
        s,
        t,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.SHOULDERED.value,
        shooter_weapon=gun,
    )
    n_hol = sum(len(v) for v in a_hol.column_crossings.values())
    n_sh = sum(len(v) for v in a_sh.column_crossings.values())
    assert n_hol == 3
    assert n_sh == 0
    assert a_hol.blocked is True
    assert a_sh.blocked is False
    assert a_sh.clear_silhouette is True
    assert a_hol.visibility_fraction == 0.0
    assert a_sh.visibility_fraction == 1.0


def test_lateral_ray_origin_center_when_holstered():
    ms, s, t, gun = _muzzle_corner_map()
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "off"})
    cx_h = gather_barrier_crossings(
        ms,
        s,
        t,
        ctx=ctx,
        shooter_ready=WeaponReady.HOLSTERED.value,
        shooter_weapon=gun,
    )
    cx_none = gather_barrier_crossings(
        ms, s, t, ctx=ctx, shooter_ready="holstered", shooter_weapon=None
    )
    assert [c.pf for c in cx_h] == [c.pf for c in cx_none]


def test_lateral_ray_origin_muzzle_when_ready_positions_off():
    """hr.ready_positions is Table 4B ALM only — muzzle XY still uses ready pose."""
    ms, s, t, gun = _muzzle_corner_map()
    ctx = LosContext.build(
        {
            "geometry.los": "on",
            "hr.lateral_occlusion": "on",
            "hr.ready_positions": "off",
        }
    )
    a_off = classify_cover_for_shot_lateral(
        ms,
        s,
        t,
        ctx=ctx,
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.SHOULDERED.value,
        shooter_weapon=gun,
    )
    a_on = classify_cover_for_shot_lateral(
        ms,
        s,
        t,
        ctx=LosContext.build(
            {
                "geometry.los": "on",
                "hr.lateral_occlusion": "on",
                "hr.ready_positions": "on",
            }
        ),
        pen=None,
        target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.SHOULDERED.value,
        shooter_weapon=gun,
    )
    assert {k: len(v) for k, v in a_off.column_crossings.items()} == {
        k: len(v) for k, v in a_on.column_crossings.items()
    }


def test_lateral_off_geo_center_ray_uses_muzzle():
    ms, s, t, gun = _muzzle_corner_map()
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "off"})
    cx_muzzle = gather_barrier_crossings(
        ms,
        s,
        t,
        ctx=ctx,
        shooter_ready=WeaponReady.SHOULDERED.value,
        shooter_weapon=gun,
    )
    cx_center = gather_barrier_crossings(
        ms,
        s,
        t,
        ctx=ctx,
        shooter_ready=WeaponReady.HOLSTERED.value,
        shooter_weapon=gun,
    )
    assert len(cx_center) == 1
    assert len(cx_muzzle) == 0


# ── BUG-07 ──────────────────────────────────────────────────────────────


def test_z17_exact_one_third_fire_around():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [_wall(grid, "jamb", 0.5, -3.0, 0.07)],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert abs(a.visibility_fraction - 1 / 3) < 1e-6
    assert a.lateral_table4e == "fire_around"
    assert TargetExposure.FIRING_OVER_COVER in a.visible_exposures
    assert a.blocked is False


def test_z17_two_thirds():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [_wall(grid, "jamb", 0.5, -3.0, -0.07)],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert abs(a.visibility_fraction - 2 / 3) < 1e-6
    assert a.lateral_table4e == "fire_around"


def test_z17_look_around_peek_only():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [
            _wall(grid, "jamb", 0.5, -3.0, 0.07),
            _wall(grid, "low", 0.55, 0.07, 3.0, zh=1.5),
        ],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a.lateral_table4e == "look_around"
    assert TargetExposure.LOOKING_OVER_COVER in a.visible_exposures
    assert TargetExposure.FIRING_OVER_COVER not in a.visible_exposures


def test_golden_corner_one_third():
    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [_wall(grid, "jamb", 0.5, -3.0, 0.07)],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing", shooter_stance="standing"
    )
    assert a.visibility_fraction == pytest.approx(1 / 3)
    assert a.lateral_table4e == "fire_around"


def test_ast_muzzle_and_side_pf_kwargs_present():
    """New FAIL kwargs exist on gather / lateral / cover_pf (no silent drop)."""
    root = Path(__file__).resolve().parents[2] / "phoenix_command" / "simulations"
    cover = ast.parse((root / "map_cover.py").read_text(encoding="utf-8"))
    by_name = {
        n.name: n
        for n in ast.walk(cover)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    gather = by_name["gather_barrier_crossings"]
    lat = by_name["classify_cover_for_shot_lateral"]
    pf = by_name["cover_pf_for_location"]
    col = by_name["lateral_column_for_location"]

    def _names(fn):
        a = fn.args
        return [x.arg for x in list(a.args) + list(a.kwonlyargs)]

    for fn, need in (
        (gather, ("shooter_ready", "shooter_weapon", "source_height")),
        (lat, ("shooter_ready", "shooter_weapon")),
        (pf, ("lateral_table4e", "target_facing", "grid", "muzzle_z")),
        (col, ("target_facing", "target_q", "shooter_q", "grid")),
    ):
        have = set(_names(fn))
        missing = [k for k in need if k not in have]
        assert not missing, (fn.name, missing)
    col_args = [x.arg for x in list(col.args.args) + list(col.args.kwonlyargs)]
    assert "orientation" not in col_args
    pf_args = [x.arg for x in list(pf.args.args) + list(pf.args.kwonlyargs)]
    assert "orientation" not in pf_args
