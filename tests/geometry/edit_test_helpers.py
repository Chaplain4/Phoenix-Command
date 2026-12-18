"""Test-only layer mutation helpers (not product code)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator

from phoenix_command.gui.widgets import edit_history as eh
from phoenix_command.gui.widgets.edit_history import snapshot_layer_dicts
from phoenix_command.session.domains.map_state import (
    GeoWall,
    HexCondition,
    LayerStair,
    MapLayer,
    MapState,
    Obstacle,
    WallSegment,
    geometry_from_dict,
)

if TYPE_CHECKING:
    from phoenix_command.gui.widgets.hex_map_view import HexMapView


@contextmanager
def temporary_edit_depth() -> Iterator[None]:
    """Raise edit depth without recording (test setup)."""
    token = eh._EDIT_DEPTH.set(int(eh._EDIT_DEPTH.get() or 0) + 1)
    try:
        yield
    finally:
        eh._EDIT_DEPTH.reset(token)


def restore_layer_geometry(layer: MapLayer, snap: dict) -> None:
    """Test helper: restore free-geometry (or full edit snap) onto layer."""
    with temporary_edit_depth():
        if isinstance(snap, dict) and "geometry" in snap and (
            "walls" in snap
            or "obstacles" in snap
            or "stairs" in snap
            or "conditions" in snap
        ):
            restore_layer_edit(layer, snap)
            return
        layer.geometry = geometry_from_dict(snap)


def restore_layer_edit(layer: MapLayer, snap: dict) -> None:
    """Test helper: full restore of edit snapshot."""
    with temporary_edit_depth():
        layer.geometry = geometry_from_dict(snap.get("geometry"))
        layer.walls = {
            k: WallSegment.from_dict(v) for k, v in (snap.get("walls") or {}).items()
        }
        layer.obstacles = {
            k: Obstacle.from_dict(v) for k, v in (snap.get("obstacles") or {}).items()
        }
        layer.stairs = {
            k: LayerStair.from_dict(v) for k, v in (snap.get("stairs") or {}).items()
        }
        layer.conditions = {
            k: HexCondition.from_dict(v)
            for k, v in (snap.get("conditions") or {}).items()
        }


def geo_edit_view(wall: GeoWall | None = None) -> tuple[HexMapView, MapState]:
    """Editable HexMapView in GEO_EDIT (keep returned view ref alive for sip)."""
    from PyQt6.QtWidgets import QApplication

    from phoenix_command.geometry.world import meters_per_px
    from phoenix_command.gui.widgets.hex_map_modes import EditMode
    from phoenix_command.gui.widgets.hex_map_view import HexMapView
    from phoenix_command.session.domains.map_state import GeoOpening
    from tests.geometry.builders import default_grid, layer_with_geometry

    _ = QApplication.instance() or QApplication([])
    grid = default_grid()
    if wall is None:
        mpp = meters_per_px(grid)
        length_px = 4.0 / mpp
        wall = GeoWall(
            id="w4",
            points=[(10.0, 40.0), (10.0 + length_px, 40.0)],
            openings=[
                GeoOpening(kind="door", s0=1.0 / 4.0, s1=1.9 / 4.0, state="closed")
            ],
        )
    layer = layer_with_geometry(walls={wall.id: wall})
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    from PyQt6 import sip

    view = HexMapView()
    view.set_map_state(ms)
    view.set_editable(True)
    view._set_category(view._category.OBJECTS)
    view._set_mode(EditMode.GEO_EDIT)
    # Keep C++ alive after factory return (pytest/sip can drop pyowned otherwise).
    sip.transferto(view, view)
    return view, ms


__all__ = [
    "temporary_edit_depth",
    "restore_layer_geometry",
    "restore_layer_edit",
    "snapshot_layer_dicts",
    "geo_edit_view",
]
