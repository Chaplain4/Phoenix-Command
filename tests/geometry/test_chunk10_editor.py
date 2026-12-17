"""Chunk 10 editor: split/drag meters, door closed, hover without rebuild."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.widgets.geo_edit import (
    opening_meters,
    split_wall_at,
    apply_wall_points,
)
from phoenix_command.gui.widgets.geo_tools import add_opening_on_wall
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import (
    GeoOpening,
    GeoWall,
    MapState,
)
from tests.geometry.builders import default_grid, layer_with_geometry
from tests.geometry.edit_test_helpers import temporary_edit_depth


def _wall_4m(grid):
    mpp = meters_per_px(grid)
    length_px = 4.0 / mpp
    wall = GeoWall(
        id="w4",
        points=[(10.0, 40.0), (10.0 + length_px, 40.0)],
        openings=[GeoOpening(kind="door", s0=1.0 / 4.0, s1=1.9 / 4.0, state="closed")],
    )
    return wall


def test_drag_keeps_opening_meters() -> None:
    grid = default_grid()
    wall = _wall_4m(grid)
    m0, m1 = opening_meters(wall, wall.openings[0], grid)
    mpp = meters_per_px(grid)
    new_len_px = 5.0 / mpp
    with temporary_edit_depth():
        ok = apply_wall_points(
            wall, [(10.0, 40.0), (10.0 + new_len_px, 40.0)], grid
        )
    assert ok
    n0, n1 = opening_meters(wall, wall.openings[0], grid)
    assert abs(n0 - m0) < 1e-6
    assert abs(n1 - m1) < 1e-6


def test_split_keeps_door_on_first_piece() -> None:
    grid = default_grid()
    wall = _wall_4m(grid)
    layer = layer_with_geometry(walls={"w4": wall})
    with temporary_edit_depth():
        ids = split_wall_at(layer, "w4", 3.0 / 4.0, grid)
    assert ids is not None
    left = layer.geometry["walls"][ids[0]]
    assert left.openings
    m0, m1 = opening_meters(left, left.openings[0], grid)
    assert abs(m0 - 1.0) < 0.05
    assert abs(m1 - 1.9) < 0.05


def test_drag_shorten_past_opening_rejected() -> None:
    grid = default_grid()
    wall = _wall_4m(grid)
    m0, m1 = opening_meters(wall, wall.openings[0], grid)
    mpp = meters_per_px(grid)
    short_px = 1.5 / mpp
    with temporary_edit_depth():
        ok = apply_wall_points(wall, [(10.0, 40.0), (10.0 + short_px, 40.0)], grid)
    assert ok is False
    n0, n1 = opening_meters(wall, wall.openings[0], grid)
    assert abs(n0 - m0) < 1e-6
    assert abs(n1 - m1) < 1e-6
    assert abs(polyline_len(wall, grid) - 4.0) < 1e-6


def polyline_len(wall, grid) -> float:
    from phoenix_command.gui.widgets.geo_edit import polyline_length_m

    return polyline_length_m(wall, grid)


def test_split_through_opening_rejected() -> None:
    grid = default_grid()
    wall = _wall_4m(grid)
    layer = layer_with_geometry(walls={"w4": wall})
    with temporary_edit_depth():
        ids = split_wall_at(layer, "w4", 1.4 / 4.0, grid)
    assert ids is None
    assert "w4" in layer.geometry["walls"]


def test_geo_door_placed_closed() -> None:
    grid = default_grid()
    wall = GeoWall(id="dw", points=[(0.0, 0.0), (200.0, 0.0)])
    layer = layer_with_geometry(walls={"dw": wall})
    with temporary_edit_depth():
        op = add_opening_on_wall(layer, "dw", kind="door", grid=grid, click_xy=(100.0, 0.0))
    assert op is not None
    assert op.state == "closed"
    assert op.door is not None
    assert op.door.angle_deg == 0.0


def _viewport_mouse_move(view: HexMapView, scene_x: float, scene_y: float) -> None:
    vp = view._view.viewport()
    local = view._view.mapFromScene(QPointF(scene_x, scene_y))
    ev = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(local),
        QPointF(local),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    view.eventFilter(vp, ev)


def test_snap_quantizes_so_subquantum_jitter_undos() -> None:
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
    from phoenix_command.gui.widgets.geo_tools import snap_geo_point

    _ = QApplication.instance() or QApplication([])
    grid = default_grid()
    wall = _wall_4m(grid)
    layer = layer_with_geometry(walls={"w4": wall})
    view = HexMapView()
    ms = MapState(grid=grid, layers=[layer], active_layer_id="ground")
    view.set_map_state(ms)
    view.set_editable(True)
    view._set_category(view._category.OBJECTS)
    view._set_mode(EditMode.GEO_WALL)
    x, y = axial_to_pixel(2, 2, grid)
    sx, sy = snap_geo_point(x - 12.0, y - 6.0, layer, grid)
    assert abs(sx * 100.0 - round(sx * 100.0)) < 1e-6
    assert abs(sy * 100.0 - round(sy * 100.0)) < 1e-6
    view._geo_wall_click(x - 12.0, y - 6.0, shift=False)
    view._geo_wall_click(x + 12.0, y + 6.0, shift=False)
    view._finish_geo_wall()
    live = view.get_map_state().get_active_layer()
    assert live is not None
    wid = next(k for k in live.geometry["walls"] if k != "w4")
    placed = live.geometry["walls"][wid]
    placed.points = [(px + 0.001, py - 0.001) for px, py in placed.points]
    assert view._undo_geo()
    assert wid not in (live.geometry.get("walls") or {})
    view.deleteLater()


def test_hover_does_not_rebuild_scene() -> None:
    _ = QApplication.instance() or QApplication([])
    view = HexMapView()
    grid = default_grid()
    wall = _wall_4m(grid)
    layer = layer_with_geometry(walls={"w4": wall})
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="ground"))
    view.set_editable(True)
    view._set_category(view._category.OBJECTS)
    view._set_mode(EditMode.GEO_EDIT)
    calls = {"n": 0}
    orig = view._rebuild_scene

    def wrapped():
        calls["n"] += 1
        return orig()

    view._rebuild_scene = wrapped  # type: ignore[method-assign]
    for i in range(8):
        _viewport_mouse_move(view, 20.0 + i, 40.0)
    assert calls["n"] == 0
    view.deleteLater()
