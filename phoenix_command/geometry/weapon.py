"""Weapon segment, sweep sector, and muzzle blockage against GeoWorld."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Iterable

from phoenix_command.geometry.primitives import (
    GEO_EPS_MIN_M,
    Polygon,
    Segment,
    Vec2,
    point_in_polygon,
    segment_intersection,
    segment_point_distance,
)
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

if TYPE_CHECKING:
    from phoenix_command.session.domains.map_state import MapLayer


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
    hint_ready: str | None = None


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
    r = parse_weapon_ready(ready)
    if r is None or r == WeaponReady.HOLSTERED:
        return None
    from phoenix_command.geometry.weapon_ready import LONG_READY, PISTOL_READY, _long_pose, _pistol_pose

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


def _muzzle_in_gaps(
    muzzle_z: float,
    gaps: list[tuple[float, float]],
    eps: float,
) -> bool:
    for z0, z1 in gaps:
        lo, hi = (z0, z1) if z0 <= z1 else (z1, z0)
        if lo - eps <= muzzle_z <= hi + eps:
            return True
    return False


def _point_strictly_inside_poly(
    p: Vec2, pts: list[Vec2], *, eps: float
) -> bool:
    """True if inside polygon and not on boundary within eps (bodies only)."""
    if len(pts) < 3:
        return False
    n = len(pts)
    for i in range(n):
        if (
            segment_point_distance(Segment(pts[i], pts[(i + 1) % n]), p, eps=eps)
            <= eps
        ):
            return False
    return point_in_polygon(p, Polygon(tuple(pts)), eps=eps)


def _body_interior_penetrations(
    muzzle_pt: Vec2,
    *,
    world: GeoWorld,
    muzzle_z: float,
    eps: float,
    ignore_height: bool = False,
) -> dict[str, float]:
    """Hits when muzzle is strictly inside a token body polygon (not wall edges)."""
    out: dict[str, float] = {}
    polys = getattr(world, "body_polygons", None) or {}
    for eid, payload in polys.items():
        pts, z_low, z_high = payload
        if not ignore_height:
            if muzzle_z < float(z_low) - eps or muzzle_z > float(z_high) + eps:
                continue
        if not _point_strictly_inside_poly(muzzle_pt, list(pts), eps=eps):
            continue
        # Deep interior: treat as solid hit past tip-slide threshold.
        out[str(eid)] = max(out.get(str(eid), 0.0), max(eps * 2.0, 0.02))
    return out


def _segment_hit_penetrations(
    seg: Segment,
    walls: Iterable[GeoSegment],
    *,
    muzzle_z: float,
    eps: float,
    ignore_height: bool = False,
    layer: "MapLayer | None" = None,
    world: GeoWorld | None = None,
) -> dict[str, float]:
    """Map element_id → penetration depth past first hit (m toward muzzle)."""
    from phoenix_command.geometry.los import opening_gaps

    out: dict[str, float] = {}
    seg_len = max(seg.length(), GEO_EPS_MIN_M)
    for g in walls:
        if not g.blocks_movement:
            continue
        if not ignore_height:
            if muzzle_z < g.z_low - eps or muzzle_z > g.z_high + eps:
                continue
        hit = segment_intersection(seg, g.segment, eps=eps)
        if hit is None:
            continue
        t, u = hit
        if g.kind != "door_leaf":
            # Polyline parameter for opening gaps. Leaves are never cut.
            s_along = float(g.along_s0) + float(u) * (float(g.along_s1) - float(g.along_s0))
            gaps = opening_gaps(
                layer,
                g.element_id,
                g.z_low,
                g.z_high,
                s_along=s_along,
            )
            if gaps and _muzzle_in_gaps(muzzle_z, gaps, eps):
                continue
        penetration = max(0.0, (1.0 - float(t)) * seg_len)
        prev = out.get(g.element_id, 0.0)
        if penetration > prev:
            out[g.element_id] = penetration
    if world is not None:
        for eid, pen in _body_interior_penetrations(
            seg.b,
            world=world,
            muzzle_z=muzzle_z,
            eps=eps,
            ignore_height=ignore_height,
        ).items():
            if pen > out.get(eid, 0.0):
                out[eid] = pen
    return out


def _segment_hits_walls(
    seg: Segment,
    walls: Iterable[GeoSegment],
    *,
    muzzle_z: float,
    eps: float,
    ignore_height: bool = False,
    layer: "MapLayer | None" = None,
    world: GeoWorld | None = None,
) -> list[str]:
    return list(
        _segment_hit_penetrations(
            seg,
            walls,
            muzzle_z=muzzle_z,
            eps=eps,
            ignore_height=ignore_height,
            layer=layer,
            world=world,
        ).keys()
    )


def _ready_clear_hint(
    center: Vec2,
    angle1: float,
    weapon: Weapon | None,
    world: GeoWorld,
    stance: str,
    *,
    right_handed: bool,
    layer: "MapLayer | None",
    is_pistol: bool,
) -> str | None:
    from phoenix_command.geometry.weapon_ready import WeaponReady as WR
    from phoenix_command.geometry.weapon_ready import is_pistol_class

    candidates = (
        [WR.PISTOL_COMPRESSED, WR.PISTOL_HIGH_READY, WR.PISTOL_LOW_READY]
        if is_pistol or is_pistol_class(weapon)
        else [WR.HIGH_READY, WR.COMPRESSED, WR.LOW_READY]
    )
    for cand in candidates:
        mz = muzzle_blocked(
            center,
            angle1,
            weapon,
            cand,
            world,
            stance,
            right_handed=right_handed,
            layer=layer,
        )
        if not mz.blocked:
            return cand.value
    return None


def _sweep_filter_tip_slide(
    pens: dict[str, float], *, tip_eps: float
) -> dict[str, float]:
    """Sweep-only: tip graze (pen ≤ tip_eps) is not a hit (sliding)."""
    return {eid: d for eid, d in pens.items() if d > tip_eps}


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
    layer: "MapLayer | None" = None,
) -> SweepResult:
    """Annular sector sweep; allow turn iff non-worsening penetration (rule b)."""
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

    pen_eps = max(world.eps_m, 1e-4)
    tip_eps = max(world.eps_m, GEO_EPS_MIN_M)
    raw_baseline = _segment_hit_penetrations(
        base.segment,
        world.segments,
        muzzle_z=base.muzzle_z,
        eps=world.eps_m,
        ignore_height=ignore_height,
        layer=layer,
        world=world,
    )
    baseline = _sweep_filter_tip_slide(raw_baseline, tip_eps=tip_eps)
    angles = _sample_angles(angle0, angle1)

    # Sample all poses (include end); tip-slide filter matches baseline.
    sample_pens: list[dict[str, float]] = []
    for ang in angles:
        ws = weapon_segment(
            center, ang, weapon, r, stance, right_handed=right_handed
        )
        if ws.segment is None:
            sample_pens.append({})
            continue
        raw = _segment_hit_penetrations(
            ws.segment,
            world.segments,
            muzzle_z=ws.muzzle_z,
            eps=world.eps_m,
            ignore_height=ignore_height,
            layer=layer,
            world=world,
        )
        sample_pens.append(_sweep_filter_tip_slide(raw, tip_eps=tip_eps))

    # (b) Non-worsening vs start on every sample i≥1, and no new element ids.
    # No early exit on final-clear (removed rule a — mid-arc walls must block).
    first_bad_i: int | None = None
    block_ids: list[str] = []
    for i, pens in enumerate(sample_pens):
        if i == 0:
            continue
        new_ids = [eid for eid in pens if eid not in baseline]
        worsened = [
            eid
            for eid, depth in pens.items()
            if eid in baseline and depth > baseline[eid] + pen_eps
        ]
        if new_ids or worsened:
            if first_bad_i is None:
                first_bad_i = i
                block_ids = new_ids or worsened

    if first_bad_i is None:
        return SweepResult(
            blocked=False,
            max_free_turn_deg=abs(math.degrees(delta)),
        )

    n = max(1, len(angles) - 1)
    free_frac = max(0.0, (first_bad_i - 1) / n)
    max_free = abs(math.degrees(delta)) * free_frac
    hint = _ready_clear_hint(
        center,
        angle1,
        weapon,
        world,
        stance,
        right_handed=right_handed,
        layer=layer,
        is_pistol=False,
    )
    label = block_ids[0] if block_ids else "wall"
    msg = (
        f"Turn blocked: barrel would hit {label}; "
        f"max free turn {max_free:.0f}°"
    )
    if hint:
        msg += f"; {hint} would clear"
    return SweepResult(
        blocked=True,
        blocked_by=list(dict.fromkeys(block_ids)),
        reason_code="sweep_blocked",
        max_free_turn_deg=max_free,
        message=msg,
        hits=[SweepHit(eid) for eid in block_ids],
        hint_ready=hint,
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
    layer: "MapLayer | None" = None,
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
        layer=layer,
        world=world,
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
    layer: "MapLayer | None" = None,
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
        center,
        facing_rad,
        weapon,
        r,
        world,
        stance,
        right_handed=right_handed,
        layer=layer,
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
    *,
    layer: "MapLayer | None" = None,
) -> float:
    res = sweep_weapon(
        center, angle0, angle1, weapon, ready, world, stance, layer=layer
    )
    if not res.blocked:
        return abs(math.degrees(_angle_delta(angle0, angle1)))
    return float(res.max_free_turn_deg or 0.0)
