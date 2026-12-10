"""Test helpers for free-geometry round-trips."""

from __future__ import annotations

from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoMaterialRef,
    GeoWall,
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)


def default_grid(**kwargs) -> HexGridConfig:
    base = dict(
        orientation="flat",
        size=60.0,
        origin_x=0.0,
        origin_y=0.0,
        meters_per_hex=1.0,
        cols=20,
        rows=20,
    )
    base.update(kwargs)
    return HexGridConfig(**base)


def layer_with_geometry(
    *,
    walls: dict[str, GeoWall] | None = None,
    bodies: dict[str, GeoBody] | None = None,
    layer_id: str = "ground",
) -> MapLayer:
    geo = empty_layer_geometry()
    if walls:
        geo["walls"] = dict(walls)
    if bodies:
        geo["bodies"] = dict(bodies)
    return MapLayer(id=layer_id, name="Ground", geometry=geo)


def map_with_layer(layer: MapLayer, grid: HexGridConfig | None = None) -> MapState:
    return MapState(
        grid=grid or default_grid(),
        layers=[layer],
        active_layer_id=layer.id,
    )


def touching_walls() -> dict[str, GeoWall]:
    """Two walls that share an endpoint (common corner)."""
    shared = (100.0, 100.0)
    return {
        "w_a": GeoWall(
            id="w_a",
            points=[(0.0, 100.0), shared],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
        ),
        "w_b": GeoWall(
            id="w_b",
            points=[shared, (200.0, 100.0)],
            mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
        ),
    }


def t_junction_walls() -> dict[str, GeoWall]:
    """T-junction: stem meets mid of crossbar."""
    mid = (100.0, 100.0)
    return {
        "cross": GeoWall(
            id="cross",
            points=[(0.0, 100.0), (200.0, 100.0)],
        ),
        "stem": GeoWall(
            id="stem",
            points=[mid, (100.0, 200.0)],
        ),
    }


def tangent_touch_walls() -> dict[str, GeoWall]:
    """Endpoint of one wall lies on the other segment (touching, not crossing)."""
    return {
        "base": GeoWall(
            id="base",
            points=[(0.0, 100.0), (200.0, 100.0)],
        ),
        "touch": GeoWall(
            id="touch",
            points=[(100.0, 100.0), (100.0, 0.0)],
        ),
    }


def short_t_junction_walls(
    stem_len_px: float = 15.0,
    *,
    mid: tuple[float, float] = (100.003, 100.007),
) -> dict[str, GeoWall]:
    """Off-grid T-junction with short stem (BUG-2026-12-08-02 repro)."""
    mx, my = mid
    return {
        "cross": GeoWall(
            id="cross",
            points=[(0.004, my), (300.006, my)],
        ),
        "stem": GeoWall(
            id="stem",
            points=[(mx, my), (mx, my + float(stem_len_px))],
        ),
    }


def short_t_gap_walls(
    gap_px: float = 0.3,
    stem_len_px: float = 15.0,
) -> dict[str, GeoWall]:
    """Stem starts gap_px below the crossbar — must not contact."""
    mid_x, mid_y = 100.003, 100.007
    return {
        "cross": GeoWall(
            id="cross",
            points=[(0.004, mid_y), (300.006, mid_y)],
        ),
        "stem": GeoWall(
            id="stem",
            points=[
                (mid_x, mid_y + float(gap_px)),
                (mid_x, mid_y + float(gap_px) + float(stem_len_px)),
            ],
        ),
    }
