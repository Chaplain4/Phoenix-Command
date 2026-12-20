"""§5.7 same-impulse fire queue: enqueue + MPC-ordered drain."""

from __future__ import annotations

import uuid

from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingImpulseFire,
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.simulations.shot_timing import (
    HIT_BEFORE_FIRE_ALM,
    HIT_DISABLED_WITHIN_3_MPC_ALM,
    MPC_DISABLE_CANCEL_WINDOW,
    stamp_mpc,
)


def enqueue_impulse_fire(
    state: ImpulseCombatState,
    shooter_token_id: str,
    preview: PendingShotPreview,
    mpc_stamp: float,
) -> PendingImpulseFire:
    """Append a committed fire to the same-impulse queue in strict FIFO seq order."""
    seq = int(state.next_fire_seq)
    state.next_fire_seq = seq + 1
    item = PendingImpulseFire(
        fire_id=str(uuid.uuid4()),
        shooter_token_id=shooter_token_id,
        mpc_stamp=float(mpc_stamp),
        preview_snapshot=preview.to_dict(),
        enqueue_seq=seq,
    )
    state.pending_impulse_fires.append(item)
    return item


def take_sorted_impulse_fires(state: ImpulseCombatState) -> list[PendingImpulseFire]:
    """Pop all pending fires sorted stably by (mpc_stamp, enqueue_seq)."""
    items = list(state.pending_impulse_fires)
    state.pending_impulse_fires.clear()
    state.next_fire_seq = 0
    items.sort(key=lambda f: (f.mpc_stamp, f.enqueue_seq))
    return items


def clear_impulse_fires(state: ImpulseCombatState) -> None:
    state.pending_impulse_fires.clear()
    state.next_fire_seq = 0


def resolve_mpc_fire_gate(
    rt: TokenCombatRuntime | None,
    shot_mpc: float | None = None,
) -> tuple[bool, str, int]:
    """Evaluate §5.7 / §5.13 cancel vs -10/-20 ALM for a queued fire at ``shot_mpc``.

    Returns ``(should_cancel, reason, alm_penalty)``:
    - Simultaneous injuries (``injury_mpc >= shot_mpc``) neither cancel nor penalize.
    - Earlier death, head/spine disable, or both arms disabled cancels immediately.
    - Earlier Dazed / Disoriented cancels offensive fire (§5.13).
    - Earlier KO / Stunned / limb disable cancels if ``shot_mpc - injury_mpc > 3``,
      otherwise executes with ``-20 ALM`` (§5.7 p. 50).
    - Earlier non-disabling / non-incap hit executes with ``-10 ALM``.
    """
    if rt is None:
        return True, "Shooter runtime missing", 0

    is_lethal_or_cns = (
        rt.is_dead
        or rt.disabled_head_spine
        or (rt.disabled_arm_left and rt.disabled_arm_right)
    )
    if is_lethal_or_cns:
        l_mpc = rt.lethal_mpc_this_impulse
        if shot_mpc is None or l_mpc is None or l_mpc < shot_mpc - 1e-9:
            if rt.is_dead:
                return True, "Shooter dead — fire cancelled", 0
            if rt.disabled_head_spine:
                return True, "Disabled head/spine — fire cancelled", 0
            return True, "Both arms disabled — fire cancelled", 0

    if rt.dazed_or_disoriented_mpc_this_impulse is not None or rt.incap_effect in (
        "Dazed",
        "Disoriented",
    ):
        dd_mpc = rt.dazed_or_disoriented_mpc_this_impulse
        eff_label = rt.incap_effect if rt.incap_effect in ("Dazed", "Disoriented") else "Dazed/Disoriented"
        if shot_mpc is None or dd_mpc is None or dd_mpc < shot_mpc - 1e-9:
            return True, f"{eff_label} — incapable of offensive action (§5.13)", 0

    ko_mpc = rt.disable_or_ko_mpc_this_impulse
    if ko_mpc is None and rt.incap_effect in ("Knocked Out", "Stunned"):
        return True, f"{rt.incap_effect} — fire cancelled", 0

    if ko_mpc is not None:
        if shot_mpc is None:
            return True, "Disabled/KO — fire cancelled", 0
        if ko_mpc < shot_mpc - 1e-9:
            if (shot_mpc - ko_mpc) > MPC_DISABLE_CANCEL_WINDOW + 1e-9:
                return (
                    True,
                    f"Disabled/KO > {MPC_DISABLE_CANCEL_WINDOW:g} MPC before fire — fire cancelled",
                    0,
                )
            return False, "", HIT_DISABLED_WITHIN_3_MPC_ALM

    h_mpc = rt.first_hit_mpc_this_impulse
    if h_mpc is not None:
        if shot_mpc is None or h_mpc < shot_mpc - 1e-9:
            return False, "", HIT_BEFORE_FIRE_ALM
        return False, "", 0

    if rt.hit_before_fire_this_impulse:
        return False, "", HIT_BEFORE_FIRE_ALM

    return False, "", 0


def fire_should_cancel(
    rt: TokenCombatRuntime | None,
    shot_mpc: float | None = None,
) -> tuple[bool, str]:
    """True if shooter cannot resolve a queued fire at ``shot_mpc`` (§5.7)."""
    cancel, reason, _ = resolve_mpc_fire_gate(rt, shot_mpc=shot_mpc)
    return cancel, reason


def apply_mpc_injury_modifiers_to_preview(
    preview: PendingShotPreview,
    alm_penalty: int,
) -> None:
    """Inject §5.7 -10 / -20 ALM into ``preview.custom_eal_modifiers`` without duplicating."""
    cleaned = []
    for entry in preview.custom_eal_modifiers or []:
        lab = (
            entry.get("label", "")
            if isinstance(entry, dict)
            else (entry[0] if isinstance(entry, (list, tuple)) and entry else "")
        )
        if "Hit before fire" in str(lab) or "Disabled/KO within 3 MPC" in str(lab):
            continue
        cleaned.append(entry)
    if alm_penalty != 0:
        label = (
            "Disabled/KO within 3 MPC (§5.7)"
            if alm_penalty <= HIT_DISABLED_WITHIN_3_MPC_ALM
            else "Hit before fire (§5.7)"
        )
        cleaned.append({"label": label, "alm": int(alm_penalty)})
        note = f"{alm_penalty:+d} ALM ({label})"
        if note not in preview.notes:
            from phoenix_command.simulations.note_keys import append_keyed_note

            notes = list(preview.notes or [])
            keys = list(getattr(preview, "note_keys", None) or [])
            append_keyed_note(
                notes,
                keys,
                "{alm} ALM ({label})",
                alm=f"{alm_penalty:+d}",
                label=label,
            )
            preview.notes = notes
            preview.note_keys = keys
    preview.custom_eal_modifiers = cleaned


def mpc_stamp_before_fire_cost(
    rt: TokenCombatRuntime,
    fire_cost_ac: float = 1.0,
) -> float:
    """§5.7 MPC stamp from Master Phasing Table (includes recoil/balance debt + fire AC)."""
    return stamp_mpc(rt, fire_cost_ac=fire_cost_ac)
