"""Chunk #3c Pre: BUG-09 test gaps + BUG-10 warn status / map_unavailable text."""

from __future__ import annotations

import math

import pytest

from phoenix_command.geometry.primitives import Segment, Vec2
from phoenix_command.geometry.weapon import muzzle_blocked, sweep_weapon, weapon_segment
from phoenix_command.geometry.weapon_ready import PISTOL_READY_TARGETS, WeaponReady
from phoenix_command.geometry.world import GeoSegment, GeoWorld
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import HexGridConfig
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_fire_ac import (
    plan_fire_ac,
    validate_fire_ac,
    validate_fire_geometry,
)


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def test_fire_warn_mode_warnings_out_populated() -> None:
    """QA-N4: warn + muzzle in wall → ok and warnings_out non-empty."""
    m4 = _find("M4A1")
    char = Character(
        name="F",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )
    char.add_gear(m4)
    tok = TokenPlacement(
        token_id="t1", q=0, r=0, facing=0, character_name="F", layer_id="ground"
    )
    rt = TokenCombatRuntime(
        ac_remaining=6.0,
        held_weapon_name=m4.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        weapon_cycled=True,
    )
    # Wall in front of muzzle
    from phoenix_command.session.domains.map_state import (
        GeoMaterialRef,
        GeoWall,
        MapLayer,
        MapState,
        empty_layer_geometry,
    )

    half_px = 0.2 / (1.0 / (60.0 * math.sqrt(3.0)))
    geo = empty_layer_geometry()
    geo["walls"] = {
        "W": GeoWall(
            id="W",
            points=[(half_px, -200.0), (half_px, 200.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
    }
    ms = MapState(
        grid=HexGridConfig(size=60.0, meters_per_hex=1.0),
        layers=[MapLayer(id="ground", name="G", geometry=geo)],
        active_layer_id="ground",
    )
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        aim_time_ac=1,
    )
    plan = plan_fire_ac(preview, rt, "single", m4)
    warns: list[str] = []
    ok, _msg = validate_fire_ac(
        plan,
        rt,
        "single",
        weapon=m4,
        placement=tok,
        map_state=ms,
        house_rules={"hr.weapon_sweep": "warn"},
        warnings_out=warns,
    )
    assert ok is True
    assert warns, "warnings_out must receive warn-mode geometry warnings"


def test_bug10_map_unavailable_warn_human_text() -> None:
    m4 = _find("M4A1")
    tok = TokenPlacement(token_id="t1", q=0, r=0, facing=0, character_name="F")
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        held_weapon_name=m4.name,
        weapon_cycled=True,
        ac_remaining=5.0,
    )
    geom = validate_fire_geometry(
        rt,
        "single",
        m4,
        placement=tok,
        map_state=None,
        house_rules={"hr.weapon_sweep": "warn"},
    )
    assert geom.ok is True
    assert geom.reason_code == "map_unavailable"
    assert geom.warnings
    assert geom.warnings[0].startswith("[WARN]")
    assert "Map unavailable" in geom.warnings[0]
    assert geom.warnings[0].count("[WARN]") == 1


def test_sweep_small_penetration_deeper_blocked() -> None:
    """QA-T2 tip_eps=5cm would allow; 1–2 cm deepen must still block."""
    m4 = _find("M4A1")
    # Wall just past tip so start has ~1–2 cm pen
    tip_x = weapon_segment(
        Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED
    ).segment.b.x
    wall_x = tip_x - 0.015  # ~1.5 cm into tip
    world = GeoWorld(
        revision=0,
        grid=HexGridConfig(),
        segments=[GeoSegment("W", Segment(Vec2(wall_x, -2.0), Vec2(wall_x, 2.0)))],
        eps_m=1e-6,
    )
    start = muzzle_blocked(Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED, world)
    assert start.blocked
    # Turn toward shoulder that deepens pen (−π/2)
    deepen = sweep_weapon(
        Vec2(0.0, 0.0), 0.0, -math.radians(30), m4, WeaponReady.SHOULDERED, world
    )
    assert deepen.blocked is True


def test_sweep_tip_filter_symmetric_baseline(monkeypatch) -> None:
    """QA-T1: tip filter must run on baseline (same as samples)."""
    import phoenix_command.geometry.weapon as weapon_mod
    from phoenix_command.geometry.weapon import _sample_angles

    m4 = _find("M4A1")
    tip_x = weapon_segment(
        Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED
    ).segment.b.x
    wall_x = tip_x - 5e-7
    world = GeoWorld(
        revision=0,
        grid=HexGridConfig(),
        segments=[GeoSegment("W", Segment(Vec2(wall_x, -2.0), Vec2(wall_x, 3.0)))],
        eps_m=1e-6,
    )
    calls: list[dict[str, float]] = []
    real = weapon_mod._sweep_filter_tip_slide

    def _wrap(pens, *, tip_eps):
        calls.append(dict(pens))
        return real(pens, tip_eps=tip_eps)

    monkeypatch.setattr(weapon_mod, "_sweep_filter_tip_slide", _wrap)
    angle1 = -math.radians(40)
    res = sweep_weapon(
        Vec2(0.0, 0.0), 0.0, angle1, m4, WeaponReady.SHOULDERED, world
    )
    n_angles = len(_sample_angles(0.0, angle1))
    # baseline + every sample
    assert len(calls) == 1 + n_angles
    assert calls[0], "baseline raw tip contact should reach the filter"
    assert res.blocked is True
    # Tip contact still muzzle-blocks via shared path
    assert muzzle_blocked(
        Vec2(0.0, 0.0), 0.0, m4, WeaponReady.SHOULDERED, world
    ).blocked


def test_warn_tag_single_engine(monkeypatch) -> None:
    """QA-D2: if message already has [WARN], engine must not append another."""
    from phoenix_command.session.domains.map_state import (
        GeoMaterialRef,
        GeoWall,
        MapLayer,
        MapState,
        empty_layer_geometry,
    )
    from phoenix_command.simulations.hex_frame import facing_to_radians

    m4 = _find("M4A1")
    char = Character(
        name="F",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )
    char.add_gear(m4)
    half_px = 0.45 / (1.0 / (60.0 * math.sqrt(3.0)))
    geo = empty_layer_geometry()
    geo["walls"] = {
        "L": GeoWall(
            id="L",
            points=[(-half_px, -200.0), (-half_px, 200.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
        "R": GeoWall(
            id="R",
            points=[(half_px, -200.0), (half_px, 200.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            blocks_movement=True,
        ),
    }
    ms = MapState(
        grid=HexGridConfig(size=60.0, meters_per_hex=1.0),
        layers=[MapLayer(id="ground", name="G", geometry=geo)],
        active_layer_id="ground",
    )
    tokens = TokenState()
    along = [f for f in range(12) if abs(math.cos(facing_to_radians(f))) < 1e-6][0]
    tok = TokenPlacement(
        token_id="t1", q=0, r=0, facing=along, character_name="F", layer_id="ground"
    )
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=6.0,
        held_weapon_name=m4.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        weapon_cycled=True,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(ic, tokens, ms, {"F": char})
    engine._set_house_rules({"hr.weapon_sweep": "warn"})
    real_partial = engine._partial_spend

    def _partial_tagged(*args, **kwargs):
        result = real_partial(*args, **kwargs)
        # Pretend spend path already tagged — dedupe must not double-prefix.
        result.message = f"{result.message} [WARN] preexisting"
        return result

    monkeypatch.setattr(engine, "_partial_spend", _partial_tagged)
    res = engine.apply_action(
        "t1", "facing_change_60_120", {"delta_steps": 4}, "host", True
    )
    assert res.success
    assert (res.message or "").count("[WARN]") == 1
