"""hr.ready_positions ALM tests vs golden cells (no hardcoded −6/−4)."""

from __future__ import annotations

import json
from pathlib import Path

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.models.enums import SituationStanceModifier4B
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_fire_ac import ready_position_alm_mods
from phoenix_command.simulations.map_shot_context import build_map_shot_context

GOLDEN = Path(__file__).with_name("map_fire_ac_alm_golden.json")


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _golden_cell(kind: str, held: bool, aim: int = 0) -> dict:
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for c in data["cells"]:
        if (
            c["weapon_kind"] == kind
            and c["firing_stance_held"] is held
            and c["aim_ac_accumulated"] == aim
        ):
            return c
    raise AssertionError((kind, held, aim))


def test_off_matches_golden_for_any_weapon_ready() -> None:
    """off → only firing_stance_held; ready pose Table 4B must not apply."""
    long_cell = _golden_cell("long", False)
    pistol_cell = _golden_cell("pistol", False)
    long_w = _find(long_cell["weapon_name"])
    pistol_w = _find(pistol_cell["weapon_name"])
    expected_long = [
        m
        for m in long_cell["context_stance_mods"]
        if m != SituationStanceModifier4B.STANDING.name
    ]
    expected_pistol = [
        m
        for m in pistol_cell["context_stance_mods"]
        if m != SituationStanceModifier4B.STANDING.name
    ]
    for ready in (
        WeaponReady.SHOULDERED,
        WeaponReady.HIGH_READY,
        WeaponReady.COMPRESSED,
        WeaponReady.LOW_READY,
    ):
        rt = TokenCombatRuntime(
            firing_stance_held=False,
            weapon_ready=ready.value,
            held_weapon_name=long_w.name,
        )
        mods = ready_position_alm_mods(rt, long_w, rules={"hr.ready_positions": "off"})
        assert [m.name for m in mods] == expected_long
    # Critical: pistol compressed under off must stay golden Hip (−6), not OneHand (−4).
    rt = TokenCombatRuntime(
        firing_stance_held=False,
        weapon_ready=WeaponReady.PISTOL_COMPRESSED.value,
        held_weapon_name=pistol_w.name,
    )
    mods = ready_position_alm_mods(rt, pistol_w, rules={"hr.ready_positions": "off"})
    assert [m.name for m in mods] == expected_pistol
    assert SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND not in mods


def test_on_aiming_ready_without_held_long_matches_golden_v1() -> None:
    cell = _golden_cell("long", False)
    weapon = _find(cell["weapon_name"])
    rt = TokenCombatRuntime(
        firing_stance_held=False,
        weapon_ready=WeaponReady.SHOULDERED.value,
        held_weapon_name=weapon.name,
    )
    mods = ready_position_alm_mods(rt, weapon, rules={"hr.ready_positions": "on"})
    expected = [
        m
        for m in cell["context_stance_mods"]
        if m != SituationStanceModifier4B.STANDING.name
    ]
    assert [m.name for m in mods] == expected


def test_on_pistol_extended_without_held_is_one_hand_v2() -> None:
    """Arthur Q-pistol: aiming ready without held → −4 (not Hip −6)."""
    weapon = _find("M1911A1")
    rt = TokenCombatRuntime(
        firing_stance_held=False,
        weapon_ready=WeaponReady.PISTOL_EXTENDED.value,
        held_weapon_name=weapon.name,
    )
    mods = ready_position_alm_mods(rt, weapon, rules={"hr.ready_positions": "on"})
    assert mods == [SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND]
    assert SituationStanceModifier4B.FIRING_FROM_THE_HIP not in mods


def test_on_high_ready_applies_table_4b_hip() -> None:
    weapon = _find("M4A1")
    rt = TokenCombatRuntime(
        firing_stance_held=False,
        weapon_ready=WeaponReady.HIGH_READY.value,
    )
    mods = ready_position_alm_mods(rt, weapon, rules={"hr.ready_positions": "on"})
    assert mods == [SituationStanceModifier4B.FIRING_FROM_THE_HIP]


def test_on_pistol_compressed_applies_one_hand() -> None:
    weapon = _find("M1911A1")
    rt = TokenCombatRuntime(
        firing_stance_held=False,
        weapon_ready=WeaponReady.PISTOL_COMPRESSED.value,
    )
    mods = ready_position_alm_mods(rt, weapon, rules={"hr.ready_positions": "on"})
    assert mods == [SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND]


def test_default_on_in_los_context_build() -> None:
    ctx = LosContext.build(None, revision=0)
    assert ctx.house_rules["hr.ready_positions"] == "on"
    shooter = TokenPlacement(token_id="s", q=0, r=0)
    target = TokenPlacement(token_id="t", q=2, r=0)
    weapon = _find("M4A1")
    rt = TokenCombatRuntime(
        weapon_ready=WeaponReady.SHOULDERED.value,
        firing_stance_held=False,
    )
    mctx = build_map_shot_context(
        shooter, rt, target, TokenCombatRuntime(), None, ctx=ctx, weapon=weapon
    )
    cell = _golden_cell("long", False)
    names = [m.name for m in mctx.shot_params.situation_stance_modifiers]
    assert names == cell["context_stance_mods"]
