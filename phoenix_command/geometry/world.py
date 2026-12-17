"""GeoWorld: layer geometry in meters with px↔m conversion and cache."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from phoenix_command.geometry.primitives import (
    GEO_EPS_MIN_M,
    Segment,
    Vec2,
    geo_eps_m,
    quantize_px,
)
from phoenix_command.geometry.spatial_index import SpatialIndex
from phoenix_command.session.domains.map_state import HexGridConfig, MapLayer


def meters_per_px(grid: HexGridConfig) -> float:
    """Meters per scene pixel: centers of neighbors are √3·size px apart (flat)."""
    size = float(grid.size) or 1.0
    # Flat-top / pointy: distance between hex centers = size * √3
    px_between = size * math.sqrt(3.0)
    return float(grid.meters_per_hex) / px_between


@dataclass
class GeoSegment:
    """Wall polyline edge in meters with material metadata."""

    element_id: str
    segment: Segment
    material: str = "wall_cinder_block"
    thickness: float = 8.0
    protection_factor: float | None = None
    blocks_los: bool | None = None
    blocks_movement: bool = True
    z_low: float = 0.0
    z_high: float = 2.5
    kind: str = "wall"  # wall | body | door_leaf
    # Normalized polyline parameter at segment endpoints (walls only).
    along_s0: float = 0.0
    along_s1: float = 1.0


@dataclass
class GeoWorld:
    """Cached metric view of one layer's free geometry."""

    revision: int
    grid: HexGridConfig
    segments: list[GeoSegment] = field(default_factory=list)
    index: SpatialIndex = field(default_factory=SpatialIndex)
    eps_m: float = GEO_EPS_MIN_M
    m_per_px: float = 1.0
    # Token body footprints: element_id → (polygon verts m, z_low, z_high).
    body_polygons: dict[str, tuple[list[Vec2], float, float]] = field(
        default_factory=dict
    )
    # Furniture movement: element_id → (climbable, blocks_movement).
    body_flags: dict[str, tuple[bool, bool]] = field(default_factory=dict)

    _cache: dict[tuple, "GeoWorld"] = field(default_factory=dict, repr=False)

    def px_to_m(self, x_px: float, y_px: float) -> Vec2:
        ox = float(self.grid.origin_x)
        oy = float(self.grid.origin_y)
        return Vec2((x_px - ox) * self.m_per_px, (y_px - oy) * self.m_per_px)

    def m_to_px(self, p: Vec2) -> tuple[float, float]:
        ox = float(self.grid.origin_x)
        oy = float(self.grid.origin_y)
        if self.m_per_px == 0:
            return ox, oy
        return ox + p.x / self.m_per_px, oy + p.y / self.m_per_px

    @classmethod
    def cache_key(
        cls,
        revision: int,
        grid: HexGridConfig,
        layer_id: str = "",
    ) -> tuple:
        return (
            int(revision),
            str(layer_id),
            float(grid.size),
            float(grid.meters_per_hex),
            float(grid.origin_x),
            float(grid.origin_y),
            str(grid.orientation or "flat"),
        )

    @classmethod
    def from_layer(
        cls,
        layer: MapLayer,
        grid: HexGridConfig,
        *,
        revision: int = 0,
        cache: dict[tuple, "GeoWorld"] | None = None,
    ) -> "GeoWorld":
        layer_id = str(getattr(layer, "id", "") or "")
        key = cls.cache_key(revision, grid, layer_id)
        store = cache if cache is not None else {}
        hit = store.get(key)
        # Rebuild if layer geometry id set may differ; key is sync revision based.
        # Callers that mutate geometry must bump revision.
        if hit is not None:
            return hit

        mpp = meters_per_px(grid)
        eps = geo_eps_m(mpp)
        world = cls(
            revision=revision,
            grid=grid,
            eps_m=eps,
            m_per_px=mpp,
        )
        index = SpatialIndex()
        segments: list[GeoSegment] = []

        geometry = getattr(layer, "geometry", None) or {}
        walls = geometry.get("walls") or {}
        if isinstance(walls, dict):
            for wid, wall in walls.items():
                pts = getattr(wall, "points", None)
                if pts is None and isinstance(wall, dict):
                    pts = wall.get("points") or []
                    mat = wall.get("mat") or {}
                    material = mat.get("material", "wall_cinder_block") if isinstance(mat, dict) else "wall_cinder_block"
                    thickness = float(mat.get("thickness", 8.0)) if isinstance(mat, dict) else 8.0
                    pf = mat.get("protection_factor") if isinstance(mat, dict) else None
                    blocks_los = mat.get("blocks_los") if isinstance(mat, dict) else None
                    blocks_movement = bool(wall.get("blocks_movement", True))
                    z_low = float(mat.get("z_low", 0.0)) if isinstance(mat, dict) else 0.0
                    z_high = float(mat.get("z_high", 2.5)) if isinstance(mat, dict) else 2.5
                else:
                    mat = getattr(wall, "mat", None)
                    material = getattr(mat, "material", "wall_cinder_block") if mat else "wall_cinder_block"
                    thickness = float(getattr(mat, "thickness", 8.0) if mat else 8.0)
                    pf = getattr(mat, "protection_factor", None) if mat else None
                    blocks_los = getattr(mat, "blocks_los", None) if mat else None
                    blocks_movement = bool(getattr(wall, "blocks_movement", True))
                    z_low = float(getattr(mat, "z_low", 0.0) if mat else 0.0)
                    z_high = float(getattr(mat, "z_high", 2.5) if mat else 2.5)
                pts = list(pts or [])
                if len(pts) < 2:
                    continue
                # Quantize before meters so host in-memory == serialized guest.
                pts = [quantize_point_px((float(p[0]), float(p[1]))) for p in pts]
                closed = bool(getattr(wall, "closed", False) if not isinstance(wall, dict) else wall.get("closed", False))
                n_edges = len(pts) if closed else len(pts) - 1
                edge_lens = []
                for i in range(n_edges):
                    a = pts[i]
                    b = pts[(i + 1) % len(pts)]
                    edge_lens.append(math.hypot(b[0] - a[0], b[1] - a[1]))
                total_len = sum(edge_lens) or 1.0
                acc = 0.0
                for i in range(n_edges):
                    a = pts[i]
                    b = pts[(i + 1) % len(pts)]
                    ax, ay = a[0], a[1]
                    bx, by = b[0], b[1]
                    seg_px = Segment(Vec2(ax, ay), Vec2(bx, by))
                    index.insert_segment_px(str(wid), seg_px, grid)
                    am = world.px_to_m(ax, ay)
                    bm = world.px_to_m(bx, by)
                    along_s0 = acc / total_len
                    acc += edge_lens[i]
                    along_s1 = acc / total_len
                    segments.append(
                        GeoSegment(
                            element_id=str(wid),
                            segment=Segment(am, bm),
                            material=str(material),
                            thickness=thickness,
                            protection_factor=float(pf) if pf is not None else None,
                            blocks_los=blocks_los if blocks_los is None else bool(blocks_los),
                            blocks_movement=blocks_movement,
                            z_low=z_low,
                            z_high=z_high,
                            kind="wall",
                            along_s0=along_s0,
                            along_s1=along_s1,
                        )
                    )

        from phoenix_command.simulations.map_doors import (
            effective_leaf,
            iter_geo_walls,
            leaf_element_id,
            leaf_segment_m,
        )

        dummy_map = None
        # Leaf geometry needs a MapState-like grid. Build meters from this grid.
        class _GridMap:
            def __init__(self, grid_cfg: HexGridConfig) -> None:
                self.grid = grid_cfg

        dummy_map = _GridMap(grid)
        for wid, wall in iter_geo_walls(layer):
            for opening in wall.openings:
                leaf = effective_leaf(opening, wall)
                if leaf is None:
                    continue
                seg_m = leaf_segment_m(wall, opening, dummy_map)  # type: ignore[arg-type]
                if seg_m is None or seg_m.length() <= eps:
                    continue
                eid = leaf_element_id(wid, opening)
                a_px = (
                    seg_m.a.x / mpp + float(grid.origin_x),
                    seg_m.a.y / mpp + float(grid.origin_y),
                )
                b_px = (
                    seg_m.b.x / mpp + float(grid.origin_x),
                    seg_m.b.y / mpp + float(grid.origin_y),
                )
                index.insert_segment_px(
                    eid, Segment(Vec2(a_px[0], a_px[1]), Vec2(b_px[0], b_px[1])), grid
                )
                segments.append(
                    GeoSegment(
                        element_id=eid,
                        segment=seg_m,
                        material=str(leaf.mat.material),
                        thickness=float(leaf.mat.thickness),
                        protection_factor=leaf.mat.protection_factor,
                        blocks_los=leaf.mat.blocks_los,
                        blocks_movement=True,
                        z_low=0.0,
                        z_high=float(opening.head_height),
                        kind="door_leaf",
                        along_s0=0.0,
                        along_s1=1.0,
                    )
                )

        bodies = geometry.get("bodies") or {}
        if isinstance(bodies, dict):
            for bid, body in bodies.items():
                if isinstance(body, dict):
                    poly = body.get("polygon") or []
                    mat = body.get("mat") or {}
                    material = mat.get("material", "common_furniture") if isinstance(mat, dict) else "common_furniture"
                    thickness = float(mat.get("thickness", 1.0)) if isinstance(mat, dict) else 1.0
                    pf = mat.get("protection_factor") if isinstance(mat, dict) else None
                    blocks_los = mat.get("blocks_los") if isinstance(mat, dict) else None
                    blocks_movement = bool(body.get("blocks_movement", True))
                    z_low = float(mat.get("z_low", 0.0)) if isinstance(mat, dict) else 0.0
                    z_high = float(mat.get("z_high", 0.75)) if isinstance(mat, dict) else 0.75
                else:
                    poly = getattr(body, "polygon", []) or []
                    mat = getattr(body, "mat", None)
                    material = getattr(mat, "material", "common_furniture") if mat else "common_furniture"
                    thickness = float(getattr(mat, "thickness", 1.0) if mat else 1.0)
                    pf = getattr(mat, "protection_factor", None) if mat else None
                    blocks_los = getattr(mat, "blocks_los", None) if mat else None
                    blocks_movement = bool(getattr(body, "blocks_movement", True))
                    z_low = float(getattr(mat, "z_low", 0.0) if mat else 0.0)
                    z_high = float(getattr(mat, "z_high", 0.75) if mat else 0.75)
                if len(poly) < 3:
                    continue
                climbable = bool(
                    body.get("climbable", False)
                    if isinstance(body, dict)
                    else getattr(body, "climbable", False)
                )
                pts_px = [
                    Vec2(*quantize_point_px((float(p[0]), float(p[1])))) for p in poly
                ]
                index.insert_polygon_px(str(bid), pts_px, grid)
                verts_m = [world.px_to_m(p.x, p.y) for p in pts_px]
                world.body_polygons[str(bid)] = (verts_m, z_low, z_high)
                world.body_flags[str(bid)] = (climbable, blocks_movement)
                for i in range(len(pts_px)):
                    a = pts_px[i]
                    b = pts_px[(i + 1) % len(pts_px)]
                    am = world.px_to_m(a.x, a.y)
                    bm = world.px_to_m(b.x, b.y)
                    segments.append(
                        GeoSegment(
                            element_id=str(bid),
                            segment=Segment(am, bm),
                            material=str(material),
                            thickness=thickness,
                            protection_factor=float(pf) if pf is not None else None,
                            blocks_los=blocks_los if blocks_los is None else bool(blocks_los),
                            blocks_movement=blocks_movement,
                            z_low=z_low,
                            z_high=z_high,
                            kind="body",
                        )
                    )

        world.segments = segments
        world.index = index
        store[key] = world
        return world


def quantize_point_px(pt: tuple[float, float]) -> tuple[float, float]:
    return quantize_px(pt[0]), quantize_px(pt[1])
