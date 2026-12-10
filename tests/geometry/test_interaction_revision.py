"""Revision / map_changed: aborted drag must not bump revision."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QFocusEvent, QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])


def _cell(grid, c, r):
    q, rr = offset_to_axial(c, r, grid)
    x, y = axial_to_pixel(q, rr, grid)
    return x + grid.size * 0.8, y


def _view():
    L = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[L], active_layer_id="L")
    v = HexMapView()
    v._mc = [0]
    v.map_changed.connect(lambda: v._mc.__setitem__(0, v._mc[0] + 1))
    v.set_map_state(ms)
    return v, ms


def test_normal_paint_release_emits_once():
    v, ms = _view()
    grid = ms.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    x, y = _cell(grid, 2, 2)
    mc0 = v._mc[0]
    v._on_lmb_press(x, y)
    v._on_lmb_move(x + 5, y)
    v._on_lmb_release()
    assert v._mc[0] == mc0 + 1
    v.deleteLater()


def test_ctrl_z_mid_paint_no_revision():
    v, ms = _view()
    grid = ms.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    v._on_lmb_move(x + 5, y)
    mc0 = v._mc[0]
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            int(Qt.Key.Key_Z),
            Qt.KeyboardModifier.ControlModifier,
        )
    )
    assert v.interaction.is_idle
    assert v._mc[0] == mc0
    v.deleteLater()


def test_ctrl_z_mid_rubber_no_revision():
    v, ms = _view()
    grid = ms.grid
    v._mode = EditMode.WALL
    v._placement_style = "hex"
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    mc0 = v._mc[0]
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            int(Qt.Key.Key_Z),
            Qt.KeyboardModifier.ControlModifier,
        )
    )
    assert v.interaction.is_idle
    assert v._mc[0] == mc0
    v.deleteLater()


def test_set_mode_mid_paint_no_revision():
    v, ms = _view()
    grid = ms.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    mc0 = v._mc[0]
    v._set_mode(EditMode.SELECT)
    assert v._mc[0] == mc0
    v.deleteLater()


def test_focus_out_paint_emits_once():
    v, ms = _view()
    grid = ms.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    v._on_lmb_move(x + 5, y)
    mc0 = v._mc[0]
    v.focusOutEvent(
        QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason)
    )
    assert v.interaction.is_idle
    assert v._mc[0] == mc0 + 1
    v.deleteLater()
