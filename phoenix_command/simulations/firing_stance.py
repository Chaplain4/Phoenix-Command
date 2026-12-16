"""Single write path for firing_stance_held (chunk 3)."""

from __future__ import annotations

from dataclasses import dataclass

from phoenix_command.geometry.weapon_ready import (
    AIMING_READY,
    WeaponReady,
    default_ready_for_weapon,
    parse_weapon_ready,
    ready_pose,
)
from phoenix_command.models.gear import Weapon
from phoenix_command.session.domains.impulse_combat_state import TokenCombatRuntime


REASON_READY_NOT_AIMING = "ready_not_aiming"


@dataclass(frozen=True, slots=True)
class StanceSetResult:
    ok: bool
    reason_code: str | None = None
    message: str = ""


def current_weapon_ready(rt: TokenCombatRuntime, weapon: Weapon | None = None) -> WeaponReady:
    raw = getattr(rt, "weapon_ready", None)
    parsed = parse_weapon_ready(raw)
    if parsed is not None:
        return parsed
    return default_ready_for_weapon(weapon)


def can_accumulate_aim(rt: TokenCombatRuntime, weapon: Weapon | None = None) -> bool:
    """True only in shouldered / pistol_extended (catalog ``allows_aim_bank``)."""
    ready = current_weapon_ready(rt, weapon)
    if ready not in AIMING_READY:
        return False
    pose = ready_pose(weapon, ready)
    if pose is not None and not pose.allows_aim_bank:
        return False
    return True


def set_firing_stance(
    rt: TokenCombatRuntime,
    held: bool,
    *,
    weapon: Weapon | None = None,
) -> StanceSetResult:
    """Set firing_stance_held without silently changing weapon_ready or spending AC.

    ``held=True`` only succeeds when ready is already aiming
    (shouldered / pistol_extended). Otherwise refuses with ``ready_not_aiming``.
    """
    if not held:
        rt.firing_stance_held = False
        return StanceSetResult(ok=True)

    ready = current_weapon_ready(rt, weapon)
    if ready not in AIMING_READY:
        return StanceSetResult(
            ok=False,
            reason_code=REASON_READY_NOT_AIMING,
            message=(
                f"Cannot assume firing stance from {ready.value}; "
                "change_weapon_ready first"
            ),
        )
    rt.firing_stance_held = True
    return StanceSetResult(ok=True)


def ensure_weapon_ready_default(rt: TokenCombatRuntime, weapon: Weapon | None) -> None:
    """Fill missing weapon_ready from weapon type (old sessions / new tokens)."""
    if parse_weapon_ready(getattr(rt, "weapon_ready", None)) is None:
        rt.weapon_ready = default_ready_for_weapon(weapon).value


def on_weapon_ready_changed(rt: TokenCombatRuntime, new_ready: WeaponReady | str) -> None:
    """After ready change: clear held + Aim when leaving aiming poses."""
    r = parse_weapon_ready(new_ready)
    rt.weapon_ready = (r or WeaponReady.SHOULDERED).value
    if r not in AIMING_READY:
        rt.firing_stance_held = False
        from phoenix_command.simulations.map_fire_ac import clear_aim_state

        clear_aim_state(rt)
