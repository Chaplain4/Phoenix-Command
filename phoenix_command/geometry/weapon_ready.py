"""Weapon ready-position catalog (horizontal reach, height dz, 4B mods).

Numbers are house geometry defaults (§5.3), not book data — except ALM mods
which are Table 4B only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from phoenix_command.models.enums import SituationStanceModifier4B, WeaponType
from phoenix_command.models.gear import Weapon

INCH_TO_M = 0.0254
SHOULDER_OFFSET_M = 0.15  # lateral pivot from token center (right-handed)
CORRIDOR_HALF_WIDTH_M = 0.5  # 1 m corridor
# R8: compressed must clear corridor half-width with this margin (not "barely").
READY_MARGIN_R8_M = 0.05

LENGTH_FALLBACK_M: dict[str, float] = {
    "pistol": 0.20,
    "smg": 0.60,
    "rifle": 1.00,
    "shotgun": 1.05,
}


class WeaponReady(str, Enum):
    SHOULDERED = "shouldered"
    HIGH_READY = "high_ready"
    LOW_READY = "low_ready"
    COMPRESSED = "compressed"
    PISTOL_EXTENDED = "pistol_extended"
    PISTOL_HIGH_READY = "pistol_high_ready"
    PISTOL_LOW_READY = "pistol_low_ready"
    PISTOL_COMPRESSED = "pistol_compressed"
    HOLSTERED = "holstered"


AIMING_READY: frozenset[WeaponReady] = frozenset(
    {WeaponReady.SHOULDERED, WeaponReady.PISTOL_EXTENDED}
)

LONG_READY: frozenset[WeaponReady] = frozenset(
    {
        WeaponReady.SHOULDERED,
        WeaponReady.HIGH_READY,
        WeaponReady.LOW_READY,
        WeaponReady.COMPRESSED,
    }
)

PISTOL_READY: frozenset[WeaponReady] = frozenset(
    {
        WeaponReady.PISTOL_EXTENDED,
        WeaponReady.PISTOL_HIGH_READY,
        WeaponReady.PISTOL_LOW_READY,
        WeaponReady.PISTOL_COMPRESSED,
        WeaponReady.HOLSTERED,
    }
)

# Canonical ordered tables for change_weapon_ready (class from held weapon).
# holstered is a legal target and a legal current for both classes.
LONG_READY_TARGETS: tuple[WeaponReady, ...] = (
    WeaponReady.SHOULDERED,
    WeaponReady.HIGH_READY,
    WeaponReady.LOW_READY,
    WeaponReady.COMPRESSED,
    WeaponReady.HOLSTERED,
)

PISTOL_READY_TARGETS: tuple[WeaponReady, ...] = (
    WeaponReady.PISTOL_EXTENDED,
    WeaponReady.PISTOL_HIGH_READY,
    WeaponReady.PISTOL_LOW_READY,
    WeaponReady.PISTOL_COMPRESSED,
    WeaponReady.HOLSTERED,
)


def allowed_ready_for_weapon(weapon: Weapon | None) -> tuple[WeaponReady, ...]:
    """Legal target ready poses for the held weapon class (stable order)."""
    if is_pistol_class(weapon):
        return PISTOL_READY_TARGETS
    return LONG_READY_TARGETS


@dataclass(frozen=True, slots=True)
class ReadyPose:
    """Horizontal reach from shoulder pivot, vertical muzzle dz, Table 4B mod."""

    reach_m: float
    dz_m: float
    alm_mod: SituationStanceModifier4B | None
    allows_aim_bank: bool


def weapon_length_m(weapon: Weapon | None, *, folded: bool = False) -> float:
    """Deployed (or folded) length in meters; inches → m; type fallback if 0."""
    if weapon is None:
        return LENGTH_FALLBACK_M["rifle"]
    raw = float(
        getattr(weapon, "length_folded" if folded else "length_deployed", 0.0) or 0.0
    )
    if raw > 0:
        return raw * INCH_TO_M
    return LENGTH_FALLBACK_M[length_class_key(weapon)]


def length_class_key(weapon: Weapon | None) -> str:
    if is_pistol_class(weapon):
        return "pistol"
    wt = getattr(weapon, "weapon_type", None) if weapon else None
    if wt == WeaponType.SUB_MACHINEGUN:
        return "smg"
    if wt == WeaponType.SHOTGUN:
        return "shotgun"
    return "rifle"


def is_pistol_class(weapon: Weapon | None) -> bool:
    """True only for automatic pistols; unknown / other → long (stricter)."""
    if weapon is None:
        return False
    return getattr(weapon, "weapon_type", None) == WeaponType.AUTOMATIC_PISTOL


def is_long_class(weapon: Weapon | None) -> bool:
    return not is_pistol_class(weapon)


def default_ready_for_weapon(weapon: Weapon | None) -> WeaponReady:
    if weapon is None:
        return WeaponReady.SHOULDERED
    if is_pistol_class(weapon):
        return WeaponReady.PISTOL_EXTENDED
    return WeaponReady.SHOULDERED


def parse_weapon_ready(value: str | WeaponReady | None) -> WeaponReady | None:
    if value is None:
        return None
    if isinstance(value, WeaponReady):
        return value
    try:
        return WeaponReady(str(value))
    except ValueError:
        return None


def _long_pose(ready: WeaponReady, L: float) -> ReadyPose:
    if ready == WeaponReady.SHOULDERED:
        return ReadyPose(max(0.0, L - 0.30), 0.0, None, True)
    if ready == WeaponReady.HIGH_READY:
        return ReadyPose(
            0.3 * L,
            0.15,
            SituationStanceModifier4B.FIRING_FROM_THE_HIP,
            False,
        )
    if ready == WeaponReady.LOW_READY:
        return ReadyPose(
            (L - 0.30) * math.cos(math.radians(45)),
            -0.45,
            SituationStanceModifier4B.FIRING_FROM_THE_HIP,
            False,
        )
    if ready == WeaponReady.COMPRESSED:
        return ReadyPose(
            0.4 * L,
            0.0,
            SituationStanceModifier4B.FIRING_FROM_THE_HIP,
            False,
        )
    raise ValueError(f"not a long ready: {ready}")


def _pistol_pose(ready: WeaponReady, L: float) -> ReadyPose:
    one = SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND
    if ready == WeaponReady.PISTOL_EXTENDED:
        return ReadyPose(0.55 + L, 0.0, None, True)
    if ready == WeaponReady.PISTOL_HIGH_READY:
        return ReadyPose((0.40 + L) * math.cos(math.radians(45)), 0.25, one, False)
    if ready == WeaponReady.PISTOL_LOW_READY:
        return ReadyPose((0.45 + L) * math.cos(math.radians(45)), -0.45, one, False)
    if ready == WeaponReady.PISTOL_COMPRESSED:
        return ReadyPose(0.15 + L, 0.0, one, False)
    if ready == WeaponReady.HOLSTERED:
        return ReadyPose(0.0, 0.0, None, False)
    raise ValueError(f"not a pistol ready: {ready}")


def ready_pose(weapon: Weapon | None, ready: WeaponReady | str) -> ReadyPose | None:
    """Pose for ready; holstered → reach 0; incompatible family still computed via length."""
    r = parse_weapon_ready(ready)
    if r is None:
        return None
    if r == WeaponReady.HOLSTERED:
        return ReadyPose(0.0, 0.0, None, False)
    L = weapon_length_m(weapon)
    if r in LONG_READY:
        return _long_pose(r, L)
    if r in PISTOL_READY:
        return _pistol_pose(r, L)
    return None


def sector_radius_m(reach_m: float, shoulder_offset: float = SHOULDER_OFFSET_M) -> float:
    """Radius from token center to muzzle (§5.3 check table)."""
    return math.hypot(shoulder_offset, max(0.0, reach_m))


def corridor_blocks_90deg_turn(
    reach_m: float,
    *,
    half_width_m: float = CORRIDOR_HALF_WIDTH_M,
    shoulder_offset: float = SHOULDER_OFFSET_M,
) -> bool:
    """True if a 90° turn in a corridor of given half-width is blocked by radius."""
    return sector_radius_m(reach_m, shoulder_offset) > half_width_m + 1e-9


ReadyReachFn = Callable[[float], float]
