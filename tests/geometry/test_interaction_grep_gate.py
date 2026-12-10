"""Grep gates: drag fields must not live on HexMapView after controller extract."""

from __future__ import annotations

import re
from pathlib import Path

_VIEW = (
    Path(__file__).resolve().parents[2]
    / "phoenix_command"
    / "gui"
    / "widgets"
    / "hex_map_view.py"
)

_FORBIDDEN_FIELDS = re.compile(
    r"self\.(_rubber_drag|_rubber_start|_rubber_end|_rubber_band|"
    r"_rubber_kind|_rubber_scene_start|_rubber_scene_end|_painting|_last_cell|"
    r"_last_edge|_gizmo_dragging|_gesture)\s*="
)
_FORBIDDEN_HIST = re.compile(r"_edit_history\._(undo|redo)\b")
_FORBIDDEN_DEPTH = re.compile(r"_EDIT_DEPTH\.set\b")


def test_hex_map_view_has_no_drag_fields():
    text = _VIEW.read_text(encoding="utf-8")
    hits = []
    for i, line in enumerate(text.splitlines(), 1):
        if _FORBIDDEN_FIELDS.search(line):
            hits.append(f"{i}:{line.strip()}")
        if _FORBIDDEN_HIST.search(line):
            hits.append(f"{i}:hist:{line.strip()}")
        if _FORBIDDEN_DEPTH.search(line):
            hits.append(f"{i}:depth:{line.strip()}")
    assert not hits, "forbidden drag/history patterns:\n" + "\n".join(hits)
