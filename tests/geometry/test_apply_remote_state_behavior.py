"""Behavioral: guest apply_remote_state cancels mid-drag (six interaction states)."""

from __future__ import annotations

import copy

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import layer_edit_active
from phoenix_command.gui.widgets.hex_map_modes import EditMode, EditorCategory
from phoenix_command.gui.widgets.map_interaction import InteractionState
from phoenix_command.gui.widgets.transform_gizmo import HandleKind
from phoenix_command.session.domains.map_state import MapState, TerrainTile
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.game_state import GameState
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])


def _cell(grid, c: int, r: int) -> tuple[float, float]:
    x, y = axial_to_pixel(*offset_to_axial(c, r, grid), grid)
    return x + grid.size * 0.8, y


def _mkms() -> MapState:
    L = layer_with_geometry(layer_id="L")
    L.name = "Ground"
    L2 = layer_with_geometry(layer_id="L2")
    L2.name = "Upper"
    return MapState(grid=default_grid(), layers=[L, L2], active_layer_id="L")


def _guest_window() -> MainWindow:
    guest = MainWindow()
    guest._session_role = "guest"
    guest._player_id = "guest-1"
    guest._publisher = None
    guest.hex_map_view.set_map_state(_mkms())
    return guest


def _remote_other_map(guest: MainWindow) -> GameState:
    """GameState with a different map object than the guest's current view."""
    captured = guest._game_bridge.capture_from_window(guest)
    remote = GameState.from_dict(copy.deepcopy(captured.to_dict()))
    other = _mkms()
    other.layers[0].terrain["0,0"] = TerrainTile(
        terrain_type="open", movement_cost=1, color="#abc"
    )
    remote.map = other
    remote.revision = int(captured.revision or 0) + 1
    return remote


def _enter_paint(v) -> None:
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    grid = v._scene.map_state.grid
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    x2, y2 = _cell(grid, 3, 2)
    v._on_lmb_move(x2, y2)
    assert v.interaction.state is InteractionState.PAINT


def _enter_rubber_cells(v) -> None:
    v._mode = EditMode.TERRAIN
    v._placement_style = "edge"
    v._terrain_preset = next(k for k in TERRAIN_PRESETS if k != "open")
    grid = v._scene.map_state.grid
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    x2, y2 = _cell(grid, 4, 2)
    v._on_lmb_move(x2, y2)
    assert v.interaction.state is InteractionState.RUBBER_CELLS


def _enter_rubber_scene(v) -> None:
    v._mode = EditMode.GEO_BODY
    v._placement_style = "edge"
    grid = v._scene.map_state.grid
    x, y = _cell(grid, 2, 2)
    v._on_lmb_press(x, y)
    x2, y2 = _cell(grid, 5, 4)
    v._on_lmb_move(x2, y2)
    assert v.interaction.state is InteractionState.RUBBER_SCENE


def _enter_annotate_brush(v) -> None:
    v._mode = EditMode.ANNOTATE_BRUSH
    grid = v._scene.map_state.grid
    x, y = _cell(grid, 1, 1)
    v._on_lmb_press(x, y)
    x2, y2 = _cell(grid, 2, 2)
    v._on_lmb_move(x2, y2)
    assert v.interaction.state is InteractionState.ANNOTATE_BRUSH


def _enter_ruler(v) -> None:
    v._mode = EditMode.RULER
    v.interaction.begin_ruler_at(0, 0)
    v._ruler.update(3, 0)
    assert v.interaction.state is InteractionState.RULER


def _enter_gizmo(v) -> None:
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
    v._gizmo.begin_drag(HandleKind.BODY, QPointF(snap.cx, snap.cy))
    v.interaction.begin_gizmo(snap)
    assert v.interaction.state is InteractionState.GIZMO


_ENTER = {
    InteractionState.PAINT: _enter_paint,
    InteractionState.RUBBER_CELLS: _enter_rubber_cells,
    InteractionState.RUBBER_SCENE: _enter_rubber_scene,
    InteractionState.ANNOTATE_BRUSH: _enter_annotate_brush,
    InteractionState.RULER: _enter_ruler,
    InteractionState.GIZMO: _enter_gizmo,
}


@pytest.mark.parametrize("expected", list(_ENTER.keys()), ids=lambda s: s.name)
def test_apply_remote_state_cancels_six_drag_states(expected: InteractionState):
    guest = _guest_window()
    v = guest.hex_map_view
    try:
        _ENTER[expected](v)
        assert not v.interaction.is_idle
        assert v.interaction.state is expected

        remote = _remote_other_map(guest)
        rev_remote = int(remote.revision)

        guest._game_bridge.apply_remote_state(remote, guest)

        assert v.interaction.is_idle
        assert layer_edit_active() is False
        assert guest._game_bridge.state.revision == rev_remote
        assert guest._publisher is None

        # Next move must not raise after cancel.
        grid = v._scene.map_state.grid
        x, y = _cell(grid, 6, 3)
        v._on_lmb_move(x, y)
        assert v.interaction.is_idle
    finally:
        guest.close()
        guest.deleteLater()
