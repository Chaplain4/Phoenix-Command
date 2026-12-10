"""Hex-bucket spatial index for geo segment/polygon ids."""

from __future__ import annotations

import math
from collections import defaultdict

from phoenix_command.geometry.primitives import Segment, Vec2
from phoenix_command.session.domains.map_state import HexGridConfig


def _axial_from_pixel(
    x: float, y: float, grid: HexGridConfig
) -> tuple[int, int]:
    """Inverse of flat/pointy axial_to_pixel (approximate round)."""
    # Import locally to avoid GUI import cycles at module load in some tests.
    from phoenix_command.gui.utils.hex_geometry import pixel_to_axial

    return pixel_to_axial(x, y, grid)


def _segment_aabb(seg: Segment) -> tuple[float, float, float, float]:
    return (
        min(seg.a.x, seg.b.x),
        min(seg.a.y, seg.b.y),
        max(seg.a.x, seg.b.x),
        max(seg.a.y, seg.b.y),
    )


class SpatialIndex:
    """Map (q,r) → set of element ids that touch that hex."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[int, int], set[str]] = defaultdict(set)

    def clear(self) -> None:
        self._buckets.clear()

    def insert_segment_px(
        self, element_id: str, seg_px: Segment, grid: HexGridConfig
    ) -> None:
        """Register segment in scene pixels against hex buckets."""
        min_x, min_y, max_x, max_y = _segment_aabb(seg_px)
        # Sample endpoints + mid + AABB corners into hexes
        samples = [
            Vec2(min_x, min_y),
            Vec2(max_x, min_y),
            Vec2(min_x, max_y),
            Vec2(max_x, max_y),
            seg_px.a,
            seg_px.b,
            Vec2(0.5 * (seg_px.a.x + seg_px.b.x), 0.5 * (seg_px.a.y + seg_px.b.y)),
        ]
        # Walk along segment in ~half-hex steps
        length = seg_px.length()
        step = max(grid.size * 0.5, 1.0)
        n = max(1, int(math.ceil(length / step)))
        for i in range(n + 1):
            t = i / n
            samples.append(
                Vec2(
                    seg_px.a.x + (seg_px.b.x - seg_px.a.x) * t,
                    seg_px.a.y + (seg_px.b.y - seg_px.a.y) * t,
                )
            )
        for p in samples:
            q, r = _axial_from_pixel(p.x, p.y, grid)
            self._buckets[(q, r)].add(element_id)

    def insert_polygon_px(
        self, element_id: str, points_px: list[Vec2], grid: HexGridConfig
    ) -> None:
        if len(points_px) < 2:
            return
        for i in range(len(points_px)):
            a = points_px[i]
            b = points_px[(i + 1) % len(points_px)]
            self.insert_segment_px(element_id, Segment(a, b), grid)

    def query_hexes(self, hexes: list[tuple[int, int]]) -> set[str]:
        out: set[str] = set()
        for qr in hexes:
            out |= self._buckets.get(qr, set())
        return out

    def query_aabb_px(
        self,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
        grid: HexGridConfig,
    ) -> set[str]:
        # Coarse: sample AABB into hexes
        ids: set[str] = set()
        step = max(grid.size * 0.5, 1.0)
        x = min_x
        while x <= max_x + 1e-9:
            y = min_y
            while y <= max_y + 1e-9:
                ids |= self._buckets.get(_axial_from_pixel(x, y, grid), set())
                y += step
            x += step
        return ids
