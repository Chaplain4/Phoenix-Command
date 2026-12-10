"""AABB prefilter for erase_geometry_in_hex (fast BUG-23 slice)."""

from __future__ import annotations

import random
import time

from phoenix_command.gui.utils.hex_geometry import hex_corners
from phoenix_command.gui.widgets.geo_tools import (
    GeoWallDraft,
    add_rect_body,
    commit_wall_draft,
    erase_geometry_in_hex,
)
from phoenix_command.gui.widgets.edit_history import snapshot_layer_dicts
from phoenix_command.session.domains.map_state import GeoWall, GeoMaterialRef
from tests.geometry.builders import default_grid, layer_with_geometry
from tests.geometry.edit_test_helpers import restore_layer_edit, temporary_edit_depth


def _commit_wall(layer, x0, y0, x1, y1):
    draft = GeoWallDraft()
    draft.add_point(x0, y0)
    draft.add_point(x1, y1)
    return commit_wall_draft(layer, draft)


def test_prefilter_same_result_as_bruteforce():
    rng = random.Random(20261208)
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    with temporary_edit_depth():
        for i in range(40):
            x0 = rng.uniform(-400, 400)
            y0 = rng.uniform(-400, 400)
            x1 = x0 + rng.uniform(-80, 80)
            y1 = y0 + rng.uniform(-80, 80)
            _commit_wall(layer, x0, y0, x1, y1)
            if i % 3 == 0:
                add_rect_body(
                    layer,
                    x0 - 10,
                    y0 - 10,
                    x0 + 10,
                    y0 + 10,
                )
        # Snapshot ids
        walls_before = set((layer.geometry.get("walls") or {}).keys())
        bodies_before = set((layer.geometry.get("bodies") or {}).keys())

        snap = snapshot_layer_dicts(layer)
        layer_bf = layer_with_geometry(layer_id="L")
        restore_layer_edit(layer_bf, snap)
        layer_pf = layer_with_geometry(layer_id="L")
        restore_layer_edit(layer_pf, snap)

        q, r = 0, 0
        n_bf = erase_geometry_in_hex(
            layer_bf, q, r, grid, use_aabb_prefilter=False
        )
        n_pf = erase_geometry_in_hex(
            layer_pf, q, r, grid, use_aabb_prefilter=True
        )
    assert n_bf == n_pf
    assert set((layer_bf.geometry.get("walls") or {}).keys()) == set(
        (layer_pf.geometry.get("walls") or {}).keys()
    )
    assert set((layer_bf.geometry.get("bodies") or {}).keys()) == set(
        (layer_pf.geometry.get("bodies") or {}).keys()
    )
    assert walls_before  # sanity
    assert bodies_before or True


def test_aabb_edge_touch_still_erased():
    """Wall touching hex exactly on an edge / vertex is still erased."""
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    corners = hex_corners(0, 0, grid)
    # Edge between corner 0 and 1
    (x0, y0), (x1, y1) = corners[0], corners[1]
    # Vertex-only: short wall centered on a corner
    cx, cy = corners[2]
    with temporary_edit_depth():
        w_edge = _commit_wall(layer, x0, y0, x1, y1)
        w_vert = _commit_wall(layer, cx - 0.5, cy - 0.5, cx + 0.5, cy + 0.5)
        n = erase_geometry_in_hex(layer, 0, 0, grid, use_aabb_prefilter=True)
    assert w_edge is not None and w_vert is not None
    assert n >= 2
    assert w_edge.id not in (layer.geometry.get("walls") or {})
    assert w_vert.id not in (layer.geometry.get("walls") or {})


def test_aabb_prefilter_perf_smoke():
    """Eraser over many far walls should stay well under the old ~0.8s drag cost."""
    rng = random.Random(42)
    grid = default_grid()
    layer = layer_with_geometry(layer_id="L")
    with temporary_edit_depth():
        for _ in range(300):
            x0 = rng.uniform(500, 2500)
            y0 = rng.uniform(500, 2500)
            wall = GeoWall(
                points=[(x0, y0), (x0 + 40, y0 + 10)],
                mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
            )
            layer.geometry.setdefault("walls", {})[wall.id] = wall
        t0 = time.perf_counter()
        removed = 0
        for q in range(-2, 3):
            for r in range(-2, 3):
                removed += erase_geometry_in_hex(layer, q, r, grid)
        elapsed = time.perf_counter() - t0
    assert elapsed < 0.4, f"erase too slow: {elapsed:.3f}s removed={removed}"
