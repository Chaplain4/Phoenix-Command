"""D1–D4: second undo/redo drops conflicting atomic entry by identity."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.gui.widgets.edit_history import layers_edit
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.session.domains.map_state import LayerStair, MapState, Obstacle
from tests.geometry.builders import default_grid, layer_with_geometry

_APP = QApplication.instance() or QApplication([])
_VIEWS: list = []


def _stair_view():
    grid = default_grid()
    a = layer_with_geometry(layer_id="A")
    a.name = "A"
    b = layer_with_geometry(layer_id="B")
    b.name = "B"
    view = HexMapView()
    _VIEWS.append(view)
    view.set_map_state(MapState(grid=grid, layers=[a, b], active_layer_id="A"))
    msgs: list[str] = []
    view.status_message.connect(msgs.append)
    view._msgs = msgs
    with layers_edit(view._edit_history, [a, b], view._map_token(), "stair"):
        a.stairs["1,1"] = LayerStair(target_layer_id="B")
        b.stairs["1,1"] = LayerStair(target_layer_id="A")
    return view, a, b


def test_conflict_second_undo_drops():
    view, a, b = _stair_view()
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    assert view._undo_geo() is True
    assert any("(conflict)" in m for m in view._msgs)
    view._msgs.clear()
    n = len(view._edit_history.undo_entries)
    assert n == 1
    assert view._undo_geo() is True
    assert len(view._edit_history.undo_entries) == 0
    assert len(view._edit_history.redo_entries) == 0
    assert any("dropped conflicting entry" in m for m in view._msgs)


def test_conflict_second_redo_drops():
    view, a, b = _stair_view()
    # Successful undo → redo stack has the stair entry.
    assert view._undo_geo() is True
    assert len(view._edit_history.redo_entries) == 1
    # Corrupt expected redo state on B.
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    view._msgs.clear()
    assert view._redo_geo() is True
    assert any("(conflict)" in m for m in view._msgs)
    view._msgs.clear()
    assert view._redo_geo() is True
    assert len(view._edit_history.redo_entries) == 0
    assert any("dropped conflicting entry" in m for m in view._msgs)


def test_conflict_pending_reset_by_other_op():
    view, a, b = _stair_view()
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    view._undo_geo()  # conflict #1 → pending
    with layers_edit(view._edit_history, [a], view._map_token(), "obs"):
        a.obstacles["0,0"] = Obstacle(material="wall_brick", height=1.0)
    view._msgs.clear()
    assert view._undo_geo() is True  # undoes obs
    view._msgs.clear()
    assert view._undo_geo() is True  # conflict again, not drop
    assert any("(conflict)" in m for m in view._msgs)
    assert not any("dropped" in m for m in view._msgs)


def test_older_entry_reachable_after_drop():
    view, a, b = _stair_view()
    # Reset geometry + history so obs then stair are both recorded.
    view._edit_history.clear()
    a.stairs.clear()
    b.stairs.clear()
    a.obstacles.clear()
    with layers_edit(view._edit_history, [a], view._map_token(), "obs"):
        a.obstacles["3,3"] = Obstacle(material="wall_brick", height=1.0)
    with layers_edit(view._edit_history, [a, b], view._map_token(), "stair"):
        a.stairs["1,1"] = LayerStair(target_layer_id="B")
        b.stairs["1,1"] = LayerStair(target_layer_id="A")
    assert [e.label for e in view._edit_history.undo_entries] == ["obs", "stair"]
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    assert view._undo_geo() is True  # conflict
    assert view._undo_geo() is True  # drop
    assert "3,3" in a.obstacles
    assert view._undo_geo() is True  # undo obs
    assert "3,3" not in a.obstacles


def test_drag_cancel_ctrl_z_does_not_arm_drop():
    view, a, b = _stair_view()
    b.stairs["1,1"] = LayerStair(target_layer_id="FOREIGN")
    view._mode = EditMode.WALL
    view._placement_style = "edge"
    view._begin_paint_gesture("wall")
    assert view._undo_geo() is False
    assert view.interaction.is_idle
    assert view._edit_history._pending_conflict is None
    view._msgs.clear()
    assert view._undo_geo() is True  # first conflict
    assert any("(conflict)" in m for m in view._msgs)
    assert view._edit_history._pending_conflict is not None
