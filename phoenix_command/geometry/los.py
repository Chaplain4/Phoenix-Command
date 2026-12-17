"""Free-geometry LOS crossings in meters (via GeoWorld)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from phoenix_command.geometry.primitives import Segment, Vec2, segment_intersection
from phoenix_command.geometry.world import GeoSegment, GeoWorld
from phoenix_command.tables.catalogs.barrier_catalog import (
    resolve_blocks_vision,
    resolve_protection_factor,
)

if TYPE_CHECKING:
    from phoenix_command.session.domains.map_state import MapLayer


@dataclass(frozen=True, slots=True)
class GeoBarrierCrossing:
    """Metric slab along a fire ray (mirrors map_cover.BarrierCrossing fields)."""

    pf: float
    z_low: float
    z_high: float
    label: str
    blocks_vision: bool = True
    path_t: float = 0.5
    element_id: str = ""


def intersect_segments_m(
    s1: Segment,
    s2: Segment,
    *,
    world: GeoWorld,
) -> tuple[float, float] | None:
    """Intersect two segments in **meters** using ``world.eps_m`` (never px default)."""
    return segment_intersection(s1, s2, eps=world.eps_m)


def _segment_pf(seg: GeoSegment, custom: dict | None) -> float:
    return resolve_protection_factor(
        seg.material,
        seg.thickness,
        custom,
        seg.protection_factor,
    )


def _segment_blocks_vision(seg: GeoSegment, custom: dict | None) -> bool:
    return resolve_blocks_vision(seg.material, custom, seg.blocks_los)


def opening_gaps(
    layer: MapLayer | None,
    element_id: str,
    wall_z_low: float,
    wall_z_high: float,
    *,
    s_along: float,
    eps_s: float = 1e-9,
) -> list[tuple[float, float]]:
    """Height gaps cut by GeoWall openings that cover ``s_along`` on the polyline.

    Public for weapon muzzle/sweep (same rules as LOS). A geo door always cuts
    the wall span; the leaf is a separate ``door_leaf`` segment and is not
    looked up here (leaf ids are not wall ids).
    """
    if layer is None:
        return []
    geometry = getattr(layer, "geometry", None) or {}
    walls = geometry.get("walls") or {}
    wall = walls.get(element_id)
    if wall is None:
        return []
    openings = getattr(wall, "openings", None)
    if openings is None and isinstance(wall, dict):
        openings = wall.get("openings") or []
    gaps: list[tuple[float, float]] = []
    for op in openings or []:
        if isinstance(op, dict):
            kind = str(op.get("kind", "doorway"))
            state = str(op.get("state", "closed"))
            sill = float(op.get("sill_height", 0.0))
            head = float(op.get("head_height", 2.1))
            s0 = float(op.get("s0", 0.0))
            s1 = float(op.get("s1", 1.0))
        else:
            kind = str(getattr(op, "kind", "doorway"))
            state = str(getattr(op, "state", "closed"))
            sill = float(getattr(op, "sill_height", 0.0))
            head = float(getattr(op, "head_height", 2.1))
            s0 = float(getattr(op, "s0", 0.0))
            s1 = float(getattr(op, "s1", 1.0))
        leaf_angle = 0.0
        raw_door = op.get("door") if isinstance(op, dict) else getattr(op, "door", None)
        if isinstance(raw_door, dict):
            leaf_angle = float(raw_door.get("angle_deg", 0.0) or 0.0)
        elif raw_door is not None:
            leaf_angle = float(getattr(raw_door, "angle_deg", 0.0) or 0.0)
        door_gap = kind == "door" and (
            state in ("open", "broken", "closed", "locked") or leaf_angle > 1e-6
        )
        if not door_gap and state not in ("open", "broken"):
            continue
        lo, hi = (s0, s1) if s0 <= s1 else (s1, s0)
        if s_along < lo - eps_s or s_along > hi + eps_s:
            continue
        if kind == "door":
            gaps.append((wall_z_low, max(head, wall_z_high)))
        else:
            gaps.append((sill, head))
    return gaps


def _subtract_gaps(
    z_low: float, z_high: float, gaps: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    bands = [(z_low, z_high)]
    for g0, g1 in gaps:
        if g1 <= g0:
            continue
        nxt: list[tuple[float, float]] = []
        for a, b in bands:
            if g1 <= a or g0 >= b:
                nxt.append((a, b))
                continue
            if a < g0:
                nxt.append((a, min(b, g0)))
            if b > g1:
                nxt.append((max(a, g1), b))
        bands = [(a, b) for a, b in nxt if b > a]
    return bands


def crossings_between(
    world: GeoWorld,
    p0: Vec2,
    z0: float,
    p1: Vec2,
    z1: float,
    *,
    layer: MapLayer | None = None,
    custom_barriers: dict | None = None,
) -> list[GeoBarrierCrossing]:
    """
    Barrier slabs where the 3D ray (p0,z0)→(p1,z1) meets geo segments.

    All planar math is in **meters**. Uses ``world.eps_m`` for intersections.
    Openings apply only when hit ``s`` lies in [s0, s1] along the full wall polyline.
    Each GeoBody contributes at most one PF (entry crossing).
    """
    ray = Segment(p0, p1)
    ray_len = ray.length()
    if ray_len <= world.eps_m:
        return []

    a_px = world.m_to_px(p0)
    b_px = world.m_to_px(p1)
    min_x = min(a_px[0], b_px[0])
    max_x = max(a_px[0], b_px[0])
    min_y = min(a_px[1], b_px[1])
    max_y = max(a_px[1], b_px[1])
    pad = float(world.grid.size)
    ids = world.index.query_aabb_px(
        min_x - pad, min_y - pad, max_x + pad, max_y + pad, world.grid
    )
    if not ids:
        candidates = list(world.segments)
    else:
        candidates = [s for s in world.segments if s.element_id in ids]

    out: list[GeoBarrierCrossing] = []
    seen: set[tuple[str, float, float, float]] = set()
    body_hits: dict[str, list[tuple[float, GeoSegment, float]]] = {}

    for seg in candidates:
        hit = intersect_segments_m(ray, seg.segment, world=world)
        if hit is None:
            continue
        t, u = hit
        path_t = max(0.0, min(1.0, t))
        u_clamped = max(0.0, min(1.0, u))
        _ = z0, z1

        if seg.kind == "body":
            body_hits.setdefault(seg.element_id, []).append((path_t, seg, u_clamped))
            continue

        if seg.kind == "door_leaf":
            pf = _segment_pf(seg, custom_barriers)
            blocks = _segment_blocks_vision(seg, custom_barriers)
            key = (seg.element_id, round(path_t, 5), round(seg.z_low, 3), round(seg.z_high, 3))
            if key not in seen:
                seen.add(key)
                out.append(
                    GeoBarrierCrossing(
                        pf=pf,
                        z_low=seg.z_low,
                        z_high=seg.z_high,
                        label=f"Geo ({seg.element_id}) PF={pf}",
                        blocks_vision=blocks,
                        path_t=path_t,
                        element_id=seg.element_id,
                    )
                )
            continue

        s_along = seg.along_s0 + u_clamped * (seg.along_s1 - seg.along_s0)
        wall_len_m = max(seg.segment.length(), world.eps_m)
        # eps along polyline ≈ metric eps / wall length (dimensionless)
        # Use full wall scale via segment span; small floor.
        eps_s = max(1e-9, world.eps_m / max(wall_len_m, world.eps_m) * abs(seg.along_s1 - seg.along_s0))
        gaps = opening_gaps(
            layer,
            seg.element_id,
            seg.z_low,
            seg.z_high,
            s_along=s_along,
            eps_s=eps_s,
        )
        bands = _subtract_gaps(seg.z_low, seg.z_high, gaps)
        pf = _segment_pf(seg, custom_barriers)
        blocks = _segment_blocks_vision(seg, custom_barriers)
        for zl, zh in bands:
            key = (seg.element_id, round(path_t, 5), round(zl, 3), round(zh, 3))
            if key in seen:
                continue
            seen.add(key)
            out.append(
                GeoBarrierCrossing(
                    pf=pf,
                    z_low=zl,
                    z_high=zh,
                    label=f"Geo ({seg.element_id}) PF={pf}",
                    blocks_vision=blocks,
                    path_t=path_t,
                    element_id=seg.element_id,
                )
            )

    # One PF per body at entry path_t.
    for eid, hits in body_hits.items():
        hits.sort(key=lambda h: h[0])
        path_t, seg, _u = hits[0]
        pf = _segment_pf(seg, custom_barriers)
        blocks = _segment_blocks_vision(seg, custom_barriers)
        out.append(
            GeoBarrierCrossing(
                pf=pf,
                z_low=seg.z_low,
                z_high=seg.z_high,
                label=f"Geo ({eid}) PF={pf}",
                blocks_vision=blocks,
                path_t=path_t,
                element_id=eid,
            )
        )

    out.sort(key=lambda c: c.path_t)
    return out
