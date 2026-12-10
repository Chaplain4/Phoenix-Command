"""BUG-21: GestureEdit begin/end/abort/step."""

from __future__ import annotations

import pytest
from PyQt6.QtGui import QFocusEvent
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.edit_history import (
    EditHistory,
    GestureEdit,
    GestureGuardError,
    layer_edit,
    layer_edit_active,
)
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState, WallSegment
from tests.geometry.builders import default_grid, layer_with_geometry


def _gesture(view):
    paint = view.interaction.paint
    assert paint is not None
    return paint.gesture


def test_paint_gesture_exception_rolls_back_and_resets_guard():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    g = GestureEdit(h)
    g.begin(layer, "tok", "paint")
    with pytest.raises(RuntimeError, match="boom"):
        with g.step():
            layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
            raise RuntimeError("boom")
    g.abort()
    assert "0,0:0" not in layer.walls
    assert layer_edit_active() is False
    assert len(h) == 0
    assert g.is_open is False


def test_paint_gesture_exception_on_second_of_three_rolls_back_all():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    g = GestureEdit(h)
    g.begin(layer, "tok", "paint")
    painted: list[str] = []
    try:
        for i in range(3):
            with g.step():
                key = f"{i},0:0"
                layer.walls[key] = WallSegment(material="wall_cinder_block")
                painted.append(key)
                if i == 1:
                    raise RuntimeError("mid")
    except RuntimeError:
        g.abort()
    assert painted == ["0,0:0", "1,0:0"]
    assert all(k not in layer.walls for k in ("0,0:0", "1,0:0", "2,0:0"))
    assert layer_edit_active() is False
    g2 = GestureEdit(h)
    g2.begin(layer, "tok", "paint2")
    with g2.step():
        layer.walls["9,9:0"] = WallSegment(material="wall_cinder_block")
    g2.end()
    assert len(h) == 1
    assert "9,9:0" in layer.walls


def test_undo_during_paint_gesture_closes_gesture_first():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    with layer_edit(view._edit_history, layer, view._map_token(), "seed"):
        layer.walls["5,5:0"] = WallSegment(material="wall_cinder_block")
    view._begin_paint_gesture("wall")
    g = _gesture(view)
    assert g.is_open
    with g.step():
        layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    # Active drag cancel refuses history undo (does not count for atomic drop).
    assert view._undo_geo() is False
    assert view.interaction.is_idle
    assert "0,0:0" not in layer.walls
    assert "5,5:0" in layer.walls
    view.deleteLater()


def test_set_map_state_during_gesture_aborts():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    view.set_map_state(ms)
    view._begin_paint_gesture("wall")
    with _gesture(view).step():
        layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view.set_map_state(ms)
    assert "0,0:0" not in layer.walls
    assert view.interaction.is_idle
    assert len(view._edit_history) == 0
    view.deleteLater()


def test_focus_out_ends_gesture():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._begin_paint_gesture("wall")
    with _gesture(view).step():
        layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view.focusOutEvent(
        QFocusEvent(QFocusEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason)
    )
    assert "0,0:0" in layer.walls
    assert len(view._edit_history) == 1
    assert view.interaction.is_idle
    view.deleteLater()


def test_drag_paint_ten_hex_one_history_entry():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._begin_paint_gesture("wall")
    g = _gesture(view)
    for i in range(10):
        with g.step():
            layer.walls[f"{i},0:0"] = WallSegment(material="wall_cinder_block")
    view._end_paint_gesture()
    assert len(view._edit_history) == 1
    view.deleteLater()


def test_gesture_guard_error_is_runtimeerror_subclass():
    h = EditHistory()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    g = GestureEdit(h)
    g.begin(a, "tok", "paint")
    with pytest.raises(GestureGuardError, match="layer is not the gesture layer") as ei:
        with g.step(b):
            pass
    assert isinstance(ei.value, RuntimeError)
    g2 = GestureEdit(h)
    with pytest.raises(GestureGuardError, match="gesture is not open"):
        with g2.step(a):
            pass
