"""Unit tests for unified EditHistory (no GUI)."""

from __future__ import annotations

import pytest

from phoenix_command.gui.widgets.edit_history import (
    EditHistory,
    apply_redo,
    apply_undo,
    canonical_value,
    layer_edit,
    layers_edit,
    require_layer_edit,
    snapshot_layer_dicts,
    values_equal,
)
from phoenix_command.session.domains.map_state import (
    WallSegment,
)
from tests.geometry.builders import layer_with_geometry


def test_empty_diff_not_pushed():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    with layer_edit(h, layer, "tok", "noop"):
        pass
    assert len(h) == 0


def test_exception_rolls_back_and_does_not_push():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    start = snapshot_layer_dicts(layer)
    with pytest.raises(RuntimeError, match="boom"):
        with layer_edit(h, layer, "tok", "bad"):
            layer.walls.pop("0,0:0", None)
            raise RuntimeError("boom")
    assert len(h) == 0
    assert values_equal(snapshot_layer_dicts(layer), start)


def test_conflict_skip_on_undo():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    with layer_edit(h, layer, "tok", "erase"):
        layer.walls.pop("0,0:0", None)
    layer.walls["0,0:0"] = WallSegment(material="wall_brick")
    entry = h._undo.pop()
    r, s = apply_undo(layer, entry.edits[0])
    assert r == 0 and s == 1
    assert layer.walls["0,0:0"].material == "wall_brick"


def test_canonical_roundtrip_undo_no_skip():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block", thickness=8.0)
    with layer_edit(h, layer, "tok", "erase"):
        layer.walls.pop("0,0:0", None)
    # Round-trip serialize of "after" empty state already matched; restore then
    # re-serialize current before undo compare path.
    entry = h._undo[-1]
    r, s = apply_undo(layer, entry.edits[0])
    assert r == 1 and s == 0
    assert "0,0:0" in layer.walls
    # identity after round-trip dict
    d = layer.walls["0,0:0"].to_dict()
    assert values_equal(canonical_value(d), canonical_value(WallSegment.from_dict(d).to_dict()))


def test_push_clears_redo_and_redo_conflict_aware():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    with layer_edit(h, layer, "tok", "add"):
        layer.walls["1,1:0"] = WallSegment(material="wall_cinder_block")
    entry = h._undo.pop()
    apply_undo(layer, entry.edits[0])
    h._redo.append(entry)
    # conflicting redo target
    layer.walls["1,1:0"] = WallSegment(material="wall_brick")
    r, s = apply_redo(layer, h._redo[-1].edits[0])
    assert r == 0 and s == 1
    # new edit clears redo via push
    with layer_edit(h, layer, "tok", "other"):
        layer.walls["2,2:0"] = WallSegment(material="wall_cinder_block")
    assert h._redo == [] or len(h._redo) == 0


def test_stairs_batch_atomic():
    from phoenix_command.gui.widgets.edit_history import DIR_UNDO, apply_entry
    from phoenix_command.session.domains.map_state import LayerStair

    h = EditHistory()
    a = layer_with_geometry(layer_id="A")
    b = layer_with_geometry(layer_id="B")
    with layers_edit(h, [a, b], "tok", "stair"):
        a.stairs["0,0"] = LayerStair(target_layer_id="B")
        b.stairs["0,0"] = LayerStair(target_layer_id="A")
    assert len(h) == 1
    assert h._undo[0].atomic is True
    assert len(h._undo[0].edits) == 2
    entry = h.pop_undo()
    ra, sk = apply_entry(entry, {"A": a, "B": b}.get, direction=DIR_UNDO)
    assert ra == 2 and sk == 0
    assert "0,0" not in a.stairs and "0,0" not in b.stairs


def test_require_layer_edit_outside_raises():
    with pytest.raises(RuntimeError):
        require_layer_edit(action="test")


def test_limit_50():
    h = EditHistory(limit=50)
    layer = layer_with_geometry(layer_id="L")
    for i in range(60):
        with layer_edit(h, layer, "tok", f"e{i}"):
            layer.walls[f"{i},0:0"] = WallSegment(material="wall_cinder_block")
    assert len(h) == 50
