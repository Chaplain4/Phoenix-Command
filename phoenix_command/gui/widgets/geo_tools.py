"""Slim free-geometry editor helpers (GEO_WALL / GEO_BODY / GEO_OPENING)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from phoenix_command.geometry.primitives import quantize_px
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    HexGridConfig,
    MapLayer,
    empty_layer_geometry,
)
from phoenix_command.geometry.world import meters_per_px


@dataclass
class GeoWallDraft:
    """In-progress polyline for GEO_WALL."""

    points: list[tuple[float, float]] = field(default_factory=list)

    def add_point(self, x: float, y: float, *, snap_deg: float | None = None) -> None:
        if snap_deg is not None and self.points:
            px, py = self.points[-1]
            dx, dy = x - px, y - py
            if abs(dx) + abs(dy) > 1e-9:
                ang = math.degrees(math.atan2(dy, dx))
                snapped = round(ang / snap_deg) * snap_deg
                rad = math.radians(snapped)
                dist = math.hypot(dx, dy)
                x = px + dist * math.cos(rad)
                y = py + dist * math.sin(rad)
        # Snap to nearby wall endpoints (within 8 px).
        self.points.append((x, y))

    def length_m(self, grid: HexGridConfig) -> float:
        if len(self.points) < 2:
            return 0.0
        mpp = meters_per_px(grid)
        total = 0.0
        for i in range(len(self.points) - 1):
            ax, ay = self.points[i]
            bx, by = self.points[i + 1]
            total += math.hypot(bx - ax, by - ay) * mpp
        return total


def ensure_layer_geometry(layer: MapLayer) -> dict:
    if not getattr(layer, "geometry", None):
        layer.geometry = empty_layer_geometry()
    geo = layer.geometry
    if "walls" not in geo or geo["walls"] is None:
        geo["walls"] = {}
    if "bodies" not in geo or geo["bodies"] is None:
        geo["bodies"] = {}
    return geo


def snap_to_nearby_endpoint(
    x: float,
    y: float,
    layer: MapLayer,
    *,
    radius_px: float = 8.0,
) -> tuple[float, float]:
    geo = getattr(layer, "geometry", None) or {}
    best = (x, y)
    best_d = radius_px
    for wall in (geo.get("walls") or {}).values():
        pts = getattr(wall, "points", None)
        if pts is None and isinstance(wall, dict):
            pts = wall.get("points") or []
        for p in pts or []:
            d = math.hypot(float(p[0]) - x, float(p[1]) - y)
            if d <= best_d:
                best_d = d
                best = (float(p[0]), float(p[1]))
    return best


def snap_geo_point(
    x: float,
    y: float,
    layer: MapLayer,
    grid: HexGridConfig,
    *,
    step_m: float = 0.25,
) -> tuple[float, float]:
    """Snap to nearby wall endpoints, hex edges, then a 0.25 m grid."""
    from phoenix_command.gui.utils.hex_geometry import nearest_edge, pixel_to_axial

    def _q(pt: tuple[float, float]) -> tuple[float, float]:
        # Match GeoWall.to_dict so 0.001 px jitter stays inside one quantum.
        return quantize_px(pt[0]), quantize_px(pt[1])

    sx, sy = snap_to_nearby_endpoint(x, y, layer)
    if (sx, sy) != (x, y):
        return _q((sx, sy))
    q, r = pixel_to_axial(x, y, grid)
    edge = nearest_edge(x, y, q, r, grid)
    if edge is not None:
        from phoenix_command.gui.utils.hex_geometry import edge_endpoints

        a, b = edge_endpoints(q, r, int(edge), grid)
        # Project onto the nearest hex edge when within 8 px.
        ax, ay = a
        bx, by = b
        abx, aby = bx - ax, by - ay
        L2 = abx * abx + aby * aby
        if L2 > 1e-12:
            t = max(0.0, min(1.0, ((x - ax) * abx + (y - ay) * aby) / L2))
            px, py = ax + abx * t, ay + aby * t
            if math.hypot(x - px, y - py) <= 8.0:
                return _q((px, py))
    mpp = meters_per_px(grid)
    if mpp <= 0 or step_m <= 0:
        return _q((x, y))
    ox = float(grid.origin_x)
    oy = float(grid.origin_y)
    step_px = step_m / mpp
    qx = ox + round((x - ox) / step_px) * step_px
    qy = oy + round((y - oy) / step_px) * step_px
    return _q((qx, qy))


def commit_wall_draft(
    layer: MapLayer,
    draft: GeoWallDraft,
    *,
    material: str = "wall_cinder_block",
    thickness: float = 8.0,
) -> GeoWall | None:
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="commit_wall_draft")
    if len(draft.points) < 2:
        return None
    geo = ensure_layer_geometry(layer)
    wall = GeoWall(
        points=list(draft.points),
        mat=GeoMaterialRef(material=material, thickness=thickness),
    )
    geo["walls"][wall.id] = wall
    return wall


def add_rect_body(
    layer: MapLayer,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    material: str = "common_furniture",
    z_high: float = 0.75,
) -> GeoBody:
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="add_rect_body")
    geo = ensure_layer_geometry(layer)
    min_x, max_x = sorted((x0, x1))
    min_y, max_y = sorted((y0, y1))
    body = GeoBody(
        polygon=[
            (min_x, min_y),
            (max_x, min_y),
            (max_x, max_y),
            (min_x, max_y),
        ],
        mat=GeoMaterialRef(
            material=material, thickness=1.0, z_low=0.0, z_high=z_high
        ),
    )
    geo["bodies"][body.id] = body
    return body


def nearest_wall_for_opening(
    layer: MapLayer, x: float, y: float
) -> tuple[str, GeoWall] | None:
    """Pick wall whose polyline is closest to (x,y) in scene px."""
    geo = getattr(layer, "geometry", None) or {}
    best: tuple[str, GeoWall, float] | None = None
    for wid, wall in (geo.get("walls") or {}).items():
        if isinstance(wall, dict):
            wall = GeoWall.from_dict({**wall, "id": wall.get("id", wid)})
        pts = wall.points
        if len(pts) < 2:
            continue
        for i in range(len(pts) - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            # Point–segment distance in px
            abx, aby = bx - ax, by - ay
            L2 = abx * abx + aby * aby
            if L2 <= 1e-12:
                d = math.hypot(x - ax, y - ay)
            else:
                t = max(0.0, min(1.0, ((x - ax) * abx + (y - ay) * aby) / L2))
                px, py = ax + abx * t, ay + aby * t
                d = math.hypot(x - px, y - py)
            if best is None or d < best[2]:
                best = (str(wid), wall, d)
    if best is None or best[2] > 24.0:
        return None
    return best[0], best[1]


def wall_polyline_length_px(wall: GeoWall) -> float:
    pts = wall.points or []
    total = 0.0
    for i in range(len(pts) - 1):
        ax, ay = float(pts[i][0]), float(pts[i][1])
        bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
        total += math.hypot(bx - ax, by - ay)
    return total


def project_point_on_wall(
    wall: GeoWall, x: float, y: float
) -> tuple[float, float, float] | None:
    """Return (s_along, px, py) for closest point on wall polyline, or None."""
    pts = wall.points or []
    if len(pts) < 2:
        return None
    total = wall_polyline_length_px(wall)
    if total <= 1e-9:
        return None
    best_d = float("inf")
    best: tuple[float, float, float] | None = None
    acc = 0.0
    for i in range(len(pts) - 1):
        ax, ay = float(pts[i][0]), float(pts[i][1])
        bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
        abx, aby = bx - ax, by - ay
        L = math.hypot(abx, aby)
        if L <= 1e-12:
            continue
        t = max(0.0, min(1.0, ((x - ax) * abx + (y - ay) * aby) / (L * L)))
        px, py = ax + abx * t, ay + aby * t
        d = math.hypot(x - px, y - py)
        if d < best_d:
            best_d = d
            s = (acc + t * L) / total
            best = (s, px, py)
        acc += L
    return best


def add_opening_on_wall(
    layer: MapLayer,
    wall_id: str,
    *,
    kind: str = "window",
    s0: float | None = None,
    s1: float | None = None,
    click_xy: tuple[float, float] | None = None,
    width_m: float = 0.9,
    grid: HexGridConfig | None = None,
) -> GeoOpening | None:
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="add_opening_on_wall")
    geo = ensure_layer_geometry(layer)
    wall = geo["walls"].get(wall_id)
    if wall is None:
        return None
    if isinstance(wall, dict):
        wall = GeoWall.from_dict({**wall, "id": wall.get("id", wall_id)})
        geo["walls"][wall_id] = wall

    if s0 is None or s1 is None:
        if click_xy is not None and grid is not None:
            proj = project_point_on_wall(wall, click_xy[0], click_xy[1])
            length_px = wall_polyline_length_px(wall)
            mpp = meters_per_px(grid)
            half_s = 0.5
            if length_px > 1e-9 and mpp > 0:
                half_s = max(0.02, (0.5 * width_m / mpp) / length_px)
            if proj is not None:
                s_mid = proj[0]
                s0 = max(0.0, s_mid - half_s)
                s1 = min(1.0, s_mid + half_s)
            else:
                s0, s1 = 0.2, 0.8
        else:
            s0 = 0.2 if s0 is None else s0
            s1 = 0.8 if s1 is None else s1

    from phoenix_command.session.domains.map_state import default_door_leaf

    opening = GeoOpening(
        kind=kind,
        s0=float(s0),
        s1=float(s1),
        sill_height=0.9 if kind == "window" else 0.0,
        head_height=2.1,
        state="closed" if kind == "door" else "open",
        door=default_door_leaf(
            str(getattr(getattr(wall, "mat", None), "material", "") or ""),
            head_height=2.1,
        )
        if kind == "door"
        else None,
    )
    wall.openings.append(opening)
    return opening


def snapshot_layer_geometry(layer: MapLayer) -> dict:
    """Free-geometry only (legacy callers / tests). Prefer snapshot_layer_edit."""
    from phoenix_command.session.domains.map_state import geometry_to_dict

    return geometry_to_dict(getattr(layer, "geometry", None) or empty_layer_geometry())


def snapshot_layer_edit(layer: MapLayer) -> dict:
    """Read-only snapshot: free geometry + legacy walls/obstacles/stairs/conditions."""
    from phoenix_command.session.domains.map_state import geometry_to_dict

    return {
        "geometry": geometry_to_dict(
            getattr(layer, "geometry", None) or empty_layer_geometry()
        ),
        "walls": {k: v.to_dict() for k, v in (layer.walls or {}).items()},
        "obstacles": {k: v.to_dict() for k, v in (layer.obstacles or {}).items()},
        "stairs": {k: v.to_dict() for k, v in (layer.stairs or {}).items()},
        "conditions": {k: v.to_dict() for k, v in (layer.conditions or {}).items()},
    }


def erase_geometry_near(
    layer: MapLayer,
    x: float,
    y: float,
    *,
    radius_px: float = 12.0,
) -> str | None:
    """Delete nearest GeoWall, GeoBody, or opening; return what was erased."""
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="erase_geometry_near")
    geo = ensure_layer_geometry(layer)
    best: tuple[float, str, str | None] | None = None  # dist, kind, id

    for wid, wall in list((geo.get("walls") or {}).items()):
        if isinstance(wall, dict):
            wall_obj = GeoWall.from_dict({**wall, "id": wall.get("id", wid)})
        else:
            wall_obj = wall
        proj = project_point_on_wall(wall_obj, x, y)
        if proj is not None:
            s, px, py = proj
            d = math.hypot(x - px, y - py)
            if d <= radius_px and (best is None or d < best[0]):
                best = (d, "wall", str(wid))
        # openings: hit near opening midpoint on polyline
        for oi, op in enumerate(list(getattr(wall_obj, "openings", None) or [])):
            s_mid = 0.5 * (float(getattr(op, "s0", 0.2)) + float(getattr(op, "s1", 0.8)))
            # approximate opening center along wall
            pts = wall_obj.points or []
            total = wall_polyline_length_px(wall_obj)
            if total <= 1e-9 or len(pts) < 2:
                continue
            target = s_mid * total
            acc = 0.0
            ox = oy = None
            for i in range(len(pts) - 1):
                ax, ay = float(pts[i][0]), float(pts[i][1])
                bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
                L = math.hypot(bx - ax, by - ay)
                if acc + L >= target:
                    t = 0.0 if L <= 1e-12 else (target - acc) / L
                    ox, oy = ax + (bx - ax) * t, ay + (by - ay) * t
                    break
                acc += L
            if ox is None:
                continue
            d = math.hypot(x - ox, y - oy)
            if d <= radius_px and (best is None or d < best[0]):
                best = (d, "opening", f"{wid}:{oi}")

    for bid, body in list((geo.get("bodies") or {}).items()):
        poly = getattr(body, "polygon", None)
        if poly is None and isinstance(body, dict):
            poly = body.get("polygon") or []
        if len(poly or []) < 3:
            continue
        # point-in-bbox / nearest edge
        xs = [float(p[0]) for p in poly]
        ys = [float(p[1]) for p in poly]
        if min(xs) - radius_px <= x <= max(xs) + radius_px and min(ys) - radius_px <= y <= max(ys) + radius_px:
            # distance to edges
            dmin = float("inf")
            n = len(poly)
            for i in range(n):
                ax, ay = float(poly[i][0]), float(poly[i][1])
                bx, by = float(poly[(i + 1) % n][0]), float(poly[(i + 1) % n][1])
                abx, aby = bx - ax, by - ay
                L2 = abx * abx + aby * aby
                if L2 <= 1e-12:
                    d = math.hypot(x - ax, y - ay)
                else:
                    t = max(0.0, min(1.0, ((x - ax) * abx + (y - ay) * aby) / L2))
                    d = math.hypot(x - (ax + abx * t), y - (ay + aby * t))
                dmin = min(dmin, d)
            if dmin <= radius_px and (best is None or dmin < best[0]):
                best = (dmin, "body", str(bid))

    if best is None:
        return None
    _d, kind, eid = best
    if kind == "wall":
        geo["walls"].pop(eid, None)
        return f"wall:{eid}"
    if kind == "body":
        geo["bodies"].pop(eid, None)
        return f"body:{eid}"
    if kind == "opening" and eid:
        wid, oi_s = eid.split(":", 1)
        wall = geo["walls"].get(wid)
        if wall is None:
            return None
        if isinstance(wall, dict):
            wall = GeoWall.from_dict({**wall, "id": wall.get("id", wid)})
            geo["walls"][wid] = wall
        oi = int(oi_s)
        if 0 <= oi < len(wall.openings):
            wall.openings.pop(oi)
            return f"opening:{wid}:{oi}"
    return None


def _seg_hits_hex(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    hex_pts: list[tuple[float, float]],
    *,
    eps: float = 0.01,
) -> bool:
    """True if segment AB intersects hex polygon (edge or interior)."""
    from phoenix_command.geometry.primitives import (
        Polygon,
        Segment,
        Vec2,
        point_in_polygon,
        segment_intersection,
    )

    a = Vec2(ax, ay)
    b = Vec2(bx, by)
    wall_seg = Segment(a, b)
    poly = Polygon(tuple(Vec2(x, y) for x, y in hex_pts))
    if point_in_polygon(a, poly, eps=eps) or point_in_polygon(b, poly, eps=eps):
        return True
    n = len(hex_pts)
    for i in range(n):
        hx0, hy0 = hex_pts[i]
        hx1, hy1 = hex_pts[(i + 1) % n]
        edge = Segment(Vec2(hx0, hy0), Vec2(hx1, hy1))
        if segment_intersection(wall_seg, edge, eps=eps) is not None:
            return True
    return False


def _body_hits_hex(
    poly_pts: list,
    hex_pts: list[tuple[float, float]],
    cx: float,
    cy: float,
    *,
    eps: float = 0.01,
) -> bool:
    from phoenix_command.geometry.primitives import Polygon, Vec2, point_in_polygon

    if len(poly_pts) < 3:
        return False
    body = Polygon(tuple(Vec2(float(p[0]), float(p[1])) for p in poly_pts))
    # Hex center inside body, or any body vertex in hex, or any edge crosses hex.
    if point_in_polygon(Vec2(cx, cy), body, eps=eps):
        return True
    hex_poly = Polygon(tuple(Vec2(x, y) for x, y in hex_pts))
    for p in poly_pts:
        if point_in_polygon(Vec2(float(p[0]), float(p[1])), hex_poly, eps=eps):
            return True
    n = len(poly_pts)
    for i in range(n):
        ax, ay = float(poly_pts[i][0]), float(poly_pts[i][1])
        bx, by = float(poly_pts[(i + 1) % n][0]), float(poly_pts[(i + 1) % n][1])
        if _seg_hits_hex(ax, ay, bx, by, hex_pts, eps=eps):
            return True
    return False


def _pts_aabb(pts: list) -> tuple[float, float, float, float] | None:
    if not pts:
        return None
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _aabb_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    *,
    pad: float = 0.0,
) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return not (
        ax1 + pad < bx0
        or bx1 + pad < ax0
        or ay1 + pad < by0
        or by1 + pad < ay0
    )


def erase_geometry_in_hex(
    layer: MapLayer,
    q: int,
    r: int,
    grid: HexGridConfig,
    *,
    use_aabb_prefilter: bool = True,
) -> int:
    """
    Delete all free-geometry walls/bodies that intersect the hex polygon.

    Walls are removed entirely (including openings). Returns count of removed
    elements (walls + bodies). AABB prefilter skips far objects (same result).
    """
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, hex_corners
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="erase_geometry_in_hex")
    geo = ensure_layer_geometry(layer)
    hex_pts = hex_corners(q, r, grid)
    cx, cy = axial_to_pixel(q, r, grid)
    hex_bb = _pts_aabb(hex_pts)
    pad = max(1.0, float(getattr(grid, "size", 60.0)) * 0.02)
    removed = 0

    walls = geo.get("walls") or {}
    for wid in list(walls.keys()):
        wall = walls[wid]
        if isinstance(wall, dict):
            pts = wall.get("points") or []
        else:
            pts = wall.points or []
        if use_aabb_prefilter and hex_bb is not None:
            wbb = _pts_aabb(list(pts))
            if wbb is not None and not _aabb_overlap(hex_bb, wbb, pad=pad):
                continue
        hit = False
        for i in range(len(pts) - 1):
            ax, ay = float(pts[i][0]), float(pts[i][1])
            bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
            if _seg_hits_hex(ax, ay, bx, by, hex_pts):
                hit = True
                break
        if hit:
            walls.pop(wid, None)
            removed += 1

    bodies = geo.get("bodies") or {}
    for bid in list(bodies.keys()):
        body = bodies[bid]
        if isinstance(body, dict):
            poly = body.get("polygon") or []
        else:
            poly = getattr(body, "polygon", None) or []
        poly_list = list(poly)
        if use_aabb_prefilter and hex_bb is not None:
            bbb = _pts_aabb(poly_list)
            if bbb is not None and not _aabb_overlap(hex_bb, bbb, pad=pad):
                continue
        if _body_hits_hex(poly_list, hex_pts, cx, cy):
            bodies.pop(bid, None)
            removed += 1

    return removed


def layer_has_free_geometry(layer: MapLayer | None) -> bool:
    if layer is None:
        return False
    geo = getattr(layer, "geometry", None) or {}
    return bool(geo.get("walls") or geo.get("bodies"))


def map_has_free_geometry(map_state) -> bool:
    if map_state is None:
        return False
    return any(layer_has_free_geometry(L) for L in (map_state.layers or []))
