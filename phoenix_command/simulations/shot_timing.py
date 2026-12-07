"""§5.7 Master Phasing Count and §9.1 free-action gates (non-fire)."""

from __future__ import annotations

import math

from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime

# After firing, next non-snap shot this impulse needs Aim rebuild.
MPC_AIM_REBUILD_AC = 1.0
HIT_BEFORE_FIRE_ALM = -10
HIT_DISABLED_WITHIN_3_MPC_ALM = -20
MPC_DISABLE_CANCEL_WINDOW = 3.0

# LEG10200 §5.7 Master Phasing Table (tenths of a second within a 0.5s Impulse).
MASTER_PHASING_TABLE: dict[int, tuple[float, ...]] = {
    1: (3.0,),
    2: (2.0, 4.0),
    3: (1.0, 3.0, 5.0),
    4: (1.0, 3.0, 4.0, 5.0),
    5: (1.0, 2.0, 3.0, 4.0, 5.0),
    6: (1.0, 1.0, 2.0, 3.0, 4.0, 5.0),
}


def lookup_master_phasing_mpc(combat_actions_this_impulse: int, ac_number: int) -> float:
    """Return §5.7 MPC (1..5) for 1-based ``ac_number`` given impulse CA."""
    ca = max(1, min(6, int(combat_actions_this_impulse)))
    row = MASTER_PHASING_TABLE[ca]
    idx = max(0, min(len(row) - 1, int(ac_number) - 1))
    return row[idx]


def stamp_mpc(rt: TokenCombatRuntime, fire_cost_ac: float = 1.0) -> float:
    """§5.7 MPC when completing ``fire_cost_ac`` after prior spend + recoil/KD debt."""
    debt = max(0.0, float(rt.recoil_ac_owed)) + max(0.0, float(rt.balance_ac_owed))
    spent_before = max(0.0, float(rt.ac_spent_this_impulse)) + debt
    total_at_fire = spent_before + max(1.0, float(fire_cost_ac))
    ac_number = max(1, int(math.ceil(total_at_fire - 1e-9)))
    allotted = int(rt.ac_allotted_this_impulse)
    if allotted <= 0:
        inferred = spent_before + max(0.0, float(rt.ac_remaining))
        allotted = max(ac_number, int(math.ceil(inferred - 1e-9)), 1)
    return lookup_master_phasing_mpc(allotted, ac_number)


def record_ac_spend(rt: TokenCombatRuntime, amount: float) -> None:
    if amount > 0:
        rt.ac_spent_this_impulse += float(amount)


def after_fire_mpc(rt: TokenCombatRuntime) -> None:
    """Apply post-shot concentration debt (§5.7 engine reading)."""
    rt.mpc_aim_owed = max(rt.mpc_aim_owed, MPC_AIM_REBUILD_AC)


def apply_aim_toward_mpc(rt: TokenCombatRuntime, aim_ac: float) -> None:
    """Aim spend rebuilds concentration after a prior shot this impulse."""
    if aim_ac > 0 and rt.mpc_aim_owed > 0:
        rt.mpc_aim_owed = max(0.0, rt.mpc_aim_owed - float(aim_ac))


def clear_impulse_timing(rt: TokenCombatRuntime) -> None:
    rt.mpc_aim_owed = 0.0
    rt.ac_spent_this_impulse = 0.0
    rt.hexes_entered_this_impulse = 0
    rt.hit_before_fire_this_impulse = False
    rt.first_hit_mpc_this_impulse = None
    rt.disable_or_ko_mpc_this_impulse = None
    rt.dazed_or_disoriented_mpc_this_impulse = None
    rt.lethal_mpc_this_impulse = None


def mark_hit_this_impulse(rt: TokenCombatRuntime, mpc: float | None = None) -> None:
    rt.hit_before_fire_this_impulse = True
    stamp = 0.0 if mpc is None else float(mpc)
    if rt.first_hit_mpc_this_impulse is None or stamp < rt.first_hit_mpc_this_impulse:
        rt.first_hit_mpc_this_impulse = stamp


def validate_aim_vs_mpc(rt: TokenCombatRuntime, effective_aim_time: int) -> tuple[bool, str]:
    """Non-snap shots require mpc_aim_owed cleared via Aim AC spend."""
    if effective_aim_time <= 1:
        return True, ""
    if rt.mpc_aim_owed > 1e-9:
        return False, (
            f"MPC: need {rt.mpc_aim_owed:.0f} Aim AC rebuild this impulse "
            f"before Aim Time {effective_aim_time}"
        )
    return True, ""


def note_hex_entered(rt: TokenCombatRuntime) -> None:
    rt.hexes_entered_this_impulse += 1
    rt.moved_this_impulse = True
