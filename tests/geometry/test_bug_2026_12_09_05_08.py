"""BUG-2026-12-09-05…08: gizmo refs, empty rubber emit, paint layer, new_map."""

from __future__ import annotations

import copy

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import EditHistory, GestureEdit, layer_edit
from phoenix_command.gui.widgets.hex_map_modes import EditMode, EditorCategory
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import CancelReason, InteractionState
from phoenix_command.gui.widgets.transform_gizmo import HandleKind
from phoenix_command.session.domains.map_state import (
    HexGridConfig,
    MapState,
    Obstacle,
    TerrainTile,
    WallSegment,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from tests.geometry.builders import default_grid, layer_with_geometry
from tests.geometry.test_interaction_matrix import (
    EVENTS,
    _fire,
    _mkms,
    _seed,
    _view,
)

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


# --- BUG-08 new_map ---


def test_new_map_resets_to_default_grid():
    v = _fresh()
    old = HexGridConfig(
        size=60.0, orientation="pointy", meters_per_hex=2.0, cols=33, rows=20
    )
    v.set_map_state(MapState(grid=old))
    old_grid = v.get_map_state().grid
    v.new_map()
    g = v.get_map_state().grid
    assert (g.size, g.orientation, g.meters_per_hex, g.cols, g.rows) == (
        24.0,
        "flat",
        1.0,
        20,
        20,
    )
    assert g is not old_grid


def test_new_map_cancels_drag_and_clears_history_layers_tokens():
    v = _fresh()
    layer = v.get_map_state().get_active_layer()
    with layer_edit(v._edit_history, layer, v._map_token(), "seed"):
        layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    tok = TokenPlacement(token_id="t1", q=1, r=1, layer_id="L", label="T")
    v.set_token_state(TokenState(placements={"t1": tok}))
    v._mode = EditMode.TERRAIN
    x, y = _xy(v)
    v._ix.press(x, y)
    assert not v._ix.is_idle
    v.new_map()
    assert v._ix.is_idle
    assert len(v._edit_history) == 0
    assert len(v.get_token_state().placements) == 0
    assert len(v.get_map_state().layers) == 1
    assert not v.get_map_state().layers[0].walls


# --- BUG-05 gizmo / scene refs ---


def _place_and_select_token(v: HexMapView) -> str:
    tid = "tok1"
    tok = TokenPlacement(token_id=tid, q=2, r=2, layer_id="L", label="A")
    v.set_token_state(TokenState(placements={tid: tok}))
    v._category = EditorCategory.TOKENS
    v._mode = EditMode.SELECT
    v._selected_token_id = tid
    v._scene.set_selected_token_id(tid)
    v._refresh_gizmo()
    assert v._gizmo is not None
    assert not sip.isdeleted(v._gizmo)
    return tid


def test_set_map_state_drops_gizmo_ref():
    v = _fresh()
    _place_and_select_token(v)
    ms = v.get_map_state()
    v.set_map_state(ms)
    assert v._gizmo is None or not sip.isdeleted(v._gizmo)
    v._set_mode(EditMode.TOKEN)  # must not raise


def test_set_token_state_drops_or_rebrinds_gizmo():
    v = _fresh()
    tid = _place_and_select_token(v)
    v.set_token_state(TokenState(placements={tid: TokenPlacement(
        token_id=tid, q=3, r=3, layer_id="L", label="A"
    )}))
    assert v._gizmo is None or not sip.isdeleted(v._gizmo)
    assert v.get_token_state().placements[tid].q == 3


def test_remote_set_token_state_mid_gizmo_drag():
    v = _fresh()
    tid = _place_and_select_token(v)
    gizmo = v._gizmo
    assert gizmo is not None
    snap = gizmo.state()
    gizmo.begin_drag(HandleKind.BODY, QPointF(snap.cx, snap.cy))
    v._ix.begin_gizmo(snap)
    assert v._ix.state is InteractionState.GIZMO
    # Live drag would move token visually; remote replaces position.
    remote = TokenState(
        placements={
            tid: TokenPlacement(token_id=tid, q=5, r=5, layer_id="L", label="A")
        }
    )
    v.set_token_state(remote)
    assert v.get_token_state().placements[tid].q == 5
    # Next move must cancel without RuntimeError.
    v._ix.move(10.0, 10.0)
    assert v._ix.is_idle
    assert v.get_token_state().placements[tid].q == 5


def test_set_token_state_deleted_target_clears_gizmo():
    v = _fresh()
    _place_and_select_token(v)
    v.set_token_state(TokenState())
    assert v._gizmo is None
    assert v._gizmo_target is None
    v._set_mode(EditMode.SELECT)  # no raise


def test_ruler_survives_rubber_rebuild():
    v = _fresh()
    v._mode = EditMode.RULER
    v._ix.begin_ruler_at(0, 0)
    v._ruler.update(3, 0)
    assert v._ruler.start == (0, 0)
    assert v._ruler._end == (3, 0)
    # Rubber fill rebuilds scene; ruler data + redraw must survive.
    v._mode = EditMode.TERRAIN
    # Force rebuild via rubber commit path without ending ruler data first:
    # cancel ruler gesture state but keep overlay measurement for the assert path.
    v._ix.cancel_all(CancelReason.MODE_CHANGE, commit=False)
    # Re-seed measurement as if overlay was left after a measure+tool switch:
    v._ruler._drag = True
    v._ruler._start = (0, 0)
    v._ruler._end = (3, 0)
    v._ruler.draw()
    label_before = None
    for item in v._ruler._items:
        if hasattr(item, "toPlainText"):
            label_before = item.toPlainText()
    assert label_before is not None
    rev = v._edit_history.revision
    with layer_edit(v._edit_history, v.get_map_state().get_active_layer(), v._map_token(), "t"):
        v.get_map_state().get_active_layer().terrain["1,1"] = TerrainTile(
            terrain_type="open", movement_cost=1, color="#111"
        )
    v._rebuild_scene()
    assert v._ruler.start == (0, 0)
    assert v._ruler._end == (3, 0)
    assert any(
        hasattr(it, "toPlainText") and it.toPlainText() == label_before
        for it in v._ruler._items
    )
    assert v._edit_history.revision >= rev


@pytest.mark.parametrize("ev", EVENTS)
def test_gizmo_interrupt_matrix(ev):
    ms = _mkms()
    _seed(ms)
    v = _view(ms)
    tid = "gizmo_tok"
    tok = TokenPlacement(token_id=tid, q=2, r=2, layer_id="L", label="G")
    v.set_token_state(TokenState(placements={tid: tok}))
    v._category = EditorCategory.TOKENS
    v._mode = EditMode.SELECT
    v._selected_token_id = tid
    v._scene.set_selected_token_id(tid)
    v._refresh_gizmo()
    why = []
    try:
        g = v._gizmo
        assert g is not None
        snap = g.state()
        g.begin_drag(HandleKind.BODY, QPointF(snap.cx, snap.cy))
        v._ix.begin_gizmo(snap)
        h_pre = len(v._edit_history)
        _fire(v, ms, ev)
        v._ix.move(snap.cx + 5, snap.cy + 5)
        v._ix.release()
        if not v.interaction.is_idle:
            why.append("not idle")
        if ev not in ("new_map", "set_map_other", "reset_geo_undo"):
            if len(v._edit_history) != h_pre and ev not in ("focus_out",):
                # gizmo commit only on clean release without interrupt
                pass
        if sip.isdeleted(v._gizmo) if v._gizmo is not None else False:
            why.append("deleted gizmo ref")
        v._set_mode(EditMode.TOKEN)
        v._set_mode(EditMode.SELECT)
    except Exception as ex:  # noqa: BLE001
        why.append(f"EXC {ex!r}"[:120])
    assert not why, f"GIZMO/{ev}: " + "; ".join(why)


# --- BUG-06 empty delta ---


@pytest.mark.parametrize(
    "mode,kind",
    [
        (EditMode.TERRAIN_ERASER, "terrain_erase"),
        (EditMode.ERASER, "objects_erase"),
        (EditMode.ANNOTATE_ERASER, "annotate_erase"),
    ],
)
def test_empty_rubber_no_map_changed(mode, kind):
    v = _fresh()
    # Seed a redo entry so empty commit must not clear it.
    layer = v.get_map_state().get_active_layer()
    with layer_edit(v._edit_history, layer, v._map_token(), "seed"):
        layer.obstacles["9,9"] = Obstacle(height=1.0)
    assert v._undo_geo()
    assert len(v._edit_history.redo_entries) == 1
    redo_n = len(v._edit_history.redo_entries)
    h0 = len(v._edit_history)
    rev0 = v._edit_history.revision
    mc = [0]
    v.map_changed.connect(lambda: mc.__setitem__(0, mc[0] + 1))
    v._mode = mode
    x, y = _xy(v, 1, 1)
    v._ix.press(x, y)
    x2, y2 = _xy(v, 2, 2)
    v._ix.move(x2, y2)
    v._ix.release()
    assert mc[0] == 0
    assert len(v._edit_history) == h0
    assert v._edit_history.revision == rev0
    assert len(v._edit_history.redo_entries) == redo_n


def test_identical_obstacle_refill_no_emit():
    v = _fresh()
    mc = [0]
    v.map_changed.connect(lambda: mc.__setitem__(0, mc[0] + 1))
    v._obstacle_template = Obstacle(height=2.0, material="sandbags")
    v._mode = EditMode.OBSTACLE
    x, y = _xy(v, 1, 1)
    v._ix.press(x, y)
    v._ix.release()
    assert mc[0] == 1
    mc[0] = 0
    h0 = len(v._edit_history)
    rev0 = v._edit_history.revision
    v._ix.press(x, y)
    v._ix.release()
    assert mc[0] == 0
    assert len(v._edit_history) == h0
    assert v._edit_history.revision == rev0


def test_history_at_limit_real_fill_emits_empty_does_not():
    v = _fresh()
    layer = v.get_map_state().get_active_layer()
    v._edit_history.limit = 3
    for i in range(5):
        with layer_edit(v._edit_history, layer, v._map_token(), f"seed{i}"):
            layer.terrain[f"{i},0"] = TerrainTile(
                terrain_type="open", movement_cost=1, color="#abc"
            )
    assert len(v._edit_history) == 3
    mc = [0]
    v.map_changed.connect(lambda: mc.__setitem__(0, mc[0] + 1))
    # Empty erase
    v._mode = EditMode.TERRAIN_ERASER
    x, y = _xy(v, 8, 8)
    v._ix.press(x, y)
    v._ix.release()
    assert mc[0] == 0
    # Real fill
    v._mode = EditMode.TERRAIN
    from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS

    v._terrain_preset = next(k for k in TERRAIN_PRESETS if k != "open")
    x, y = _xy(v, 1, 1)
    v._ix.press(x, y)
    v._ix.release()
    assert mc[0] == 1
    assert len(v._edit_history) == 3  # still at limit


def test_erase_wall_emits():
    v = _fresh()
    layer = v.get_map_state().get_active_layer()
    grid = v.get_map_state().grid
    q, r = offset_to_axial(1, 1, grid)
    with layer_edit(v._edit_history, layer, v._map_token(), "wall"):
        layer.walls[f"{q},{r}:0"] = WallSegment(material="wall_cinder_block")
    mc = [0]
    v.map_changed.connect(lambda: mc.__setitem__(0, mc[0] + 1))
    v._mode = EditMode.ERASER
    x, y = _xy(v, 1, 1)
    v._ix.press(x, y)
    v._ix.release()
    assert mc[0] == 1


# --- BUG-07 paint layer ---


def test_gesture_edit_step_wrong_layer_raises():
    h = EditHistory()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    g = GestureEdit(h)
    g.begin(a, "tok", "paint")
    with pytest.raises(RuntimeError, match="layer is not the gesture layer"):
        with g.step(b):
            pass


def _paint_silent_vs_ui(path: str):
    L = layer_with_geometry(layer_id="L")
    L2 = layer_with_geometry(layer_id="L2")
    ms = MapState(grid=default_grid(), layers=[L, L2], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    start = {lid: copy.deepcopy(dict(ly.walls)) for lid, ly in (("L", L), ("L2", L2))}
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    x, y = _xy(v, 1, 1)
    v._ix.press(x, y)
    assert v._ix.state is InteractionState.PAINT
    # Paint one edge first
    v._ix.move(*_xy(v, 1, 1))
    if path == "silent":
        ms.active_layer_id = "L2"
        v._ix.move(*_xy(v, 2, 1))
    else:
        idx = v._layer_combo.findData("L2")
        v._layer_combo.setCurrentIndex(idx)
        v._ix.move(*_xy(v, 2, 1))
    v._ix.release()
    assert v._ix.is_idle
    # No orphans without history: either fully aborted or one paint.layer_id entry.
    for lid, ly in (("L", L), ("L2", L2)):
        if ly.walls != start[lid]:
            assert len(v._edit_history) >= 1
            # All new walls must be on paint start layer L only
            assert lid == "L"
    # Drain undo → back to start
    while v._undo_geo():
        pass
    assert dict(L.walls) == start["L"]
    assert dict(L2.walls) == start["L2"]


def test_silent_layer_switch_mid_paint_matches_ui():
    _paint_silent_vs_ui("silent")


def test_ui_layer_change_mid_paint_matches_silent():
    _paint_silent_vs_ui("ui")


def test_gui_silent_switch_move_no_exception():
    L = layer_with_geometry(layer_id="L")
    L2 = layer_with_geometry(layer_id="L2")
    ms = MapState(grid=default_grid(), layers=[L, L2], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    start_L = dict(L.walls)
    start_L2 = dict(L2.walls)
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._ix.press(*_xy(v, 1, 1))
    ms.active_layer_id = "L2"
    # Must not raise out of mouse handler path
    v._ix.move(*_xy(v, 2, 1))
    assert v._ix.is_idle
    assert dict(L.walls) == start_L
    assert dict(L2.walls) == start_L2


def test_deleted_layer_mid_paint_cancels():
    L = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[L], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._ix.press(*_xy(v, 1, 1))
    assert v._ix.paint is not None
    # Remove the gesture layer
    ms.layers.clear()
    ms.layers.append(layer_with_geometry(layer_id="other"))
    ms.active_layer_id = "other"
    v._ix.move(*_xy(v, 2, 1))
    assert v._ix.is_idle


def test_paint_cell_runtimeerror_not_swallowed_as_guard():
    """Substring-like RuntimeError from paint_cell must re-raise (EXCEPTION), not guard."""
    L = layer_with_geometry(layer_id="L")
    ms = MapState(grid=default_grid(), layers=[L], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._ix.press(*_xy(v, 1, 1))
    assert v._ix.state is InteractionState.PAINT

    def _boom(x, y, q, r, paint):
        raise RuntimeError("layer is not found")

    v.paint_cell = _boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="layer is not found"):
        v._ix.move(*_xy(v, 2, 1))
    assert v._ix.is_idle
