"""BUG-13: Objects Eraser clears all geo in hex polygon; conditional undo."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, hex_corners
from tests.geometry.edit_test_helpers import temporary_edit_depth
from phoenix_command.gui.widgets.geo_tools import (
    GeoWallDraft,
    add_rect_body,
    commit_wall_draft,
    erase_geometry_in_hex,
    snapshot_layer_edit,
)
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState, WallSegment, hex_wall_key
from tests.geometry.builders import default_grid, layer_with_geometry


def test_erase_objects_rect_clears_all_geo_and_legacy_in_hex():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls[hex_wall_key(0, 0)] = WallSegment(material="wall_cinder_block")
    cx, cy = axial_to_pixel(0, 0, grid)
    draft = GeoWallDraft()
    draft.add_point(cx - 15.0, cy - 5.0)
    draft.add_point(cx + 15.0, cy + 5.0)
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
        body = add_rect_body(layer, cx - 10.0, cy - 10.0, cx + 10.0, cy + 10.0)
    assert wall is not None
    before = snapshot_layer_edit(layer)

    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)

    active = view.get_map_state().get_active_layer()
    assert hex_wall_key(0, 0) not in active.walls
    assert wall.id not in (active.geometry.get("walls") or {})
    assert body.id not in (active.geometry.get("bodies") or {})

    assert view._undo_geo()
    active = view.get_map_state().get_active_layer()
    restored = snapshot_layer_edit(active)
    assert restored["walls"].keys() == before["walls"].keys()
    assert restored["geometry"]["walls"].keys() == before["geometry"]["walls"].keys()
    assert restored["geometry"]["bodies"].keys() == before["geometry"]["bodies"].keys()
    view.deleteLater()


def test_erase_wall_through_hex_corner_outside_radius():
    """Wall grazing a hex tip (farther than 0.6·size from center) is erased."""
    grid = default_grid(size=60.0)
    layer = layer_with_geometry(layer_id="L")
    corners = hex_corners(0, 0, grid)
    # Flat-top: corner 0 is at (cx+size, cy). Vertical chord just inside the tip.
    hx, hy = corners[0]
    draft = GeoWallDraft()
    draft.add_point(hx - 5.0, hy - 30.0)
    draft.add_point(hx - 5.0, hy + 30.0)
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    cx, cy = axial_to_pixel(0, 0, grid)
    radius = max(12.0, float(grid.size) * 0.6)
    # Closest point on wall to center is still outside old radius disk.
    assert abs((hx - 5.0) - cx) > radius
    for px, py in wall.points:
        assert (px - cx) ** 2 + (py - cy) ** 2 > radius * radius

    with temporary_edit_depth():
        n = erase_geometry_in_hex(layer, 0, 0, grid)
    assert n == 1
    assert wall.id not in (layer.geometry.get("walls") or {})


def test_empty_hex_erase_does_not_grow_undo_stack():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    before_len = len(view._geo_undo_stack)
    view._erase_objects_rect(0, 0, 0, 0)
    assert len(view._geo_undo_stack) == before_len
    view.deleteLater()


def test_long_wall_erased_entirely_from_one_hex():
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    c0 = axial_to_pixel(0, 0, grid)
    c2 = axial_to_pixel(2, 0, grid)
    draft = GeoWallDraft()
    draft.add_point(c0[0] - 40.0, c0[1])
    draft.add_point(c2[0] + 40.0, c2[1])
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    with temporary_edit_depth():
        assert erase_geometry_in_hex(layer, 1, 0, grid) == 1
    assert wall.id not in (layer.geometry.get("walls") or {})
