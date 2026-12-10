"""Slim editor helpers."""

from tests.geometry.edit_test_helpers import temporary_edit_depth
from phoenix_command.gui.widgets.geo_tools import (
    GeoWallDraft,
    add_opening_on_wall,
    add_rect_body,
    commit_wall_draft,
    map_has_free_geometry,
    snap_to_nearby_endpoint,
)
from phoenix_command.session.domains.map_state import MapLayer, MapState, geometry_to_dict
from tests.geometry.builders import layer_with_geometry, map_with_layer


def test_commit_wall_and_roundtrip_dict():
    layer = layer_with_geometry(layer_id="L")
    draft = GeoWallDraft()
    draft.add_point(10.0, 10.0)
    draft.add_point(100.0, 10.0)
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
    assert wall is not None
    assert wall.id in layer.geometry["walls"]
    raw = geometry_to_dict(layer.geometry)
    assert wall.id in raw["walls"]


def test_shift_snap_15_deg():
    draft = GeoWallDraft()
    draft.add_point(0.0, 0.0)
    draft.add_point(10.0, 1.0, snap_deg=15.0)
    x, y = draft.points[1]
    # Should be near horizontal after 15° snap from ~5.7°.
    assert abs(y) < 1e-6


def test_add_body_and_opening():
    layer = layer_with_geometry(layer_id="L")
    draft = GeoWallDraft()
    draft.add_point(0.0, 0.0)
    draft.add_point(100.0, 0.0)
    with temporary_edit_depth():
        wall = commit_wall_draft(layer, draft)
        assert wall is not None
        body = add_rect_body(layer, 20.0, 20.0, 40.0, 50.0)
        assert body.id in layer.geometry["bodies"]
        op = add_opening_on_wall(layer, wall.id, kind="window")
    assert op is not None
    assert layer.geometry["walls"][wall.id].openings


def test_snap_to_endpoint():
    layer = layer_with_geometry(layer_id="L")
    draft = GeoWallDraft()
    draft.add_point(50.0, 50.0)
    draft.add_point(150.0, 50.0)
    with temporary_edit_depth():
        commit_wall_draft(layer, draft)
    sx, sy = snap_to_nearby_endpoint(50.5, 50.2, layer, radius_px=8.0)
    assert abs(sx - 50.0) < 1e-9 and abs(sy - 50.0) < 1e-9


def test_map_has_free_geometry():
    empty = MapState(layers=[MapLayer(id="a")], active_layer_id="a")
    assert not map_has_free_geometry(empty)
    layer = layer_with_geometry(layer_id="b")
    draft = GeoWallDraft()
    draft.add_point(0.0, 0.0)
    draft.add_point(1.0, 0.0)
    with temporary_edit_depth():
        commit_wall_draft(layer, draft)
    assert map_has_free_geometry(map_with_layer(layer))
