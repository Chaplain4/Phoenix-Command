"""set_firing_stance: refuse non-aiming / holstered without AC; knockdown high_ready."""

from __future__ import annotations

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.simulations.firing_stance import (
    REASON_READY_NOT_AIMING,
    on_weapon_ready_changed,
    set_firing_stance,
)
from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine
from phoenix_command.simulations.map_knockdown import (
    apply_knock_down_effects,
    apply_shooter_after_fire,
)
from phoenix_command.tables.advanced_rules.knock_down import KnockDownEffect


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def test_set_firing_stance_true_refuses_high_ready_no_ac() -> None:
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.HIGH_READY.value,
        firing_stance_held=False,
        ac_remaining=5.0,
    )
    ac0 = rt.ac_remaining
    res = set_firing_stance(rt, True, weapon=_find("M4A1"))
    assert res.ok is False
    assert res.reason_code == REASON_READY_NOT_AIMING
    assert rt.firing_stance_held is False
    assert rt.weapon_ready == WeaponReady.HIGH_READY.value
    assert rt.ac_remaining == ac0


def test_holstered_set_firing_stance_true_refuses() -> None:
    rt = TokenCombatRuntime(weapon_ready=WeaponReady.HOLSTERED.value, ac_remaining=4.0)
    res = set_firing_stance(rt, True, weapon=_find("M1911A1"))
    assert res.ok is False
    assert res.reason_code == REASON_READY_NOT_AIMING
    assert rt.ac_remaining == 4.0


def test_shouldered_set_firing_stance_true_ok() -> None:
    rt = TokenCombatRuntime(weapon_ready=WeaponReady.SHOULDERED.value)
    res = set_firing_stance(rt, True, weapon=_find("M4A1"))
    assert res.ok is True
    assert rt.firing_stance_held is True


def test_knockdown_high_ready_held_stays_false() -> None:
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.HIGH_READY.value,
        firing_stance_held=False,
        ac_remaining=4.0,
    )
    # Off-feet knockdown clears held.
    apply_knock_down_effects(
        rt,
        [KnockDownEffect(off_feet=True, ac_penalty=0)],
    )
    assert rt.firing_stance_held is False
    assert rt.weapon_ready == WeaponReady.HIGH_READY.value
    # After-fire path must not raise held while high_ready.
    apply_shooter_after_fire(
        rt,
        fire_kind="single",
        weapon=_find("M4A1"),
        shooter=Character(
            name="X",
            strength=10,
            intelligence=10,
            will=10,
            health=10,
            agility=10,
            gun_combat_skill_level=4,
        ),
        aim_tok=TokenPlacement(token_id="t", q=1, r=0),
        aim_q=None,
        aim_r=None,
    )
    assert rt.firing_stance_held is False


def test_on_weapon_ready_changed_clears_aim_directly() -> None:
    """Unit guard: non-aiming ready clears Aim (kills mutation that skips clear_aim_state)."""
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        firing_stance_held=True,
        aim_ac_accumulated=4.0,
        aim_target_token_id="t2",
    )
    on_weapon_ready_changed(rt, WeaponReady.HIGH_READY)
    assert rt.firing_stance_held is False
    assert rt.aim_ac_accumulated == 0.0
    assert rt.aim_target_token_id is None


def test_change_weapon_ready_clears_held_and_aim() -> None:
    char = Character(
        name="F",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=4,
    )
    m4 = _find("M4A1")
    char.equipment.append(m4)
    tokens = TokenState()
    tok = TokenPlacement(token_id="t1", q=0, r=0, character_name="F")
    tokens.placements["t1"] = tok
    ic = ImpulseCombatState(map_mode="combat")
    rt = TokenCombatRuntime(
        ac_remaining=5.0,
        held_weapon_name=m4.name,
        weapon_ready=WeaponReady.SHOULDERED.value,
        firing_stance_held=True,
        aim_ac_accumulated=3.0,
        weapon_cycled=True,
    )
    ic.token_runtime["t1"] = rt
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {"F": char})
    engine._set_house_rules({"hr.weapon_sweep": "off"})
    res = engine.apply_action(
        "t1", "change_weapon_ready", {"weapon_ready": "high_ready"}, "host", True
    )
    assert res.success
    assert rt.weapon_ready == "high_ready"
    assert rt.firing_stance_held is False
    assert rt.aim_ac_accumulated == 0.0
