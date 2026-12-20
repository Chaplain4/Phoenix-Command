"""Map fire AC validation and aim state for Confirm shot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from phoenix_command.geometry.weapon_ready import (
    AIMING_READY,
    WeaponReady,
    is_pistol_class,
    ready_pose,
)
from phoenix_command.models.enums import SituationStanceModifier4B
from phoenix_command.models.gear import Grenade, Weapon
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.simulations.firing_stance import (
    can_accumulate_aim,
    current_weapon_ready,
)
from phoenix_command.simulations.map_knockdown import BURST_FIRE_KINDS
from phoenix_command.simulations.shot_timing import (
    after_fire_mpc,
    record_ac_spend,
    validate_aim_vs_mpc,
)
from phoenix_command.simulations.grenade_fuse import clear_grenade_state
from phoenix_command.tables.catalogs.action_catalog import BUILTIN_ACTIONS

SINGLE_FIRE_KINDS = frozenset({"single", "shotgun"})
FIRE_COST_AC = 1.0
GRENADE_THROW_AC = float(BUILTIN_ACTIONS["throw_small_object"].cost)

_READY_ALM_NAMES = frozenset(
    {
        SituationStanceModifier4B.FIRING_FROM_THE_HIP.name,
        SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND.name,
    }
)


@dataclass
class FireAcPlan:
    """AC and aim model for one Confirm fire action."""

    fire_cost: float = FIRE_COST_AC
    is_hip: bool = False
    effective_aim_time: int = 1
    requested_aim_time: int = 1
    is_burst: bool = False
    is_grenade: bool = False
    grenade_arm_time: int = 0
    ready_alm_mods: list[SituationStanceModifier4B] = field(default_factory=list)


def proper_firing_stance(rt: TokenCombatRuntime) -> bool:
    """True when weapon is in a proper (non-hip) firing stance — clears −6 hip ALM."""
    return bool(rt.firing_stance_held)


def ready_positions_mode(rules: dict[str, Any] | None) -> str:
    if rules and "hr.ready_positions" in rules and rules["hr.ready_positions"] is not None:
        return str(rules["hr.ready_positions"]).lower()
    return str(HOUSE_RULE_DEFAULTS.get("hr.ready_positions", "on")).lower()


def ready_position_alm_mods(
    shooter_rt: TokenCombatRuntime,
    weapon: Weapon | Grenade | None,
    *,
    rules: dict[str, Any] | None = None,
) -> list[SituationStanceModifier4B]:
    """Table 4B / legacy hip mods from weapon_ready + hr.ready_positions.

    ``off`` → only ``firing_stance_held`` (ALM golden v1 / pre-W3d).
    ``on`` + aiming ready without held: long → Hip −6; pistol → One Hand −4 (v2).
    ``on`` + other ready → pose Table 4B row.
    """
    if isinstance(weapon, Grenade):
        return []
    w = weapon if isinstance(weapon, Weapon) else None
    mode = ready_positions_mode(rules)
    if mode == "off":
        if not proper_firing_stance(shooter_rt):
            return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]
        return []

    ready = current_weapon_ready(shooter_rt, w)
    if ready in AIMING_READY:
        if not proper_firing_stance(shooter_rt):
            if is_pistol_class(w):
                return [SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND]
            return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]
        return []

    pose = ready_pose(w, ready)
    if pose is not None and pose.alm_mod is not None:
        return [pose.alm_mod]
    if not proper_firing_stance(shooter_rt):
        if is_pistol_class(w):
            return [SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND]
        return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]
    return []


def plan_fire_ac(
    preview: PendingShotPreview,
    shooter_rt: TokenCombatRuntime,
    fire_kind: str,
    weapon: Weapon | Grenade | None,
    *,
    house_rules: dict[str, Any] | None = None,
) -> FireAcPlan:
    """Derive hip from stance and aim time from accumulated Aim AC (independent)."""
    is_grenade = fire_kind == "grenade" or isinstance(weapon, Grenade)
    is_burst = fire_kind in BURST_FIRE_KINDS
    grenade_arm_time = 0
    if is_grenade and isinstance(weapon, Grenade):
        grenade_arm_time = int(weapon.arm_time or 0)

    accumulated = int(shooter_rt.aim_ac_accumulated or 0)
    ready_mods: list[SituationStanceModifier4B] = []
    if not is_grenade:
        ready_mods = ready_position_alm_mods(
            shooter_rt, weapon if isinstance(weapon, Weapon) else None, rules=house_rules
        )
    is_hip = bool(ready_mods)
    requested = max(1, int(preview.aim_time_ac or 1))

    if is_grenade:
        if accumulated > 0:
            effective = max(1, min(requested, accumulated))
        else:
            effective = requested
        fire_cost = GRENADE_THROW_AC
    elif not can_accumulate_aim(
        shooter_rt, weapon if isinstance(weapon, Weapon) else None
    ):
        # Z25: outside shouldered / pistol_extended, Confirm Aim time is always 1
        # even if a leftover bank or a raised preview spin survived an old session.
        effective = 1
        requested = 1
        fire_cost = FIRE_COST_AC
    elif accumulated > 0:
        effective = max(1, min(requested, accumulated))
        fire_cost = FIRE_COST_AC
    else:
        # No Aim banked: hip/snap column only (Aim Time 1). Requested >1 is gated in validate.
        effective = 1
        fire_cost = FIRE_COST_AC

    return FireAcPlan(
        fire_cost=fire_cost,
        is_hip=is_hip,
        effective_aim_time=effective,
        requested_aim_time=requested,
        is_burst=is_burst,
        is_grenade=is_grenade,
        grenade_arm_time=grenade_arm_time,
        ready_alm_mods=ready_mods,
    )


def sync_preview_from_plan(
    preview: PendingShotPreview,
    plan: FireAcPlan,
    shooter_rt: TokenCombatRuntime,
) -> None:
    """Apply ready/hip fire mods and aim time to preview before resolve."""
    preview.aim_time_ac = plan.effective_aim_time
    cleaned = [m for m in preview.stance_mods if m not in _READY_ALM_NAMES]
    for mod in plan.ready_alm_mods:
        if mod.name not in cleaned:
            cleaned.append(mod.name)
    preview.stance_mods = cleaned
    if plan.ready_alm_mods:
        note = "Hip fire (not in firing stance)"
        if SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND in plan.ready_alm_mods:
            note = "Pistol one-hand ready (Table 4B)"
        if note not in " ".join(preview.notes):
            from phoenix_command.simulations.note_keys import append_keyed_note

            notes = list(preview.notes)
            keys = list(preview.note_keys or [])
            append_keyed_note(notes, keys, note)
            preview.notes = notes
            preview.note_keys = keys
    aim_note = f"Aim time {plan.effective_aim_time}"
    if aim_note not in " ".join(preview.notes):
        from phoenix_command.simulations.note_keys import append_keyed_note

        notes = list(preview.notes)
        keys = list(preview.note_keys or [])
        append_keyed_note(
            notes, keys, "Aim time {aim_ac}", aim_ac=plan.effective_aim_time
        )
        preview.notes = notes
        preview.note_keys = keys


def _owed_ac(rt: TokenCombatRuntime) -> float:
    return max(0.0, rt.recoil_ac_owed) + max(0.0, rt.balance_ac_owed)


def _consume_owed_ac(rt: TokenCombatRuntime, amount: float) -> float:
    """Pay recoil then balance debt; returns AC actually spent on debt."""
    left = amount
    take = min(max(0.0, rt.recoil_ac_owed), left)
    rt.recoil_ac_owed -= take
    left -= take
    take = min(max(0.0, rt.balance_ac_owed), left)
    rt.balance_ac_owed -= take
    left -= take
    return amount - left


@dataclass
class FireGeometryGate:
    """Result of holstered / muzzle pre-AC fire gate."""

    ok: bool
    message: str = ""
    reason_code: str | None = None
    blocked_by: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_fire_geometry(
    rt: TokenCombatRuntime,
    fire_kind: str,
    weapon: Weapon | Grenade | None,
    *,
    placement: Any = None,
    map_state: Any = None,
    house_rules: dict[str, Any] | None = None,
    tokens: Any = None,
    token_runtimes: Any = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> FireGeometryGate:
    """Sole pre-AC holstered/muzzle gate for all fire paths (grenades skip muzzle).

    Call from every fire entrypoint before AC spend. Guest NACK uses reason_code.
    """
    is_grenade = fire_kind == "grenade" or isinstance(weapon, Grenade)
    if is_grenade:
        return FireGeometryGate(ok=True)

    w = weapon if isinstance(weapon, Weapon) else None
    ready = current_weapon_ready(rt, w)
    if ready == WeaponReady.HOLSTERED:
        return FireGeometryGate(
            ok=False,
            message="Weapon holstered — cannot fire",
            reason_code="weapon_holstered",
        )
    from phoenix_command.simulations.weapon_sweep import weapon_sweep_mode

    mode = weapon_sweep_mode(house_rules)
    if placement is not None and map_state is None:
        if mode in ("off", "allow"):
            return FireGeometryGate(ok=True)
        if mode == "warn":
            return FireGeometryGate(
                ok=True,
                message="[WARN] Map unavailable — muzzle not checked",
                reason_code="map_unavailable",
                warnings=["[WARN] Map unavailable — muzzle not checked"],
            )
        # block
        return FireGeometryGate(
            ok=False,
            message="[BLOCK] Map unavailable for muzzle check",
            reason_code="map_unavailable",
        )
    if placement is None or map_state is None:
        return FireGeometryGate(ok=True)

    from phoenix_command.simulations.weapon_sweep import check_muzzle

    gate = check_muzzle(
        placement,
        rt,
        w,
        map_state,
        rules=house_rules,
        tokens=tokens,
        token_runtimes=token_runtimes,
        ignore_token_ids=ignore_token_ids,
    )
    if gate.mode in ("off", "allow"):
        return FireGeometryGate(ok=True)
    if not gate.blocked:
        return FireGeometryGate(ok=True)
    if gate.mode == "warn":
        return FireGeometryGate(
            ok=True,
            message=gate.message,
            reason_code=gate.reason_code,
            blocked_by=list(gate.blocked_by),
            warnings=list(gate.warnings) or ([gate.message] if gate.message else []),
        )
    return FireGeometryGate(
        ok=False,
        message=f"[BLOCK] {gate.message or 'Muzzle blocked'}",
        reason_code=gate.reason_code or "muzzle_blocked",
        blocked_by=list(gate.blocked_by),
    )


def validate_fire_ac(
    plan: FireAcPlan,
    rt: TokenCombatRuntime,
    fire_kind: str,
    *,
    weapon: Weapon | Grenade | None = None,
    placement: Any = None,
    map_state: Any = None,
    house_rules: dict[str, Any] | None = None,
    warnings_out: list[str] | None = None,
    tokens: Any = None,
    token_runtimes: Any = None,
    ignore_token_ids: set[str] | frozenset[str] | None = None,
) -> tuple[bool, str]:
    """Return (ok, message). Warn-mode geometry warnings append to warnings_out."""
    if rt.knockdown_phase == "falling":
        return False, "Knocked off feet this impulse"
    if rt.knockdown_phase == "grounded" and not rt.hands_free:
        return False, "Must spend 3 AC to use hands first"
    owed = _owed_ac(rt)
    total_needed = owed + plan.fire_cost
    if total_needed > rt.ac_remaining:
        if owed > 0:
            return (
                False,
                (
                    f"Need {owed:.0f} AC recover + {plan.fire_cost:.0f} AC fire, "
                    f"have {rt.ac_remaining:.1f}"
                ),
            )
        return False, f"Need {plan.fire_cost:.0f} AC, have {rt.ac_remaining:.1f}"
    if fire_kind in SINGLE_FIRE_KINDS and not rt.weapon_cycled:
        return False, "Cycle weapon first"
    if plan.is_burst and rt.impulse_burst_used:
        return False, "Already fired a burst this impulse"
    if plan.is_grenade and plan.grenade_arm_time > 0 and not rt.grenade_armed:
        return False, "Arm grenade first"
    # Use requested Aim Time so preview Aim Time>1 cannot silently become snap after fire.
    ok_mpc, mpc_msg = validate_aim_vs_mpc(rt, plan.requested_aim_time)
    if not ok_mpc:
        return False, mpc_msg
    if not plan.is_grenade and plan.requested_aim_time > 1:
        if rt.aim_ac_accumulated < plan.requested_aim_time:
            return (
                False,
                (
                    f"Need {plan.requested_aim_time} AC aim, "
                    f"have {int(rt.aim_ac_accumulated)}"
                ),
            )
    geom = validate_fire_geometry(
        rt,
        fire_kind,
        weapon,
        placement=placement,
        map_state=map_state,
        house_rules=house_rules,
        tokens=tokens,
        token_runtimes=token_runtimes,
        ignore_token_ids=ignore_token_ids,
    )
    if not geom.ok:
        return False, geom.message or (geom.reason_code or "Fire blocked")
    if warnings_out is not None and geom.warnings:
        warnings_out.extend(geom.warnings)
    return True, ""


def apply_fire_ac(plan: FireAcPlan, rt: TokenCombatRuntime) -> None:
    owed = _owed_ac(rt)
    if owed > 0:
        paid = _consume_owed_ac(rt, owed)
        rt.ac_remaining -= paid
        record_ac_spend(rt, paid)
    if plan.fire_cost > 0:
        rt.ac_remaining -= plan.fire_cost
        record_ac_spend(rt, plan.fire_cost)
    if plan.is_burst:
        rt.impulse_burst_used = True
    after_fire_mpc(rt)


def clear_aim_state(rt: TokenCombatRuntime) -> None:
    rt.aim_ac_accumulated = 0.0
    rt.aim_ac_this_impulse = 0.0
    rt.aim_target_token_id = None
    rt.aim_impulses = 0
    rt.aimed_this_impulse = False


def clear_grenade_hand(rt: TokenCombatRuntime) -> None:
    clear_grenade_state(rt)
