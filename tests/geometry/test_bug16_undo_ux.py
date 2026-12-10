"""BUG-16: undo status on refuse; nearest-layer undo; same-map preserve."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState, WallSegment
from tests.geometry.builders import default_grid, layer_with_geometry


def test_undo_refuse_emits_status_keeps_entry():
    """(a) wrong active layer → False, one status_message, stack unchanged."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer_c = layer_with_geometry(layer_id="C")
    layer_c.name = "Ground"
    layer_c.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    layer_d = layer_with_geometry(layer_id="D")
    layer_d.name = "Upper"
    ms = MapState(grid=grid, layers=[layer_c, layer_d], active_layer_id="C")
    view = HexMapView()
    view.set_map_state(ms)
    messages: list[str] = []
    view.status_message.connect(messages.append)
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    before_len = len(view._geo_undo_stack)

    ms.active_layer_id = "D"
    assert view._undo_geo() is False
    assert len(view._geo_undo_stack) == before_len
    assert len(messages) == 1
    assert "Ground" in messages[0] or "C" in messages[0]
    view.deleteLater()


def test_undo_finds_active_layer_under_other_layer_entry():
    """(b) erase D then C; active D undoes D; C entry remains on top."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer_c = layer_with_geometry(layer_id="C")
    layer_c.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    layer_d = layer_with_geometry(layer_id="D")
    layer_d.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    ms = MapState(grid=grid, layers=[layer_c, layer_d], active_layer_id="D")
    view = HexMapView()
    view.set_map_state(ms)
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert "0,0:0" not in layer_d.walls

    ms.active_layer_id = "C"
    view._erase_objects_rect(0, 0, 0, 0)
    assert "0,0:0" not in layer_c.walls
    assert len(view._geo_undo_stack) == 2
    assert view._geo_undo_stack[-1].edits[0].layer_id == "C"

    ms.active_layer_id = "D"
    assert view._undo_geo() is True
    assert "0,0:0" in layer_d.walls
    assert "0,0:0" not in layer_c.walls
    assert len(view._geo_undo_stack) == 1
    assert view._geo_undo_stack[-1].edits[0].layer_id == "C"
    view.deleteLater()


def test_set_map_state_same_object_preserves_undo_stack():
    """(c) Layers… path: set_map_state(same ms) keeps undo stack."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    view = HexMapView()
    view.set_map_state(ms)
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert len(view._geo_undo_stack) == 1

    view.set_map_state(ms)
    assert len(view._geo_undo_stack) == 1
    assert view._undo_geo() is True
    assert "0,0:0" in layer.walls
    view.deleteLater()
