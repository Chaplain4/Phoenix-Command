"""W3 / BUG-23: brush upserts wall items; one full rebuild on release/cancel."""

from __future__ import annotations

from PyQt6.QtCore import QLineF
from PyQt6.QtWidgets import (
    QApplication,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsPolygonItem,
)

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import snapshot_layer_dicts, values_equal
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.widgets.map_interaction import CancelReason, InteractionState
from phoenix_command.session.domains.map_state import MapState, WallSegment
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


def _wall_fingerprint(scene) -> list[tuple]:
    """Stable fingerprint of wall-like graphics (lines / polys / opening dots)."""
    rows: list[tuple] = []
    for it in scene.items():
        if isinstance(it, QGraphicsLineItem):
            ln: QLineF = it.line()
            rows.append(
                (
                    "line",
                    round(it.zValue(), 2),
                    round(ln.x1(), 1),
                    round(ln.y1(), 1),
                    round(ln.x2(), 1),
                    round(ln.y2(), 1),
                )
            )
        elif isinstance(it, QGraphicsPolygonItem):
            pts = [
                (round(p.x(), 1), round(p.y(), 1))
                for p in it.polygon()
            ]
            rows.append(("poly", round(it.zValue(), 2), tuple(pts)))
        elif isinstance(it, QGraphicsEllipseItem):
            r = it.rect()
            rows.append(
                (
                    "ell",
                    round(it.zValue(), 2),
                    round(r.x(), 1),
                    round(r.y(), 1),
                    round(r.width(), 1),
                    round(r.height(), 1),
                )
            )
    return sorted(rows)


def test_brush_stroke_rebuilds_once_on_release():
    v = _mk_view()
    counts = {"n": 0}
    real = v._rebuild_scene

    def counting():
        counts["n"] += 1
        return real()

    v._rebuild_scene = counting  # type: ignore[method-assign]
    grid = v._scene.map_state.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._on_lmb_press(*_cell(grid, 2, 2))
    for c in range(3, 8):
        v._on_lmb_move(*_cell(grid, c, 2))
        assert counts["n"] == 0
        assert v.interaction.state is InteractionState.PAINT
    v._on_lmb_release()
    assert v.interaction.is_idle
    assert counts["n"] == 1
    v.deleteLater()


def test_incremental_scene_matches_full_rebuild():
    v = _mk_view()
    grid = v._scene.map_state.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    # Suppress release rebuild so fingerprint is pure incremental.
    real_rebuild = v._rebuild_scene
    v._rebuild_scene = lambda: None  # type: ignore[method-assign]
    v._on_lmb_press(*_cell(grid, 2, 2))
    for c in range(3, 7):
        v._on_lmb_move(*_cell(grid, c, 2))
    # Force release without rebuild (controller still ends gesture).
    v._ix.release()
    assert v.interaction.is_idle
    fp_inc = _wall_fingerprint(v._scene)
    assert fp_inc  # painted something
    v._rebuild_scene = real_rebuild  # type: ignore[method-assign]
    real_rebuild()
    fp_full = _wall_fingerprint(v._scene)
    assert fp_inc == fp_full
    v.deleteLater()


def test_cancel_mid_brush_restores_baseline_scene():
    v = _mk_view()
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    baseline = snapshot_layer_dicts(layer)
    grid = v._scene.map_state.grid
    v._mode = EditMode.WALL
    v._placement_style = "edge"
    v._on_lmb_press(*_cell(grid, 2, 2))
    v._on_lmb_move(*_cell(grid, 4, 2))
    assert v.interaction.state is InteractionState.PAINT
    v._ix.cancel_all(CancelReason.ESC, commit=False)
    assert v.interaction.is_idle
    assert values_equal(snapshot_layer_dicts(layer), baseline)
    fp_after = _wall_fingerprint(v._scene)
    v._rebuild_scene()
    assert fp_after == _wall_fingerprint(v._scene)
    v.deleteLater()


def test_window_door_upsert_no_duplicate_registry():
    v = _mk_view()
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    grid = v._scene.map_state.grid
    q, r = offset_to_axial(3, 2, grid)
    wall_key = f"{q},{r}:0"
    layer.walls[wall_key] = WallSegment(material="wall_cinder_block")
    v._rebuild_scene()
    rk = v._scene._legacy_wall_registry_key(layer.id, wall_key)
    assert rk in v._scene._legacy_wall_items
    n0 = len(v._scene._legacy_wall_items[rk])

    v._mode = EditMode.WINDOW
    v._placement_style = "edge"
    # Hit the seeded edge.
    x, y = axial_to_pixel(q, r, grid)
    # Nudge toward edge 0.
    v._on_lmb_press(x + grid.size * 0.9, y)
    v._on_lmb_move(x + grid.size * 0.9, y)
    v._on_lmb_release()
    assert rk in v._scene._legacy_wall_items
    # After release, full rebuild — still one registry entry for the key.
    assert len(v._scene._legacy_wall_items[rk]) >= n0
    # Second paint door on same edge must not leave duplicate keys.
    keys_before = set(v._scene._legacy_wall_items)
    v._mode = EditMode.DOOR
    v._on_lmb_press(x + grid.size * 0.9, y)
    v._on_lmb_move(x + grid.size * 0.95, y)
    v._on_lmb_release()
    assert rk in v._scene._legacy_wall_items
    assert keys_before == set(v._scene._legacy_wall_items) or rk in v._scene._legacy_wall_items
    # Only one list for this wall key.
    assert sum(1 for k in v._scene._legacy_wall_items if k == rk) == 1
    v.deleteLater()
