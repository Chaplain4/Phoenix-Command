"""S9 / W4: map_editor_commands + map_eraser units (no Qt) and view delegate gate."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from phoenix_command.gui.widgets.edit_history import EditHistory
from phoenix_command.gui.widgets.geo_tools import GeoWallDraft
from phoenix_command.gui.widgets import map_editor_commands as cmds
from phoenix_command.gui.widgets import map_eraser
from phoenix_command.session.domains.map_state import (
    LayerStair,
    MapState,
    Obstacle,
    WallSegment,
    hex_wall_key,
)
from phoenix_command.tables.catalogs.movement_catalog import TERRAIN_PRESETS
from tests.geometry.builders import default_grid, layer_with_geometry
from tests.geometry.test_layer_mutation_guard import scan_product_tree

_VIEW = (
    Path(__file__).resolve().parents[2]
    / "phoenix_command"
    / "gui"
    / "widgets"
    / "hex_map_view.py"
)

_DELEGATE_NAMES = (
    "_fill_terrain_rect",
    "_fill_obstacle_rect",
    "_fill_wall_hex_rect",
    "_fill_condition_rect",
    "_erase_terrain_rect",
    "_erase_objects_rect",
    "_finish_geo_wall",
    "_geo_opening_click",
    "_place_stair",
)

_FORBIDDEN_IN_DELEGATES = (
    "layer.walls[",
    "layer.terrain[",
    "erase_geometry_in_hex(",
)


def _hist_layer():
    h = EditHistory()
    layer = layer_with_geometry(layer_id="L")
    grid = default_grid()
    return h, layer, grid


def test_fill_terrain_rect_true_then_identical_false():
    h, layer, grid = _hist_layer()
    preset = TERRAIN_PRESETS["open"]
    assert cmds.fill_terrain_rect(h, layer, "tok", grid, 1, 1, 1, 1, preset) is True
    rev = h.revision
    assert layer.terrain
    # Same cells + same values → no push
    assert cmds.fill_terrain_rect(h, layer, "tok", grid, 1, 1, 1, 1, preset) is False
    assert h.revision == rev


def test_erase_terrain_rect_empty_false():
    h, layer, grid = _hist_layer()
    assert cmds.erase_terrain_rect(h, layer, "tok", grid, 0, 0, 0, 0) is False


def test_erase_terrain_rect_removes():
    h, layer, grid = _hist_layer()
    assert cmds.fill_terrain_rect(
        h, layer, "tok", grid, 2, 2, 2, 2, TERRAIN_PRESETS["open"]
    )
    assert cmds.erase_terrain_rect(h, layer, "tok", grid, 2, 2, 2, 2) is True
    assert not layer.terrain


def test_fill_obstacle_rect():
    h, layer, grid = _hist_layer()
    tpl = Obstacle(height=1.0, material="wood")
    assert cmds.fill_obstacle_rect(h, layer, "tok", grid, 0, 0, 0, 0, tpl) is True
    assert layer.obstacles
    rev = h.revision
    assert cmds.fill_obstacle_rect(h, layer, "tok", grid, 0, 0, 0, 0, tpl) is False
    assert h.revision == rev


def test_fill_wall_hex_rect():
    h, layer, grid = _hist_layer()
    tpl = WallSegment(material="wall_cinder_block", thickness=8.0)
    assert cmds.fill_wall_hex_rect(h, layer, "tok", grid, 0, 0, 0, 0, tpl) is True
    assert any(k.endswith(":hex") for k in layer.walls)
    rev = h.revision
    assert cmds.fill_wall_hex_rect(h, layer, "tok", grid, 0, 0, 0, 0, tpl) is False
    assert h.revision == rev


def test_fill_condition_rect_and_clear():
    h, layer, grid = _hist_layer()
    layer.default_visibility = "clear"
    assert cmds.fill_condition_rect(h, layer, "tok", grid, 0, 0, 0, 0, "smoke") is True
    assert layer.conditions
    assert cmds.fill_condition_rect(h, layer, "tok", grid, 0, 0, 0, 0, "clear") is True
    assert not layer.conditions


def test_erase_objects_rect_empty_false():
    h, layer, grid = _hist_layer()
    assert map_eraser.erase_objects_rect(h, layer, "tok", grid, 0, 0, 0, 0) is False


def test_erase_objects_rect_removes_obstacle_and_wall():
    h, layer, grid = _hist_layer()
    cmds.fill_obstacle_rect(h, layer, "tok", grid, 1, 1, 1, 1, Obstacle())
    cmds.fill_wall_hex_rect(h, layer, "tok", grid, 1, 1, 1, 1, WallSegment())
    assert map_eraser.erase_objects_rect(h, layer, "tok", grid, 1, 1, 1, 1) is True
    assert not layer.obstacles
    assert hex_wall_key(1, 1) not in layer.walls


def test_add_geo_body_rect_tiny_false():
    h, layer, _grid = _hist_layer()
    assert cmds.add_geo_body_rect(h, layer, "tok", 0.0, 0.0, 1.0, 0.0) is False
    assert not (layer.geometry or {}).get("bodies")


def test_add_geo_body_rect_true():
    h, layer, _grid = _hist_layer()
    assert cmds.add_geo_body_rect(h, layer, "tok", 0.0, 0.0, 40.0, 40.0) is True
    assert (layer.geometry or {}).get("bodies")


def test_commit_geo_wall():
    h, layer, _grid = _hist_layer()
    draft = GeoWallDraft(points=[(0.0, 0.0), (50.0, 0.0)])
    assert cmds.commit_geo_wall(h, layer, "tok", draft) is True
    assert (layer.geometry or {}).get("walls")
    empty = GeoWallDraft(points=[(0.0, 0.0)])
    assert cmds.commit_geo_wall(h, layer, "tok", empty) is False


def test_add_geo_opening_at():
    h, layer, grid = _hist_layer()
    draft = GeoWallDraft(points=[(0.0, 0.0), (100.0, 0.0)])
    assert cmds.commit_geo_wall(h, layer, "tok", draft)
    assert cmds.add_geo_opening_at(h, layer, "tok", grid, 50.0, 0.0) is True
    walls = (layer.geometry or {}).get("walls") or {}
    assert any(getattr(w, "openings", None) for w in walls.values())
    assert cmds.add_geo_opening_at(h, layer, "tok", grid, 9999.0, 9999.0) is False


def test_place_stair():
    h = EditHistory()
    L = layer_with_geometry(layer_id="L")
    L2 = layer_with_geometry(layer_id="L2")
    ms = MapState(grid=default_grid(), layers=[L, L2], active_layer_id="L")
    stair = LayerStair(target_layer_id="L2", label="up", source_layer_id="L")
    assert cmds.place_stair(h, ms, L, "tok", 3, 3, stair, None) is True
    assert "3,3" in L.stairs
    assert "3,3" in L2.stairs
    # Identical re-place → False
    rev = h.revision
    assert cmds.place_stair(h, ms, L, "tok", 3, 3, stair, stair) is False
    assert h.revision == rev


def test_hex_map_view_delegates_have_no_direct_layer_mutations():
    src = _VIEW.read_text(encoding="utf-8")
    tree = ast.parse(src)
    bodies: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "HexMapView":
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if item.name in _DELEGATE_NAMES:
                        bodies[item.name] = item
    missing = set(_DELEGATE_NAMES) - set(bodies)
    assert not missing, f"missing delegates: {missing}"
    for name, fn in bodies.items():
        chunk = ast.get_source_segment(src, fn) or ""
        for bad in _FORBIDDEN_IN_DELEGATES:
            assert bad not in chunk, f"{name} still contains {bad!r}"
        assert "map_editor_commands" in chunk or "map_eraser" in chunk, name


def test_ast_scan_product_tree_still_clean():
    offenders = scan_product_tree()
    assert not offenders, offenders


def test_commands_modules_import_without_qt():
    import phoenix_command.gui.widgets.map_editor_commands as m1
    import phoenix_command.gui.widgets.map_eraser as m2

    for mod in (m1, m2):
        src = Path(inspect.getfile(mod)).read_text(encoding="utf-8")
        assert "PyQt" not in src
        assert "from PyQt" not in src
