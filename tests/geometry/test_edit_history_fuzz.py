"""Fixed-seed fuzz: random edits → full undo → start; redo; seed on fail."""

from __future__ import annotations

import random

from phoenix_command.gui.widgets.edit_history import (
    EditHistory,
    apply_redo,
    apply_undo,
    layer_edit,
    snapshot_layer_dicts,
    values_equal,
)
from phoenix_command.session.domains.map_state import (
    HexCondition,
    Obstacle,
    TerrainTile,
    WallSegment,
)
from tests.geometry.builders import layer_with_geometry

SEED = 20261208


def test_fuzz_undo_redo_returns_to_start():
    rng = random.Random(SEED)
    layer = layer_with_geometry(layer_id="L")
    start = snapshot_layer_dicts(layer)
    h = EditHistory()
    ops = []

    def do_op(kind: str) -> None:
        with layer_edit(h, layer, "tok", kind):
            if kind == "wall":
                k = f"{rng.randint(0, 5)},{rng.randint(0, 5)}:0"
                layer.walls[k] = WallSegment(material="wall_cinder_block")
            elif kind == "obstacle":
                k = f"{rng.randint(0, 5)},{rng.randint(0, 5)}"
                layer.obstacles[k] = Obstacle()
            elif kind == "condition":
                k = f"{rng.randint(0, 5)},{rng.randint(0, 5)}"
                layer.conditions[k] = HexCondition(tags=["t"])
            elif kind == "terrain":
                k = f"{rng.randint(0, 5)},{rng.randint(0, 5)}"
                layer.terrain[k] = TerrainTile(terrain_type="open")
            elif kind == "erase_wall" and layer.walls:
                k = rng.choice(list(layer.walls.keys()))
                layer.walls.pop(k, None)

    kinds = ["wall", "obstacle", "condition", "terrain", "erase_wall"]
    try:
        for _ in range(40):
            kind = rng.choice(kinds)
            ops.append(kind)
            do_op(kind)
        # Full undo
        while h._undo:
            entry = h._undo.pop()
            for edit in entry.edits:
                apply_undo(layer, edit)
            h._redo.append(entry)
        assert values_equal(snapshot_layer_dicts(layer), start), f"seed={SEED} ops={ops}"
        # Redo all
        while h._redo:
            entry = h._redo.pop()
            for edit in entry.edits:
                apply_redo(layer, edit)
            h._undo.append(entry)
        # Undo again to start
        while h._undo:
            entry = h._undo.pop()
            for edit in entry.edits:
                apply_undo(layer, edit)
        assert values_equal(snapshot_layer_dicts(layer), start), f"seed={SEED} ops={ops}"
        # Empty undo idempotent
        assert h._undo == []
    except AssertionError:
        raise
    except Exception as exc:
        raise AssertionError(f"fuzz failed seed={SEED} ops={ops}: {exc}") from exc
