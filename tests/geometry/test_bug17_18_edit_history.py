"""BUG-17/18 + REQUEST acceptance: geo undo delta, conflict skip, gesture."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.edit_history import layer_edit
from phoenix_command.gui.widgets.geo_tools import GeoWallDraft, commit_wall_draft
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState, WallSegment
from tests.geometry.builders import default_grid, layer_with_geometry


def test_bug17_geo_then_legacy_undo_keeps_legacy():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    draft = GeoWallDraft()
    draft.add_point(10.0, 10.0)
    draft.add_point(80.0, 10.0)
    with layer_edit(view._edit_history, layer, view._map_token(), "geo wall"):
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    layer.walls["5,5:0"] = WallSegment(material="wall_cinder_block")
    assert view._undo_geo() is True
    assert wall.id not in (layer.geometry.get("walls") or {})
    assert "5,5:0" in layer.walls
    view.deleteLater()


def test_bug18_same_key_skip_and_status():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    msgs: list[str] = []
    view.status_message.connect(msgs.append)
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    # Force different material string used in catalog
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block", thickness=12.0)
    assert view._undo_geo() is True
    assert float(layer.walls["0,0:0"].thickness) == 12.0
    assert any("skipped" in m for m in msgs)
    view.deleteLater()


def test_gesture_erase_rect_one_history_entry():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    for i in range(10):
        layer.walls[f"{i},0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 9, 0)
    assert len(view._edit_history) == 1
    assert view._undo_geo() is True
    assert all(f"{i},0:0" in layer.walls for i in range(10))
    view.deleteLater()


def test_undo_all_skipped_no_map_changed():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    emits: list[int] = []
    view.map_changed.connect(lambda: emits.append(1))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    emits.clear()
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block", thickness=12.0)
    assert view._undo_geo() is True
    assert emits == []
    view.deleteLater()


def test_undo_restored_emits_map_changed():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    emits: list[int] = []
    view.map_changed.connect(lambda: emits.append(1))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    emits.clear()
    assert view._undo_geo() is True
    assert emits == [1]
    view.deleteLater()


def test_undo_restored_bumps_game_state_revision():
    from phoenix_command.session.game_state import GameState

    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    view = HexMapView()
    view.set_map_state(ms)
    state = GameState(map=ms)
    view.map_changed.connect(lambda: state.bump_revision())
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    r0 = state.revision
    assert view._undo_geo() is True
    assert state.revision > r0
    view.deleteLater()
