"""Weapon segment, sweep sector, and muzzle blockage against GeoWorld."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Iterable

from phoenix_command.geometry.primitives import GEO_EPS_MIN_M, Segment, Vec2, segment_intersection
from phoenix_command.geometry.weapon_ready import (
    SHOULDER_OFFSET_M,
    WeaponReady,
    parse_weapon_ready,
    ready_pose,
    sector_radius_m,
    weapon_length_m,
)
from phoenix_command.geometry.world import GeoSegment, GeoWorld
from phoenix_command.models.gear import Weapon
from phoenix_command.simulations.map_cover import muzzle_height as stance_muzzle_height


@dataclass(frozen=True, slots=True)
class WeaponSegmentResult:
    """Shoulder→muzzle segment in meters (None if holstered / no segment)."""

    segment: Segment | None
    muzzle_z: float
    reach_m: float
    radius_m: float
    ready: WeaponReady


@dataclass
class SweepHit:
    element_id: str
    reason_code: str = "sweep_blocked"


@dataclass
class SweepResult:
    blocked: bool
    blocked_by: list[str] = field(default_factory=list)
    reason_code: str | None = None
    max_free_turn_deg: float | None = None
    message: str = ""
    hits: list[SweepHit] = field(default_factory=list)


@dataclass
class MuzzleResult:
    blocked: bool
    blocked_by: list[str] = field(default_factory=list)
    reason_code: str | None = None
    message: str = ""


def _cache_key(
    weapon_id: str,
    length_m: float,
    ready: str,
    stance: str,
) -> tuple:
    return (weapon_id, round(length_m, 6), ready, stance)


@lru_cache(maxsize=256)
def _cached_reach_dz(weapon_id: str, length_m: float, ready: str) -> tuple[float, float] | None:
    """Cache reach/dz by weapon identity (pose math only)."""
    # Reconstruct pose without Weapon object using length override via synthetic.
    r = parse_weapon_ready(ready)
    if r is None or r == WeaponReady.HOLSTERED:
        return None
    from phoenix_command.geometry.weapon_ready import _long_pose, _pistol_pose, LONG_READY, PISTOL_READY

    if r in LONG_READY:
        pose = _long_pose(r, length_m)
    elif r in PISTOL_READY:
        pose = _pistol_pose(r, length_m)
    else:
        return None
    return (pose.reach_m, pose.dz_m)


def clear_weapon_geom_cache() -> None:
    _cached_reach_dz.cache_clear()


def shoulder_pivot(center: Vec2, facing_rad: float, *, right_handed: bool = True) -> Vec2:
    """Shoulder point 0.15 m lateral from token center."""
    # Facing is barrel direction; lateral is +90° (right) or −90° (left).
    side = facing_rad + (math.pi / 2.0 if right_handed else -math.pi / 2.0)
    return Vec2(
        center.x + SHOULDER_OFFSET_M * math.cos(side),
        center.y + SHOULDER_OFFSET_M * math.sin(side),
    )


def weapon_segment(
    center: Vec2,
    facing_rad: float,
    weapon: Weapon | None,
    ready: WeaponReady | str,
    stance: str = "standing",
    *,
    right_handed: bool = True,
) -> WeaponSegmentResult:
    """Shoulder→muzzle segment; holstered → no segment."""
    r = parse_weapon_ready(ready) or WeaponReady.SHOULDERED
    if r == WeaponReady.HOLSTERED:
        z = stance_muzzle_height(stance)
        return WeaponSegmentResult(None, z, 0.0, 0.0, r)

    length_m = weapon_length_m(weapon)
    wid = getattr(weapon, "name", None) or "unknown"
    cached = _cached_reach_dz(str(wid), length_m, r.value)
    if cached is None:
        pose = ready_pose(weapon, r)
        if pose is None:
            z = stance_muzzle_height(stance)
            return WeaponSegmentResult(None, z, 0.0, 0.0, r)
        reach, dz = pose.reach_m, pose.dz_m
    else:
        reach, dz = cached

    pivot = shoulder_pivot(center, facing_rad, right_handed=right_handed)
    muzzle = Vec2(
        pivot.x + reach * math.cos(facing_rad),
        pivot.y + reach * math.sin(facing_rad),
    )
    z = stance_muzzle_height(stance) + dz
    return WeaponSegmentResult(
        Segment(pivot, muzzle),
        z,
        reach,
        sector_radius_m(reach),
        r,
    )


def _angle_delta(a0: float, a1: float) -> float:
    """Shortest signed delta a0→a1 in (−π, π]."""
    d = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
    return d


def _sample_angles(a0: float, a1: float, step_deg: float = 2.0) -> list[float]:
    delta = _angle_delta(a0, a1)
    if abs(delta) < 1e-12:
        return [a0]
    n = max(1, int(math.ceil(abs(math.degrees(delta)) / step_deg)))
    return [a0 + delta * (i / n) for i in range(n + 1)]


def _segment_hits_walls(
    seg: Segment,
    walls: Iterable[GeoSegment],
    *,
    muzzle_z: float,
    eps: float,
    ignore_height: bool = False,
) -> list[str]:
    hits: list[str] = []
    for g in walls:
        if not g.blocks_movement:
            continue
        if not ignore_height:
            if muzzle_z < g.z_low - eps or muzzle_z > g.z_high + eps:
                continue
        if segment_intersection(seg, g.segment, eps=eps) is not None:
            hits.append(g.element_id)
    return hits


def sweep_weapon(
    center: Vec2,
    angle0: float,
    angle1: float,
    weapon: Weapon | None,
    ready: WeaponReady | str,
    world: GeoWorld | None,
    stance: str = "standing",
    *,
    right_handed: bool = True,
    ignore_height: bool = False,
) -> SweepResult:
    """Annular sector sweep against movement-blocking geo segments."""
    r = parse_weapon_ready(ready) or WeaponReady.SHOULDERED
    if r == WeaponReady.HOLSTERED or weapon is None:
        return SweepResult(blocked=False, message="")
    if world is None:
        return SweepResult(blocked=False, message="")

    delta = _angle_delta(angle0, angle1)
    if abs(delta) < 1e-12:
        return SweepResult(blocked=False, message="")

    base = weapon_segment(
        center, angle0, weapon, r, stance, right_handed=right_handed
    )
    if base.segment is None:
        return SweepResult(blocked=False, message="")

    blocked_ids: list[str] = []
    free_frac = 1.0
    angles = _sample_angles(angle0, angle1)
    for i, ang in enumerate(angles):
        ws = weapon_segment(
            center, ang, weapon, r, stance, right_handed=right_handed
        )
        if ws.segment is None:
            continue
        hits = _segment_hits_walls(
            ws.segment,
            world.segments,
            muzzle_z=ws.muzzle_z,
            eps=world.eps_m,
            ignore_height=ignore_height,
        )
        if hits:
            blocked_ids = hits
            free_frac = i / max(1, len(angles) - 1)
            break

    if not blocked_ids:
        return SweepResult(blocked=False, max_free_turn_deg=abs(math.degrees(delta)))

    max_free = abs(math.degrees(delta)) * free_frac
    label = blocked_ids[0]
    msg = (
        f"Turn blocked: barrel would hit {label}; "
        f"max free turn {max_free:.0f}°"
    )
    return SweepResult(
        blocked=True,
        blocked_by=list(dict.fromkeys(blocked_ids)),
        reason_code="sweep_blocked",
        max_free_turn_deg=max_free,
        message=msg,
        hits=[SweepHit(eid) for eid in blocked_ids],
    )


def muzzle_blocked(
    center: Vec2,
    facing_rad: float,
    weapon: Weapon | None,
    ready: WeaponReady | str,
    world: GeoWorld | None,
    stance: str = "standing",
    *,
    right_handed: bool = True,
    ignore_height: bool = False,
) -> MuzzleResult:
    """True if shoulder→muzzle crosses a movement-blocking barrier at muzzle height."""
    r = parse_weapon_ready(ready) or WeaponReady.SHOULDERED
    if r == WeaponReady.HOLSTERED or weapon is None or world is None:
        return MuzzleResult(blocked=False)

    ws = weapon_segment(
        center, facing_rad, weapon, r, stance, right_handed=right_handed
    )
    if ws.segment is None:
        return MuzzleResult(blocked=False)

    hits = _segment_hits_walls(
        ws.segment,
        world.segments,
        muzzle_z=ws.muzzle_z,
        eps=max(world.eps_m, GEO_EPS_MIN_M),
        ignore_height=ignore_height,
    )
    if not hits:
        return MuzzleResult(blocked=False)
    return MuzzleResult(
        blocked=True,
        blocked_by=list(dict.fromkeys(hits)),
        reason_code="muzzle_blocked",
        message=f"Muzzle blocked by {hits[0]}",
    )


def ready_blocked(
    center: Vec2,
    facing_rad: float,
    weapon: Weapon | None,
    new_ready: WeaponReady | str,
    world: GeoWorld | None,
    stance: str = "standing",
    *,
    right_handed: bool = True,
) -> MuzzleResult:
    """Target ready pose physically possible (segment clear at new height)."""
    r = parse_weapon_ready(new_ready)
    if r is None:
        return MuzzleResult(
            blocked=True,
            reason_code="ready_blocked",
            message="Unknown weapon ready",
        )
    if r == WeaponReady.HOLSTERED:
        return MuzzleResult(blocked=False)
    mz = muzzle_blocked(
        center, facing_rad, weapon, r, world, stance, right_handed=right_handed
    )
    if mz.blocked:
        return MuzzleResult(
            blocked=True,
            blocked_by=mz.blocked_by,
            reason_code="ready_blocked",
            message=mz.message or "Ready pose blocked",
        )
    return MuzzleResult(blocked=False)


def max_free_turn_deg(
    center: Vec2,
    angle0: float,
    angle1: float,
    weapon: Weapon | None,
    ready: WeaponReady | str,
    world: GeoWorld | None,
    stance: str = "standing",
) -> float:
    res = sweep_weapon(center, angle0, angle1, weapon, ready, world, stance)
    if not res.blocked:
        return abs(math.degrees(_angle_delta(angle0, angle1)))
    return float(res.max_free_turn_deg or 0.0)
