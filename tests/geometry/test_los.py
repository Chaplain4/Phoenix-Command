"""geometry.los crossings + cover facade integration."""

from __future__ import annotations

from phoenix_command.simulations.los_context import LosContext
from phoenix_command.geometry.los import crossings_between, intersect_segments_m
from phoenix_command.geometry.primitives import Segment, Vec2, segment_intersection
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoMaterialRef,
    GeoWall,
    MapState,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.map_cover import gather_barrier_crossings
from phoenix_command.simulations.map_los import check_los
from tests.geometry.builders import default_grid, layer_with_geometry


def test_intersect_segments_m_uses_world_eps():
    grid = default_grid()
    layer = layer_with_geometry()
    world = GeoWorld.from_layer(layer, grid, revision=1)
    s1 = Segment(Vec2(0.0, 0.0), Vec2(1.0, 0.0))
    s2 = Segment(Vec2(0.5, -0.1), Vec2(0.5, 0.1))
    hit = intersect_segments_m(s1, s2, world=world)
    assert hit is not None
    # Same call must equal explicit world.eps_m (meter contract).
    assert hit == segment_intersection(s1, s2, eps=world.eps_m)


def _partition_between_r(grid):
    """Horizontal fire (0,0)→(0,2): place vertical wall midway in px."""
    from phoenix_command.gui.utils.hex_geometry import axial_to_pixel

    ax0, ay0 = axial_to_pixel(0, 0, grid)
    ax2, ay2 = axial_to_pixel(0, 2, grid)
    mid_y = 0.5 * (ay0 + ay2)
    return ax0, ay0, ax2, ay2, mid_y


def test_crossings_between_partition_wall():
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="partition",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"partition": wall}, layer_id="L")
    world = GeoWorld.from_layer(layer, grid, revision=1)
    p0 = world.px_to_m(ax0, ay0)
    p1 = world.px_to_m(ax2, ay2)
    hits = crossings_between(world, p0, 1.5, p1, 0.9, layer=layer)
    assert hits
    assert hits[0].element_id == "partition"
    assert hits[0].pf == 4.0


def test_gather_facade_legacy_plus_geo_and_off():
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    wall = GeoWall(
        id="g1",
        points=[(ax0 - 40.0, mid_y), (ax0 + 40.0, mid_y)],
        mat=GeoMaterialRef(material="wall_cinder_block", thickness=8.0),
    )
    layer = layer_with_geometry(walls={"g1": wall}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    s = TokenPlacement(token_id="s", q=0, r=0, layer_id="L")
    t = TokenPlacement(token_id="t", q=0, r=2, layer_id="L")

    with_geo = gather_barrier_crossings(ms, s, t, ctx=LosContext.build({"geometry.los": "on"}, revision=1))
    assert any("Geo (g1)" in c.label for c in with_geo)

    off = gather_barrier_crossings(ms, s, t, ctx=LosContext.build({"geometry.los": "off"}, revision=1))
    assert not any("Geo (" in c.label for c in off)

    los = check_los(ms, s, t, ctx=LosContext.build({"geometry.los": "on"}, revision=1))
    assert los.blocked or los.clear
    assert any("Geo (g1)" in n or "PF=" in n for n in los.notes) or (
        los.cover and any("Geo (g1)" in c.label for c in los.cover.crossings)
    )


def test_table_over_cover_body():
    """Z3-ish: low furniture body leaves upper ray clear / legs through cover."""
    grid = default_grid()
    ax0, ay0, ax2, ay2, mid_y = _partition_between_r(grid)
    body = GeoBody(
        id="table",
        polygon=[
            (ax0 - 20, mid_y - 10),
            (ax0 + 20, mid_y - 10),
            (ax0 + 20, mid_y + 10),
            (ax0 - 20, mid_y + 10),
        ],
        mat=GeoMaterialRef(
            material="common_furniture", thickness=1.0, z_low=0.0, z_high=0.75
        ),
    )
    layer = layer_with_geometry(bodies={"table": body}, layer_id="L")
    ms = MapState(grid=grid, layers=[layer], active_layer_id="L")
    s = TokenPlacement(token_id="s", q=0, r=0, layer_id="L")
    t = TokenPlacement(token_id="t", q=0, r=2, layer_id="L")
    crossings = gather_barrier_crossings(ms, s, t, ctx=LosContext.build(None, revision=1))
    assert any("table" in c.label for c in crossings)
    assert all(c.z_high <= 0.75 + 1e-6 for c in crossings if "table" in c.label)
