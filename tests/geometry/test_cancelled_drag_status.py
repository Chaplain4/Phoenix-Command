"""3.3: mid-drag Ctrl+Z status is 'cancelled drag' (not paint-specific)."""

from __future__ import annotations

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.hex_map_modes import EditMode, EditorCategory
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import InteractionState
from phoenix_command.gui.widgets.transform_gizmo import HandleKind
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])


def _cell(grid, c: int, r: int) -> tuple[float, float]:
    x, y = axial_to_pixel(*offset_to_axial(c, r, grid), grid)
    return x + grid.size * 0.8, y


def _mk_view() -> HexMapView:
    L = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[L], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    return v


def _ctrl_z(v: HexMapView) -> None:
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Z,
            Qt.KeyboardModifier.ControlModifier,
        )
    )


@pytest.mark.parametrize(
    "kind",
    ["paint", "rubber", "ruler", "gizmo"],
)
def test_cancelled_drag_status_no_paint(kind: str):
    v = _mk_view()
    msgs: list[str] = []
    v.status_message.connect(msgs.append)
    grid = v._scene.map_state.grid
    try:
        if kind == "paint":
            v._mode = EditMode.WALL
            v._placement_style = "edge"
            v._on_lmb_press(*_cell(grid, 2, 2))
            v._on_lmb_move(*_cell(grid, 3, 2))
            assert v.interaction.state is InteractionState.PAINT
        elif kind == "rubber":
            v._mode = EditMode.TERRAIN
            v._terrain_preset = next(k for k in TERRAIN_PRESETS if k != "open")
            v._on_lmb_press(*_cell(grid, 2, 2))
            v._on_lmb_move(*_cell(grid, 4, 2))
            assert v.interaction.state is InteractionState.RUBBER_CELLS
        elif kind == "ruler":
            v._mode = EditMode.RULER
            v._on_lmb_press(*_cell(grid, 2, 2))
            v._on_lmb_move(*_cell(grid, 4, 2))
            assert v.interaction.state is InteractionState.RULER
        else:
            tid = "tok1"
            tok = TokenPlacement(token_id=tid, q=2, r=2, layer_id="L", label="A")
            v.set_token_state(TokenState(placements={tid: tok}))
            v._category = EditorCategory.TOKENS
            v._mode = EditMode.SELECT
            v._selected_token_id = tid
            v._scene.set_selected_token_id(tid)
            v._refresh_gizmo()
            assert v._gizmo is not None and not sip.isdeleted(v._gizmo)
            snap = v._gizmo.state()
            v._start_gizmo_drag(HandleKind.BODY, QPointF(snap.cx, snap.cy))
            assert v.interaction.state is InteractionState.GIZMO

        _ctrl_z(v)
        assert v.interaction.is_idle
        assert msgs, f"expected status for {kind}"
        text = msgs[-1]
        assert "cancelled drag" in text
        assert "paint" not in text.lower()
    finally:
        v.deleteLater()
