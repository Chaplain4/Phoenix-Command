"""S6 / 3.8: each map tool via real LMB → undo → redo → save/load → undo."""

from __future__ import annotations

from pathlib import Path

import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.utils.hex_geometry import axial_to_pixel, offset_to_axial
from phoenix_command.gui.widgets.edit_history import (
    layer_edit,
    snapshot_layer_dicts,
    values_equal,
)
from phoenix_command.gui.widgets.geo_tools import GeoWallDraft, commit_wall_draft
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import (
    LayerStair,
    MapState,
    TerrainTile,
    WallSegment,
    hex_wall_key,
)
from phoenix_command.session.persistence import load_map_file, save_map_file
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])


def _cell(grid, c: int, r: int) -> tuple[float, float]:
    x, y = axial_to_pixel(*offset_to_axial(c, r, grid), grid)
    return x + grid.size * 0.8, y


def _mk_view() -> HexMapView:
    L = layer_with_geometry(layer_id="L")
    L.name = "Ground"
    L2 = layer_with_geometry(layer_id="L2")
    L2.name = "Upper"
    ms = MapState(grid=default_grid(), layers=[L, L2], active_layer_id="L")
    v = HexMapView()
    v.set_map_state(ms)
    return v


def _snap_active(v: HexMapView) -> dict:
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    return snapshot_layer_dicts(layer)


def _ctrl_z(v: HexMapView) -> None:
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Z,
            Qt.KeyboardModifier.ControlModifier,
        )
    )


def _ctrl_y(v: HexMapView) -> None:
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Y,
            Qt.KeyboardModifier.ControlModifier,
        )
    )


def _enter(v: HexMapView) -> None:
    v.keyPressEvent(
        QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.NoModifier,
        )
    )


def _rubber(v: HexMapView, mode: EditMode, style: str, cols: list[int], row: int = 2) -> None:
    grid = v._scene.map_state.grid
    v._mode = mode
    v._placement_style = style
    x, y = _cell(grid, cols[0], row)
    v._on_lmb_press(x, y)
    for c in cols[1:]:
        x, y = _cell(grid, c, row)
        v._on_lmb_move(x, y)
    v._on_lmb_release()


def _paint(v: HexMapView, mode: EditMode, cols: list[int], row: int = 2) -> None:
    grid = v._scene.map_state.grid
    v._mode = mode
    v._placement_style = "edge"
    x, y = _cell(grid, cols[0], row)
    v._on_lmb_press(x, y)
    for c in cols[1:]:
        x, y = _cell(grid, c, row)
        v._on_lmb_move(x, y)
    v._on_lmb_release()


def _roundtrip_active_equals(v: HexMapView, expected: dict, tmp_path: Path) -> None:
    path = tmp_path / "tool_cycle.json"
    save_map_file(path, v.get_map_state(), v.get_token_state())
    loaded, _, _ = load_map_file(path)
    layer = loaded.get_active_layer()
    assert layer is not None
    assert values_equal(snapshot_layer_dicts(layer), expected)


def _assert_history_cycle(v: HexMapView, baseline: dict, tmp_path: Path) -> None:
    post = _snap_active(v)
    assert not values_equal(post, baseline)
    rev_after = v._edit_history.revision
    assert rev_after > 0

    _ctrl_z(v)
    assert values_equal(_snap_active(v), baseline)

    _ctrl_y(v)
    assert values_equal(_snap_active(v), post)

    _roundtrip_active_equals(v, post, tmp_path)

    _ctrl_z(v)
    assert values_equal(_snap_active(v), baseline)


def _seed_geo_wall_on_active(v: HexMapView) -> tuple[float, float]:
    """Commit a short geo wall; return mid-segment click for GEO_OPENING."""
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    grid = v._scene.map_state.grid
    x0, y0 = _cell(grid, 2, 2)
    x1, y1 = _cell(grid, 5, 2)
    draft = GeoWallDraft()
    draft.add_point(x0, y0)
    draft.add_point(x1, y1)
    with layer_edit(v._edit_history, layer, v._map_token(), "seed geo wall"):
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    # Clear seed history so the tool under test owns the next undo step.
    v._reset_geo_undo()
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def _seed_eraser_targets(v: HexMapView) -> None:
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    grid = v._scene.map_state.grid
    q, r = offset_to_axial(3, 2, grid)
    with layer_edit(v._edit_history, layer, v._map_token(), "seed erase"):
        layer.walls[hex_wall_key(q, r)] = WallSegment(material="wall_cinder_block")
        layer.walls[f"{q},{r}:0"] = WallSegment(material="wall_cinder_block")
        cx, cy = axial_to_pixel(q, r, grid)
        draft = GeoWallDraft()
        draft.add_point(cx - 20.0, cy)
        draft.add_point(cx + 20.0, cy)
        commit_wall_draft(layer, draft)
    v._reset_geo_undo()


def _seed_terrain(v: HexMapView) -> None:
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    grid = v._scene.map_state.grid
    with layer_edit(v._edit_history, layer, v._map_token(), "seed terrain"):
        for c in (2, 3, 4):
            q, r = offset_to_axial(c, 2, grid)
            layer.terrain[f"{q},{r}"] = TerrainTile(
                terrain_type="road", movement_cost=1, color="#aaaaaa"
            )
    v._reset_geo_undo()


class _StubStairDialog:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def exec(self) -> bool:
        return True

    def get_stair(self) -> LayerStair:
        return LayerStair(target_layer_id="L2", label="ladder")


def _apply_eraser(v: HexMapView) -> dict:
    _seed_eraser_targets(v)
    baseline = _snap_active(v)
    _rubber(v, EditMode.ERASER, "edge", [3, 4], row=2)
    return baseline


def _apply_geo_wall(v: HexMapView) -> None:
    grid = v._scene.map_state.grid
    v._mode = EditMode.GEO_WALL
    v._on_lmb_press(*_cell(grid, 2, 2))
    v._on_lmb_press(*_cell(grid, 5, 2))
    v._on_lmb_press(*_cell(grid, 5, 4))
    _enter(v)


def _apply_geo_body(v: HexMapView) -> None:
    _rubber(v, EditMode.GEO_BODY, "edge", [2, 5], row=2)


def _apply_geo_open(v: HexMapView) -> dict:
    mx, my = _seed_geo_wall_on_active(v)
    baseline = _snap_active(v)
    v._mode = EditMode.GEO_OPENING
    v._on_lmb_press(mx, my)
    return baseline


def _apply_wall_edge(v: HexMapView) -> None:
    _paint(v, EditMode.WALL, [2, 3, 4])


def _apply_wall_hex(v: HexMapView) -> None:
    _rubber(v, EditMode.WALL, "hex", [2, 3, 4])


def _apply_window(v: HexMapView) -> None:
    _paint(v, EditMode.WINDOW, [2, 3, 4])


def _apply_door(v: HexMapView) -> None:
    _paint(v, EditMode.DOOR, [2, 3, 4])


def _apply_obstacle(v: HexMapView) -> None:
    _rubber(v, EditMode.OBSTACLE, "edge", [2, 3, 4])


def _apply_condition(v: HexMapView) -> None:
    v._condition_visibility = "SMOKE"
    _rubber(v, EditMode.CONDITION, "edge", [2, 3, 4])


def _apply_terrain(v: HexMapView) -> None:
    v._terrain_preset = next(k for k in TERRAIN_PRESETS if k != "open")
    _rubber(v, EditMode.TERRAIN, "edge", [2, 3, 4])


def _apply_terrain_eraser(v: HexMapView) -> dict:
    _seed_terrain(v)
    baseline = _snap_active(v)
    _rubber(v, EditMode.TERRAIN_ERASER, "edge", [2, 3, 4])
    return baseline


def _apply_stair(v: HexMapView, monkeypatch: pytest.MonkeyPatch) -> None:
    import phoenix_command.gui.widgets.hex_map_view as hmv

    monkeypatch.setattr(hmv, "StairDialog", _StubStairDialog)
    grid = v._scene.map_state.grid
    v._mode = EditMode.STAIR
    v._on_lmb_press(*_cell(grid, 3, 2))


_HISTORY_TOOLS = {
    "eraser": _apply_eraser,
    "geo_wall": _apply_geo_wall,
    "geo_body": _apply_geo_body,
    "geo_open": _apply_geo_open,
    "wall_edge": _apply_wall_edge,
    "wall_hex": _apply_wall_hex,
    "window": _apply_window,
    "door": _apply_door,
    "obstacle": _apply_obstacle,
    "condition": _apply_condition,
    "terrain": _apply_terrain,
    "terrain_eraser": _apply_terrain_eraser,
}


@pytest.mark.parametrize("tool", list(_HISTORY_TOOLS.keys()))
def test_tool_edit_undo_redo_save_load(tool: str, tmp_path: Path):
    v = _mk_view()
    try:
        baseline = _snap_active(v)
        maybe_seeded = _HISTORY_TOOLS[tool](v)
        if isinstance(maybe_seeded, dict):
            baseline = maybe_seeded
        assert v.interaction.is_idle
        _assert_history_cycle(v, baseline, tmp_path)
    finally:
        v.deleteLater()


def test_tool_edit_stair_undo_redo_save_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    v = _mk_view()
    try:
        baseline = _snap_active(v)
        _apply_stair(v, monkeypatch)
        assert v.interaction.is_idle
        layer = v.get_map_state().get_active_layer()
        assert layer is not None
        assert any(s.target_layer_id == "L2" for s in layer.stairs.values())
        _assert_history_cycle(v, baseline, tmp_path)
    finally:
        v.deleteLater()


def _annotate_b64(v: HexMapView) -> str:
    layer = v.get_map_state().get_active_layer()
    assert layer is not None
    return layer.annotations_b64 or ""


def _roundtrip_annotations(v: HexMapView, expected_b64: str, tmp_path: Path) -> None:
    path = tmp_path / "annotate_cycle.json"
    save_map_file(path, v.get_map_state(), v.get_token_state())
    loaded, _, _ = load_map_file(path)
    layer = loaded.get_active_layer()
    assert layer is not None
    assert (layer.annotations_b64 or "") == expected_b64


def test_tool_annotate_brush_save_load_no_history_undo(tmp_path: Path):
    """Annotate writes outside EditHistory — lock current contract (no Ctrl+Z revert)."""
    v = _mk_view()
    try:
        before = _annotate_b64(v)
        grid = v._scene.map_state.grid
        v._mode = EditMode.ANNOTATE_BRUSH
        v._on_lmb_press(*_cell(grid, 1, 1))
        v._on_lmb_move(*_cell(grid, 3, 3))
        v._on_lmb_release()
        after = _annotate_b64(v)
        assert after != before
        h0 = len(v._edit_history)
        rev0 = v._edit_history.revision
        _roundtrip_annotations(v, after, tmp_path)
        _ctrl_z(v)
        _ctrl_y(v)
        assert _annotate_b64(v) == after
        assert len(v._edit_history) == h0
        assert v._edit_history.revision == rev0
    finally:
        v.deleteLater()


def test_tool_annotate_eraser_save_load_no_history_undo(tmp_path: Path):
    v = _mk_view()
    try:
        grid = v._scene.map_state.grid
        v._mode = EditMode.ANNOTATE_BRUSH
        v._on_lmb_press(*_cell(grid, 1, 1))
        v._on_lmb_move(*_cell(grid, 4, 4))
        v._on_lmb_release()
        painted = _annotate_b64(v)
        assert painted

        v._mode = EditMode.ANNOTATE_ERASER
        v._on_lmb_press(*_cell(grid, 1, 1))
        v._on_lmb_move(*_cell(grid, 4, 4))
        v._on_lmb_release()
        erased = _annotate_b64(v)
        assert erased != painted

        h0 = len(v._edit_history)
        rev0 = v._edit_history.revision
        _roundtrip_annotations(v, erased, tmp_path)
        _ctrl_z(v)
        _ctrl_y(v)
        assert _annotate_b64(v) == erased
        assert len(v._edit_history) == h0
        assert v._edit_history.revision == rev0
    finally:
        v.deleteLater()
