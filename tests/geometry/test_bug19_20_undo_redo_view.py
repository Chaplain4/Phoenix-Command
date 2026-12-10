"""BUG-19/20 HexMapView: atomic status + redo other-layer refuse."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.edit_history import layer_edit, layers_edit
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import LayerStair, MapState, WallSegment
from tests.geometry.builders import default_grid, layer_with_geometry


def test_redo_other_layer_status_message():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    a = layer_with_geometry(layer_id="A")
    a.name = "Alpha"
    b = layer_with_geometry(layer_id="B")
    b.name = "Beta"
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[a, b], active_layer_id="A"))
    msgs: list[str] = []
    view.status_message.connect(msgs.append)
    with layer_edit(view._edit_history, b, view._map_token(), "wall B"):
        b.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    assert view._undo_geo() is False
    assert any("switch to layer" in m for m in msgs)
    view._scene.map_state.active_layer_id = "B"
    msgs.clear()
    assert view._undo_geo() is True
    view._scene.map_state.active_layer_id = "A"
    msgs.clear()
    assert view._redo_geo() is False
    assert any("switch to layer" in m and "Redo" in m for m in msgs)
    view.deleteLater()


def test_stairs_atomic_conflict_status_via_view():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[a, b], active_layer_id="A"))
    msgs: list[str] = []
    view.status_message.connect(msgs.append)
    with layers_edit(view._edit_history, [a, b], view._map_token(), "stair"):
        a.stairs["1,1"] = LayerStair(target_layer_id="B")
        b.stairs["1,1"] = LayerStair(target_layer_id="A")
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    assert view._undo_geo() is True
    assert "1,1" in a.stairs and "1,1" in b.stairs
    assert any("nothing restored" in m and "conflict" in m for m in msgs)
    view.deleteLater()
