"""GeoWorld cache, px↔m, orientation in cache key."""

from phoenix_command.geometry.world import GeoWorld, meters_per_px
from tests.geometry.builders import default_grid, layer_with_geometry, touching_walls


def test_cache_key_includes_orientation():
    flat = default_grid(orientation="flat")
    pointy = default_grid(orientation="pointy")
    assert GeoWorld.cache_key(1, flat, "L") != GeoWorld.cache_key(1, pointy, "L")


def test_cache_key_includes_layer_id():
    grid = default_grid()
    assert GeoWorld.cache_key(5, grid, "A") != GeoWorld.cache_key(5, grid, "B")


def test_from_layer_cache_hit_same_revision():
    layer = layer_with_geometry(walls=touching_walls())
    grid = default_grid()
    cache: dict = {}
    a = GeoWorld.from_layer(layer, grid, revision=7, cache=cache)
    b = GeoWorld.from_layer(layer, grid, revision=7, cache=cache)
    assert a is b
    c = GeoWorld.from_layer(layer, grid, revision=8, cache=cache)
    assert c is not a


def test_cache_does_not_share_worlds_across_layers():
    """BUG-2026-12-08-01: empty layer B must not reuse layer A world."""
    grid = default_grid()
    cache: dict = {}
    layer_a = layer_with_geometry(walls=touching_walls(), layer_id="layer-A")
    layer_b = layer_with_geometry(layer_id="layer-B")
    world_a = GeoWorld.from_layer(layer_a, grid, revision=5, cache=cache)
    world_b = GeoWorld.from_layer(layer_b, grid, revision=5, cache=cache)
    assert world_a is not world_b
    assert len(world_a.segments) == 2
    assert world_b.segments == []


def test_px_to_m_uses_grid_origin():
    grid = default_grid(origin_x=10.0, origin_y=20.0, size=60.0, meters_per_hex=1.0)
    layer = layer_with_geometry()
    world = GeoWorld.from_layer(layer, grid, revision=0)
    p = world.px_to_m(10.0, 20.0)
    assert abs(p.x) < 1e-12 and abs(p.y) < 1e-12
    mpp = meters_per_px(grid)
    q = world.px_to_m(10.0 + 1.0 / mpp, 20.0)
    assert abs(q.x - 1.0) < 1e-9


def test_segments_built_from_walls():
    layer = layer_with_geometry(walls=touching_walls())
    world = GeoWorld.from_layer(layer, default_grid(), revision=1)
    assert len(world.segments) == 2
    ids = {s.element_id for s in world.segments}
    assert ids == {"w_a", "w_b"}


def test_empty_geometry_world():
    layer = layer_with_geometry()
    world = GeoWorld.from_layer(layer, default_grid(), revision=0)
    assert world.segments == []
