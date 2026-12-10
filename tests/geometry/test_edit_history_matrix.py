"""Pair matrix: edit A then B then undo → B undone, A remains."""

from __future__ import annotations

import pytest

from phoenix_command.gui.widgets.edit_history import (
    EditHistory,
    apply_undo,
    layer_edit,
)
from phoenix_command.session.domains.map_state import (
    HexCondition,
    Obstacle,
    TerrainTile,
    WallSegment,
)
from tests.geometry.builders import layer_with_geometry

KINDS = ("wall", "obstacle", "condition", "terrain")


def _apply(h: EditHistory, layer, kind: str, key: str) -> None:
    with layer_edit(h, layer, "tok", kind):
        if kind == "wall":
            layer.walls[key] = WallSegment(material="wall_cinder_block")
        elif kind == "obstacle":
            layer.obstacles[key] = Obstacle()
        elif kind == "condition":
            layer.conditions[key] = HexCondition(tags=["x"])
        elif kind == "terrain":
            layer.terrain[key] = TerrainTile()


def _has(layer, kind: str, key: str) -> bool:
    if kind == "wall":
        return key in layer.walls
    if kind == "obstacle":
        return key in layer.obstacles
    if kind == "condition":
        return key in layer.conditions
    if kind == "terrain":
        return key in layer.terrain
    return False


@pytest.mark.parametrize("a", KINDS)
@pytest.mark.parametrize("b", KINDS)
def test_pair_undo_only_latest(a: str, b: str):
    layer = layer_with_geometry(layer_id="L")
    h = EditHistory()
    key_a = "1,1:0" if a == "wall" else "1,1"
    key_b = "2,2:0" if b == "wall" else "2,2"
    _apply(h, layer, a, key_a)
    _apply(h, layer, b, key_b)
    assert len(h) == 2
    entry = h._undo.pop()
    apply_undo(layer, entry.edits[0])
    assert _has(layer, a, key_a)
    assert not _has(layer, b, key_b)
