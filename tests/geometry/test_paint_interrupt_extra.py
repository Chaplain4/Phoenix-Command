"""BUG-01 conflict stack, keypress, modes, fuzz."""

from __future__ import annotations

import random

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFocusEvent, QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.gui.widgets.edit_history import (
    layers_edit,
    snapshot_layer_dicts,
    values_equal,
)
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import LayerStair, MapState
from tests.geometry.builders import default_grid, layer_with_geometry

FUZZ_SEED_BASE = 20261209


def test_atomic_conflict_stays_on_undo_stack():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[a, b], active_layer_id="A"))
    with layers_edit(view._edit_history, [a, b], view._map_token(), "stair"):
        a.stairs["1,1"] = LayerStair(target_layer_id="B")
        b.stairs["1,1"] = LayerStair(target_layer_id="A")
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    n = len(view._edit_history.undo_entries)
    assert view._undo_geo() is True
    assert len(view._edit_history.undo_entries) == n
    assert len(view._edit_history.redo_entries) == 0
    view.deleteLater()


def test_keypress_ctrl_z_cancels_paint():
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
    view.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            int(Qt.Key.Key_Z),
            Qt.KeyboardModifier.ControlModifier,
        )
    )
    assert view.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), start)
    view.deleteLater()


def test_modes_interrupt_smoke_wall_hex():
    """Wall hex uses rubber-band (not edge paint)."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WALL
    view._placement_style = "hex"
    x, y = axial_to_pixel(0, 0, grid)
    view._on_lmb_press(x, y)
    assert not view.interaction.is_idle
    x2, y2 = axial_to_pixel(1, 0, grid)
    view._on_lmb_move(x2, y2)
    view._undo_geo()
    assert view.interaction.is_idle
    assert view.interaction.rubber is None or view.interaction.rubber.band is None
    view.deleteLater()


def test_modes_interrupt_smoke_wall_edge():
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
    view._undo_geo()
    assert view.interaction.is_idle
    view.deleteLater()


def test_modes_interrupt_smoke_window():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.WINDOW
    view._placement_style = "edge"
    view._begin_paint_gesture("window")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view._undo_geo()
    assert view.interaction.is_idle
    view.deleteLater()


def test_modes_interrupt_smoke_door():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.DOOR
    view._placement_style = "edge"
    view._begin_paint_gesture("door")
    x, y = axial_to_pixel(0, 0, grid)
    view._paint_at(x + 8, y, 0, 0)
    view._undo_geo()
    assert view.interaction.is_idle
    view.deleteLater()


def test_fuzz_interrupt_drain_undo_returns_start():
    rng = random.Random(FUZZ_SEED_BASE)
    modes = [
        (EditMode.WALL, "edge"),
        (EditMode.WALL, "hex"),
        (EditMode.WINDOW, "edge"),
        (EditMode.DOOR, "edge"),
        (EditMode.TERRAIN, "edge"),
        (EditMode.OBSTACLE, "edge"),
        (EditMode.ERASER, "edge"),
        (EditMode.CONDITION, "edge"),
        (EditMode.GEO_BODY, "edge"),
        (EditMode.TERRAIN_ERASER, "edge"),
        (EditMode.ANNOTATE_ERASER, "edge"),
    ]
    events = [
        "undo",
        "redo",
        "set_map_same",
        "reset",
        "focus",
        "mode",
        "esc",
        "layer",
        "new_map",
        "set_map_other",
        "style",
    ]
    for seed in range(200):
        rng.seed(FUZZ_SEED_BASE + seed)
        try:
            app = QApplication.instance() or QApplication([])
            _ = app
            grid = default_grid()
            layer = layer_with_geometry(layer_id="L")
            layer2 = layer_with_geometry(layer_id="L2")
            view = HexMapView()
            ms = MapState(grid=grid, layers=[layer, layer2], active_layer_id="L")
            view.set_map_state(ms)
            mode, style = modes[rng.randrange(len(modes))]
            view._mode = mode
            view._placement_style = style
            start = snapshot_layer_dicts(layer)
            x, y = axial_to_pixel(0, 0, grid)
            view._on_lmb_press(x, y)
            x2, y2 = axial_to_pixel(1, 0, grid)
            view._on_lmb_move(x2, y2)
            ev = events[rng.randrange(len(events))]
            if ev == "undo":
                view._undo_geo()
            elif ev == "redo":
                view._redo_geo()
            elif ev == "set_map_same":
                view.set_map_state(view.get_map_state())
            elif ev == "reset":
                view._reset_geo_undo()
            elif ev == "focus":
                view.focusOutEvent(
                    QFocusEvent(
                        QFocusEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason
                    )
                )
            elif ev == "mode":
                view._set_mode(EditMode.SELECT)
            elif ev == "esc":
                view.keyPressEvent(
                    QKeyEvent(
                        QKeyEvent.Type.KeyPress,
                        int(Qt.Key.Key_Escape),
                        Qt.KeyboardModifier.NoModifier,
                    )
                )
            elif ev == "layer":
                view._on_layer_changed(view._layer_combo.findData("L2"))
            elif ev == "new_map":
                view.new_map()
            elif ev == "set_map_other":
                other = layer_with_geometry(layer_id="X")
                view.set_map_state(
                    MapState(grid=grid, layers=[other], active_layer_id="X")
                )
            elif ev == "style":
                view._set_placement_style("hex" if style == "edge" else "edge")
            assert view.interaction.is_idle, f"seed={seed} event={ev} mode={mode}"
            while view._undo_geo():
                pass
            if ev not in ("new_map", "set_map_other", "reset"):
                assert values_equal(snapshot_layer_dicts(layer), start), (
                    f"seed={seed} event={ev} walls={list(layer.walls)}"
                )
            view.deleteLater()
        except Exception:
            print(f"FUZZ FAIL seed={seed} base={FUZZ_SEED_BASE}")
            raise
