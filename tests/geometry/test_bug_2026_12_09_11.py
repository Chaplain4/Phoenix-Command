"""BUG-2026-12-09-11: external set_token_state mid gizmo-drag must not restore stale snapshot."""

from __future__ import annotations

import copy

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.gui.widgets.hex_map_modes import EditMode, EditorCategory
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import InteractionState
from phoenix_command.gui.widgets.transform_gizmo import HandleKind
from phoenix_command.session.domains.map_state import MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])


def _fresh() -> HexMapView:
    layer = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[layer], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    return v


def _place(v: HexMapView, tid: str = "t1", q: int = 4, r: int = 4, **kw) -> str:
    tok = TokenPlacement(token_id=tid, q=q, r=r, layer_id="L", label="A", **kw)
    v.set_token_state(TokenState(placements={tid: tok}))
    return tid


def _begin_token_gizmo_drag(v: HexMapView, tid: str) -> None:
    v._category = EditorCategory.TOKENS
    v._mode = EditMode.SELECT
    v._selected_token_id = tid
    v._scene.set_selected_token_id(tid)
    v._refresh_gizmo()
    g = v._gizmo
    assert g is not None and not sip.isdeleted(g)
    snap = g.state()
    v._start_gizmo_drag(HandleKind.BODY, QPointF(snap.cx, snap.cy))
    g.update_drag(QPointF(snap.cx + 80, snap.cy + 60))
    v.apply_gizmo_live(g.state())
    assert v._ix.state is InteractionState.GIZMO


def _item_center(v: HexMapView, tid: str) -> tuple[float, float]:
    tok = v._scene._token_items[tid]
    w, h = tok.display_size()
    return tok.pos().x() + w / 2.0, tok.pos().y() + h / 2.0


def _esc(v: HexMapView) -> None:
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Escape,
            Qt.KeyboardModifier.NoModifier,
        )
    )


def test_remote_move_mid_gizmo_esc_follows_model():
    v = _fresh()
    tid = _place(v, q=4, r=4)
    _begin_token_gizmo_drag(v, tid)

    remote = TokenPlacement(token_id=tid, q=6, r=-1, layer_id="L", label="A")
    v.set_token_state(TokenState(placements={tid: remote}))
    assert v._ix.is_idle

    _esc(v)
    assert v._ix.is_idle
    model = v.get_token_state().placements[tid]
    assert (model.q, model.r) == (6, -1)

    grid = v.get_map_state().grid
    exp_x, exp_y = axial_to_pixel(6, -1, grid)
    cx, cy = _item_center(v, tid)
    assert abs(cx - exp_x) < 1.0
    assert abs(cy - exp_y) < 1.0
    assert v._gizmo is not None and not sip.isdeleted(v._gizmo)
    gs = v._gizmo.state()
    assert abs(gs.cx - cx) < 1.0
    assert abs(gs.cy - cy) < 1.0


def test_identical_token_state_mid_gizmo_esc_restores_snapshot():
    v = _fresh()
    tid = _place(v, q=4, r=4)
    _begin_token_gizmo_drag(v, tid)
    assert v._ix.state is InteractionState.GIZMO

    same = copy.deepcopy(v.get_token_state())
    v.set_token_state(same)
    assert v._ix.state is InteractionState.GIZMO

    _esc(v)
    assert v._ix.is_idle
    model = v.get_token_state().placements[tid]
    assert (model.q, model.r) == (4, 4)
    grid = v.get_map_state().grid
    exp_x, exp_y = axial_to_pixel(4, 4, grid)
    cx, cy = _item_center(v, tid)
    assert abs(cx - exp_x) < 1.0
    assert abs(cy - exp_y) < 1.0
    gs = v._gizmo.state()
    assert abs(gs.cx - cx) < 1.0
    assert abs(gs.cy - cy) < 1.0


def test_external_size_facing_mid_gizmo_follows_model():
    v = _fresh()
    tid = _place(v, q=4, r=4, size=0.35, facing=0)
    _begin_token_gizmo_drag(v, tid)

    changed = TokenPlacement(
        token_id=tid, q=4, r=4, layer_id="L", label="A", size=0.7, facing=4
    )
    v.set_token_state(TokenState(placements={tid: changed}))
    assert v._ix.is_idle

    _esc(v)
    model = v.get_token_state().placements[tid]
    assert model.size == 0.7
    assert model.facing == 4
    assert v._gizmo is not None and not sip.isdeleted(v._gizmo)
    cx, cy = _item_center(v, tid)
    gs = v._gizmo.state()
    assert abs(gs.cx - cx) < 1.0
    assert abs(gs.cy - cy) < 1.0


def test_release_after_remote_move_keeps_remote_placement():
    v = _fresh()
    tid = _place(v, q=4, r=4)
    _begin_token_gizmo_drag(v, tid)

    remote = TokenPlacement(token_id=tid, q=6, r=-1, layer_id="L", label="A")
    v.set_token_state(TokenState(placements={tid: remote}))
    assert v._ix.is_idle

    v._on_lmb_release()
    model = v.get_token_state().placements[tid]
    assert (model.q, model.r) == (6, -1)
