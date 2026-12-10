"""BUG-2026-12-09-09/-10: transient overlays after rebuild; gizmo Esc frame."""

from __future__ import annotations

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QPointF, Qt, QEvent
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.hex_map_modes import EditMode, EditorCategory
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import CancelReason, InteractionState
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


def _xy(v: HexMapView, c: int = 1, r: int = 1) -> tuple[float, float]:
    grid = v.get_map_state().grid
    q, rr = offset_to_axial(c, r, grid)
    x, y = axial_to_pixel(q, rr, grid)
    return x + grid.size * 0.8, y


def _place_token(v: HexMapView, tid: str = "tok1", q: int = 2, r: int = 2) -> str:
    tok = TokenPlacement(token_id=tid, q=q, r=r, layer_id="L", label="A")
    v.set_token_state(TokenState(placements={tid: tok}))
    return tid


# --- BUG-09 overlays ---


def test_ruler_survives_set_token_state():
    v = _fresh()
    v._mode = EditMode.RULER
    v._ix.begin_ruler_at(0, 0)
    v._ruler.update(3, 0)
    assert v._ruler.start == (0, 0)
    assert len(v._ruler._items) == 4
    _place_token(v)
    assert v._ruler.start == (0, 0)
    assert v._ruler._end == (3, 0)
    assert len(v._ruler._items) == 4
    assert all(it.scene() is v._scene for it in v._ruler._items)


def test_annotate_brush_preview_survives_set_token():
    v = _fresh()
    v._mode = EditMode.ANNOTATE_BRUSH
    x, y = _xy(v, 1, 1)
    v._ix.press(x, y)
    v._ix.move(*_xy(v, 2, 2))
    assert v._annotations.painting
    live = v._annotations._annotate_live_item
    assert live is not None
    _place_token(v)
    assert v._annotations.painting
    assert v._annotations._annotate_live_item is not None
    assert v._annotations._annotate_live_item.scene() is v._scene
    layer = v.get_map_state().get_active_layer()
    before = layer.annotations_b64 or ""
    v._ix.release()
    # Stroke commits once — layer annotations updated, no live preview left.
    assert v._ix.is_idle
    assert not v._annotations.painting
    assert (layer.annotations_b64 or "") != before
    assert v._annotations._annotate_live_item is None


def test_geo_wall_draft_survives_set_token():
    v = _fresh()
    v._mode = EditMode.GEO_WALL
    x0, y0 = _xy(v, 1, 1)
    x1, y1 = _xy(v, 3, 1)
    # Two clicks via press path used by geo wall
    v._on_lmb_press(x0, y0)
    v._on_lmb_press(x1, y1)
    assert v._geo_wall_draft is not None
    n_before = len(v._geo_draft_items)
    assert n_before > 0
    _place_token(v)
    assert v._geo_wall_draft is not None
    assert len(v._geo_draft_items) > 0
    assert all(
        (not sip.isdeleted(it)) and it.scene() is v._scene for it in v._geo_draft_items
    )


@pytest.mark.parametrize(
    "overlay",
    ["ruler", "rubber", "annotate"],
)
@pytest.mark.parametrize(
    "path",
    ["set_token_state", "rebuild_scene"],
)
def test_overlay_x_rebuild_path(overlay, path):
    """Paths that rebuild without cancel_all (set_map_state cancels — separate)."""
    v = _fresh()
    if overlay == "ruler":
        v._mode = EditMode.RULER
        v._ix.begin_ruler_at(0, 0)
        v._ruler.update(2, 0)
    elif overlay == "rubber":
        v._mode = EditMode.TERRAIN
        v._ix.press(*_xy(v, 1, 1))
        v._ix.move(*_xy(v, 3, 3))
        assert v._ix.state is InteractionState.RUBBER_CELLS
        assert v._ix.rubber is not None and v._ix.rubber.band is not None
        start, end = v._ix.rubber.start, v._ix.rubber.end
    else:
        v._mode = EditMode.ANNOTATE_BRUSH
        v._ix.press(*_xy(v, 1, 1))
        v._ix.move(*_xy(v, 2, 1))

    if path == "set_token_state":
        _place_token(v)
    else:
        v._rebuild_scene()

    if overlay == "ruler":
        assert len(v._ruler._items) == 4
        assert all(it.scene() is v._scene for it in v._ruler._items)
    elif overlay == "rubber":
        assert v._ix.state is InteractionState.RUBBER_CELLS
        assert v._ix.rubber is not None
        assert v._ix.rubber.band is not None
        assert v._ix.rubber.band.scene() is v._scene
        assert v._ix.rubber.start == start and v._ix.rubber.end == end
        h0 = v._edit_history.revision
        v._ix.release()
        assert v._edit_history.revision == h0 + 1
    else:
        assert v._annotations.painting
        assert v._annotations._annotate_live_item is not None
        assert v._annotations._annotate_live_item.scene() is v._scene


def test_set_map_same_cancels_rubber_no_band():
    v = _fresh()
    ms = v.get_map_state()
    v._mode = EditMode.TERRAIN
    v._ix.press(*_xy(v, 1, 1))
    v.set_map_state(ms)
    assert v._ix.is_idle
    assert v._ix.rubber is None


def test_double_rebuild_no_duplicate_ruler_items():
    v = _fresh()
    v._ruler._drag = True
    v._ruler._start = (0, 0)
    v._ruler._end = (2, 0)
    v._ruler.draw()
    v._rebuild_scene()
    v._rebuild_scene()
    assert len(v._ruler._items) == 4


def test_fire_preview_cleared_on_new_map_and_clear():
    v = _fresh()
    v._fire_overlay_preview = object()
    # new_map clears cache before rebuild — markers must not resurrect.
    v.new_map()
    assert v._fire_overlay_preview is None
    assert v._fire_overlay_items == []
    v2 = _fresh()
    v2._fire_overlay_preview = object()
    v2.clear_fire_overlay()
    assert v2._fire_overlay_preview is None
    v2._rebuild_scene()
    assert v2._fire_overlay_preview is None
    assert v2._fire_overlay_items == []


def test_fire_preview_survives_set_token_same():
    v = _fresh()
    _place_token(v, "s", 0, 0)
    marker = object()
    v._fire_overlay_preview = marker
    # Not in combat → redraw skips set_fire_overlay; cache must remain.
    v.set_token_state(v.get_token_state())
    assert v._fire_overlay_preview is marker


def test_route_overlay_gone_when_token_deleted():
    v = _fresh()
    tid = _place_token(v, "r1", 2, 2)
    v._impulse_combat.map_mode = "combat"
    v._selected_token_id = tid
    v._impulse_combat.selected_token_id = tid
    # Minimal runtime with route
    class RT:
        route_steps = [{"kind": "hex", "q": 3, "r": 2}]
        route_cursor = 0
        declared_target_token_id = None

    v._impulse_combat.token_runtime[tid] = RT()
    v._refresh_route_overlay()
    assert v._route_overlay_items
    v.set_token_state(TokenState())
    assert v._route_overlay_items == []
    assert v._selected_token_id is None


def test_in_redraw_guard_blocks_reentry():
    v = _fresh()
    entries = {"n": 0}
    real = v._redraw_transient_overlays

    def counting():
        entries["n"] += 1
        # Re-enter while flag is set — must no-op without stacking.
        real()

    v._redraw_transient_overlays = counting  # type: ignore[method-assign]
    # Drive nested call through restore_rubber_band during a real redraw body.
    real_restore = v._ix.restore_rubber_band
    nested_hits = {"n": 0}

    def nested_restore():
        nested_hits["n"] += 1
        before = entries["n"]
        v._redraw_transient_overlays()
        assert entries["n"] == before  # guard blocked nested entry
        return real_restore()

    v._ix.restore_rubber_band = nested_restore  # type: ignore[method-assign]
    # Use original implementation once so _in_redraw is set around restore.
    v._redraw_transient_overlays = real  # type: ignore[method-assign]
    entries["n"] = 0
    body_entries = {"n": 0}
    orig_ruler = v._ruler.draw

    def counting_draw():
        body_entries["n"] += 1
        return orig_ruler()

    v._ruler._drag = True
    v._ruler._start = (0, 0)
    v._ruler._end = (1, 0)
    v._ruler.draw = counting_draw  # type: ignore[method-assign]
    v._redraw_transient_overlays()
    assert nested_hits["n"] == 1
    assert body_entries["n"] == 1


def test_esc_then_rebuild_no_overlays():
    v = _fresh()
    v._mode = EditMode.RULER
    v._ix.begin_ruler_at(0, 0)
    v._ruler.update(2, 0)
    v._ix.cancel_all(CancelReason.ESC, commit=False)
    v._rebuild_scene()
    assert not v._ruler.dragging
    assert v._ruler._items == []


def test_gizmo_above_overlays_z():
    v = _fresh()
    tid = _place_token(v)
    v._category = EditorCategory.TOKENS
    v._mode = EditMode.SELECT
    v._selected_token_id = tid
    v._scene.set_selected_token_id(tid)
    v._refresh_gizmo()
    assert v._gizmo is not None
    v._ruler._drag = True
    v._ruler._start = (0, 0)
    v._ruler._end = (1, 0)
    v._ruler.draw()
    assert v._gizmo.zValue() >= max(it.zValue() for it in v._ruler._items)


# --- BUG-10 gizmo Esc ---


def _start_gizmo_drag(v: HexMapView, tid: str, kind=HandleKind.BODY):
    v._category = EditorCategory.TOKENS
    v._mode = EditMode.SELECT
    v._selected_token_id = tid
    v._scene.set_selected_token_id(tid)
    v._refresh_gizmo()
    g = v._gizmo
    assert g is not None
    snap = g.state()
    g.begin_drag(kind, QPointF(snap.cx, snap.cy))
    v._ix.begin_gizmo(snap)
    g.update_drag(QPointF(snap.cx + 40, snap.cy + 30))
    v.apply_gizmo_live(g.state())
    return snap


def test_gizmo_esc_frame_follows_token():
    v = _fresh()
    tid = _place_token(v, q=2, r=2)
    snap = _start_gizmo_drag(v, tid)
    v._ix.cancel_all(CancelReason.ESC, commit=False)
    assert v._ix.is_idle
    assert v._gizmo is not None and not sip.isdeleted(v._gizmo)
    tok = v._scene._token_items[tid]
    w, h = tok.display_size()
    tcx = tok.pos().x() + w / 2.0
    tcy = tok.pos().y() + h / 2.0
    gs = v._gizmo.state()
    assert abs(gs.cx - tcx) < 1.0
    assert abs(gs.cy - tcy) < 1.0
    # Snapshot restore roughly matched original center (token snapped back).
    assert abs(gs.cx - snap.cx) < 50


def test_gizmo_esc_scale_and_rotate():
    v = _fresh()
    tid = _place_token(v)
    for kind in (HandleKind.BR, HandleKind.ROTATE):
        snap = _start_gizmo_drag(v, tid, kind=kind)
        v._ix.cancel_all(CancelReason.ESC, commit=False)
        assert v._gizmo is not None
        gs = v._gizmo.state()
        tok = v._scene._token_items[tid]
        w, h = tok.display_size()
        tcx = tok.pos().x() + w / 2.0
        tcy = tok.pos().y() + h / 2.0
        assert abs(gs.cx - tcx) < 1.0
        assert abs(gs.cy - tcy) < 1.0
        _ = snap


def test_gizmo_target_gone_uses_refresh():
    v = _fresh()
    tid = _place_token(v)
    snap = _start_gizmo_drag(v, tid)
    assert v._ix.state is InteractionState.GIZMO
    v._scene.token_state.placements.clear()
    v._selected_token_id = tid  # stale id
    v.restore_gizmo(snap)
    assert v._ix.is_idle
    assert v._gizmo is None


def test_gizmo_two_esc_cycles():
    v = _fresh()
    tid = _place_token(v)
    for _ in range(2):
        _start_gizmo_drag(v, tid)
        v.keyPressEvent(
            QKeyEvent(
                QEvent.Type.KeyPress,
                Qt.Key.Key_Escape,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        assert v._ix.is_idle
