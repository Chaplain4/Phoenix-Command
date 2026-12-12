"""W5a: mid-drag cancel matrix + EditHistory fuzz (REQUEST §6)."""

from __future__ import annotations

import random

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import snapshot_layer_dicts, values_equal
from phoenix_command.gui.widgets.hex_map_modes import EditMode, EditorCategory
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import InteractionState
from phoenix_command.gui.widgets.transform_gizmo import HandleKind
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])

_SIX_STATES = (
    "paint",
    "rubber_cells",
    "rubber_scene",
    "annotate",
    "ruler",
    "gizmo",
)


def _cell(grid, c: int, r: int) -> tuple[float, float]:
    x, y = axial_to_pixel(*offset_to_axial(c, r, grid), grid)
    return x + grid.size * 0.8, y


def _mk_view() -> HexMapView:
    L = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[L], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    return v


def _key(v: HexMapView, key: Qt.Key, mod: Qt.KeyboardModifier) -> None:
    v.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, mod))


def _ctrl_z(v: HexMapView) -> None:
    _key(v, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)


def _ctrl_y(v: HexMapView) -> None:
    _key(v, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)


def _enter_state(v: HexMapView, kind: str) -> None:
    grid = v._scene.map_state.grid
    if kind == "paint":
        v._mode = EditMode.WALL
        v._placement_style = "edge"
        v._on_lmb_press(*_cell(grid, 2, 2))
        v._on_lmb_move(*_cell(grid, 3, 2))
        assert v.interaction.state is InteractionState.PAINT
    elif kind == "rubber_cells":
        v._mode = EditMode.TERRAIN
        v._terrain_preset = next(k for k in TERRAIN_PRESETS if k != "open")
        v._on_lmb_press(*_cell(grid, 2, 2))
        v._on_lmb_move(*_cell(grid, 4, 2))
        assert v.interaction.state is InteractionState.RUBBER_CELLS
    elif kind == "rubber_scene":
        v._mode = EditMode.GEO_BODY
        v._on_lmb_press(*_cell(grid, 2, 2))
        v._on_lmb_move(*_cell(grid, 5, 4))
        assert v.interaction.state is InteractionState.RUBBER_SCENE
    elif kind == "annotate":
        v._mode = EditMode.ANNOTATE_BRUSH
        v._on_lmb_press(*_cell(grid, 2, 2))
        v._on_lmb_move(*_cell(grid, 3, 2))
        assert v.interaction.state is InteractionState.ANNOTATE_BRUSH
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


@pytest.mark.parametrize("kind", list(_SIX_STATES))
@pytest.mark.parametrize("chord", ["z", "y"])
def test_six_states_ctrl_zy_cancel_no_history(kind: str, chord: str):
    v = _mk_view()
    msgs: list[str] = []
    v.status_message.connect(msgs.append)
    # Seed one history entry so cancel must not consume it.
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    grid = v._scene.map_state.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._on_lmb_press(*_cell(grid, 6, 6))
    v._on_lmb_move(*_cell(grid, 7, 6))
    v._on_lmb_release()
    rev0 = v._edit_history.revision
    n_undo = len(v._edit_history.undo_entries)
    snap0 = snapshot_layer_dicts(layer)
    try:
        _enter_state(v, kind)
        if chord == "z":
            _ctrl_z(v)
        else:
            _ctrl_y(v)
        assert v.interaction.is_idle
        assert msgs and "cancelled" in msgs[-1].lower()
        assert v._edit_history.revision == rev0
        assert len(v._edit_history.undo_entries) == n_undo
        assert values_equal(snapshot_layer_dicts(layer), snap0)
    finally:
        v.deleteLater()


def test_fuzz_edit_history_replay_seed_20261209():
    """Random edits/undo/redo/cancel; drain undo → layer matches start."""
    rng = random.Random(20261209)
    v = _mk_view()
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    start = snapshot_layer_dicts(layer)
    grid = v._scene.map_state.grid
    preset = next(k for k in TERRAIN_PRESETS if k != "open")

    def stroke_wall(c0: int, c1: int, row: int = 2) -> None:
        v._mode = EditMode.WALL
        v._placement_style = "edge"
        v._on_lmb_press(*_cell(grid, c0, row))
        for c in range(c0 + 1, c1 + 1):
            v._on_lmb_move(*_cell(grid, c, row))
        v._on_lmb_release()

    def stroke_obstacle(c0: int, c1: int, row: int = 4) -> None:
        v._mode = EditMode.OBSTACLE
        v._on_lmb_press(*_cell(grid, c0, row))
        for c in range(c0 + 1, c1 + 1):
            v._on_lmb_move(*_cell(grid, c, row))
        v._on_lmb_release()

    def stroke_terrain(c0: int, c1: int, row: int = 6) -> None:
        v._mode = EditMode.TERRAIN
        v._terrain_preset = preset
        v._on_lmb_press(*_cell(grid, c0, row))
        v._on_lmb_move(*_cell(grid, c1, row))
        v._on_lmb_release()

    try:
        for _ in range(40):
            op = rng.choice(
                ["wall", "obstacle", "terrain", "undo", "redo", "cancel_paint"]
            )
            if op == "wall":
                c0 = rng.randint(1, 5)
                stroke_wall(c0, c0 + rng.randint(1, 3), rng.randint(1, 8))
            elif op == "obstacle":
                c0 = rng.randint(1, 5)
                stroke_obstacle(c0, c0 + rng.randint(1, 2), rng.randint(1, 8))
            elif op == "terrain":
                c0 = rng.randint(1, 5)
                stroke_terrain(c0, c0 + rng.randint(1, 3), rng.randint(1, 8))
            elif op == "undo":
                v._undo_geo()
            elif op == "redo":
                v._redo_geo()
            else:
                v._mode = EditMode.WALL
                v._placement_style = "edge"
                v._on_lmb_press(*_cell(grid, 2, 2))
                v._on_lmb_move(*_cell(grid, 3, 2))
                _ctrl_z(v)
                assert v.interaction.is_idle

        # Drain undo stack → start snapshot.
        for _ in range(200):
            if not v._edit_history.undo_entries:
                break
            v._undo_geo()
        assert not v._edit_history.undo_entries
        assert values_equal(snapshot_layer_dicts(layer), start)
    finally:
        v.deleteLater()


def test_public_paint_step_and_clear_state():
    v = _mk_view()
    grid = v._scene.map_state.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._on_lmb_press(*_cell(grid, 2, 2))
    assert v._ix.paint is not None
    q, r = offset_to_axial(3, 2, grid)
    x, y = _cell(grid, 3, 2)
    v._ix.paint_step(x, y, q, r)
    assert len(v.get_map_state().get_active_layer().walls) >= 1
    v._ix.clear_state()
    assert v.interaction.is_idle
    assert v._ix.paint is None
    v.deleteLater()
