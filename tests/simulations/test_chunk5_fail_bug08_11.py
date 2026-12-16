"""Chunk #5 FAIL→green: BUG-2026-12-15-08..09 (muzzle LOS + muzzle Z)."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.models.character import Character
from phoenix_command.models.gear import AmmoType, BallisticData, Weapon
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
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.hex_frame import facing_to_radians, relative_orientation
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_dispatch import (
    _params_for_target,
    dispatch_map_fire,
    filter_ids_by_los,
)
from phoenix_command.simulations.map_los import check_los_from_shooter
from phoenix_command.simulations.map_shot_context import build_map_shot_context
import phoenix_command.item_database.weapons as wm

REPO = Path(__file__).resolve().parents[2]
SIZE = 60.0
MPX = 1.0 / (SIZE * math.sqrt(3.0))
ON = {"geometry.los": "on", "hr.lateral_occlusion": "on"}


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _pen_ammo(pen: float) -> AmmoType:
    return AmmoType(
        name=f"QA-pen{pen}",
        weight=0.1,
        ballistic_data=[
            BallisticData(range_hexes=10, penetration=pen, damage_class=1),
            BallisticData(range_hexes=100, penetration=pen, damage_class=1),
        ],
    )


def _char(name: str) -> Character:
    return Character(
        name=name,
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )


class _Scene:
    """Flat/pointy geo map; walls in meters along the fire line."""

    def __init__(self, orientation: str = "flat", tq: int = 0, tr: int = 4):
        self.g = HexGridConfig(size=SIZE, meters_per_hex=1.0, orientation=orientation)
        self.tq, self.tr = tq, tr
        self.sx, self.sy = axial_to_pixel(0, 0, self.g)
        tx, ty = axial_to_pixel(tq, tr, self.g)
        self.dx, self.dy = tx - self.sx, ty - self.sy
        length = math.hypot(self.dx, self.dy)
        self.ux, self.uy = self.dx / length, self.dy / length
        self.nx, self.ny = -self.uy, self.ux
        self.fire_m = length * MPX

    def wall(self, wid, t, a_m, b_m, *, mat="wall_cinder_block", th=8.0, zh=2.0):
        cx, cy = self.sx + self.dx * t, self.sy + self.dy * t
        p0 = (cx + self.nx * a_m / MPX, cy + self.ny * a_m / MPX)
        p1 = (cx + self.nx * b_m / MPX, cy + self.ny * b_m / MPX)
        return wid, GeoWall(
            id=wid,
            points=[p0, p1],
            mat=GeoMaterialRef(material=mat, thickness=th, z_high=zh),
            blocks_movement=True,
        )

    def wall_abs(self, wid, u_m, a_m, b_m, **kw):
        return self.wall(wid, u_m / self.fire_m, a_m, b_m, **kw)

    def facing_of(self, ori: str) -> int:
        return next(
            f
            for f in range(12)
            if relative_orientation(f, self.tq, self.tr, 0, 0, self.g) == ori
        )

    def shooter_facing(self) -> int:
        return min(
            range(12),
            key=lambda f: abs(
                math.atan2(
                    math.sin(facing_to_radians(f) - math.atan2(self.dy, self.dx)),
                    math.cos(facing_to_radians(f) - math.atan2(self.dy, self.dx)),
                )
            ),
        )

    def mk(self, walls, *, tfacing: int | None = None, sfacing: int | None = None):
        geo = empty_layer_geometry()
        geo["walls"] = dict(walls)
        ms = MapState(
            grid=self.g,
            layers=[MapLayer(id="g", name="G", geometry=geo)],
            active_layer_id="g",
        )
        front = self.facing_of("front")
        s = TokenPlacement(
            token_id="s",
            q=0,
            r=0,
            facing=self.shooter_facing() if sfacing is None else sfacing,
            layer_id="g",
            character_name="S",
        )
        t = TokenPlacement(
            token_id="t",
            q=self.tq,
            r=self.tr,
            facing=front if tfacing is None else tfacing,
            layer_id="g",
            character_name="T",
        )
        t2 = TokenPlacement(
            token_id="t2",
            q=self.tq,
            r=self.tr + (1 if self.tr >= 0 else -1),
            facing=front if tfacing is None else tfacing,
            layer_id="g",
            character_name="T2",
        )
        return ms, s, t, t2


def _ctx(**kw) -> LosContext:
    d = dict(ON)
    d.update(kw)
    return LosContext.build(d)


def _b06_map(*, orientation: str = "flat"):
    """Jamb ahead of shooter: hex-center ray hits, ready muzzle misses."""
    from phoenix_command.simulations.map_cover import gather_barrier_crossings

    sc = _Scene(orientation, 0, 4)
    pistol = _find("M1911A1")
    off = _ctx(**{"hr.lateral_occlusion": "off"})
    chosen = None
    for sign in (+1, -1):
        ms, s, t, t2 = sc.mk(
            [sc.wall_abs("jamb", 1.0, -3.0 * sign, 0.12 * sign)]
        )
        n_h = len(
            gather_barrier_crossings(
                ms,
                s,
                t,
                ctx=off,
                shooter_ready=WeaponReady.HOLSTERED.value,
                shooter_weapon=pistol,
            )
        )
        n_ext = len(
            gather_barrier_crossings(
                ms,
                s,
                t,
                ctx=off,
                shooter_ready=WeaponReady.PISTOL_EXTENDED.value,
                shooter_weapon=pistol,
            )
        )
        if n_h > 0 and n_ext == 0:
            chosen = (ms, s, t, t2, pistol, sc)
            break
    assert chosen is not None, "B06 jamb side not found"
    return chosen


def _runtime(ready: str, stance: str = "standing") -> dict:
    return {
        "s": TokenCombatRuntime(stance=stance, weapon_ready=ready),
        "t": TokenCombatRuntime(stance="standing"),
        "t2": TokenCombatRuntime(stance="standing"),
    }


def _tokens(*placements: TokenPlacement) -> TokenState:
    return TokenState(placements={p.token_id: p for p in placements})


def test_filter_ids_by_los_requires_weapon_kwarg() -> None:
    tree = ast.parse(
        (REPO / "phoenix_command/simulations/map_fire_dispatch.py").read_text(
            encoding="utf-8"
        )
    )
    fn = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "filter_ids_by_los"
    )
    kwonly = [a.arg for a in fn.args.kwonlyargs]
    assert "ctx" in kwonly and "weapon" in kwonly
    assert fn.args.kw_defaults[kwonly.index("weapon")] is None
    src = (REPO / "phoenix_command/simulations/map_fire_dispatch.py").read_text(
        encoding="utf-8"
    )
    assert src.count("weapon=weapon") >= 3


def test_dispatch_fire_uses_muzzle_los_like_preview() -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    ctx = _ctx()
    tokens = _tokens(s, t)
    ammo = _pen_ammo(1.0)
    rt = _runtime(WeaponReady.PISTOL_EXTENDED.value)
    preview_ctx = build_map_shot_context(
        s,
        rt["s"],
        t,
        rt["t"],
        ms,
        ctx=ctx,
        pen=1.0,
        weapon=pistol,
    )
    assert preview_ctx.los is not None
    assert preview_ctx.los.blocked is False
    rt_h = _runtime(WeaponReady.HOLSTERED.value)
    hol = build_map_shot_context(
        s,
        rt_h["s"],
        t,
        rt_h["t"],
        ms,
        ctx=ctx,
        pen=1.0,
        weapon=pistol,
    )
    assert hol.los is not None
    assert hol.los.blocked is True
    chars = {"S": _char("S"), "T": _char("T")}
    pv = PendingShotPreview(
        preview_id="p",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        aim_time_ac=1,
        fire_mode="single",
        stance_mods=["STANDING"],
        visibility_mods=["GOOD_VISIBILITY"],
        per_target={
            "t": {
                "range_hexes": 4,
                "exposure": "STANDING_EXPOSED",
                "orientation": "FRONT_REAR",
                "is_front": True,
            }
        },
    )
    oc = dispatch_map_fire(
        pv, chars["S"], pistol, ammo, tokens, chars, ms, rt, ctx=ctx
    )
    assert not any("no LOS" in m for m in oc.miss_reasons)


@pytest.mark.parametrize(
    "ready",
    [
        WeaponReady.HOLSTERED.value,
        WeaponReady.SHOULDERED.value,
        WeaponReady.PISTOL_EXTENDED.value,
        WeaponReady.PISTOL_LOW_READY.value,
    ],
)
@pytest.mark.parametrize("stance", ["standing", "kneeling", "prone"])
def test_filter_ids_by_los_parity_with_shot_context(ready: str, stance: str) -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    rifle = _find("M4A1")
    weapon = pistol if "pistol" in ready or ready == "holstered" else rifle
    ctx = _ctx()
    tokens = _tokens(s, t)
    rt = _runtime(ready, stance)
    ammo = _pen_ammo(1.0)
    _clear, blocked = filter_ids_by_los(
        s, ["t"], tokens, ms, rt, ammo, ctx=ctx, weapon=weapon
    )
    built = build_map_shot_context(
        s, rt["s"], t, rt["t"], ms, ctx=ctx, pen=1.0, weapon=weapon
    )
    assert built.los is not None
    assert ("t" in blocked) is bool(built.los.blocked)


def test_tof_ready_change_matches_preview() -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    ctx = _ctx()
    tokens = _tokens(s, t)
    ammo = _pen_ammo(1.0)
    rt = _runtime(WeaponReady.PISTOL_EXTENDED.value)
    clear1, blocked1 = filter_ids_by_los(
        s, ["t"], tokens, ms, rt, ammo, ctx=ctx, weapon=pistol
    )
    rt["s"].weapon_ready = WeaponReady.HOLSTERED.value
    clear2, blocked2 = filter_ids_by_los(
        s, ["t"], tokens, ms, rt, ammo, ctx=ctx, weapon=pistol
    )
    built_h = build_map_shot_context(
        s, rt["s"], t, rt["t"], ms, ctx=ctx, pen=1.0, weapon=pistol
    )
    assert clear1 == ["t"] and blocked1 == []
    assert clear2 == [] and blocked2 == ["t"]
    assert built_h.los is not None and built_h.los.blocked is True


def test_shotgun_secondaries_and_burst_use_muzzle_filter() -> None:
    ms, s, t, t2, pistol, _sc = _b06_map()
    ctx = _ctx()
    tokens = _tokens(s, t, t2)
    ammo = _pen_ammo(1.0)
    rt = _runtime(WeaponReady.PISTOL_EXTENDED.value)
    clear, blocked = filter_ids_by_los(
        s, ["t", "t2"], tokens, ms, rt, ammo, ctx=ctx, weapon=pistol
    )
    built_t = build_map_shot_context(
        s, rt["s"], t, rt["t"], ms, ctx=ctx, pen=1.0, weapon=pistol
    )
    built_t2 = build_map_shot_context(
        s, rt["s"], t2, rt["t2"], ms, ctx=ctx, pen=1.0, weapon=pistol
    )
    assert built_t.los is not None and built_t2.los is not None
    assert ("t" in blocked) is bool(built_t.los.blocked)
    assert ("t2" in blocked) is bool(built_t2.los.blocked)
    assert "t" in clear

    rifle = _find("M4A1")
    rt_sh = _runtime(WeaponReady.SHOULDERED.value)
    chars = {"S": _char("S"), "T": _char("T"), "T2": _char("T2")}
    burst = PendingShotPreview(
        preview_id="pb",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        aim_time_ac=1,
        fire_mode="auto",
        target_token_ids=["t"],
        stance_mods=["STANDING"],
        visibility_mods=["GOOD_VISIBILITY"],
        per_target={
            "t": {
                "range_hexes": 4,
                "exposure": "STANDING_EXPOSED",
                "orientation": "FRONT_REAR",
                "is_front": True,
            }
        },
    )
    oc_b = dispatch_map_fire(
        burst, chars["S"], rifle, ammo, tokens, chars, ms, rt_sh, ctx=ctx
    )
    assert not any("no LOS" in m for m in oc_b.miss_reasons)

    from phoenix_command.item_database.weapons import ammo_12g_remington_shot

    shotty = _find("Remington M870")
    slug = ammo_12g_remington_shot
    sg = PendingShotPreview(
        preview_id="ps",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        aim_time_ac=1,
        fire_mode="single",
        target_token_ids=["t"],
        secondary_by_primary={"t": ["t2"]},
        stance_mods=["STANDING"],
        visibility_mods=["GOOD_VISIBILITY"],
        per_target={
            "t": {
                "range_hexes": 4,
                "exposure": "STANDING_EXPOSED",
                "orientation": "FRONT_REAR",
                "is_front": True,
            },
            "t2": {
                "range_hexes": 5,
                "exposure": "STANDING_EXPOSED",
                "orientation": "FRONT_REAR",
                "is_front": True,
            },
        },
    )
    oc_s = dispatch_map_fire(
        sg, chars["S"], shotty, slug, tokens, chars, ms, rt_sh, ctx=ctx
    )
    built_sg = build_map_shot_context(
        s, rt_sh["s"], t, rt_sh["t"], ms, ctx=ctx, pen=None, weapon=shotty
    )
    assert built_sg.los is not None
    if not built_sg.los.blocked:
        assert not any(m.startswith("no LOS") for m in oc_s.miss_reasons)


def test_kneeling_prone_low_wall_filter_matches_preview() -> None:
    sc = _Scene("flat", 0, 4)
    ms, s, t, _t2 = sc.mk([sc.wall_abs("low", 1.2, -3.0, 3.0, zh=1.3)])
    tokens = _tokens(s, t)
    pistol = _find("M1911A1")
    ammo = _pen_ammo(1.0)
    ctx = _ctx(**{"hr.lateral_occlusion": "off"})
    for stance in ("kneeling", "prone"):
        rt = _runtime(WeaponReady.PISTOL_EXTENDED.value, stance)
        _clear, blocked = filter_ids_by_los(
            s, ["t"], tokens, ms, rt, ammo, ctx=ctx, weapon=pistol
        )
        built = build_map_shot_context(
            s, rt["s"], t, rt["t"], ms, ctx=ctx, pen=1.0, weapon=pistol
        )
        assert built.los is not None
        assert ("t" in blocked) is bool(built.los.blocked)


def test_filter_pen_none_and_lateral_off_parity() -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    tokens = _tokens(s, t)
    rt = _runtime(WeaponReady.PISTOL_EXTENDED.value)
    for extra in ({}, {"hr.lateral_occlusion": "off"}):
        ctx = _ctx(**extra)
        _clear, blocked = filter_ids_by_los(
            s, ["t"], tokens, ms, rt, None, ctx=ctx, weapon=pistol
        )
        built = build_map_shot_context(
            s, rt["s"], t, rt["t"], ms, ctx=ctx, pen=None, weapon=pistol
        )
        assert built.los is not None
        assert ("t" in blocked) is bool(built.los.blocked)


def test_holstered_gate_message_unchanged() -> None:
    from phoenix_command.simulations.map_fire_ac import validate_fire_geometry

    rt = TokenCombatRuntime(stance="standing", weapon_ready="holstered")
    gate = validate_fire_geometry(rt, "single", _find("M1911A1"))
    assert gate.ok is False
    assert gate.message == "Weapon holstered — cannot fire"


def test_missing_shooter_rt_does_not_touch_stance() -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    ctx = _ctx()
    los = check_los_from_shooter(
        ms,
        s,
        t,
        TokenCombatRuntime(stance="standing"),
        ctx=ctx,
        shooter_rt=None,
        shooter_weapon=pistol,
        pen=1.0,
    )
    hol = check_los_from_shooter(
        ms,
        s,
        t,
        TokenCombatRuntime(stance="standing"),
        ctx=ctx,
        shooter_rt=TokenCombatRuntime(stance="standing", weapon_ready="holstered"),
        shooter_weapon=pistol,
        pen=1.0,
    )
    assert los.blocked is hol.blocked


def test_params_for_target_uses_muzzle_not_holstered() -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    ctx = _ctx()
    pv = PendingShotPreview(
        preview_id="p",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        aim_time_ac=1,
    )
    rt = _runtime(WeaponReady.PISTOL_EXTENDED.value)
    params = _params_for_target(
        pv, None, map_state=ms, shooter_tok=s, target_tok=t,
        token_runtime=rt, weapon=pistol, ctx=ctx,
    )
    hol = _runtime(WeaponReady.HOLSTERED.value)
    params_h = _params_for_target(
        pv, None, map_state=ms, shooter_tok=s, target_tok=t,
        token_runtime=hol, weapon=pistol, ctx=ctx,
    )
    n = 0 if not params.intervening_barriers else len(params.intervening_barriers)
    nh = 0 if not params_h.intervening_barriers else len(params_h.intervening_barriers)
    assert n != nh


def test_shot_context_shouldered_jamb_clear_holstered_blocked() -> None:
    ms, s, t, _t2, pistol, _sc = _b06_map()
    rifle = _find("M4A1")
    ctx = _ctx()
    sh = build_map_shot_context(
        s,
        TokenCombatRuntime(stance="standing", weapon_ready="shouldered"),
        t,
        TokenCombatRuntime(stance="standing"),
        ms,
        ctx=ctx,
        pen=1.0,
        weapon=rifle,
    )
    ho = build_map_shot_context(
        s,
        TokenCombatRuntime(stance="standing", weapon_ready="holstered"),
        t,
        TokenCombatRuntime(stance="standing"),
        ms,
        ctx=ctx,
        pen=1.0,
        weapon=rifle,
    )
    assert sh.los is not None and sh.los.blocked is False
    assert ho.los is not None and ho.los.blocked is True
    del pistol


def test_muzzle_z_low_ready_vs_high_ready_low_wall() -> None:
    from phoenix_command.simulations.map_cover import classify_cover_for_shot_lateral

    sc = _Scene("flat", 0, 4)
    ms, s, t, _t2 = sc.mk([sc.wall_abs("low", 1.2, -3.0, 3.0, zh=1.3)])
    pistol = _find("M1911A1")
    ctx = _ctx(**{"hr.lateral_occlusion": "off"})
    low = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.PISTOL_LOW_READY.value,
        shooter_weapon=pistol,
    )
    high = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.PISTOL_HIGH_READY.value,
        shooter_weapon=pistol,
    )
    ext = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.PISTOL_EXTENDED.value,
        shooter_weapon=pistol,
    )
    assert low.blocked is True
    assert high.blocked is False
    assert high.clear_silhouette is True
    assert ext.blocked is False
    assert high.blocked <= ext.blocked
    assert abs(float(low.muzzle_z) - 1.05) < 1e-9
    assert abs(float(high.muzzle_z) - 1.75) < 1e-9


def test_muzzle_z_parity_dz0_shouldered_extended() -> None:
    """Shouldered / pistol_extended (dz 0) keep pre-BUG-09 LOS/PF."""
    from phoenix_command.simulations.map_cover import classify_cover_for_shot_lateral

    ms, s, t, _t2, pistol, _sc = _b06_map()
    rifle = _find("M4A1")
    ctx = _ctx()
    sh = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=1.0, target_stance="standing",
        shooter_stance="standing", shooter_ready="shouldered",
        shooter_weapon=rifle,
    )
    ext = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=1.0, target_stance="standing",
        shooter_stance="standing", shooter_ready="pistol_extended",
        shooter_weapon=pistol,
    )
    assert sh.blocked is False
    assert sh.through_cover is True
    assert sh.estimated_cover_pf == 4.0
    assert sh.lateral_table4e == "fire_around"
    assert abs(sh.visibility_fraction - 2 / 3) < 1e-9
    assert ext.blocked is False
    assert ext.clear_silhouette is True
    assert ext.estimated_cover_pf == 0.0
    assert ext.lateral_table4e is None
    assert abs(float(sh.muzzle_z) - 1.5) < 1e-9
    assert abs(float(ext.muzzle_z) - 1.5) < 1e-9


def test_process_hit_pf_uses_muzzle_z() -> None:
    from unittest.mock import patch

    from phoenix_command.models.enums import (
        AdvancedHitLocation,
        SituationStanceModifier4B,
        TargetExposure,
        TargetOrientation,
        VisibilityModifier4C,
    )
    from phoenix_command.models.hit_result_advanced import ShotParameters
    from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils
    from phoenix_command.simulations.map_cover import (
        BarrierCrossing,
        cover_pf_for_location,
    )

    wall = BarrierCrossing(
        pf=4.0, z_low=0.0, z_high=1.3, label="low", blocks_vision=True, path_t=0.0
    )
    pf_low = cover_pf_for_location(
        [wall], AdvancedHitLocation.FOREHEAD, "standing", "standing", muzzle_z=1.05
    )
    pf_high = cover_pf_for_location(
        [wall], AdvancedHitLocation.FOREHEAD, "standing", "standing", muzzle_z=1.75
    )
    assert pf_low == 4.0
    assert pf_high == 0.0

    ammo = _pen_ammo(2.0)
    target = _char("T")
    params = ShotParameters(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[VisibilityModifier4C.GOOD_VISIBILITY],
        target_orientation=TargetOrientation.FRONT_REAR,
        intervening_barriers=[wall],
        shooter_stance="standing",
        target_stance="standing",
        cover_muzzle_z=1.05,
    )
    log: list[str] = []
    with patch(
        "phoenix_command.simulations.combat_simulator_utils."
        "Table1AdvancedDamageHitLocation.get_hit_location",
        return_value=AdvancedHitLocation.FOREHEAD,
    ):
        dmg, *_rest = CombatSimulatorUtils.process_hit(
            target, ammo, 4, TargetExposure.STANDING_EXPOSED, params, True, log
        )
    assert any("Intervening cover PF: 4.0" in line for line in log)
    assert dmg.damage == 0

    params.cover_muzzle_z = 1.75
    log2: list[str] = []
    with patch(
        "phoenix_command.simulations.combat_simulator_utils."
        "Table1AdvancedDamageHitLocation.get_hit_location",
        return_value=AdvancedHitLocation.FOREHEAD,
    ):
        CombatSimulatorUtils.process_hit(
            target, ammo, 4, TargetExposure.STANDING_EXPOSED, params, True, log2
        )
    assert not any("Intervening cover PF" in line for line in log2)


def test_muzzle_z_edges_floor_long_compressed_lateral() -> None:
    from phoenix_command.simulations.map_cover import (
        classify_cover_for_shot_lateral,
        resolve_cover_muzzle_z,
    )

    pistol = _find("M1911A1")
    rifle = _find("M4A1")
    assert resolve_cover_muzzle_z(
        shooter_stance="prone",
        shooter_ready=WeaponReady.PISTOL_LOW_READY.value,
        shooter_weapon=pistol,
    ) == 0.0
    assert resolve_cover_muzzle_z(
        shooter_stance="standing",
        shooter_ready="holstered",
        shooter_weapon=pistol,
    ) == 1.5
    assert abs(
        resolve_cover_muzzle_z(
            shooter_stance="standing",
            shooter_ready=WeaponReady.LOW_READY.value,
            shooter_weapon=rifle,
        )
        - 1.05
    ) < 1e-9
    assert abs(
        resolve_cover_muzzle_z(
            shooter_stance="standing",
            shooter_ready=WeaponReady.HIGH_READY.value,
            shooter_weapon=rifle,
        )
        - 1.65
    ) < 1e-9
    assert resolve_cover_muzzle_z(
        shooter_stance="standing",
        shooter_ready=WeaponReady.COMPRESSED.value,
        shooter_weapon=rifle,
    ) == 1.5
    assert resolve_cover_muzzle_z(
        shooter_stance="standing",
        shooter_ready=WeaponReady.PISTOL_COMPRESSED.value,
        shooter_weapon=pistol,
    ) == 1.5
    assert resolve_cover_muzzle_z(
        shooter_stance="standing",
        shooter_ready="shouldered",
        shooter_weapon=rifle,
        source_height=0.2,
    ) == 0.2

    sc = _Scene("flat", 0, 4)
    ms, s, t, _t2 = sc.mk([sc.wall_abs("low", 1.2, -3.0, 3.0, zh=1.3)])
    ctx = _ctx()
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=None, target_stance="standing",
        shooter_stance="standing",
        shooter_ready=WeaponReady.PISTOL_LOW_READY.value,
        shooter_weapon=pistol,
    )
    assert abs(float(a.muzzle_z) - 1.05) < 1e-9
    assert set(a.column_crossings) == {"L", "C", "R"}
    built = build_map_shot_context(
        s,
        TokenCombatRuntime(
            stance="standing", weapon_ready=WeaponReady.PISTOL_LOW_READY.value
        ),
        t,
        TokenCombatRuntime(stance="standing"),
        ms,
        ctx=_ctx(**{"hr.lateral_occlusion": "off"}),
        pen=1.0,
        weapon=pistol,
    )
    assert built.shot_params.cover_muzzle_z == pytest.approx(1.05)


def test_cover_pf_side_band_only_in_partial_modes() -> None:
    from phoenix_command.models.enums import AdvancedHitLocation
    from phoenix_command.simulations.map_cover import (
        BarrierCrossing,
        cover_pf_for_location,
        lateral_column_for_location,
    )

    wall = BarrierCrossing(
        pf=4.0, z_low=0.0, z_high=2.5, label="w", blocks_vision=True, path_t=0.5
    )
    cols = {"L": [], "C": [wall], "R": [wall]}
    loc = AdvancedHitLocation.ARM_FLESH_LEFT
    pf_empty_mode = cover_pf_for_location(
        [wall], loc, "standing", "standing",
        column_crossings=cols, lateral_table4e="",
    )
    assert pf_empty_mode == 4.0
    tree = ast.parse(
        (REPO / "phoenix_command/simulations/map_cover.py").read_text(encoding="utf-8")
    )
    col_fn = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "lateral_column_for_location"
    )
    names = [a.arg for a in list(col_fn.args.args) + list(col_fn.args.kwonlyargs)]
    assert "orientation" not in names
    assert lateral_column_for_location(loc) == "C"
    with pytest.raises(TypeError):
        cover_pf_for_location(
            [wall], loc, "standing", "standing",
            column_crossings=cols, lateral_table4e="fire_around",
        )


def test_f1_all_blocked_mixed_pf_reaches_all_lateral_note() -> None:
    from tests.simulations.test_chunk5_fail_bug03_07 import (
        _front_facing,
        _grid,
        _mk,
        _verdicts,
        _wall,
    )
    from phoenix_command.simulations.map_cover import classify_cover_for_shot_lateral

    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [
            _wall(grid, "L", 0.5, -3.0, -0.07),
            _wall(
                grid, "C", 0.5, -0.07, 0.07,
                mat="wall_wood_exterior_stucco", th=8.0,
            ),
            _wall(
                grid, "R", 0.55, 0.07, 3.0,
                mat="wall_wood_interior_plaster", th=8.0,
            ),
        ],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=0.1, target_stance="standing",
        shooter_stance="standing",
    )
    assert all(v == "blocked" for v in _verdicts(a, pen=0.1).values())
    assert a.blocked is True
    assert any("all lateral columns" in n for n in a.notes)


def test_f2_nonblocking_center_pf_not_side_max() -> None:
    from tests.simulations.test_chunk5_fail_bug03_07 import (
        _front_facing,
        _grid,
        _mk,
        _verdicts,
        _wall,
    )
    from phoenix_command.simulations.map_cover import classify_cover_for_shot_lateral

    grid = _grid()
    front = _front_facing(grid)
    ms, s, t, _ = _mk(
        [
            _wall(
                grid, "plaster", 0.5, -3.0, 3.0,
                mat="wall_wood_interior_plaster", th=1.0,
            ),
            _wall(grid, "L", 0.55, -3.0, -0.07),
            _wall(
                grid, "R", 0.58, 0.07, 3.0,
                mat="door_exterior_wood", th=2.0,
            ),
        ],
        tfacing=front,
    )
    ctx = LosContext.build({"geometry.los": "on", "hr.lateral_occlusion": "on"})
    a = classify_cover_for_shot_lateral(
        ms, s, t, ctx=ctx, pen=2.5, target_stance="standing",
        shooter_stance="standing",
    )
    vd = _verdicts(a, pen=2.5)
    assert vd["C"] == "nonblocking"
    assert vd["R"] == "nonblocking"
    assert vd["L"] == "blocked"
    assert a.nonblocking is True
    assert a.estimated_cover_pf == 0.3


def test_f11_source_height_matches_holstered_xy() -> None:
    from phoenix_command.simulations.map_cover import gather_barrier_crossings

    ms, s, t, _t2, pistol, _sc = _b06_map()
    rifle = _find("M4A1")
    ctx = _ctx(**{"hr.lateral_occlusion": "off"})
    grenade = gather_barrier_crossings(
        ms, s, t, ctx=ctx,
        shooter_ready=WeaponReady.SHOULDERED.value,
        shooter_weapon=rifle,
        source_height=1.5,
    )
    holstered = gather_barrier_crossings(
        ms, s, t, ctx=ctx,
        shooter_ready=WeaponReady.HOLSTERED.value,
        shooter_weapon=rifle,
    )
    assert [(c.label, c.pf, round(c.path_t, 6)) for c in grenade] == [
        (c.label, c.pf, round(c.path_t, 6)) for c in holstered
    ]
    assert len(holstered) == 1
    del pistol


@pytest.mark.parametrize("orientation", ["flat", "pointy"])
def test_muzzle_origin_exact_flat_and_pointy(orientation: str) -> None:
    from phoenix_command.simulations.map_cover import gather_barrier_crossings

    ms, s, t, _t2, pistol, _sc = _b06_map(orientation=orientation)
    ctx = _ctx(**{"hr.lateral_occlusion": "off"})
    n_h = len(
        gather_barrier_crossings(
            ms, s, t, ctx=ctx,
            shooter_ready=WeaponReady.HOLSTERED.value,
            shooter_weapon=pistol,
        )
    )
    n_e = len(
        gather_barrier_crossings(
            ms, s, t, ctx=ctx,
            shooter_ready=WeaponReady.PISTOL_EXTENDED.value,
            shooter_weapon=pistol,
        )
    )
    assert n_h == 1
    assert n_e == 0


def _front_facing_flat() -> int:
    grid = HexGridConfig(size=SIZE, meters_per_hex=1.0, orientation="flat")
    return next(
        f
        for f in range(12)
        if relative_orientation(f, 4, 0, 0, 0, grid) == "front"
    )


def _side_pf_columns():
    from phoenix_command.simulations.map_cover import BarrierCrossing

    wall = BarrierCrossing(
        pf=4.0, z_low=0.0, z_high=2.5, label="w", blocks_vision=True, path_t=0.5
    )
    return {"L": [], "C": [wall], "R": [wall]}, wall


def _shot_params_side(**kw):
    from phoenix_command.models.enums import (
        SituationStanceModifier4B,
        TargetOrientation,
        VisibilityModifier4C,
    )
    from phoenix_command.models.hit_result_advanced import ShotParameters

    cols, wall = _side_pf_columns()
    base = dict(
        aim_time_ac=1,
        situation_stance_modifiers=[SituationStanceModifier4B.STANDING],
        visibility_modifiers=[VisibilityModifier4C.GOOD_VISIBILITY],
        target_orientation=TargetOrientation.FRONT_REAR,
        intervening_barriers=[wall],
        cover_column_crossings=cols,
        cover_lateral_table4e="fire_around",
        shooter_stance="standing",
        target_stance="standing",
    )
    base.update(kw)
    return ShotParameters(**base)


def _process_hit_log(params, location):
    from unittest.mock import patch

    from phoenix_command.models.enums import TargetExposure
    from phoenix_command.simulations.combat_simulator_utils import CombatSimulatorUtils

    ammo = _pen_ammo(10.0)
    log: list[str] = []
    with patch(
        "phoenix_command.simulations.combat_simulator_utils."
        "Table1AdvancedDamageHitLocation.get_hit_location",
        return_value=location,
    ):
        CombatSimulatorUtils.process_hit(
            _char("T"),
            ammo,
            4,
            TargetExposure.STANDING_EXPOSED,
            params,
            True,
            log,
        )
    return log


def test_shot_parameters_side_pf_coords_default_none() -> None:
    from phoenix_command.models.hit_result_advanced import ShotParameters

    fields = ShotParameters.__dataclass_fields__
    for name in (
        "cover_target_facing",
        "cover_target_q",
        "cover_target_r",
        "cover_shooter_q",
        "cover_shooter_r",
    ):
        assert fields[name].default is None
    params = _shot_params_side()
    assert params.cover_target_facing is None
    assert params.cover_target_q is None
    src = (
        Path(__file__).resolve().parents[2]
        / "phoenix_command"
        / "models"
        / "hit_result_advanced.py"
    ).read_text(encoding="utf-8")
    assert "cover_target_facing: Optional[int] = None" in src


def test_process_hit_side_pf_missing_coords_raises() -> None:
    from phoenix_command.models.enums import AdvancedHitLocation

    params = _shot_params_side()
    with pytest.raises(TypeError, match="side-band PF requires"):
        _process_hit_log(params, AdvancedHitLocation.SHOULDER_GLANCE_RIGHT)


def test_process_hit_open_side_pf_zero_with_real_coords() -> None:
    from phoenix_command.models.enums import AdvancedHitLocation
    from phoenix_command.simulations.map_cover import lateral_column_for_location

    grid = HexGridConfig(size=SIZE, meters_per_hex=1.0, orientation="flat")
    front = _front_facing_flat()
    loc = AdvancedHitLocation.SHOULDER_GLANCE_RIGHT
    col = lateral_column_for_location(
        loc,
        target_facing=front,
        target_q=4,
        target_r=0,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    if col != "L":
        loc = AdvancedHitLocation.SHOULDER_GLANCE_LEFT
        col = lateral_column_for_location(
            loc,
            target_facing=front,
            target_q=4,
            target_r=0,
            shooter_q=0,
            shooter_r=0,
            grid=grid,
        )
    assert col == "L"
    params = _shot_params_side(
        cover_target_facing=front,
        cover_target_q=4,
        cover_target_r=0,
        cover_shooter_q=0,
        cover_shooter_r=0,
        cover_grid=grid,
    )
    log = _process_hit_log(params, loc)
    assert not any("Intervening cover PF" in line for line in log)


def test_process_hit_same_hex_stays_column_c() -> None:
    from phoenix_command.models.enums import AdvancedHitLocation

    params = _shot_params_side(
        cover_target_facing=0,
        cover_target_q=0,
        cover_target_r=0,
        cover_shooter_q=0,
        cover_shooter_r=0,
        cover_grid=HexGridConfig(size=SIZE, meters_per_hex=1.0, orientation="flat"),
    )
    log = _process_hit_log(params, AdvancedHitLocation.SHOULDER_GLANCE_RIGHT)
    assert any("Intervening cover PF: 4.0" in line for line in log)


def test_process_hit_grid_none_uses_default_bearing() -> None:
    from phoenix_command.models.enums import AdvancedHitLocation
    from phoenix_command.simulations.map_cover import lateral_column_for_location

    front = _front_facing_flat()
    loc = AdvancedHitLocation.SHOULDER_GLANCE_RIGHT
    col = lateral_column_for_location(
        loc,
        target_facing=front,
        target_q=4,
        target_r=0,
        shooter_q=0,
        shooter_r=0,
        grid=None,
    )
    if col != "L":
        loc = AdvancedHitLocation.SHOULDER_GLANCE_LEFT
    params = _shot_params_side(
        cover_target_facing=front,
        cover_target_q=4,
        cover_target_r=0,
        cover_shooter_q=0,
        cover_shooter_r=0,
        cover_grid=None,
    )
    log = _process_hit_log(params, loc)
    assert not any("Intervening cover PF" in line for line in log)


def test_legacy_shot_parameters_without_coord_fields_do_not_pick_c() -> None:
    from types import SimpleNamespace

    from phoenix_command.models.enums import AdvancedHitLocation

    cols, wall = _side_pf_columns()
    params = SimpleNamespace(
        cover_pf=0.0,
        intervening_barriers=[wall],
        cover_column_crossings=cols,
        cover_lateral_table4e="fire_around",
        cover_muzzle_z=None,
        target_stance="standing",
        shooter_stance="standing",
        cover_target_facing=None,
        cover_target_q=None,
        cover_target_r=None,
        cover_shooter_q=None,
        cover_shooter_r=None,
        cover_grid=None,
        custom_eal_modifiers=[],
        reflexive_duck_shooter=False,
        reflexive_duck_target=False,
        aim_time_ac=1,
        situation_stance_modifiers=[],
        visibility_modifiers=[],
        target_orientation=None,
        shooter_speed_hex_per_impulse=0.0,
        target_speed_hex_per_impulse=0.0,
    )
    # Dataclass load of missing keys uses None defaults; side mode must not pick C.
    with pytest.raises(TypeError, match="side-band PF requires"):
        _process_hit_log(params, AdvancedHitLocation.SHOULDER_GLANCE_RIGHT)

