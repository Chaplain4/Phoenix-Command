"""GEO_EDIT helpers: opening meters, split, drag, copy/rotate. No Qt."""

from __future__ import annotations

import copy
import math
import uuid

from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.widgets.geo_tools import (
    ensure_layer_geometry,
    wall_polyline_length_px,
)
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoOpening,
    GeoWall,
    HexGridConfig,
    MapLayer,
)

MIN_OPENING_M = 0.4


def polyline_length_m(wall: GeoWall, grid: HexGridConfig) -> float:
    return wall_polyline_length_px(wall) * meters_per_px(grid)


def opening_meters(wall: GeoWall, opening: GeoOpening, grid: HexGridConfig) -> tuple[float, float]:
    length = polyline_length_m(wall, grid) or 1.0
    return float(opening.s0) * length, float(opening.s1) * length


def set_opening_meters(
    wall: GeoWall,
    opening: GeoOpening,
    m0: float,
    m1: float,
    grid: HexGridConfig,
) -> bool:
    length = polyline_length_m(wall, grid)
    if length + 1e-9 < MIN_OPENING_M:
        return False
    lo, hi = (m0, m1) if m0 <= m1 else (m1, m0)
    width = hi - lo
    if width < MIN_OPENING_M:
        mid = 0.5 * (lo + hi)
        lo = mid - 0.5 * MIN_OPENING_M
        hi = mid + 0.5 * MIN_OPENING_M
    if lo < 0.0:
        hi -= lo
        lo = 0.0
    if hi > length:
        lo -= hi - length
        hi = length
    lo = max(0.0, lo)
    hi = min(length, hi)
    if hi - lo + 1e-9 < MIN_OPENING_M:
        return False
    opening.s0 = lo / length
    opening.s1 = hi / length
    return True


def capture_opening_meters(
    wall: GeoWall, grid: HexGridConfig
) -> list[tuple[GeoOpening, float, float]]:
    return [(op, *opening_meters(wall, op, grid)) for op in wall.openings]


def restore_opening_meters(
    wall: GeoWall,
    captured: list[tuple[GeoOpening, float, float]],
    grid: HexGridConfig,
) -> bool:
    """Write captured meters onto the current length. No slide. False if they no longer fit."""
    length = polyline_length_m(wall, grid)
    if length <= 1e-12:
        return False
    for op, m0, m1 in captured:
        lo, hi = (float(m0), float(m1)) if m0 <= m1 else (float(m1), float(m0))
        if lo < -1e-9 or hi > length + 1e-9:
            return False
        op.s0 = lo / length
        op.s1 = hi / length
    return True


def apply_wall_points(
    wall: GeoWall,
    new_points: list[tuple[float, float]],
    grid: HexGridConfig,
) -> bool:
    """Replace points and keep opening meters. False if an opening no longer fits."""
    captured = capture_opening_meters(wall, grid)
    old = list(wall.points)
    wall.points = list(new_points)
    if not restore_opening_meters(wall, captured, grid):
        wall.points = old
        restore_opening_meters(wall, captured, grid)
        return False
    return True


def _point_at_s(wall: GeoWall, s: float) -> tuple[float, float] | None:
    pts = wall.points or []
    if len(pts) < 2:
        return None
    total = wall_polyline_length_px(wall) or 1.0
    target = max(0.0, min(1.0, float(s))) * total
    acc = 0.0
    for i in range(len(pts) - 1):
        ax, ay = float(pts[i][0]), float(pts[i][1])
        bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
        L = math.hypot(bx - ax, by - ay)
        if acc + L >= target - 1e-12 or i == len(pts) - 2:
            t = 0.0 if L <= 1e-15 else (target - acc) / L
            t = max(0.0, min(1.0, t))
            return ax + (bx - ax) * t, ay + (by - ay) * t
        acc += L
    return float(pts[-1][0]), float(pts[-1][1])


def split_wall_at(
    layer: MapLayer,
    wall_id: str,
    s: float,
    grid: HexGridConfig,
) -> tuple[str, str] | None:
    """Split a wall at fraction s. Openings that cross the cut reject the split."""
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="split_wall_at")
    geo = ensure_layer_geometry(layer)
    wall = geo["walls"].get(wall_id)
    if wall is None:
        return None
    if isinstance(wall, dict):
        wall = GeoWall.from_dict({**wall, "id": wall.get("id", wall_id)})
        geo["walls"][wall_id] = wall
    if wall.closed or len(wall.points) < 2:
        return None
    s = max(0.0, min(1.0, float(s)))
    if s <= 1e-6 or s >= 1.0 - 1e-6:
        return None
    for op in wall.openings:
        lo, hi = (float(op.s0), float(op.s1)) if op.s0 <= op.s1 else (float(op.s1), float(op.s0))
        if lo < s < hi:
            return None
    cut = _point_at_s(wall, s)
    if cut is None:
        return None
    length_m = polyline_length_m(wall, grid) or 1.0
    left_pts: list[tuple[float, float]] = []
    right_pts: list[tuple[float, float]] = [cut]
    total_px = wall_polyline_length_px(wall) or 1.0
    acc = 0.0
    placed_cut = False
    pts = list(wall.points)
    left_pts.append((float(pts[0][0]), float(pts[0][1])))
    for i in range(len(pts) - 1):
        ax, ay = float(pts[i][0]), float(pts[i][1])
        bx, by = float(pts[i + 1][0]), float(pts[i + 1][1])
        L = math.hypot(bx - ax, by - ay)
        s1 = (acc + L) / total_px
        acc += L
        if not placed_cut and s1 + 1e-12 >= s:
            left_pts.append(cut)
            if math.hypot(bx - cut[0], by - cut[1]) > 1e-9:
                right_pts.append((bx, by))
            placed_cut = True
            continue
        if not placed_cut:
            left_pts.append((bx, by))
        else:
            right_pts.append((bx, by))
    if len(left_pts) < 2 or len(right_pts) < 2:
        return None
    left = GeoWall(
        id=str(uuid.uuid4()),
        points=left_pts,
        closed=False,
        width_m=wall.width_m,
        mat=copy.deepcopy(wall.mat),
        blocks_movement=wall.blocks_movement,
        openings=[],
    )
    right = GeoWall(
        id=str(uuid.uuid4()),
        points=right_pts,
        closed=False,
        width_m=wall.width_m,
        mat=copy.deepcopy(wall.mat),
        blocks_movement=wall.blocks_movement,
        openings=[],
    )
    for op in wall.openings:
        m0, m1 = opening_meters(wall, op, grid)
        clone = copy.deepcopy(op)
        mid = 0.5 * (m0 + m1)
        if mid <= s * length_m + 1e-9:
            if not set_opening_meters(left, clone, m0, m1, grid):
                return None
            left.openings.append(clone)
        else:
            split_m = s * length_m
            if not set_opening_meters(right, clone, m0 - split_m, m1 - split_m, grid):
                return None
            right.openings.append(clone)
    del geo["walls"][wall_id]
    geo["walls"][left.id] = left
    geo["walls"][right.id] = right
    return left.id, right.id


def add_polygon_body(
    layer: MapLayer,
    points: list[tuple[float, float]],
    *,
    material: str = "common_furniture",
    z_high: float = 0.75,
    climbable: bool = False,
    label: str = "",
) -> GeoBody | None:
    from phoenix_command.gui.widgets.edit_history import require_layer_edit
    from phoenix_command.session.domains.map_state import GeoMaterialRef

    require_layer_edit(action="add_polygon_body")
    if len(points) < 3:
        return None
    geo = ensure_layer_geometry(layer)
    body = GeoBody(
        polygon=list(points),
        mat=GeoMaterialRef(material=material, thickness=1.0, z_low=0.0, z_high=z_high),
        climbable=climbable,
        label=label,
    )
    geo["bodies"][body.id] = body
    return body


PRESETS: dict[str, dict] = {
    "table": {
        "w_m": 1.2,
        "h_m": 0.6,
        "z_high": 0.75,
        "climbable": True,
        "label": "table",
    },
    "chair": {
        "w_m": 0.45,
        "h_m": 0.45,
        "z_high": 0.9,
        "climbable": False,
        "label": "chair",
    },
    "cabinet": {
        "w_m": 0.8,
        "h_m": 0.4,
        "z_high": 1.8,
        "climbable": False,
        "label": "cabinet",
    },
    "column": {
        "w_m": 0.4,
        "h_m": 0.4,
        "z_high": 2.5,
        "climbable": False,
        "label": "column",
    },
}


def add_preset_body(
    layer: MapLayer,
    name: str,
    cx: float,
    cy: float,
    grid: HexGridConfig,
) -> GeoBody | None:
    spec = PRESETS.get(name)
    if spec is None:
        return None
    mpp = meters_per_px(grid) or 1.0
    hw = 0.5 * float(spec["w_m"]) / mpp
    hh = 0.5 * float(spec["h_m"]) / mpp
    return add_polygon_body(
        layer,
        [
            (cx - hw, cy - hh),
            (cx + hw, cy - hh),
            (cx + hw, cy + hh),
            (cx - hw, cy + hh),
        ],
        z_high=float(spec["z_high"]),
        climbable=bool(spec["climbable"]),
        label=str(spec["label"]),
    )


def snapshot_geo_ids(layer: MapLayer, wall_ids: list[str], body_ids: list[str]) -> dict:
    geo = getattr(layer, "geometry", None) or {}
    walls = {}
    bodies = {}
    for wid in wall_ids:
        wall = (geo.get("walls") or {}).get(wid)
        if wall is None:
            continue
        walls[wid] = wall.to_dict() if hasattr(wall, "to_dict") else copy.deepcopy(wall)
    for bid in body_ids:
        body = (geo.get("bodies") or {}).get(bid)
        if body is None:
            continue
        bodies[bid] = body.to_dict() if hasattr(body, "to_dict") else copy.deepcopy(body)
    return {"walls": walls, "bodies": bodies}


def paste_geo_snapshot(
    layer: MapLayer,
    snap: dict,
    *,
    dx: float,
    dy: float,
) -> list[str]:
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="paste_geo_snapshot")
    geo = ensure_layer_geometry(layer)
    new_ids: list[str] = []
    for wall in (snap.get("walls") or {}).values():
        data = copy.deepcopy(wall)
        data["id"] = str(uuid.uuid4())
        data["points"] = [(float(p[0]) + dx, float(p[1]) + dy) for p in data.get("points") or []]
        parsed = GeoWall.from_dict(data)
        geo["walls"][parsed.id] = parsed
        new_ids.append(parsed.id)
    for body in (snap.get("bodies") or {}).values():
        data = copy.deepcopy(body)
        data["id"] = str(uuid.uuid4())
        data["polygon"] = [
            (float(p[0]) + dx, float(p[1]) + dy) for p in data.get("polygon") or []
        ]
        parsed = GeoBody.from_dict(data)
        geo["bodies"][parsed.id] = parsed
        new_ids.append(parsed.id)
    return new_ids


def rotate_geo_ids(
    layer: MapLayer,
    wall_ids: list[str],
    body_ids: list[str],
    *,
    origin: tuple[float, float],
    deg: float = 90.0,
) -> None:
    from phoenix_command.gui.widgets.edit_history import require_layer_edit

    require_layer_edit(action="rotate_geo_ids")
    geo = ensure_layer_geometry(layer)
    ang = math.radians(deg)
    ca, sa = math.cos(ang), math.sin(ang)
    ox, oy = origin

    def rot(p: tuple[float, float]) -> tuple[float, float]:
        x, y = float(p[0]) - ox, float(p[1]) - oy
        return ox + x * ca - y * sa, oy + x * sa + y * ca

    for wid in wall_ids:
        wall = geo["walls"].get(wid)
        if wall is None:
            continue
        if isinstance(wall, dict):
            wall = GeoWall.from_dict({**wall, "id": wall.get("id", wid)})
            geo["walls"][wid] = wall
        wall.points = [rot((float(p[0]), float(p[1]))) for p in wall.points]
    for bid in body_ids:
        body = geo["bodies"].get(bid)
        if body is None:
            continue
        if isinstance(body, dict):
            body = GeoBody.from_dict({**body, "id": body.get("id", bid)})
            geo["bodies"][bid] = body
        body.polygon = [rot((float(p[0]), float(p[1]))) for p in body.polygon]
