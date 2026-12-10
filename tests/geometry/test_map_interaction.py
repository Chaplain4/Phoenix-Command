"""Unit tests for MapInteractionController (via real HexMapView host)."""

from __future__ import annotations

import pytest
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import layer_edit_active
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import (
    CancelReason,
    InteractionState,
)
from phoenix_command.session.domains.map_state import MapState
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])


def _fresh_view() -> HexMapView:
    layer = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[layer], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    return v


def _cell(v: HexMapView, c: int = 1, r: int = 1) -> tuple[float, float]:
    grid = v.get_map_state().grid
    q, rr = offset_to_axial(c, r, grid)
    x, y = axial_to_pixel(q, rr, grid)
    return x + grid.size * 0.8, y


def test_cancel_all_idempotent():
    v = _fresh_view()
    r1 = v._ix.cancel_all(CancelReason.ESC)
    assert r1.was_active is False
    r2 = v._ix.cancel_all(CancelReason.ESC)
    assert r2.was_active is False
    assert layer_edit_active() is False


def test_band_nulled_before_remove():
    v = _fresh_view()
    v._mode = EditMode.TERRAIN
    x, y = _cell(v)
    v._ix.press(x, y)
    assert v._ix.state is InteractionState.RUBBER_CELLS
    assert v._ix.rubber is not None and v._ix.rubber.band is not None

    scene = v.map_scene()
    real_remove = scene.removeItem

    def boom(item):
        raise RuntimeError("remove failed")

    scene.removeItem = boom  # type: ignore[method-assign]
    try:
        v._ix.cancel_all(CancelReason.ESC)
    finally:
        scene.removeItem = real_remove  # type: ignore[method-assign]
    assert v._ix.is_idle
    assert v._ix.rubber is None


def test_on_scene_rebuilt_nulls_band():
    v = _fresh_view()
    v._mode = EditMode.TERRAIN
    x, y = _cell(v)
    v._ix.press(x, y)
    assert v._ix.rubber is not None and v._ix.rubber.band is not None
    v._ix.on_scene_rebuilt()
    assert v._ix.rubber.band is None
    assert not v._ix.is_idle


@pytest.mark.parametrize(
    "reason,setup,expect_commit",
    [
        (CancelReason.UNDO, "paint", False),
        (CancelReason.REDO, "paint", False),
        (CancelReason.ESC, "paint", False),
        (CancelReason.FOCUS_OUT, "paint", True),
        (CancelReason.MODE_CHANGE, "rubber", False),
        (CancelReason.LAYER_CHANGE, "rubber", False),
        (CancelReason.SET_MAP, "rubber", False),
        (CancelReason.EXCEPTION, "paint", False),
        (CancelReason.ESC, "ruler", False),
        (CancelReason.ESC, "gizmo", False),
    ],
)
def test_cancel_policy_table(reason, setup, expect_commit):
    v = _fresh_view()
    mc = [0]
    v.map_changed.connect(lambda: mc.__setitem__(0, mc[0] + 1))
    x, y = _cell(v)
    if setup == "paint":
        v._mode = EditMode.WALL
        v._placement_style = "edge"
        v._ix.press(x, y)
        assert v._ix.state is InteractionState.PAINT
        assert v._ix.paint is not None
        v._ix.paint.dirty = True
    elif setup == "rubber":
        v._mode = EditMode.TERRAIN
        v._ix.press(x, y)
    elif setup == "ruler":
        v._mode = EditMode.RULER
        v._ix.begin_ruler_at(0, 0)
    elif setup == "gizmo":
        v._ix.begin_gizmo({"snap": 1})
    before = mc[0]
    result = v._ix.cancel_all(reason)
    assert result.was_active
    assert v._ix.is_idle
    assert layer_edit_active() is False
    if expect_commit:
        assert result.committed is True
        assert mc[0] == before + 1
    else:
        assert result.committed is False
        if setup == "paint":
            assert mc[0] == before


def test_release_snapshot_idle_then_commit():
    v = _fresh_view()
    v._mode = EditMode.TERRAIN
    x, y = _cell(v)
    v._ix.press(x, y)

    def boom(*a, **k):
        raise RuntimeError("commit boom")

    v.commit_rubber_cells = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="commit boom"):
        v._ix.release()
    assert v._ix.is_idle


def test_reentrancy_cancel_from_emit_during_commit():
    v = _fresh_view()
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    x, y = _cell(v)
    v._ix.press(x, y)
    assert v._ix.paint is not None
    v._ix.paint.dirty = True

    def on_changed():
        v._ix.cancel_all(CancelReason.EXCEPTION, commit=False)

    v.map_changed.connect(on_changed)
    v._ix.release()
    assert v._ix.is_idle


def test_token_layer_mismatch_on_release_writes_nothing():
    v = _fresh_view()
    L2 = layer_with_geometry(layer_id="L2")
    v.get_map_state().layers.append(L2)
    v._mode = EditMode.TERRAIN
    x, y = _cell(v)
    v._ix.press(x, y)
    h0 = len(v._edit_history)
    v.get_map_state().active_layer_id = "L2"
    v._ix.release()
    assert v._ix.is_idle
    assert len(v._edit_history) == h0
