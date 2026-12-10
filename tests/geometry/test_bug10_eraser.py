"""BUG-10: Objects Eraser NameError + atomic erase + undo restores legacy."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from tests.geometry.edit_test_helpers import temporary_edit_depth
from phoenix_command.gui.widgets.geo_tools import (
    GeoWallDraft,
    commit_wall_draft,
    snapshot_layer_edit,
)
from phoenix_command.gui.widgets.hex_map_modes import EditMode
from phoenix_command.gui.widgets.hex_map_view import HexMapView
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.session.domains.map_state import MapState, WallSegment, hex_wall_key
from tests.geometry.builders import default_grid, layer_with_geometry


def test_hex_map_view_imports_axial_to_pixel():
    import phoenix_command.gui.widgets.hex_map_view as hmv

    assert hasattr(hmv, "axial_to_pixel")
    src = Path(hmv.__file__).read_text(encoding="utf-8")
    assert "axial_to_pixel" in src.split("from phoenix_command.gui.utils.hex_geometry import")[1][
        :400
    ]


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff not installed")
def test_ruff_f821_phoenix_command():
    root = Path(__file__).resolve().parents[2] / "phoenix_command"
    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--select", "F821", str(root)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_erase_objects_rect_legacy_and_geo_then_undo():
    app = QApplication.instance() or QApplication([])
    _ = app
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    # Legacy wall on (0,0)
    layer.walls[hex_wall_key(0, 0)] = WallSegment(material="wall_cinder_block")
    layer.walls["0,0:0"] = WallSegment(material="wall_cinder_block")
    # Geo wall near hex center
    cx, cy = axial_to_pixel(0, 0, grid)
    draft = GeoWallDraft()
    draft.add_point(cx - 20.0, cy)
    draft.add_point(cx + 20.0, cy)
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    before = snapshot_layer_edit(layer)

    view = HexMapView()
    view.set_map_state(MapState(grid=grid, layers=[layer], active_layer_id="L"))
    view._mode = EditMode.ERASER
    # Single-hex rubber erase (offset coords for 0,0)
    view._erase_objects_rect(0, 0, 0, 0)
    view._rebuild_scene()

    active = view.get_map_state().get_active_layer()
    assert hex_wall_key(0, 0) not in active.walls
    assert "0,0:0" not in active.walls
    assert wall.id not in (active.geometry.get("walls") or {})

    assert view._undo_geo()
    active = view.get_map_state().get_active_layer()
    assert hex_wall_key(0, 0) in active.walls
    assert "0,0:0" in active.walls
    assert wall.id in (active.geometry.get("walls") or {})
    after_undo = snapshot_layer_edit(active)
    assert after_undo["walls"].keys() == before["walls"].keys()
    assert after_undo["geometry"]["walls"].keys() == before["geometry"]["walls"].keys()
    view.deleteLater()
