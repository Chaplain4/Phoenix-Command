"""Geo door leaves: reach, swing arc, and leaf segment in meters."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from phoenix_command.geometry.primitives import Segment, Vec2
from phoenix_command.geometry.world import meters_per_px
from phoenix_command.session.domains.map_state import (
    GeoDoorLeaf,
    GeoOpening,
    GeoWall,
    MapLayer,
    MapState,
    default_door_leaf,
)
from phoenix_command.session.domains.token_state import TokenPlacement

DOOR_REACH_M = 1.0
CRACK_ANGLE_DEG = 30.0
CLIMB_LANDING_CLEAR_M = 0.40


@dataclass(frozen=True)
class GeoDoorHit:
    wall_id: str
    opening: GeoOpening
    wall: GeoWall
    distance_m: float


def effective_leaf(opening: GeoOpening, wall: GeoWall | None) -> GeoDoorLeaf | None:
    if opening.kind != "door":
        return None
    if opening.door is not None:
        return opening.door
    material = ""
    if wall is not None and wall.mat is not None:
        material = str(wall.mat.material or "")
    return default_door_leaf(material, head_height=float(opening.head_height))


def door_fully_open(opening: GeoOpening, wall: GeoWall | None = None) -> bool:
    if opening.kind != "door":
        return opening.state in ("open", "broken")
    if opening.state in ("open", "broken"):
        return True
    leaf = effective_leaf(opening, wall)
    if leaf is None:
        return False
    return float(leaf.angle_deg) + 1e-6 >= float(leaf.open_angle_deg)


def door_cuts_wall(opening: GeoOpening, wall: GeoWall | None = None) -> bool:
    """Door span is a wall gap when open, broken, or swung off the closed plane."""
    if opening.kind != "door":
        return opening.state in ("open", "broken")
    if door_fully_open(opening, wall):
        return True
    leaf = effective_leaf(opening, wall)
    if leaf is not None and float(leaf.angle_deg) > 1e-6:
        return True
    # Closed leaf is a separate segment; the wall span itself is cut.
    return opening.kind == "door"


def leaf_element_id(wall_id: str, opening: GeoOpening) -> str:
    return f"{wall_id}:leaf:{float(opening.s0):.5f}:{float(opening.s1):.5f}"


def _wall_points_m(wall: GeoWall, map_state: MapState) -> list[Vec2]:
    grid = map_state.grid
    mpp = meters_per_px(grid)
    ox = float(grid.origin_x)
    oy = float(grid.origin_y)
    return [
        Vec2((float(p[0]) - ox) * mpp, (float(p[1]) - oy) * mpp) for p in wall.points
    ]


def point_on_wall_m(wall: GeoWall, map_state: MapState, s: float) -> Vec2 | None:
    pts = _wall_points_m(wall, map_state)
    if len(pts) < 2:
        return None
    lengths = [(pts[i + 1] - pts[i]).length() for i in range(len(pts) - 1)]
    total = sum(lengths) or 1.0
    target = max(0.0, min(1.0, float(s))) * total
    acc = 0.0
    for i, length in enumerate(lengths):
        if acc + length >= target - 1e-12 or i == len(lengths) - 1:
            t = 0.0 if length <= 1e-15 else (target - acc) / length
            t = max(0.0, min(1.0, t))
            return pts[i] + (pts[i + 1] - pts[i]) * t
        acc += length
    return pts[-1]


def wall_tangent_m(wall: GeoWall, map_state: MapState, s: float) -> Vec2 | None:
    pts = _wall_points_m(wall, map_state)
    if len(pts) < 2:
        return None
    lengths = [(pts[i + 1] - pts[i]).length() for i in range(len(pts) - 1)]
    total = sum(lengths) or 1.0
    target = max(0.0, min(1.0, float(s))) * total
    acc = 0.0
    for i, length in enumerate(lengths):
        if acc + length >= target - 1e-12 or i == len(lengths) - 1:
            delta = pts[i + 1] - pts[i]
            n = delta.length()
            if n <= 1e-15:
                return None
            return Vec2(delta.x / n, delta.y / n)
        acc += length
    return None


def leaf_segment_m(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
) -> Segment | None:
    if opening.kind != "door" or door_fully_open(opening, wall):
        return None
    leaf = effective_leaf(opening, wall)
    if leaf is None:
        return None
    s_h = float(opening.s0) if leaf.hinge_at == "s0" else float(opening.s1)
    s_f = float(opening.s1) if leaf.hinge_at == "s0" else float(opening.s0)
    hinge = point_on_wall_m(wall, map_state, s_h)
    free = point_on_wall_m(wall, map_state, s_f)
    if hinge is None or free is None:
        return None
    vec = free - hinge
    ang = math.radians(float(leaf.swing) * float(leaf.angle_deg))
    ca, sa = math.cos(ang), math.sin(ang)
    rotated = Vec2(vec.x * ca - vec.y * sa, vec.x * sa + vec.y * ca)
    return Segment(hinge, hinge + rotated)


def iter_geo_walls(layer: MapLayer | None) -> Iterable[tuple[str, GeoWall]]:
    if layer is None:
        return
    geometry = getattr(layer, "geometry", None) or {}
    walls = geometry.get("walls") or {}
    if not isinstance(walls, dict):
        return
    for wid, wall in walls.items():
        if isinstance(wall, GeoWall):
            yield str(wid), wall
        elif isinstance(wall, dict):
            parsed = GeoWall.from_dict({**wall, "id": wall.get("id", wid)})
            walls[wid] = parsed
            yield str(wid), parsed


def find_geo_door(
    layer: MapLayer | None,
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    reach_m: float = DOOR_REACH_M,
) -> GeoDoorHit | None:
    if layer is None or map_state is None:
        return None
    from phoenix_command.geometry.placement import token_world_position_m

    origin = token_world_position_m(placement, map_state)
    best: GeoDoorHit | None = None
    for wid, wall in iter_geo_walls(layer):
        for opening in wall.openings:
            if opening.kind != "door":
                continue
            if opening.state not in ("closed", "locked"):
                continue
            leaf = effective_leaf(opening, wall)
            open_ang = float(leaf.open_angle_deg) if leaf is not None else 90.0
            angle = float(leaf.angle_deg) if leaf is not None else 0.0
            if angle + 1e-6 >= open_ang:
                continue
            mid_s = 0.5 * (float(opening.s0) + float(opening.s1))
            center = point_on_wall_m(wall, map_state, mid_s)
            if center is None:
                continue
            dist = (center - origin).length()
            if dist > reach_m + 1e-9:
                continue
            hit = GeoDoorHit(wid, opening, wall, dist)
            if best is None:
                best = hit
                continue
            if dist < best.distance_m - 1e-9:
                best = hit
            elif abs(dist - best.distance_m) <= 1e-9:
                if (wid, float(opening.s0)) < (best.wall_id, float(best.opening.s0)):
                    best = hit
    return best


def _rotate(vec: Vec2, ang: float) -> Vec2:
    ca, sa = math.cos(ang), math.sin(ang)
    return Vec2(vec.x * ca - vec.y * sa, vec.x * sa + vec.y * ca)


def _leaf_samples(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
    target_angle: float,
) -> list[Segment]:
    leaf = effective_leaf(opening, wall)
    if leaf is None:
        return []
    start = float(leaf.angle_deg)
    end = float(target_angle)
    if abs(end - start) <= 1e-6:
        return []
    steps = max(2, int(math.ceil(abs(end - start) / 5.0)))
    saved = float(leaf.angle_deg)
    samples: list[Segment] = []
    try:
        for i in range(steps + 1):
            leaf.angle_deg = start + (end - start) * (i / steps)
            seg = leaf_segment_m(wall, opening, map_state)
            if seg is not None:
                samples.append(seg)
    finally:
        leaf.angle_deg = saved
    return samples


def _token_hits_segments(
    tok: TokenPlacement,
    map_state: MapState,
    stance: str,
    samples: list[Segment],
) -> bool:
    from phoenix_command.geometry.placement import (
        _exact_then_eps_hit_segment,
        _footprint_at,
        token_world_position_m,
    )

    if not samples:
        return False
    center = token_world_position_m(tok, map_state)
    poly = _footprint_at(center, int(tok.facing), stance)
    return any(_exact_then_eps_hit_segment(poly, seg, 1e-4) for seg in samples)


def swing_hits_tokens(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
    mover: TokenPlacement,
    tokens: dict[str, TokenPlacement],
    runtimes: dict[str, Any] | None,
    *,
    target_angle: float,
) -> list[str]:
    """Token ids of other bodies inside the swing sector, stable insertion order."""
    samples = _leaf_samples(wall, opening, map_state, target_angle)
    hits: list[str] = []
    for tid, tok in tokens.items():
        if tid == mover.token_id:
            continue
        if tok.layer_id != mover.layer_id:
            continue
        stance = "standing"
        if runtimes and tid in runtimes:
            stance = str(getattr(runtimes[tid], "stance", "standing") or "standing")
        if _token_hits_segments(tok, map_state, stance, samples):
            hits.append(tid)
    return hits


def swing_hits_token(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
    mover: TokenPlacement,
    tokens: dict[str, TokenPlacement],
    runtimes: dict[str, Any] | None,
    *,
    target_angle: float,
) -> str | None:
    """Return token_id of a body inside the swing sector, else None."""
    hits = swing_hits_tokens(
        wall,
        opening,
        map_state,
        mover,
        tokens,
        runtimes,
        target_angle=target_angle,
    )
    return hits[0] if hits else None


def leaf_hits_placement(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
    placement: TokenPlacement,
    *,
    target_angle: float,
    stance: str,
) -> bool:
    """True when the leaf at ``target_angle`` intersects this token's footprint."""
    leaf = effective_leaf(opening, wall)
    if leaf is None:
        return False
    saved = float(leaf.angle_deg)
    try:
        leaf.angle_deg = float(target_angle)
        seg = leaf_segment_m(wall, opening, map_state)
    finally:
        leaf.angle_deg = saved
    if seg is None:
        return False
    return _token_hits_segments(placement, map_state, stance, [seg])


def ensure_opening_leaf(opening: GeoOpening, wall: GeoWall) -> GeoDoorLeaf:
    if opening.door is None:
        opening.door = effective_leaf(opening, wall)
    assert opening.door is not None
    return opening.door


@dataclass(frozen=True)
class GeoWindowHit:
    wall_id: str
    opening: GeoOpening
    wall: GeoWall
    distance_m: float


def find_geo_window(
    layer: MapLayer | None,
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    reach_m: float = DOOR_REACH_M,
) -> GeoWindowHit | None:
    if layer is None or map_state is None:
        return None
    from phoenix_command.geometry.placement import token_world_position_m

    origin = token_world_position_m(placement, map_state)
    best: GeoWindowHit | None = None
    for wid, wall in iter_geo_walls(layer):
        for opening in wall.openings:
            if opening.kind != "window":
                continue
            if opening.state not in ("closed", "locked", "open", "broken"):
                continue
            mid_s = 0.5 * (float(opening.s0) + float(opening.s1))
            center = point_on_wall_m(wall, map_state, mid_s)
            if center is None:
                continue
            dist = (center - origin).length()
            if dist > reach_m + 1e-9:
                continue
            hit = GeoWindowHit(wid, opening, wall, dist)
            if best is None or dist < best.distance_m - 1e-9:
                best = hit
            elif best is not None and abs(dist - best.distance_m) <= 1e-9:
                if (wid, float(opening.s0)) < (best.wall_id, float(best.opening.s0)):
                    best = hit
    return best


def _wall_normal_m(wall: GeoWall, map_state: MapState, s: float) -> Vec2 | None:
    tangent = wall_tangent_m(wall, map_state, s)
    if tangent is None:
        return None
    return Vec2(-tangent.y, tangent.x)


def geo_token_side(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
    placement: TokenPlacement,
    *,
    eps: float = 1e-4,
) -> int:
    """+1 / -1 along the wall normal. Side 0 uses facing; parallel facing uses +1."""
    from phoenix_command.geometry.placement import token_world_position_m
    from phoenix_command.simulations.hex_frame import facing_to_radians

    mid_s = 0.5 * (float(opening.s0) + float(opening.s1))
    center = point_on_wall_m(wall, map_state, mid_s)
    normal = _wall_normal_m(wall, map_state, mid_s)
    if center is None or normal is None:
        return 1
    token = token_world_position_m(placement, map_state)
    delta = token - center
    dot = delta.x * normal.x + delta.y * normal.y
    if abs(dot) > eps:
        return 1 if dot > 0.0 else -1
    ang = facing_to_radians(int(placement.facing))
    fdot = math.cos(ang) * normal.x + math.sin(ang) * normal.y
    if abs(fdot) <= eps:
        return 1
    return 1 if fdot > 0.0 else -1


def geo_climb_landing(
    wall: GeoWall,
    opening: GeoOpening,
    map_state: MapState,
    placement: TokenPlacement,
) -> tuple[int, int, float, float] | None:
    """Hex + offset on the far side of a geo window. None if off the grid."""
    from phoenix_command.geometry.world import meters_per_px
    from phoenix_command.gui.utils.hex_geometry import (
        axial_to_pixel,
        is_in_bounds,
        pixel_to_axial,
    )

    mid_s = 0.5 * (float(opening.s0) + float(opening.s1))
    center = point_on_wall_m(wall, map_state, mid_s)
    normal = _wall_normal_m(wall, map_state, mid_s)
    if center is None or normal is None:
        return None
    side = geo_token_side(wall, opening, map_state, placement)
    dist = float(wall.width_m) * 0.5 + CLIMB_LANDING_CLEAR_M
    land = Vec2(center.x - side * dist * normal.x, center.y - side * dist * normal.y)
    grid = map_state.grid
    mpp = meters_per_px(grid)
    if mpp == 0:
        return None
    px = float(grid.origin_x) + land.x / mpp
    py = float(grid.origin_y) + land.y / mpp
    q, r = pixel_to_axial(px, py, grid)
    if not is_in_bounds(int(q), int(r), grid):
        return None
    cx, cy = axial_to_pixel(int(q), int(r), grid)
    ox = (px - cx) * mpp
    oy = (py - cy) * mpp
    return int(q), int(r), float(ox), float(oy)
