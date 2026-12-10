"""Matrix: drag modes × interrupts (Chunk 2 interaction controller)."""

from __future__ import annotations

import pytest
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QFocusEvent, QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import (
    layer_edit_active,
    snapshot_layer_dicts,
    values_equal,
)
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState, WallSegment, TerrainTile
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])

MODES = [
    ("TERRAIN", EditMode.TERRAIN, "edge", "rubber", True),
    ("TERRAIN_ERASER", EditMode.TERRAIN_ERASER, "edge", "rubber", True),
    ("OBSTACLE", EditMode.OBSTACLE, "edge", "rubber", True),
    ("WALL-hex", EditMode.WALL, "hex", "rubber", True),
    ("ERASER", EditMode.ERASER, "edge", "rubber", True),
    ("GEO_BODY", EditMode.GEO_BODY, "edge", "rubber", True),
    ("CONDITION", EditMode.CONDITION, "edge", "rubber", True),
    ("ANNOTATE_ERASER", EditMode.ANNOTATE_ERASER, "edge", "rubber", False),
    ("WALL-edge", EditMode.WALL, "edge", "paint", True),
    ("WINDOW", EditMode.WINDOW, "edge", "paint", True),
    ("DOOR", EditMode.DOOR, "edge", "paint", True),
]
EVENTS = [
    "ctrl_z",
    "ctrl_y",
    "esc",
    "set_map_same",
    "set_map_other",
    "new_map",
    "reset_geo_undo",
    "layer_change",
    "set_mode",
    "focus_out",
]
RESETS_HISTORY = {"set_map_other", "new_map", "reset_geo_undo"}
REPLACES_MAP = {"set_map_other", "new_map"}


def _cell(grid, c, r):
    q, rr = offset_to_axial(c, r, grid)
    x, y = axial_to_pixel(q, rr, grid)
    return x + grid.size * 0.8, y


def _seed_layer(layer, grid) -> None:
    for row in (2, 3):
        for c in range(1, 10):
            q, rr = offset_to_axial(c, row, grid)
            layer.terrain[f"{q},{rr}"] = TerrainTile(
                terrain_type="seeded", movement_cost=3, color="#123456"
            )
            for e in range(6):
                layer.walls[f"{q},{rr}:{e}"] = WallSegment(material="wall_brick")


def _seed(ms: MapState) -> None:
    grid = ms.grid
    for layer in ms.layers:
        _seed_layer(layer, grid)


def _mkms() -> MapState:
    L = layer_with_geometry(layer_id="L")
    L.name = "Ground"
    L2 = layer_with_geometry(layer_id="L2")
    L2.name = "Upper"
    return MapState(grid=default_grid(), layers=[L, L2], active_layer_id="L")


def _view(ms: MapState) -> HexMapView:
    v = HexMapView()
    v._mc = [0]
    v.map_changed.connect(lambda: v._mc.__setitem__(0, v._mc[0] + 1))
    v.set_map_state(ms)
    return v


def _key(v, k, *, ctrl=True):
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            k,
            Qt.KeyboardModifier.ControlModifier
            if ctrl
            else Qt.KeyboardModifier.NoModifier,
        )
    )


def _drag_begin(v, mode, style, cols):
    grid = v._scene.map_state.grid
    v._mode = mode
    v._placement_style = style
    x, y = _cell(grid, cols[0], 2)
    v._on_lmb_press(x, y)
    for c in cols[1:]:
        x, y = _cell(grid, c, 2)
        v._on_lmb_move(x, y)


def _full_drag(v, mode, style, row, cols):
    grid = v._scene.map_state.grid
    v._mode = mode
    v._placement_style = style
    x, y = _cell(grid, cols[0], row)
    v._on_lmb_press(x, y)
    for c in cols[1:]:
        x, y = _cell(grid, c, row)
        v._on_lmb_move(x, y)
    v._on_lmb_release()


def _fire(v, ms, ev):
    if ev == "ctrl_z":
        _key(v, Qt.Key.Key_Z)
    elif ev == "ctrl_y":
        _key(v, Qt.Key.Key_Y)
    elif ev == "esc":
        _key(v, Qt.Key.Key_Escape, ctrl=False)
    elif ev == "set_map_same":
        v.set_map_state(ms)
    elif ev == "set_map_other":
        ms2 = _mkms()
        _seed(ms2)
        v.set_map_state(ms2)
        return ms2
    elif ev == "new_map":
        v.new_map()
    elif ev == "reset_geo_undo":
        v._reset_geo_undo()
    elif ev == "layer_change":
        idx = v._layer_combo.findData("L2")
        v._layer_combo.setCurrentIndex(idx)
    elif ev == "set_mode":
        v._set_mode(EditMode.SELECT)
    elif ev == "focus_out":
        v.focusOutEvent(
            QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason)
        )
    return None


def _drain(v, limit=200):
    n = 0
    ms = v._scene.map_state
    orig = ms.active_layer_id
    progress = True
    while progress and n < limit:
        progress = False
        for lyr in list(ms.layers):
            ms.active_layer_id = lyr.id
            while n < limit and v._undo_geo():
                n += 1
                progress = True
    ms.active_layer_id = orig


def _snap(ms):
    return {L.id: snapshot_layer_dicts(L) for L in ms.layers}


@pytest.mark.parametrize("mname,mode,style,kind,writes", MODES)
@pytest.mark.parametrize("ev", EVENTS)
def test_mode_interrupt_cell(mname, mode, style, kind, writes, ev):
    ms = _mkms()
    _seed(ms)
    v = _view(ms)
    v._condition_visibility = "SMOKE"
    from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS

    v._terrain_preset = next(k for k in TERRAIN_PRESETS if k != "open")
    # seed history entry that Ctrl+Z must not pop while drag is active
    v._mode = EditMode.OBSTACLE
    _full_drag(v, EditMode.OBSTACLE, "edge", 8, [8])
    pre = _snap(ms)
    h_pre = len(v._edit_history)
    mc0 = v._mc[0]
    why = []
    try:
        _drag_begin(v, mode, style, [2, 3, 4, 5])
        _fire(v, ms, ev)
        cur = v._scene.map_state
        grid = cur.grid
        for c in (6, 7, 8):
            x, y = _cell(grid, c, 2)
            v._on_lmb_move(x, y)
        v._on_lmb_release()
        if not v.interaction.is_idle:
            why.append("not idle")
        h_after = len(v._edit_history)
        if ev == "focus_out" and kind == "paint":
            if h_after > h_pre + 1:
                why.append(f"focus_out committed {h_after - h_pre}")
        elif ev in REPLACES_MAP:
            if h_after != 0:
                why.append(f"history not reset ({h_after})")
        elif ev == "reset_geo_undo":
            if h_after != 0:
                why.append(f"history not reset ({h_after})")
        else:
            if not values_equal(_snap(cur), pre):
                why.append("layer changed by cancelled gesture")
            if h_after != h_pre:
                why.append(f"history {h_pre}->{h_after}")
        allowed = 1 if ev == "new_map" else (
            1 if (ev == "focus_out" and kind == "paint") else 0
        )
        if v._mc[0] - mc0 > allowed:
            why.append(f"map_changed {v._mc[0] - mc0} allowed {allowed}")
        if ev == "new_map":
            _seed(cur)
        h2 = len(v._edit_history)
        # Ensure second-drag tools have content (condition visibility / seed).
        v._condition_visibility = "SMOKE"
        if ev == "layer_change":
            _seed(cur)
        _full_drag(v, mode, style, 3, [2, 3, 4, 5])
        added = len(v._edit_history) - h2
        if writes and added != 1:
            why.append(f"second drag wrote {added}")
        if not v.interaction.is_idle:
            why.append("not idle after second drag")
        if layer_edit_active():
            why.append("guard open")
    except Exception as ex:  # noqa: BLE001
        why.append(f"EXC {ex!r}"[:120])
    assert not why, f"{mname}/{ev}: " + "; ".join(why)


@pytest.mark.parametrize("mname,mode,style,kind,writes", MODES)
def test_second_press_without_release(mname, mode, style, kind, writes):
    ms = _mkms()
    _seed(ms)
    v = _view(ms)
    why = []
    try:
        _drag_begin(v, mode, style, [2, 3, 4])
        grid = v._scene.map_state.grid
        x, y = _cell(grid, 6, 2)
        v._on_lmb_press(x, y)
        for c in (7, 8):
            x, y = _cell(grid, c, 2)
            v._on_lmb_move(x, y)
        v._on_lmb_release()
        if not v.interaction.is_idle:
            why.append("not idle")
        if layer_edit_active():
            why.append("guard open")
    except Exception as ex:  # noqa: BLE001
        why.append(repr(ex)[:120])
    v.deleteLater()
    assert not why, f"{mname}: " + "; ".join(why)


def test_style_change_cancels_wall_hex_rubber():
    ms = _mkms()
    v = _view(ms)
    grid = ms.grid
    v._mode = EditMode.WALL
    v._placement_style = "hex"
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    assert not v.interaction.is_idle
    v._set_placement_style("edge")
    assert v.interaction.is_idle
    v.deleteLater()


def test_set_map_state_same_is_layers_path():
    """Layers dialog routes through set_map_state(same object) — must cancel."""
    ms = _mkms()
    v = _view(ms)
    grid = ms.grid
    v._mode = EditMode.TERRAIN
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    assert not v.interaction.is_idle
    v.set_map_state(ms)  # same identity
    assert v.interaction.is_idle
    v.deleteLater()


def test_apply_remote_state_cancels_via_set_map_state():
    """Alias: full guest apply_remote_state covers PAINT (see behavior module)."""
    from phoenix_command.gui.widgets.map_interaction import InteractionState
    from tests.geometry.test_apply_remote_state_behavior import (
        test_apply_remote_state_cancels_six_drag_states,
    )

    test_apply_remote_state_cancels_six_drag_states(InteractionState.PAINT)


def test_exception_in_event_filter_cancels():

    ms = _mkms()
    v = _view(ms)
    grid = ms.grid
    v._mode = EditMode.TERRAIN
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    assert not v.interaction.is_idle

    class Boom:
        def type(self):
            raise RuntimeError("synthetic")

    with pytest.raises(RuntimeError, match="synthetic"):
        v.eventFilter(v._view.viewport(), Boom())
    assert v.interaction.is_idle
    v.deleteLater()
