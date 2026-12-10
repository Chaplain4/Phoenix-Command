"""BUG-14: geo undo scoped to layer + map; reset on MapState replace."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.geo_tools import snapshot_layer_edit
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import MapState, WallSegment, hex_wall_key
from tests.geometry.builders import default_grid, layer_with_geometry


def test_undo_after_set_map_state_does_not_clobber_new_map():
    """(a) erase on A then set_map_state(B): undo is False and B unchanged."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer_a = layer_with_geometry(layer_id="qa-ground-layer")
    layer_a.walls[hex_wall_key(0, 0)] = WallSegment(material="wall_cinder_block")
    layer_a.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    map_a = MapState(grid=grid, layers=[layer_a], active_layer_id="qa-ground-layer")

    layer_b = layer_with_geometry(layer_id="qa-ground-layer")
    layer_b.walls["5,5:0"] = WallSegment(material="wall_cinder_block")
    layer_b.walls["5,5:1"] = WallSegment(material="wall_cinder_block")
    layer_b.walls["6,6:2"] = WallSegment(material="wall_cinder_block")
    map_b = MapState(grid=grid, layers=[layer_b], active_layer_id="qa-ground-layer")
    before_b = snapshot_layer_edit(layer_b)

    view = HexMapView()
    view.set_map_state(map_a)
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert len(view._geo_undo_stack) == 1

    view.set_map_state(map_b)
    assert len(view._geo_undo_stack) == 0
    assert view._undo_geo() is False
    active = view.get_map_state().get_active_layer()
    assert set(snapshot_layer_edit(active)["walls"].keys()) == set(before_b["walls"].keys())
    view.deleteLater()


def test_undo_refuses_other_active_layer_then_restores_original():
    """(b) erase C, switch to D: undo False; switch back to C: undo restores."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer_c = layer_with_geometry(layer_id="C")
    layer_c.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    layer_d = layer_with_geometry(layer_id="D")
    layer_d.walls["9,9:0"] = WallSegment(material="wall_cinder_block")
    ms = MapState(grid=grid, layers=[layer_c, layer_d], active_layer_id="C")
    before_c_keys = set(snapshot_layer_edit(layer_c)["walls"].keys())
    before_d_keys = set(snapshot_layer_edit(layer_d)["walls"].keys())

    view = HexMapView()
    view.set_map_state(ms)
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert "0,0:0" not in layer_c.walls
    assert len(view._geo_undo_stack) == 1

    ms.active_layer_id = "D"
    assert view._undo_geo() is False
    assert len(view._geo_undo_stack) == 1
    assert set(snapshot_layer_edit(layer_d)["walls"].keys()) == before_d_keys
    assert "0,0:0" not in layer_c.walls

    ms.active_layer_id = "C"
    assert view._undo_geo() is True
    assert set(snapshot_layer_edit(layer_c)["walls"].keys()) == before_c_keys
    assert "0,0:0" in layer_c.walls
    view.deleteLater()


def test_new_map_and_reload_clear_undo_stack():
    """(c) erase then new_map / set_map_state clears undo stack."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert len(view._geo_undo_stack) == 1

    view.new_map()
    assert len(view._geo_undo_stack) == 0

    layer2 = layer_with_geometry(layer_id="L")
    layer2.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view.set_map_state(MapState(grid=grid, layers=[layer2], active_layer_id="L"))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert len(view._geo_undo_stack) == 1

    layer3 = layer_with_geometry(layer_id="L")
    view.set_map_state(MapState(grid=grid, layers=[layer3], active_layer_id="L"))
    assert len(view._geo_undo_stack) == 0
    view.deleteLater()


def test_apply_remote_set_map_state_same_layer_id_clears_stack():
    """(d) set_map_state with same layer.id (remote/load path) clears stack."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="qa-ground-layer")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(
        MapState(grid=grid, layers=[layer], active_layer_id="qa-ground-layer")
    )
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert len(view._geo_undo_stack) == 1

    remote_layer = layer_with_geometry(layer_id="qa-ground-layer")
    remote_layer.walls["2,2:0"] = WallSegment(material="wall_cinder_block")
    remote_keys = set(snapshot_layer_edit(remote_layer)["walls"].keys())
    view.set_map_state(
        MapState(
            grid=grid,
            layers=[remote_layer],
            active_layer_id="qa-ground-layer",
        )
    )
    assert len(view._geo_undo_stack) == 0
    assert view._undo_geo() is False
    assert set(snapshot_layer_edit(remote_layer)["walls"].keys()) == remote_keys
    view.deleteLater()
