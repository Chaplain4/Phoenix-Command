"""BUG-19/20: atomic HistoryEntry + unified undo/redo stack API."""

from __future__ import annotations

from phoenix_command.gui.widgets.edit_history import (
    DIR_REDO,
    DIR_UNDO,
    EditHistory,
    HistoryEntry,
    KeyChange,
    LayerEdit,
    apply_entry,
    layer_edit,
    layers_edit,
)
from phoenix_command.session.domains.map_state import LayerStair, WallSegment
from tests.geometry.builders import layer_with_geometry


def test_stairs_batch_atomic_on_conflict_undo():
    h = EditHistory()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    with layers_edit(h, [a, b], "tok", "stair"):
        a.stairs["0,0"] = LayerStair(target_layer_id="B")
        b.stairs["0,0"] = LayerStair(target_layer_id="A")
    assert len(h) == 1
    assert h._undo[0].atomic is True
    b.stairs["0,0"] = LayerStair(target_layer_id="FOREIGN")
    entry = h.pop_undo()
    r, s = apply_entry(entry, {"A": a, "B": b}.get, direction=DIR_UNDO)
    assert r == 0 and s >= 1
    assert "0,0" in a.stairs and "0,0" in b.stairs
    assert b.stairs["0,0"].target_layer_id == "FOREIGN"


def test_stairs_batch_atomic_on_conflict_redo():
    h = EditHistory()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    with layers_edit(h, [a, b], "tok", "stair"):
        a.stairs["0,0"] = LayerStair(target_layer_id="B")
        b.stairs["0,0"] = LayerStair(target_layer_id="A")
    entry = h.pop_undo()
    apply_entry(entry, {"A": a, "B": b}.get, direction=DIR_UNDO)
    h.push_redo(entry)
    assert "0,0" not in a.stairs and "0,0" not in b.stairs
    a.stairs["0,0"] = LayerStair(target_layer_id="X")
    r, s = apply_entry(entry, {"A": a, "B": b}.get, direction=DIR_REDO)
    assert r == 0 and s >= 1
    assert "0,0" not in b.stairs
    assert a.stairs["0,0"].target_layer_id == "X"


def test_atomic_missing_layer_refuses_all():
    h = EditHistory()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    with layers_edit(h, [a, b], "tok", "stair"):
        a.stairs["0,0"] = LayerStair(target_layer_id="B")
        b.stairs["0,0"] = LayerStair(target_layer_id="A")
    entry = h.pop_undo()
    r, s = apply_entry(entry, {"A": a}.get, direction=DIR_UNDO)
    assert r == 0 and s >= 1
    assert "0,0" in a.stairs


def test_redo_limit_50():
    h = EditHistory(limit=50)
    for i in range(60):
        edit = LayerEdit(
            layer_id="L",
            map_token="tok",
            label=f"r{i}",
            changes={
                "walls": {
                    f"{i},0:0": KeyChange(
                        before=None,
                        after=WallSegment(material="wall_cinder_block").to_dict(),
                    )
                }
            },
        )
        h.push_redo(HistoryEntry(edits=[edit], label=f"r{i}", atomic=False))
    assert len(h._redo) == 50


def test_non_atomic_still_partial_skip():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    with layer_edit(h, layer, "tok", "add2"):
        layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
        layer.walls["1,0:0"] = WallSegment(material="wall_cinder_block")
    layer.walls["0,0:0"] = WallSegment(material="wall_brick")
    entry = h.pop_undo()
    assert entry.atomic is False
    r, s = apply_entry(entry, {"L": layer}.get, direction=DIR_UNDO)
    assert r == 1 and s == 1
    assert "0,0:0" in layer.walls
    assert "1,0:0" not in layer.walls
