"""Body placement: can_stand / can_enter / can_rotate in meters.

``primitives.py`` is used as-is. Exact polygon contact is tested first,
then ``world.eps_m``. Open geo doors are cut along wall length here;
``GeoWorld`` LOS segments stay unchanged.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from phoenix_command.geometry.body import (
    STANDING_R_M,
    footprint_polygon_m,
)
from phoenix_command.geometry.primitives import (
    GEO_EPS_MIN_M,
    Polygon,
    Segment,
    Vec2,
    point_in_polygon,
    segment_intersection,
    segment_point_distance,
    segment_segment_distance,
)
from phoenix_command.geometry.world import GeoWorld, meters_per_px
from phoenix_command.gui.utils.hex_geometry import (
    axial_to_pixel,
    edge_endpoints,
    pixel_to_axial,
)
from phoenix_command.session.domains.house_rules import HOUSE_RULE_DEFAULTS
from phoenix_command.session.domains.map_state import (
    MapLayer,
    MapState,
    WallSegment,
    is_hex_wall_key,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.hex_frame import facing_to_radians, shortest_facing_delta
from phoenix_command.simulations.map_movement import _wall_allows_passage

RING_STEP_M = 0.10
# Scene +X then clockwise with Y down.
RING_DIRS: tuple[tuple[float, float], ...] = (
    (1.0, 0.0),
    (1.0, 1.0),
    (0.0, 1.0),
    (-1.0, 1.0),
    (-1.0, 0.0),
    (-1.0, -1.0),
    (0.0, -1.0),
    (1.0, -1.0),
)


@dataclass(frozen=True)
class PlaceResult:
    ok: bool
    reason_code: str = ""
    blocked_by: str = ""
    message: str = ""


def _rule(rules: dict[str, Any] | None, key: str) -> str:
    if rules and key in rules and rules[key] is not None:
        return str(rules[key]).lower()
    return str(HOUSE_RULE_DEFAULTS.get(key, "off")).lower()


def body_footprint_on(rules: dict[str, Any] | None) -> bool:
    return _rule(rules, "hr.body_footprint") == "on"


def hex_capacity_geometric(rules: dict[str, Any] | None) -> bool:
    return _rule(rules, "hr.hex_capacity") == "geometric"


def token_scene_center_px(
    placement: TokenPlacement,
    map_state: MapState | None,
) -> tuple[float, float]:
    """Hex center plus offset in scene pixels. +x right, +y down."""
    if map_state is None:
        return float(placement.q), float(placement.r)
    grid = map_state.grid
    cx, cy = axial_to_pixel(placement.q, placement.r, grid)
    mpp = meters_per_px(grid)
    if mpp == 0:
        return cx, cy
    return cx + float(placement.offset_x) / mpp, cy + float(placement.offset_y) / mpp


def token_world_position_m(
    placement: TokenPlacement,
    map_state: MapState | None,
) -> Vec2:
    """Hex center plus offset (meters). +x right, +y down."""
    if map_state is None:
        return Vec2(
            float(placement.q) + float(placement.offset_x),
            float(placement.r) + float(placement.offset_y),
        )
    grid = map_state.grid
    x_px, y_px = axial_to_pixel(placement.q, placement.r, grid)
    mpp = meters_per_px(grid)
    ox = float(grid.origin_x)
    oy = float(grid.origin_y)
    return Vec2(
        (x_px - ox) * mpp + float(placement.offset_x),
        (y_px - oy) * mpp + float(placement.offset_y),
    )


def _layer_for(map_state: MapState | None, placement: TokenPlacement) -> MapLayer | None:
    if map_state is None:
        return None
    lid = placement.layer_id or map_state.active_layer_id
    for ly in map_state.layers:
        if ly.id == lid:
            return ly
    return map_state.layers[0] if map_state.layers else None


def _world_for(map_state: MapState, layer: MapLayer, revision: int = 0) -> GeoWorld:
    return GeoWorld.from_layer(layer, map_state.grid, revision=revision)


def _poly_segments(pts: list[Vec2]) -> list[Segment]:
    n = len(pts)
    return [Segment(pts[i], pts[(i + 1) % n]) for i in range(n)]


def _exact_then_eps_hit_segment(poly: list[Vec2], wall: Segment, eps: float) -> bool:
    """True if polygon contacts wall: exact first, then eps."""
    segs = _poly_segments(poly)
    tiny = GEO_EPS_MIN_M
    for seg in segs:
        if segment_intersection(seg, wall, eps=tiny) is not None:
            return True
    if point_in_polygon(wall.a, Polygon(tuple(poly)), eps=tiny):
        return True
    if point_in_polygon(wall.b, Polygon(tuple(poly)), eps=tiny):
        return True
    for seg in segs:
        if segment_intersection(seg, wall, eps=eps) is not None:
            return True
        if segment_segment_distance(seg, wall, eps=eps) <= eps:
            return True
    if point_in_polygon(wall.a, Polygon(tuple(poly)), eps=eps):
        return True
    if point_in_polygon(wall.b, Polygon(tuple(poly)), eps=eps):
        return True
    for p in poly:
        if segment_point_distance(wall, p, eps=eps) <= eps:
            return True
    return False


def _aabb(pts: list[Vec2]) -> tuple[float, float, float, float]:
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _polygons_overlap(a: list[Vec2], b: list[Vec2], eps: float) -> bool:
    if len(a) < 3 or len(b) < 3:
        return False
    ax0, ay0, ax1, ay1 = _aabb(a)
    bx0, by0, bx1, by1 = _aabb(b)
    if ax1 < bx0 - eps or bx1 < ax0 - eps or ay1 < by0 - eps or by1 < ay0 - eps:
        return False
    tiny = GEO_EPS_MIN_M
    pa, pb = Polygon(tuple(a)), Polygon(tuple(b))
    for seg in _poly_segments(a):
        for other in _poly_segments(b):
            if segment_intersection(seg, other, eps=tiny) is not None:
                return True
    if point_in_polygon(a[0], pb, eps=tiny) or point_in_polygon(b[0], pa, eps=tiny):
        return True
    for seg in _poly_segments(a):
        for other in _poly_segments(b):
            if segment_intersection(seg, other, eps=eps) is not None:
                return True
            if segment_segment_distance(seg, other, eps=eps) <= eps:
                return True
    if point_in_polygon(a[0], pb, eps=eps) or point_in_polygon(b[0], pa, eps=eps):
        return True
    return False


def _open_cut_intervals(layer: MapLayer | None, element_id: str) -> list[tuple[float, float]]:
    """Open/broken door and doorway spans along the wall polyline (0..1)."""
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
    cuts: list[tuple[float, float]] = []
    for op in openings or []:
        if isinstance(op, dict):
            kind = str(op.get("kind", "doorway"))
            state = str(op.get("state", "closed"))
            s0 = float(op.get("s0", 0.0))
            s1 = float(op.get("s1", 1.0))
        else:
            kind = str(getattr(op, "kind", "doorway"))
            state = str(getattr(op, "state", "closed"))
            s0 = float(getattr(op, "s0", 0.0))
            s1 = float(getattr(op, "s1", 1.0))
        leaf_angle = 0.0
        raw_door = op.get("door") if isinstance(op, dict) else getattr(op, "door", None)
        if isinstance(raw_door, dict):
            leaf_angle = float(raw_door.get("angle_deg", 0.0) or 0.0)
        elif raw_door is not None:
            leaf_angle = float(getattr(raw_door, "angle_deg", 0.0) or 0.0)
        if kind == "door":
            # Wall span is always cut; the leaf segment blocks separately.
            pass
        elif kind == "doorway":
            if state not in ("open", "broken"):
                continue
        elif state not in ("open", "broken"):
            continue
        _ = leaf_angle
        lo, hi = (s0, s1) if s0 <= s1 else (s1, s0)
        cuts.append((lo, hi))
    return cuts


def _height_overlaps(z_low: float, z_high: float, stance: str) -> bool:
    from phoenix_command.simulations.map_cover import stance_height_range

    s0, s1 = stance_height_range(stance)
    if z_low > s1 or z_high < s0:
        return False
    return True


def _furniture_block(
    poly: list[Vec2],
    layer: MapLayer,
    world: GeoWorld | None,
    stance: str,
    *,
    allow_climb: bool,
) -> PlaceResult | None:
    """Capsule vs GeoBody. Climbable z_high<=1.0 may be crossed when allow_climb."""
    if world is None:
        return None
    eps = float(world.eps_m)
    for bid, (verts, z_low, z_high) in world.body_polygons.items():
        climbable, blocks = world.body_flags.get(bid, (False, True))
        if not blocks:
            continue
        if not _height_overlaps(float(z_low), float(z_high), stance):
            continue
        if not _polygons_overlap(poly, list(verts), eps):
            continue
        if allow_climb and climbable and float(z_high) <= 1.0 + 1e-9:
            continue
        return PlaceResult(
            False, "body_blocked", bid, f"blocked by furniture {bid}"
        )
    return None


def climb_surcharge_ac(
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    dest_q: int,
    dest_r: int,
    dest_offset_x: float,
    dest_offset_y: float,
    stance: str,
    facing: int | None = None,
    rules: dict[str, Any] | None = None,
    revision: int = 0,
) -> float:
    """+2 AC when body_footprint is on and the hex step crosses climbable furniture."""
    if not body_footprint_on(rules) or map_state is None:
        return 0.0
    layer = _layer_for(map_state, placement)
    if layer is None:
        return 0.0
    world = _world_for(map_state, layer, revision)
    start = token_world_position_m(placement, map_state)
    dest_probe = TokenPlacement(
        token_id=placement.token_id,
        layer_id=placement.layer_id,
        q=int(dest_q),
        r=int(dest_r),
        facing=int(placement.facing if facing is None else facing),
        offset_x=float(dest_offset_x),
        offset_y=float(dest_offset_y),
    )
    end = token_world_position_m(dest_probe, map_state)
    dist = (end - start).length()
    steps = max(1, int(math.ceil(dist / 0.05)))
    face = int(placement.facing if facing is None else facing)
    for i in range(steps + 1):
        t = i / steps
        c = Vec2(start.x + (end.x - start.x) * t, start.y + (end.y - start.y) * t)
        poly = _footprint_at(c, face, stance)
        for bid, (verts, z_low, z_high) in world.body_polygons.items():
            climbable, blocks = world.body_flags.get(bid, (False, True))
            if not blocks or not climbable or float(z_high) > 1.0 + 1e-9:
                continue
            if not _height_overlaps(float(z_low), float(z_high), stance):
                continue
            if _polygons_overlap(poly, list(verts), world.eps_m):
                return 2.0
    return 0.0


def _subtract_span(
    a0: float, a1: float, cuts: Iterable[tuple[float, float]]
) -> list[tuple[float, float]]:
    pieces = [(a0, a1)]
    for c0, c1 in cuts:
        nxt: list[tuple[float, float]] = []
        for p0, p1 in pieces:
            if c1 <= p0 or c0 >= p1:
                nxt.append((p0, p1))
                continue
            if c0 > p0:
                nxt.append((p0, min(p1, c0)))
            if c1 < p1:
                nxt.append((max(p0, c1), p1))
        pieces = [(x, y) for x, y in nxt if y - x > 1e-12]
    return pieces


def _lerp_seg(seg: Segment, t0: float, t1: float) -> Segment:
    d = seg.b - seg.a
    return Segment(seg.a + d * t0, seg.a + d * t1)


def movement_wall_segments(
    map_state: MapState,
    layer: MapLayer,
    *,
    revision: int = 0,
) -> list[tuple[str, Segment]]:
    """Blocking segments for capsules: geo walls with open doors cut, hex walls/doors."""
    world = _world_for(map_state, layer, revision)
    out: list[tuple[str, Segment]] = []
    for gs in world.segments:
        if gs.kind != "wall" or not gs.blocks_movement:
            continue
        span = gs.along_s1 - gs.along_s0
        cuts = _open_cut_intervals(layer, gs.element_id)
        local_cuts: list[tuple[float, float]] = []
        if span > 1e-15:
            for c0, c1 in cuts:
                lo = max(gs.along_s0, c0)
                hi = min(gs.along_s1, c1)
                if hi > lo:
                    local_cuts.append(((lo - gs.along_s0) / span, (hi - gs.along_s0) / span))
        for t0, t1 in _subtract_span(0.0, 1.0, local_cuts):
            piece = gs.segment if (t0 <= 0.0 and t1 >= 1.0) else _lerp_seg(gs.segment, t0, t1)
            if piece.length() > world.eps_m:
                out.append((gs.element_id, piece))

    for gs in world.segments:
        if gs.kind != "door_leaf" or not gs.blocks_movement:
            continue
        if gs.segment.length() > world.eps_m:
            out.append((gs.element_id, gs.segment))

    grid = map_state.grid
    mpp = world.m_per_px
    ox = float(grid.origin_x)
    oy = float(grid.origin_y)

    def px_m(pt: tuple[float, float]) -> Vec2:
        return Vec2((pt[0] - ox) * mpp, (pt[1] - oy) * mpp)

    for key, wall in (layer.walls or {}).items():
        if not isinstance(wall, WallSegment):
            continue
        if is_hex_wall_key(key):
            continue
        if _wall_allows_passage(wall):
            continue
        try:
            coords, edge_s = key.rsplit(":", 1)
            q_s, r_s = coords.split(",")
            q, r, edge = int(q_s), int(r_s), int(edge_s)
        except (ValueError, AttributeError):
            continue
        a, b = edge_endpoints(q, r, edge, grid)
        out.append((key, Segment(px_m(a), px_m(b))))
    return out


def _hex_fill_blocks(layer: MapLayer | None, q: int, r: int) -> str:
    if layer is None:
        return ""
    key = f"{q},{r}:hex"
    if key in (layer.walls or {}):
        return key
    return ""


def _stance_of(token_id: str, runtimes: dict | None) -> str:
    rt = (runtimes or {}).get(token_id)
    return str(getattr(rt, "stance", None) or "standing")


def _footprint_at(
    center: Vec2,
    facing: int,
    stance: str,
) -> list[Vec2]:
    return footprint_polygon_m(center, facing_to_radians(int(facing)), stance)


def _other_footprints(
    *,
    mover: TokenPlacement,
    map_state: MapState,
    tokens: dict[str, TokenPlacement] | None,
    runtimes: dict | None,
) -> list[tuple[str, list[Vec2]]]:
    if not tokens:
        return []
    layer_id = mover.layer_id or map_state.active_layer_id
    found: list[tuple[str, list[Vec2]]] = []
    for tid, tok in tokens.items():
        if tid == mover.token_id or tok.token_id == mover.token_id:
            continue
        tok_layer = tok.layer_id or map_state.active_layer_id
        if tok_layer != layer_id:
            continue
        center = token_world_position_m(tok, map_state)
        stance = _stance_of(tid, runtimes)
        found.append((tid, _footprint_at(center, tok.facing, stance)))
    return found


def why_not_stand(
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    stance: str,
    facing: int | None = None,
    offset_x: float | None = None,
    offset_y: float | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    runtimes: dict | None = None,
    rules: dict[str, Any] | None = None,
    revision: int = 0,
) -> PlaceResult:
    """Return ok, or the first blocking reason for this pose."""
    check_walls = body_footprint_on(rules)
    check_bodies = hex_capacity_geometric(rules)
    if not check_walls and not check_bodies:
        return PlaceResult(True)

    face = int(placement.facing if facing is None else facing)
    ox = float(placement.offset_x if offset_x is None else offset_x)
    oy = float(placement.offset_y if offset_y is None else offset_y)
    probe = TokenPlacement(
        token_id=placement.token_id,
        layer_id=placement.layer_id,
        q=placement.q,
        r=placement.r,
        facing=face,
        offset_x=ox,
        offset_y=oy,
    )
    if map_state is None:
        center = token_world_position_m(probe, None)
        poly = _footprint_at(center, face, stance)
        if check_bodies and tokens:
            for tid, tok in tokens.items():
                if tid == probe.token_id:
                    continue
                other = _footprint_at(
                    token_world_position_m(tok, None),
                    tok.facing,
                    _stance_of(tid, runtimes),
                )
                if _polygons_overlap(poly, other, GEO_EPS_MIN_M):
                    return PlaceResult(
                        False, "no_room_in_hex", tid, f"no room: overlaps {tid}"
                    )
        return PlaceResult(True)

    layer = _layer_for(map_state, probe)
    world = _world_for(map_state, layer, revision) if layer is not None else None
    eps = float(world.eps_m) if world is not None else GEO_EPS_MIN_M
    center = token_world_position_m(probe, map_state)
    poly = _footprint_at(center, face, stance)

    if check_walls and layer is not None:
        fill = _hex_fill_blocks(layer, probe.q, probe.r)
        if fill:
            return PlaceResult(False, "blocked_by_wall", fill, "blocked by hex wall")
        for eid, seg in movement_wall_segments(map_state, layer, revision=revision):
            if _exact_then_eps_hit_segment(poly, seg, eps):
                return PlaceResult(
                    False, "blocked_by_wall", eid, f"blocked by wall {eid}"
                )
        furn = _furniture_block(poly, layer, world, stance, allow_climb=True)
        if furn is not None:
            return furn

    if check_bodies:
        for tid, other in _other_footprints(
            mover=probe, map_state=map_state, tokens=tokens, runtimes=runtimes
        ):
            if _polygons_overlap(poly, other, eps):
                return PlaceResult(
                    False, "no_room_in_hex", tid, f"no room: overlaps {tid}"
                )
    return PlaceResult(True)


def can_stand(*args, **kwargs) -> bool:
    return why_not_stand(*args, **kwargs).ok


def why_not_enter(
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    dest_q: int,
    dest_r: int,
    dest_offset_x: float,
    dest_offset_y: float,
    stance: str,
    facing: int | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    runtimes: dict | None = None,
    rules: dict[str, Any] | None = None,
    revision: int = 0,
) -> PlaceResult:
    """Capsule path from current pose to dest hex/offset must stay clear."""
    stand = why_not_stand(
        TokenPlacement(
            token_id=placement.token_id,
            layer_id=placement.layer_id,
            q=int(dest_q),
            r=int(dest_r),
            facing=int(placement.facing if facing is None else facing),
            offset_x=float(dest_offset_x),
            offset_y=float(dest_offset_y),
        ),
        map_state,
        stance=stance,
        facing=facing,
        tokens=tokens,
        runtimes=runtimes,
        rules=rules,
        revision=revision,
    )
    if not stand.ok:
        return stand
    if not body_footprint_on(rules) or map_state is None:
        return PlaceResult(True)

    start = token_world_position_m(placement, map_state)
    dest_probe = TokenPlacement(
        token_id=placement.token_id,
        layer_id=placement.layer_id,
        q=int(dest_q),
        r=int(dest_r),
        facing=int(placement.facing if facing is None else facing),
        offset_x=float(dest_offset_x),
        offset_y=float(dest_offset_y),
    )
    end = token_world_position_m(dest_probe, map_state)
    dist = (end - start).length()
    steps = max(1, int(math.ceil(dist / 0.05)))
    face = int(placement.facing if facing is None else facing)
    layer = _layer_for(map_state, placement)
    if layer is None:
        return PlaceResult(True)
    world = _world_for(map_state, layer, revision)
    walls = movement_wall_segments(map_state, layer, revision=revision)
    start_poly = _footprint_at(start, face, stance)
    start_leaves = {
        eid
        for eid, seg in walls
        if ":leaf:" in eid and _exact_then_eps_hit_segment(start_poly, seg, world.eps_m)
    }
    escaping = bool(start_leaves)
    for i in range(steps + 1):
        t = i / steps
        c = Vec2(start.x + (end.x - start.x) * t, start.y + (end.y - start.y) * t)
        poly = _footprint_at(c, face, stance)
        hits = [
            eid
            for eid, seg in walls
            if _exact_then_eps_hit_segment(poly, seg, world.eps_m)
        ]
        if escaping:
            foreign = [eid for eid in hits if eid not in start_leaves]
            if foreign:
                eid = foreign[0]
                return PlaceResult(
                    False, "blocked_by_wall", eid, f"blocked by wall {eid}"
                )
            if not hits:
                escaping = False
        else:
            for eid in hits:
                return PlaceResult(
                    False, "blocked_by_wall", eid, f"blocked by wall {eid}"
                )
        furn = _furniture_block(poly, layer, world, stance, allow_climb=True)
        if furn is not None:
            return furn
    return PlaceResult(True)


def can_enter(*args, **kwargs) -> bool:
    return why_not_enter(*args, **kwargs).ok


def why_not_rotate(
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    new_facing: int,
    stance: str,
    tokens: dict[str, TokenPlacement] | None = None,
    runtimes: dict | None = None,
    rules: dict[str, Any] | None = None,
    revision: int = 0,
) -> PlaceResult:
    """Sample footprint from current facing to ``new_facing``."""
    if not body_footprint_on(rules) and not hex_capacity_geometric(rules):
        return PlaceResult(True)
    start = int(placement.facing) % 12
    dest = int(new_facing) % 12
    delta = shortest_facing_delta(start, dest)
    steps = abs(delta)
    sign = 1 if delta >= 0 else -1
    start_hit = why_not_stand(
        placement,
        map_state,
        stance=stance,
        facing=start,
        tokens=tokens,
        runtimes=runtimes,
        rules=rules,
        revision=revision,
    )
    # A pose that is already invalid (old save) may turn out; the start sample
    # itself does not block. Same-facing "rotate" still requires a valid pose.
    first = 1 if (steps > 0 and not start_hit.ok) else 0
    if steps == 0 and not start_hit.ok:
        return PlaceResult(
            False,
            "body_rotate_blocked",
            start_hit.blocked_by,
            start_hit.message or "body rotate blocked",
        )
    for i in range(first, steps + 1):
        face = (start + sign * i) % 12
        hit = why_not_stand(
            placement,
            map_state,
            stance=stance,
            facing=face,
            tokens=tokens,
            runtimes=runtimes,
            rules=rules,
            revision=revision,
        )
        if not hit.ok:
            return PlaceResult(
                False,
                "body_rotate_blocked",
                hit.blocked_by,
                hit.message or "body rotate blocked",
            )
    return PlaceResult(True)


def can_rotate(*args, **kwargs) -> bool:
    return why_not_rotate(*args, **kwargs).ok


def _center_in_hex(
    placement: TokenPlacement,
    map_state: MapState,
    offset_x: float,
    offset_y: float,
) -> bool:
    grid = map_state.grid
    cx, cy = axial_to_pixel(placement.q, placement.r, grid)
    mpp = meters_per_px(grid)
    if mpp == 0:
        return True
    px = cx + offset_x / mpp
    py = cy + offset_y / mpp
    q, r = pixel_to_axial(px, py, grid)
    return int(q) == int(placement.q) and int(r) == int(placement.r)


def candidate_offsets(
    placement: TokenPlacement,
    map_state: MapState | None,
    stance: str,
) -> list[tuple[float, float]]:
    """Deterministic ring: center, then k*0.10 m, 8 directions from +X clockwise."""
    out: list[tuple[float, float]] = [(0.0, 0.0)]
    meters = 1.0
    if map_state is not None:
        meters = float(map_state.grid.meters_per_hex) or 1.0
    half = meters * 0.5
    st = (stance or "standing").lower()
    if st == "standing":
        max_r = max(0.0, half - STANDING_R_M)
    else:
        max_r = half
    k = 1
    while True:
        radius = k * RING_STEP_M
        if radius > max_r + 1e-12:
            break
        for dx, dy in RING_DIRS:
            n = math.hypot(dx, dy) or 1.0
            ox, oy = radius * dx / n, radius * dy / n
            if st != "standing" and map_state is not None:
                if not _center_in_hex(placement, map_state, ox, oy):
                    continue
            out.append((ox, oy))
        k += 1
    return out


def fit_forced_prone(
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    facing: int | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    runtimes: dict | None = None,
    rules: dict[str, Any] | None = None,
    revision: int = 0,
) -> str | None:
    """Keep stance prone; pick an offset or return ``prone_no_fit``."""
    if not body_footprint_on(rules) and not hex_capacity_geometric(rules):
        return None
    face = int(placement.facing if facing is None else facing)
    if can_stand(
        placement,
        map_state,
        stance="prone",
        facing=face,
        tokens=tokens,
        runtimes=runtimes,
        rules=rules,
        revision=revision,
    ):
        return None
    picked = pick_offset(
        placement,
        map_state,
        stance="prone",
        facing=face,
        tokens=tokens,
        runtimes=runtimes,
        rules=rules,
        revision=revision,
    )
    if picked is None:
        return "prone_no_fit"
    placement.offset_x, placement.offset_y = picked
    if can_stand(
        placement,
        map_state,
        stance="prone",
        facing=face,
        tokens=tokens,
        runtimes=runtimes,
        rules=rules,
        revision=revision,
    ):
        return None
    return "prone_no_fit"


def pick_offset(
    placement: TokenPlacement,
    map_state: MapState | None,
    *,
    stance: str,
    facing: int | None = None,
    tokens: dict[str, TokenPlacement] | None = None,
    runtimes: dict | None = None,
    rules: dict[str, Any] | None = None,
    revision: int = 0,
) -> tuple[float, float] | None:
    """First ring candidate where can_stand is true; None if no room."""
    for ox, oy in candidate_offsets(placement, map_state, stance):
        if can_stand(
            placement,
            map_state,
            stance=stance,
            facing=facing,
            offset_x=ox,
            offset_y=oy,
            tokens=tokens,
            runtimes=runtimes,
            rules=rules,
            revision=revision,
        ):
            return (ox, oy)
    return None
