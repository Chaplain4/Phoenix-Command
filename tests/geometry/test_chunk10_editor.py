"""Chunk 10 editor: split/drag meters, door closed, hover without rebuild."""

from __future__ import annotations

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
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
from tests.geometry.edit_test_helpers import geo_edit_view, temporary_edit_depth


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


def _viewport_mouse(
    view: HexMapView,
    kind: str,
    scene_x: float,
    scene_y: float,
    *,
    held: bool = False,
) -> None:
    vp = view._view.viewport()
    local = view._view.mapFromScene(QPointF(scene_x, scene_y))
    typ = {
        "press": QEvent.Type.MouseButtonPress,
        "move": QEvent.Type.MouseMove,
        "release": QEvent.Type.MouseButtonRelease,
    }[kind]
    btn = Qt.MouseButton.LeftButton if kind != "move" else Qt.MouseButton.NoButton
    buttons = Qt.MouseButton.LeftButton if held else Qt.MouseButton.NoButton
    ev = QMouseEvent(
        typ,
        QPointF(local),
        QPointF(local),
        btn,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    view.eventFilter(vp, ev)


def _viewport_mouse_move(view: HexMapView, scene_x: float, scene_y: float) -> None:
    _viewport_mouse(view, "move", scene_x, scene_y, held=False)


def _key(view: HexMapView, key: int, *, ctrl: bool = False) -> None:
    mods = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
    view.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, key, mods)
    )


def _live_hover_count(view: HexMapView) -> int:
    return sum(
        1
        for it in view._geo_hover_items
        if (not sip.isdeleted(it)) and it.scene() is view._scene
    )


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
    view, _ms = geo_edit_view()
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


def test_hover_survives_vertex_drag_and_second_drag_moves() -> None:
    view, _ms = geo_edit_view()
    live = view.get_map_state().get_active_layer().geometry["walls"]["w4"]
    mpp = meters_per_px(view.get_map_state().grid)
    ex, ey = live.points[1]
    errs: list[str] = []
    try:
        _viewport_mouse_move(view, ex - 30, ey + 3)
        _viewport_mouse_move(view, ex, ey)
        assert _live_hover_count(view) >= 1
        _viewport_mouse(view, "press", ex, ey, held=True)
        _viewport_mouse(view, "move", ex + 0.5 / mpp, ey, held=True)
        _viewport_mouse(view, "move", ex + 1.0 / mpp, ey, held=True)
        _viewport_mouse(view, "release", ex + 1.0 / mpp, ey, held=False)
        live = view.get_map_state().get_active_layer().geometry["walls"]["w4"]
        _viewport_mouse_move(view, live.points[1][0] - 40, live.points[1][1] + 5)
        assert _live_hover_count(view) >= 1
        ex2, ey2 = live.points[1]
        _viewport_mouse(view, "press", ex2, ey2, held=True)
        _viewport_mouse(view, "move", ex2 + 0.5 / mpp, ey2, held=True)
        _viewport_mouse(view, "move", ex2 + 1.0 / mpp, ey2, held=True)
        _viewport_mouse(view, "release", ex2 + 1.0 / mpp, ey2, held=False)
        live = view.get_map_state().get_active_layer().geometry["walls"]["w4"]
        assert abs(live.points[1][0] - ex2) > 1.0
        _viewport_mouse_move(view, live.points[1][0] - 20, live.points[1][1])
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001 — assert empty below
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_undo_redo_then_hover_alive() -> None:
    view, _ms = geo_edit_view()
    live = view.get_map_state().get_active_layer().geometry["walls"]["w4"]
    mpp = meters_per_px(view.get_map_state().grid)
    ex, ey = live.points[1]
    errs: list[str] = []
    try:
        _viewport_mouse(view, "press", ex, ey, held=True)
        _viewport_mouse(view, "move", ex + 1.0 / mpp, ey, held=True)
        _viewport_mouse(view, "release", ex + 1.0 / mpp, ey, held=False)
        _key(view, Qt.Key.Key_Z, ctrl=True)
        _viewport_mouse_move(view, ex - 10, ey)
        assert _live_hover_count(view) >= 1
        _key(view, Qt.Key.Key_Y, ctrl=True)
        _viewport_mouse_move(view, ex - 15, ey + 2)
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_geo_door_click_then_hover_alive() -> None:
    view, _ms = geo_edit_view(
        GeoWall(id="dw", points=[(0.0, 0.0), (200.0, 0.0)])
    )
    errs: list[str] = []
    try:
        view._set_mode(EditMode.GEO_DOOR)
        _viewport_mouse(view, "press", 100.0, 0.0, held=True)
        _viewport_mouse(view, "release", 100.0, 0.0, held=False)
        _viewport_mouse_move(view, 110.0, 5.0)
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_geo_poly_enter_then_hover_alive() -> None:
    view, _ms = geo_edit_view()
    errs: list[str] = []
    try:
        view._set_mode(EditMode.GEO_POLY)
        for x, y in ((20.0, 20.0), (80.0, 20.0), (50.0, 70.0)):
            _viewport_mouse(view, "press", x, y, held=True)
            _viewport_mouse(view, "release", x, y, held=False)
        _key(view, Qt.Key.Key_Return)
        _viewport_mouse_move(view, 40.0, 40.0)
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_geo_preset_click_then_hover_alive() -> None:
    view, _ms = geo_edit_view()
    errs: list[str] = []
    try:
        view._set_mode(EditMode.GEO_PRESET)
        _viewport_mouse(view, "press", 120.0, 80.0, held=True)
        _viewport_mouse(view, "release", 120.0, 80.0, held=False)
        _viewport_mouse_move(view, 130.0, 85.0)
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_set_map_state_rebuild_then_hover_alive() -> None:
    view, ms = geo_edit_view()
    errs: list[str] = []
    try:
        _viewport_mouse_move(view, 30.0, 40.0)
        assert _live_hover_count(view) >= 1
        view.set_map_state(ms)
        view._set_mode(EditMode.GEO_EDIT)
        _viewport_mouse_move(view, 35.0, 42.0)
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_mode_door_to_edit_after_rebuild_hover_alive() -> None:
    view, _ms = geo_edit_view()
    live = view.get_map_state().get_active_layer().geometry["walls"]["w4"]
    mpp = meters_per_px(view.get_map_state().grid)
    ex, ey = live.points[1]
    errs: list[str] = []
    try:
        _viewport_mouse(view, "press", ex, ey, held=True)
        _viewport_mouse(view, "move", ex + 1.0 / mpp, ey, held=True)
        _viewport_mouse(view, "release", ex + 1.0 / mpp, ey, held=False)
        view._set_mode(EditMode.GEO_DOOR)
        view._set_mode(EditMode.GEO_EDIT)
        _viewport_mouse_move(view, ex - 20, ey + 4)
        assert _live_hover_count(view) >= 1
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()


def test_select_after_hover_rebuild_has_no_live_hover() -> None:
    view, ms = geo_edit_view()
    errs: list[str] = []
    try:
        _viewport_mouse_move(view, 25.0, 40.0)
        assert _live_hover_count(view) >= 1
        view._set_mode(EditMode.SELECT)
        view.set_map_state(ms)
        assert _live_hover_count(view) == 0
    except Exception as exc:  # noqa: BLE001
        errs.append(repr(exc))
    assert errs == []
    view.deleteLater()
