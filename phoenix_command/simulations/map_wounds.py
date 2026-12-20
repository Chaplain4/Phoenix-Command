"""Map application of §2.7–2.10 / §5.13 incapacitation, disables, CTP survival, HT/20 CA."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, Literal

from phoenix_command.models.character import Character
from phoenix_command.models.enums import (
    AdvancedHitLocation,
    IncapacitationEffect,
    MedicalAid,
    SituationStanceModifier4B,
    WeaponType,
)
from phoenix_command.models.gear import Weapon
from phoenix_command.models.hit_result_advanced import DamageResult, ShotResult
from phoenix_command.models.recovery import Recovery
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime
from phoenix_command.session.domains.token_state import TokenState
from phoenix_command.simulations.map_knockdown import tokens_for_character
from phoenix_command.tables.core.table8_healing_and_recovery import Table8HealingAndRecovery

if TYPE_CHECKING:
    from phoenix_command.simulations.impulse_combat_engine import ActionResult, ImpulseCombatEngine

DisableKind = Literal["head_spine", "arm_l", "arm_r", "leg", "none"]

IMPULSES_PER_PHASE = 4

_INCAP_SEVERITY: dict[str, int] = {
    IncapacitationEffect.DISORIENTED.value: 1,
    IncapacitationEffect.DAZED.value: 2,
    IncapacitationEffect.STUNNED.value: 3,
    IncapacitationEffect.KNOCKED_OUT.value: 4,
    "Disoriented": 1,
    "Dazed": 2,
    "Stunned": 3,
    "Knocked Out": 4,
}

# §5.13: Dazed / Disoriented are "incapable of offensive action". Single white list
# for both effects (default-deny: anything not listed — aim, reload, weapon draw /
# handling, grenades, bayonet, equipment, cover firing stances, ... — is blocked).
_NON_OFFENSIVE_OK = frozenset(
    {
        "duck",
        "duck_from_firing",
        "skip_impulse",
        "abandon_pending",
        "set_fire_mode",
        "recover",
        "recover_hands",
        "move",
        # Dazed may flee to cover along a route (§5.13); closing on enemies is
        # still rejected per hex by ``ImpulseCombatEngine._apply_move``.
        "plan_route_chain",
        "plan_route_pathfind",
        "continue_route",
        "edit_route",
        "clear_route",
        "movement_while_braced",
        "custom_action",  # generic AC spend, offered in the incapacitated menu
        "clear_declared_target",
        "facing_change_60_120",  # turning to flee; firing-stance facing stays blocked
        "open_door",
        "kick_open_door",
        "crack_door",
        "set_medical_aid",
        # Stance changes while fleeing / going to ground.
        "standing_to_prone",
        "kneeling_to_prone",
        "standing_to_kneeling",
        "kneeling_to_standing",
        "prone_to_kneeling",
        "prone_to_standing",
    }
)


def incap_severity(effect: str | IncapacitationEffect | None) -> int:
    if effect is None:
        return 0
    if isinstance(effect, IncapacitationEffect):
        return _INCAP_SEVERITY.get(effect.value, 0)
    return _INCAP_SEVERITY.get(effect, 0)


def merge_incapacitation(
    current: str | None,
    new: IncapacitationEffect | str | None,
) -> str | None:
    """Keep the more severe incapacitation; never downgrade."""
    if new is None:
        return current
    new_name = new.value if isinstance(new, IncapacitationEffect) else str(new)
    if incap_severity(new_name) >= incap_severity(current):
        return new_name
    return current


# Shaded (disabling) organs from Advanced Damage Tables 1–64 (is_gray).
_SPINE_ORGANS = frozenset({"Spine"})
_ARM_ORGANS = frozenset(
    {"Humerus", "Scapula", "Elbow Joint", "Radius", "Metacarpals"}
)
_LEG_ORGANS = frozenset({"Femur", "Knee Joint", "Tibia", "Metatarsals"})


def _arm_side_from_location(location: AdvancedHitLocation) -> DisableKind:
    name = location.name
    if "LEFT" in name or "OFF_SIDE" in name:
        return "arm_l"
    if "RIGHT" in name or "SHOT_SIDE" in name:
        return "arm_r"
    return "arm_l"


def classify_disable(
    location: AdvancedHitLocation,
    pierced_organs: list[str] | None = None,
    *,
    is_disabled: bool = True,
) -> DisableKind:
    """Map pierced shaded organs (§3.3) to disabling injury category.

    Location is used only for arm side when a limb bone is disabled.
    """
    if not is_disabled:
        return "none"
    if location in (
        AdvancedHitLocation.MISS,
        AdvancedHitLocation.BLAST_DAMAGE,
        AdvancedHitLocation.WEAPON_CRITICAL,
    ):
        return "none"
    organs = list(pierced_organs or [])
    if any(o in _SPINE_ORGANS for o in organs):
        return "head_spine"
    if any(o in _ARM_ORGANS for o in organs):
        return _arm_side_from_location(location)
    if any(o in _LEG_ORGANS for o in organs):
        return "leg"
    if organs:
        return "none"
    # Fallback when no organ list was supplied (e.g. synthetic/low-velocity call): use zone.
    name = location.name
    if (
        name.startswith(("HEAD", "SKULL", "FOREHEAD", "EYE", "MOUTH", "JAW", "NECK", "BASE_OF_SKULL"))
        or name == "BASE_OF_NECK"
        or "SPINE" in name
    ):
        return "head_spine"
    if name.startswith(("SHOULDER", "ARM", "ELBOW", "FOREARM", "HAND")):
        return _arm_side_from_location(location)
    if name.startswith(("LEG", "THIGH", "KNEE", "SHIN", "FOOT", "HIP", "ANKLE", "PELVIS")):
        return "leg"
    return "none"


def apply_disable_flags(
    rt: TokenCombatRuntime,
    location: AdvancedHitLocation,
    pierced_organs: list[str] | None = None,
    *,
    is_disabled: bool = True,
) -> None:
    kind = classify_disable(
        location, pierced_organs, is_disabled=is_disabled
    )
    if kind == "head_spine":
        rt.disabled_head_spine = True
        rt.ac_remaining = 0.0
    elif kind == "arm_l":
        rt.disabled_arm_left = True
    elif kind == "arm_r":
        rt.disabled_arm_right = True
    elif kind == "leg":
        rt.disabled_leg = True
        rt.stance = "prone"
        rt.braced = False


def wound_ca_penalty_from_healing_days(healing_days: float) -> float:
    """§2.10: CA penalty = Healing Time / 20 (half rounds up)."""
    import math

    return float(math.floor(healing_days / 20.0 + 0.5))


def _medical_aid_from_name(name: str) -> MedicalAid:
    for aid in MedicalAid:
        if aid.value == name or aid.name == name:
            return aid
    return MedicalAid.NO_AID


def refresh_recovery_clock(
    rt: TokenCombatRuntime,
    character: Character,
    abs_impulse: int,
    *,
    allow_ctp_extend: bool = False,
) -> None:
    """Recompute HT / CTP / RR from current PD for rt.medical_aid."""
    if character.physical_damage_total <= 0:
        return
    recovery = Table8HealingAndRecovery.get_critical_time_period_and_recovery_chance_8a(
        character.physical_damage_total, character.health
    )
    apply_recovery_to_runtime(
        rt, recovery, abs_impulse, allow_ctp_extend=allow_ctp_extend
    )


def apply_recovery_to_runtime(
    rt: TokenCombatRuntime,
    recovery: Recovery | None,
    abs_impulse: int,
    *,
    allow_ctp_extend: bool = False,
) -> None:
    """Apply Table 8A Recovery to runtime CTP clock.

    New damage never lengthens an active CTP deadline (``min`` with candidate).
    After a successful RR, a new wound restarts onset at ``abs_impulse``.
    Medical-aid upgrades may extend via ``allow_ctp_extend=True``.
    """
    if recovery is None:
        return
    rt.healing_days = float(recovery.healing_time_in_days)
    aid = _medical_aid_from_name(rt.medical_aid)
    ctp_phases, rr = recovery.aid_data.get(aid, (None, None))
    if ctp_phases is None:
        ctp_phases = 0
    ctp_phases = int(ctp_phases)

    if not allow_ctp_extend and rt.ctp_resolved and not rt.is_dead:
        # New wound after surviving prior CTP — restart the clock
        rt.wound_onset_abs_impulse = abs_impulse
        rt.ctp_resolved = False
    elif rt.wound_onset_abs_impulse is None:
        rt.wound_onset_abs_impulse = abs_impulse

    onset = rt.wound_onset_abs_impulse
    if ctp_phases <= 0:
        rt.is_dead = True
        rt.ctp_deadline_abs_impulse = onset
        rt.recovery_rr = None
        rt.ctp_resolved = True
        rt.ac_remaining = 0.0
        return

    candidate = onset + ctp_phases * IMPULSES_PER_PHASE
    old = rt.ctp_deadline_abs_impulse
    if allow_ctp_extend or old is None:
        rt.ctp_deadline_abs_impulse = candidate
    else:
        # Active CTP + new damage: never extend past the prior deadline
        rt.ctp_deadline_abs_impulse = min(old, candidate)
    # RR 0 ('00' -> 1% survival on roll 0) vs None (blank -> auto-death at CTP end)
    rt.recovery_rr = int(rr) if rr is not None else None


_PRONE_INCAP_EFFECTS = frozenset(
    {
        IncapacitationEffect.KNOCKED_OUT.value,
        IncapacitationEffect.STUNNED.value,
        IncapacitationEffect.DAZED.value,
    }
)


def _drop_prone_on_incap(rt: TokenCombatRuntime) -> None:
    """§5.13: KO, Stunned, and Dazed drop to the ground, losing stance/braced/aim/AC."""
    from phoenix_command.simulations.map_fire_ac import clear_aim_state

    rt.stance = "prone"
    rt.braced = False
    rt.firing_stance_held = False
    rt.looking_over_cover = False
    rt.ac_remaining = 0.0
    clear_aim_state(rt)


def apply_incap_to_runtime(
    rt: TokenCombatRuntime,
    effect: IncapacitationEffect | str | None,
    time_phases: int | None,
) -> bool:
    """Apply incap if not a downgrade. Returns True if status changed/accepted."""
    if effect is None:
        return False
    effect_name = effect.value if isinstance(effect, IncapacitationEffect) else str(effect)
    new_sev = incap_severity(effect_name)
    cur_sev = incap_severity(rt.incap_effect)
    if new_sev < cur_sev:
        return False
    if new_sev == cur_sev:
        if time_phases is not None:
            rt.incap_remaining_phases = max(
                int(rt.incap_remaining_phases or 0), max(0, int(time_phases))
            )
            rt.incap_remaining_impulses = max(
                int(rt.incap_remaining_impulses or 0),
                max(0, int(time_phases)) * IMPULSES_PER_PHASE,
            )
        if rt.incap_effect == IncapacitationEffect.DAZED.value:
            # 2: survives wound impulse advance + full next impulse (§5.13).
            rt.dazed_wait_impulses = max(rt.dazed_wait_impulses, 2)
        if rt.incap_effect in _PRONE_INCAP_EFFECTS:
            _drop_prone_on_incap(rt)
        return True
    rt.incap_effect = effect_name
    if time_phases is not None:
        rt.incap_remaining_phases = max(0, int(time_phases))
        rt.incap_remaining_impulses = rt.incap_remaining_phases * IMPULSES_PER_PHASE
    if rt.incap_effect == IncapacitationEffect.DAZED.value:
        rt.dazed_wait_impulses = max(rt.dazed_wait_impulses, 2)
    if rt.incap_effect in _PRONE_INCAP_EFFECTS:
        _drop_prone_on_incap(rt)
    return True


def apply_damage_result_disables(rt: TokenCombatRuntime, damage: DamageResult | None) -> None:
    if damage is None or not damage.is_disabled:
        return
    apply_disable_flags(
        rt,
        damage.location,
        list(damage.pierced_organs or []),
        is_disabled=True,
    )


def apply_shot_result_to_runtime(
    rt: TokenCombatRuntime,
    result: ShotResult,
    abs_impulse: int,
    event_mpc: float | None = None,
) -> None:
    if rt.is_dead:
        return
    from phoenix_command.simulations.shot_timing import mark_hit_this_impulse

    stamp = 0.0 if event_mpc is None else float(event_mpc)
    # §5.7: marked for MPC / hit-before-fire handling this impulse
    mark_hit_this_impulse(rt, mpc=stamp)
    if result.damage_result is not None:
        apply_damage_result_disables(rt, result.damage_result)
    if result.recovery is not None:
        apply_recovery_to_runtime(rt, result.recovery, abs_impulse)
    if result.incapacitation_effect is not None:
        apply_incap_to_runtime(
            rt,
            result.incapacitation_effect,
            result.incapacitation_time_phases,
        )
    has_disable = bool(result.damage_result is not None and result.damage_result.is_disabled)
    has_ko_or_stun = rt.incap_effect in (
        IncapacitationEffect.KNOCKED_OUT.value,
        IncapacitationEffect.STUNNED.value,
    )
    if (has_disable or has_ko_or_stun) and (
        rt.disable_or_ko_mpc_this_impulse is None
        or stamp < rt.disable_or_ko_mpc_this_impulse
    ):
        rt.disable_or_ko_mpc_this_impulse = stamp
    if rt.incap_effect in (
        IncapacitationEffect.DAZED.value,
        IncapacitationEffect.DISORIENTED.value,
    ) and (
        rt.dazed_or_disoriented_mpc_this_impulse is None
        or stamp < rt.dazed_or_disoriented_mpc_this_impulse
    ):
        rt.dazed_or_disoriented_mpc_this_impulse = stamp
    if (
        rt.is_dead
        or rt.disabled_head_spine
        or (rt.disabled_arm_left and rt.disabled_arm_right)
    ) and (
        rt.lethal_mpc_this_impulse is None or stamp < rt.lethal_mpc_this_impulse
    ):
        rt.lethal_mpc_this_impulse = stamp


def result_has_wound(results: list[ShotResult]) -> bool:
    return any(
        (r.damage_result is not None and r.damage_result.damage > 0)
        or r.recovery is not None
        or r.incapacitation_effect is not None
        for r in results
    )


def apply_shot_wounds(
    shot_results: list[ShotResult],
    tokens: TokenState,
    runtime: dict[str, TokenCombatRuntime],
    characters: dict[str, Character],
    abs_impulse: int,
    event_mpc: float | None = None,
) -> None:
    """Apply disable / incap / CTP from map fire ShotResults onto token runtimes."""
    by_name: dict[str, list[ShotResult]] = {}
    by_token: dict[str, list[ShotResult]] = {}
    for result in shot_results:
        if (
            result.damage_result is None
            and result.incapacitation_effect is None
            and result.recovery is None
        ):
            continue
        tid = str(getattr(result, "token_id", "") or "")
        if tid:
            by_token.setdefault(tid, []).append(result)
            continue
        name = result.target.name
        by_name.setdefault(name, []).append(result)

    for tid, results in by_token.items():
        tok = tokens.placements.get(tid)
        name = (tok.character_name if tok is not None else "") or results[0].target.name
        char = characters.get(name)
        rt = runtime.get(tid)
        if rt is None:
            rt = TokenCombatRuntime()
            runtime[tid] = rt
        for result in results:
            apply_shot_result_to_runtime(
                rt, result, abs_impulse, event_mpc=event_mpc
            )
        if char is not None and char.physical_damage_total > 0 and result_has_wound(results):
            refresh_recovery_clock(rt, char, abs_impulse)
            if rt.is_dead and rt.lethal_mpc_this_impulse is None:
                rt.lethal_mpc_this_impulse = 0.0 if event_mpc is None else float(event_mpc)

    for name, results in by_name.items():
        char = characters.get(name)
        for tid in tokens_for_character(tokens, name):
            rt = runtime.get(tid)
            if rt is None:
                rt = TokenCombatRuntime()
                runtime[tid] = rt
            for result in results:
                apply_shot_result_to_runtime(
                    rt, result, abs_impulse, event_mpc=event_mpc
                )
            if char is not None and char.physical_damage_total > 0 and result_has_wound(results):
                refresh_recovery_clock(rt, char, abs_impulse)
                if rt.is_dead and rt.lethal_mpc_this_impulse is None:
                    rt.lethal_mpc_this_impulse = 0.0 if event_mpc is None else float(event_mpc)


def resolve_ctp_if_due(rt: TokenCombatRuntime, abs_impulse: int, rng=random) -> str | None:
    """If CTP expired, roll RR or die. Returns log message or None."""
    if rt.is_dead or rt.ctp_resolved:
        return None
    if rt.ctp_deadline_abs_impulse is None:
        return None
    if abs_impulse < rt.ctp_deadline_abs_impulse:
        return None
    rt.ctp_resolved = True
    if rt.recovery_rr is None:
        rt.is_dead = True
        rt.ac_remaining = 0.0
        return "CTP expired with no Recovery Roll — dead"
    roll = rng.randint(0, 99)
    if roll > rt.recovery_rr:
        rt.is_dead = True
        rt.ac_remaining = 0.0
        return f"Recovery Roll {roll} > {rt.recovery_rr} — dead"
    rt.ctp_deadline_abs_impulse = None
    return f"Recovery Roll {roll} <= {rt.recovery_rr} — survived"


def _clear_incap(rt: TokenCombatRuntime) -> None:
    """Recovered from incapacitation → HT/20 CA penalty (§2.10)."""
    rt.incap_effect = None
    rt.incap_remaining_impulses = 0
    rt.incap_remaining_phases = 0
    rt.dazed_wait_impulses = 0
    if rt.healing_days > 0:
        rt.wound_ca_penalty = wound_ca_penalty_from_healing_days(rt.healing_days)


def tick_impulse_flags(rt: TokenCombatRuntime) -> None:
    """Call every impulse advance.

    Incapacitation Time (Table 8B, in phases) is counted in **elapsed impulses**
    (``phases * 4`` from the wounding impulse inclusive), not at phase boundaries,
    so a wound in the last impulse of a phase still lasts a full 4 impulses.
    The Dazed wait is nested inside that time.
    """
    if rt.is_dead:
        return
    wait_burned = False
    if rt.dazed_wait_impulses > 0:
        rt.dazed_wait_impulses -= 1
        wait_burned = rt.dazed_wait_impulses <= 0
    if rt.incap_effect and rt.incap_remaining_impulses > 0:
        rt.incap_remaining_impulses -= 1
        rt.incap_remaining_phases = -(-rt.incap_remaining_impulses // IMPULSES_PER_PHASE)
        if rt.incap_remaining_impulses <= 0:
            _clear_incap(rt)
            return
    # Untimed Dazed (no Table 8B time): ends as soon as its wait burns.
    if (
        wait_burned
        and rt.incap_effect == "Dazed"
        and rt.incap_remaining_impulses <= 0
    ):
        _clear_incap(rt)


def tick_wounds_on_impulse_advance(engine: "ImpulseCombatEngine") -> list[str]:
    """Tick incap time (per elapsed impulse), dazed wait, and CTP. Returns log lines."""
    from phoenix_command.simulations.note_keys import keyed_text

    logs: list[str] = []
    keyed: list[dict] = []
    abs_now = engine.absolute_impulse_index()
    for tid, rt in engine.impulse_combat.token_runtime.items():
        tick_impulse_flags(rt)
        msg = resolve_ctp_if_due(rt, abs_now)
        if msg:
            placement = engine.tokens.placements.get(tid)
            name = placement.character_name if placement else tid
            if msg == "CTP expired with no Recovery Roll — dead":
                key = "{name}: CTP expired with no Recovery Roll — dead"
                args = {"name": name}
            elif "Recovery Roll" in msg and msg.endswith("— dead"):
                roll = msg.split()[2]
                key = "{name}: Recovery Roll {roll} > {rr} — dead"
                args = {"name": name, "roll": roll, "rr": rt.recovery_rr}
            elif "Recovery Roll" in msg:
                roll = msg.split()[2]
                key = "{name}: Recovery Roll {roll} <= {rr} — survived"
                args = {"name": name, "roll": roll, "rr": rt.recovery_rr}
            else:
                key = "{name}: {msg}"
                args = {"name": name, "msg": msg}
            text, row = keyed_text(key, args)
            logs.append(text)
            keyed.append(row)
    engine.last_wound_log_keys = keyed
    return logs


def effective_impulse_ac(base_ac: float, rt: TokenCombatRuntime) -> float:
    """Apply death / incap / Dazed wait to a Table 1E impulse slot.

    HT/20 is applied to CA before Table 1E in ``refill_impulse_ac``, not here.
    """
    if rt.is_dead or rt.disabled_head_spine:
        return 0.0
    if rt.incap_effect in (
        IncapacitationEffect.KNOCKED_OUT.value,
        IncapacitationEffect.STUNNED.value,
    ):
        return 0.0
    if rt.incap_effect == IncapacitationEffect.DAZED.value and rt.dazed_wait_impulses > 0:
        return 0.0
    ac = max(0.0, float(base_ac))
    if rt.incap_effect == IncapacitationEffect.DAZED.value:
        ac *= 0.5
    return ac


def is_pistol_weapon(weapon: Weapon | None) -> bool:
    if weapon is None:
        return False
    return getattr(weapon, "weapon_type", None) == WeaponType.AUTOMATIC_PISTOL


def one_hand_alm_for_shot(
    rt: TokenCombatRuntime,
    weapon: Weapon | None,
) -> SituationStanceModifier4B | None:
    """Table 4B one-hand ALM when one arm is disabled (other arm free)."""
    if rt.disabled_head_spine:
        return None
    left = rt.disabled_arm_left
    right = rt.disabled_arm_right
    if left and right:
        return None  # cannot fire at all — caller must block
    if not left and not right:
        return None
    if is_pistol_weapon(weapon):
        return SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND
    return SituationStanceModifier4B.FIRING_RIFLE_WITH_ONE_HAND


def can_fire_weapon(rt: TokenCombatRuntime) -> tuple[bool, str]:
    if rt.is_dead:
        return False, "Character is dead"
    if rt.disabled_head_spine:
        return False, "Disabled head/spine — cannot act"
    if rt.disabled_arm_left and rt.disabled_arm_right:
        return False, "Both arms disabled — cannot fire"
    if rt.incap_effect in (
        IncapacitationEffect.KNOCKED_OUT.value,
        IncapacitationEffect.STUNNED.value,
    ):
        return False, f"{rt.incap_effect} — cannot act"
    if rt.incap_effect == IncapacitationEffect.DAZED.value:
        return False, "Dazed — no offensive actions"
    if rt.incap_effect == IncapacitationEffect.DISORIENTED.value:
        return False, "Disoriented — no offensive actions"
    return True, ""


def can_perform_action(
    rt: TokenCombatRuntime,
    action: str,
    args: dict | None = None,
) -> "ActionResult | None":
    """Return ActionResult failure if blocked by wounds/incap; else None."""
    from phoenix_command.simulations.impulse_combat_engine import ActionResult

    if action == "skip_impulse":
        return None
    if action == "set_medical_aid":
        if rt.is_dead:
            return ActionResult(False, "Character is dead", message_key='Character is dead')
        return None

    if rt.is_dead:
        return ActionResult(False, "Character is dead", message_key='Character is dead')
    if rt.disabled_head_spine:
        return ActionResult(False, "Disabled head/spine — cannot act", message_key='Disabled head/spine — cannot act')

    if rt.incap_effect in (
        IncapacitationEffect.KNOCKED_OUT.value,
        IncapacitationEffect.STUNNED.value,
    ):
        return ActionResult(False, f"{rt.incap_effect} — cannot act", message_key='{rt_incap_effect} — cannot act', message_args={'rt_incap_effect': rt.incap_effect})

    if action in ("abandon_pending", "set_fire_mode"):
        return None

    if rt.incap_effect in (
        IncapacitationEffect.DAZED.value,
        IncapacitationEffect.DISORIENTED.value,
    ):
        if (
            rt.incap_effect == IncapacitationEffect.DAZED.value
            and rt.dazed_wait_impulses > 0
        ):
            return ActionResult(False, "Dazed — recovering this impulse", message_key='Dazed — recovering this impulse')
        # Flee geometry (no closing on enemies) is enforced in ``_apply_move``.
        if action not in _NON_OFFENSIVE_OK:
            return ActionResult(False, f"{rt.incap_effect} — no offensive actions", message_key='{rt_incap_effect} — no offensive actions', message_args={'rt_incap_effect': rt.incap_effect})

    if rt.disabled_leg and action in (
        "standing_to_kneeling",
        "kneeling_to_standing",
        "prone_to_standing",
        "prone_to_kneeling",
        "standing_to_prone",
        "kneeling_to_prone",
    ):
        if action not in ("standing_to_prone", "kneeling_to_prone"):
            return ActionResult(False, "Disabled leg — crawl only (prone)", message_key='Disabled leg — crawl only (prone)')
    return None


def min_dist_to_enemies(
    q: int,
    r: int,
    self_side: str | None,
    self_token_id: str,
    tokens: TokenState,
    runtime: dict[str, TokenCombatRuntime],
) -> int | None:
    """Minimum axial distance to any living enemy token, or None if none."""
    from phoenix_command.gui.utils.hex_geometry import axial_distance

    best: int | None = None
    for tid, tok in tokens.placements.items():
        if tid == self_token_id or not tok.character_name:
            continue
        if self_side is not None and tok.side_id == self_side:
            continue
        ert = runtime.get(tid)
        if ert is not None and ert.is_dead:
            continue
        d = axial_distance(q, r, tok.q, tok.r)
        if best is None or d < best:
            best = d
    return best


def move_closes_on_enemy(
    from_q: int,
    from_r: int,
    to_q: int,
    to_r: int,
    self_side: str | None,
    self_token_id: str,
    tokens: TokenState,
    runtime: dict[str, TokenCombatRuntime],
) -> bool:
    """True if moving to (to_q,to_r) reduces distance to any enemy."""
    d0 = min_dist_to_enemies(from_q, from_r, self_side, self_token_id, tokens, runtime)
    if d0 is None:
        return False
    d1 = min_dist_to_enemies(to_q, to_r, self_side, self_token_id, tokens, runtime)
    if d1 is None:
        return False
    return d1 < d0


def set_medical_aid(
    rt: TokenCombatRuntime,
    character: Character,
    aid: MedicalAid | str,
    abs_impulse: int,
) -> None:
    """Host upgrades medical aid; CTP clock still counted from wound onset.

    After a successful Recovery Roll (§2.9), changing aid must not arm a new RR.
    """
    if isinstance(aid, MedicalAid):
        rt.medical_aid = aid.value
    else:
        rt.medical_aid = str(aid)
    if rt.ctp_resolved and rt.ctp_deadline_abs_impulse is None and not rt.is_dead:
        # Survived prior CTP — update healing estimate only, no new clock.
        if character.physical_damage_total > 0:
            recovery = Table8HealingAndRecovery.get_critical_time_period_and_recovery_chance_8a(
                character.physical_damage_total, character.health
            )
            if recovery is not None:
                rt.healing_days = float(recovery.healing_time_in_days)
        return
    if not rt.is_dead:
        rt.ctp_resolved = False
    refresh_recovery_clock(rt, character, abs_impulse, allow_ctp_extend=True)
