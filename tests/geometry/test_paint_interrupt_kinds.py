"""BUG-01 interrupt parametrization."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.gui.widgets.edit_history import snapshot_layer_dicts, values_equal
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState
from tests.geometry.builders import default_grid, layer_with_geometry


def test_interrupt_undo_only():
    """Single non-parametrized interrupt (Ctrl+Z / _undo_geo)."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    start = snapshot_layer_dicts(layer)
    view._begin_paint_gesture("wall")
    for q in range(2):
        x, y = axial_to_pixel(q, 0, grid)
        view._paint_at(x + 8, y, q, 0)
    view._undo_geo()
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()


def test_interrupt_set_map_same():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    view.set_map_state(ms)
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    start = snapshot_layer_dicts(layer)
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view.set_map_state(ms)
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()


def test_interrupt_new_map():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view.new_map()
    assert view.interaction.is_idle
    view.deleteLater()


def test_interrupt_focus_out():
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFocusEvent

    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view.focusOutEvent(
        QFocusEvent(QFocusEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason)
    )
    assert view.interaction.is_idle
    view.deleteLater()


def test_interrupt_set_mode():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    start = snapshot_layer_dicts(layer)
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view._set_mode(EditMode.SELECT)
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()


def test_interrupt_redo():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    start = snapshot_layer_dicts(layer)
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    assert view._redo_geo() is False
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()


def test_interrupt_reset_geo_undo():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    start = snapshot_layer_dicts(layer)
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view._reset_geo_undo()
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()


def test_interrupt_set_map_other():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    other = layer_with_geometry(layer_id="L2")
    view.set_map_state(MapState(grid=grid, layers=[other], active_layer_id="L2"))
    assert view.interaction.is_idle
    view.deleteLater()


def test_interrupt_layer_changed():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    start = snapshot_layer_dicts(layer)
    view._begin_paint_gesture("wall")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view._refresh_layer_combo()
    view._on_layer_changed(0)
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()
