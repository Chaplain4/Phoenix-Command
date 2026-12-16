"""Chunk #6 Z25: Aim only from shouldered / pistol_extended; high_ready still fires."""

from __future__ import annotations

import pytest

from phoenix_command.geometry.weapon_ready import WeaponReady, ready_pose
from phoenix_command.models.character import Character
from phoenix_command.models.enums import SituationStanceModifier4B
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.firing_stance import (
    REASON_READY_NOT_AIMING,
    can_accumulate_aim,
)
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_ac import (
    plan_fire_ac,
    ready_position_alm_mods,
    sync_preview_from_plan,
    validate_fire_ac,
    validate_fire_geometry,
)
from phoenix_command.simulations.map_shot_context import build_map_shot_context


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _char(weapon: Weapon) -> Character:
    c = Character(
        name="F",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    c.add_gear(weapon)
    return c


def _engine(
    weapon: Weapon,
    *,
    ready: str,
    ac: float = 6.0,
    aim: float = 0.0,
    controlled_by: str = "host",
) -> tuple[ImpulseCombatEngine, TokenCombatRuntime]:
    char = _char(weapon)
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1",
        q=0,
        r=0,
        facing=0,
        character_name="F",
        controlled_by=controlled_by,
    )
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=ac,
        held_weapon_name=weapon.name,
        weapon_ready=ready,
        weapon_cycled=True,
        aim_ac_accumulated=aim,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {"F": char})
    return engine, rt


def _preview(aim_time: int = 1) -> PendingShotPreview:
    return PendingShotPreview(
        preview_id="p",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        aim_time_ac=aim_time,
    )


def _table4b_mod(weapon: Weapon, ready: WeaponReady) -> SituationStanceModifier4B:
    pose = ready_pose(weapon, ready)
    assert pose is not None and pose.alm_mod is not None
    return pose.alm_mod


@pytest.mark.parametrize(
    "weapon_name,ready",
    [
        ("M4A1", WeaponReady.HIGH_READY),
        ("M1911A1", WeaponReady.PISTOL_HIGH_READY),
    ],
)
def test_z25_high_ready_fire_uses_table_4b(weapon_name: str, ready: WeaponReady) -> None:
    weapon = _find(weapon_name)
    rt = TokenCombatRuntime(
        ac_remaining=4.0,
        weapon_cycled=True,
        firing_stance_held=False,
        weapon_ready=ready.value,
        held_weapon_name=weapon.name,
    )
    expected = _table4b_mod(weapon, ready)
    mods = ready_position_alm_mods(rt, weapon, rules={"hr.ready_positions": "on"})
    assert mods == [expected]
    geom = validate_fire_geometry(rt, "single", weapon)
    assert geom.ok is True
    preview = _preview(3)
    plan = plan_fire_ac(preview, rt, "single", weapon, house_rules={"hr.ready_positions": "on"})
    assert plan.effective_aim_time == 1
    assert expected in plan.ready_alm_mods
    ok, _ = validate_fire_ac(plan, rt, "single", weapon=weapon)
    assert ok
    shooter = TokenPlacement(token_id="s", q=0, r=0)
    target = TokenPlacement(token_id="t", q=2, r=0)
    ctx = build_map_shot_context(
        shooter,
        rt,
        target,
        TokenCombatRuntime(),
        None,
        ctx=LosContext.build({"geometry.los": "on", "hr.ready_positions": "on"}, revision=0),
        weapon=weapon,
    )
    assert expected in ctx.shot_params.situation_stance_modifiers
    assert ctx.shot_params.aim_time_ac == 1


@pytest.mark.parametrize(
    "weapon_name,ready",
    [
        ("M4A1", WeaponReady.HIGH_READY),
        ("M4A1", WeaponReady.LOW_READY),
        ("M4A1", WeaponReady.COMPRESSED),
        ("M4A1", WeaponReady.HOLSTERED),
        ("M1911A1", WeaponReady.PISTOL_HIGH_READY),
        ("M1911A1", WeaponReady.PISTOL_LOW_READY),
        ("M1911A1", WeaponReady.PISTOL_COMPRESSED),
        ("M1911A1", WeaponReady.HOLSTERED),
    ],
)
def test_z25_aim_refused_outside_aiming_ready(weapon_name: str, ready: WeaponReady) -> None:
    weapon = _find(weapon_name)
    engine, rt = _engine(weapon, ready=ready.value, ac=5.0, aim=0.0)
    ac0 = rt.ac_remaining
    res = engine.apply_action("t1", "aim", {"ac": 1})
    assert res.success is False
    assert res.reason_code == REASON_READY_NOT_AIMING
    assert rt.ac_remaining == ac0
    assert rt.aim_ac_accumulated == 0.0
    ids = [a[0] for a in engine.available_actions("t1")]
    assert "aim" not in ids


@pytest.mark.parametrize(
    "weapon_name,ready",
    [
        ("M4A1", WeaponReady.SHOULDERED),
        ("M1911A1", WeaponReady.PISTOL_EXTENDED),
    ],
)
def test_z25_aim_succeeds_in_aiming_ready(weapon_name: str, ready: WeaponReady) -> None:
    weapon = _find(weapon_name)
    engine, rt = _engine(weapon, ready=ready.value, ac=5.0)
    assert can_accumulate_aim(rt, weapon) is True
    res = engine.apply_action("t1", "aim", {"ac": 1})
    assert res.success is True
    assert rt.aim_ac_accumulated == 1.0
    assert rt.ac_remaining == 4.0
    ids = [a[0] for a in engine.available_actions("t1")]
    assert "aim" in ids


def test_z25_assume_firing_stance_from_high_ready_still_refused() -> None:
    engine, rt = _engine(_find("M4A1"), ready=WeaponReady.HIGH_READY.value, ac=5.0)
    ac0 = rt.ac_remaining
    res = engine.apply_action("t1", "assume_firing_stance_cover", {})
    assert res.success is False
    assert res.reason_code == REASON_READY_NOT_AIMING
    assert rt.ac_remaining == ac0
    assert rt.firing_stance_held is False


def test_z25_leave_shouldered_clears_aim_bank() -> None:
    engine, rt = _engine(
        _find("M4A1"), ready=WeaponReady.SHOULDERED.value, ac=6.0, aim=0.0
    )
    assert engine.apply_action("t1", "aim", {"ac": 2}).success
    assert rt.aim_ac_accumulated == 2.0
    res = engine.apply_action(
        "t1", "change_weapon_ready", {"weapon_ready": WeaponReady.HIGH_READY.value}
    )
    assert res.success is True
    assert rt.weapon_ready == WeaponReady.HIGH_READY.value
    assert rt.aim_ac_accumulated == 0.0


@pytest.mark.parametrize(
    "weapon_name,ready",
    [
        ("M4A1", WeaponReady.HIGH_READY),
        ("M1911A1", WeaponReady.PISTOL_COMPRESSED),
        ("M1911A1", WeaponReady.HOLSTERED),
    ],
)
def test_z25_old_session_confirm_aim_time_1(weapon_name: str, ready: WeaponReady) -> None:
    weapon = _find(weapon_name)
    rt = TokenCombatRuntime(
        ac_remaining=4.0,
        weapon_cycled=True,
        weapon_ready=ready.value,
        held_weapon_name=weapon.name,
        aim_ac_accumulated=3.0,
    )
    preview = _preview(3)
    plan = plan_fire_ac(preview, rt, "single", weapon)
    assert plan.effective_aim_time == 1
    assert plan.requested_aim_time == 1
    sync_preview_from_plan(preview, plan, rt)
    assert preview.aim_time_ac == 1
    shooter = TokenPlacement(token_id="s", q=0, r=0)
    target = TokenPlacement(token_id="t", q=2, r=0)
    ctx = build_map_shot_context(
        shooter,
        rt,
        target,
        TokenCombatRuntime(),
        None,
        ctx=LosContext.build({"geometry.los": "on"}, revision=0),
        weapon=weapon,
    )
    assert ctx.shot_params.aim_time_ac == 1


@pytest.mark.parametrize(
    "weapon_name,ready",
    [
        ("M4A1", WeaponReady.SHOULDERED),
        ("M1911A1", WeaponReady.PISTOL_EXTENDED),
    ],
)
def test_z25_aiming_ready_confirm_uses_bank(weapon_name: str, ready: WeaponReady) -> None:
    weapon = _find(weapon_name)
    rt = TokenCombatRuntime(
        ac_remaining=4.0,
        weapon_cycled=True,
        weapon_ready=ready.value,
        held_weapon_name=weapon.name,
        aim_ac_accumulated=3.0,
        firing_stance_held=True,
    )
    preview = _preview(3)
    plan = plan_fire_ac(preview, rt, "single", weapon)
    assert plan.effective_aim_time == 3
    assert plan.requested_aim_time == 3


def test_z25_high_ready_bank_clears_on_enter_shouldered() -> None:
    """Old bank on high_ready must not survive change into shouldered."""
    weapon = _find("M4A1")
    engine, rt = _engine(
        weapon, ready=WeaponReady.HIGH_READY.value, ac=6.0, aim=3.0
    )
    assert rt.aim_ac_accumulated == 3.0
    res = engine.apply_action(
        "t1", "change_weapon_ready", {"weapon_ready": WeaponReady.SHOULDERED.value}
    )
    assert res.success is True
    assert rt.weapon_ready == WeaponReady.SHOULDERED.value
    assert rt.aim_ac_accumulated == 0.0
    preview = _preview(3)
    plan = plan_fire_ac(preview, rt, "single", weapon)
    assert plan.effective_aim_time == 1
    assert plan.requested_aim_time == 3
    sync_preview_from_plan(preview, plan, rt)
    assert preview.aim_time_ac == 1


def test_z25_guest_aim_same_reason_code() -> None:
    engine, rt = _engine(
        _find("M4A1"),
        ready=WeaponReady.HIGH_READY.value,
        ac=5.0,
        controlled_by="p2",
    )
    ac0 = rt.ac_remaining
    res = engine.apply_action(
        "t1", "aim", {"ac": 1}, player_id="p2", is_host=False
    )
    assert res.success is False
    assert res.reason_code == REASON_READY_NOT_AIMING
    assert rt.ac_remaining == ac0
    assert rt.aim_ac_accumulated == 0.0
