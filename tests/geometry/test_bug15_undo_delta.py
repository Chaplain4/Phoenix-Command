"""BUG-15: eraser undo merges removed delta; later legacy edits survive."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import (
    HexCondition,
    LayerStair,
    MapState,
    Obstacle,
    WallSegment,
)
from tests.geometry.builders import default_grid, layer_with_geometry


def test_undo_erase_preserves_later_legacy_wall():
    """(a) erase → add wall key → undo restores erased, keeps new wall."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert "0,0:0" not in layer.walls
    assert len(view._geo_undo_stack) == 1
    assert view._geo_undo_stack[-1].edits[0].changes

    layer.walls["7,7:0"] = WallSegment(material="wall_cinder_block")
    assert view._undo_geo() is True
    assert "0,0:0" in layer.walls
    assert "7,7:0" in layer.walls
    view.deleteLater()


def test_undo_erase_preserves_later_obstacles_stairs_conditions():
    """(b) same for obstacles / stairs / conditions."""
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    layer.obstacles["0,0"] = Obstacle(material="common_furniture")
    layer.stairs["0,0"] = LayerStair(target_layer_id="other")
    layer.conditions["0,0"] = HexCondition(visibility=["SMOKE"])
    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    view._erase_objects_rect(0, 0, 0, 0)
    assert "0,0" not in layer.obstacles
    assert "0,0" not in layer.stairs
    assert "0,0" not in layer.conditions

    layer.obstacles["3,3"] = Obstacle(material="common_furniture")
    layer.stairs["3,3"] = LayerStair(target_layer_id="other")
    layer.conditions["3,3"] = HexCondition(tags=["wet"])
    assert view._undo_geo() is True
    assert "0,0" in layer.obstacles
    assert "0,0" in layer.stairs
    assert "0,0" in layer.conditions
    assert "3,3" in layer.obstacles
    assert "3,3" in layer.stairs
    assert "3,3" in layer.conditions
    view.deleteLater()
