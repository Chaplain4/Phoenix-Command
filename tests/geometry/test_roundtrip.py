"""Geometry serialize round-trip; intersections stable after save/load."""

import json
from pathlib import Path

from phoenix_command.geometry.primitives import segment_intersection
from phoenix_command.geometry.world import GeoWorld
from phoenix_command.session.domains.map_state import (
    GeoWall,
    MapLayer,
    MapState,
    geometry_from_dict,
    geometry_to_dict,
)
from phoenix_command.session.persistence import (
    MAP_FILE_KIND,
    MAP_SCHEMA_VERSION,
    load_map_file,
    save_map_file,
)
from tests.geometry.builders import (
    default_grid,
    layer_with_geometry,
    map_with_layer,
    short_t_gap_walls,
    short_t_junction_walls,
    t_junction_walls,
    tangent_touch_walls,
    touching_walls,
)


def _pair_hits(world: GeoWorld) -> list[bool]:
    segs = [s.segment for s in world.segments]
    hits = []
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            hits.append(
                segment_intersection(segs[i], segs[j], eps=world.eps_m) is not None
            )
    return hits


def test_geometry_to_from_dict_quantizes():
    wall = GeoWall(id="w1", points=[(10.004, 20.006), (30.0, 40.0)])
    geo = {"version": 1, "walls": {"w1": wall}, "bodies": {}}
    raw = geometry_to_dict(geo)
    assert raw["walls"]["w1"]["points"][0] == (10.0, 20.01)
    restored = geometry_from_dict(raw)
    assert "w1" in restored["walls"]
    assert restored["walls"]["w1"].points[0] == (10.0, 20.01)


def test_v3_map_loads_empty_geometry(tmp_path: Path):
    layer = MapLayer(name="Ground")
    # Simulate pre-geometry layer dict (no geometry key)
    layer_dict = layer.to_dict()
    layer_dict.pop("geometry", None)
    map_state = MapState(
        grid=default_grid(),
        layers=[MapLayer.from_dict(layer_dict)],
        active_layer_id=layer.id,
    )
    path = tmp_path / "v3.json"
    path.write_text(
        json.dumps(
            {
                "file_kind": MAP_FILE_KIND,
                "schema_version": 3,
                "map": {
                    **map_state.to_dict(),
                    "layers": [layer_dict],
                },
                "tokens": {},
            }
        ),
        encoding="utf-8",
    )
    loaded, _, _ = load_map_file(path)
    geo = loaded.layers[0].geometry
    assert geo["walls"] == {}
    assert geo["bodies"] == {}


def test_map_schema_4_save_load_geometry(tmp_path: Path):
    layer = layer_with_geometry(walls=touching_walls())
    ms = map_with_layer(layer)
    path = tmp_path / "geo.json"
    save_map_file(path, ms, None)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == MAP_SCHEMA_VERSION == 4
    assert "house_rules" not in raw
    assert "house_rules" not in raw["map"]
    loaded, _, _ = load_map_file(path)
    assert "w_a" in loaded.layers[0].geometry["walls"]


def test_map_rejects_future_schema(tmp_path: Path):
    path = tmp_path / "future.json"
    path.write_text(
        json.dumps(
            {
                "file_kind": MAP_FILE_KIND,
                "schema_version": 99,
                "map": MapState().to_dict(),
                "tokens": {},
            }
        ),
        encoding="utf-8",
    )
    import pytest

    with pytest.raises(ValueError, match="Unsupported map schema version 99"):
        load_map_file(path)


def test_intersections_stable_after_roundtrip():
    cases = [
        touching_walls(),
        t_junction_walls(),
        tangent_touch_walls(),
    ]
    grid = default_grid()
    for walls in cases:
        layer = layer_with_geometry(walls=walls)
        before = GeoWorld.from_layer(layer, grid, revision=1)
        hits_before = _pair_hits(before)
        assert any(hits_before), "fixture should contact"

        raw = geometry_to_dict(layer.geometry)
        layer2 = layer_with_geometry()
        layer2.geometry = geometry_from_dict(raw)
        after = GeoWorld.from_layer(layer2, grid, revision=2)
        assert _pair_hits(after) == hits_before


def test_short_t_stem_contact_survives_quantize_roundtrip():
    """BUG-2026-12-08-02: stems ≤26 px must keep T-contact after 0.01 px quantize."""
    grid = default_grid()
    for stem_len in (5.0, 15.0, 26.0):
        layer = layer_with_geometry(walls=short_t_junction_walls(stem_len))
        before = GeoWorld.from_layer(layer, grid, revision=1)
        assert any(_pair_hits(before)), f"pre contact stem={stem_len}"

        raw = geometry_to_dict(layer.geometry)
        layer2 = layer_with_geometry(layer_id="after")
        layer2.geometry = geometry_from_dict(raw)
        after = GeoWorld.from_layer(layer2, grid, revision=2)
        assert _pair_hits(after) == _pair_hits(before)
        assert any(_pair_hits(after)), f"post contact stem={stem_len}"


def test_short_t_gap_does_not_false_contact_after_roundtrip():
    grid = default_grid()
    layer = layer_with_geometry(walls=short_t_gap_walls(0.3))
    before = GeoWorld.from_layer(layer, grid, revision=1)
    assert not any(_pair_hits(before))

    raw = geometry_to_dict(layer.geometry)
    layer2 = layer_with_geometry(layer_id="gap-after")
    layer2.geometry = geometry_from_dict(raw)
    after = GeoWorld.from_layer(layer2, grid, revision=2)
    assert not any(_pair_hits(after))


def test_short_t_stem_fuzz_roundtrip_contacts():
    """Random off-grid T-junctions: no True→False flips after serialize (seed 7)."""
    import random

    rng = random.Random(7)
    grid = default_grid()
    flips = 0
    n = 400
    for _ in range(n):
        stem = rng.choice([5.0, 15.0, 26.0])
        mid = (rng.uniform(50.0, 250.0), rng.uniform(50.0, 250.0))
        layer = layer_with_geometry(walls=short_t_junction_walls(stem, mid=mid))
        before = GeoWorld.from_layer(layer, grid, revision=1)
        hit_b = any(_pair_hits(before))
        raw = geometry_to_dict(layer.geometry)
        layer2 = layer_with_geometry(layer_id="fuzz")
        layer2.geometry = geometry_from_dict(raw)
        after = GeoWorld.from_layer(layer2, grid, revision=2)
        hit_a = any(_pair_hits(after))
        if hit_b and not hit_a:
            flips += 1
    assert flips == 0, f"True→False contact flips: {flips}/{n}"
