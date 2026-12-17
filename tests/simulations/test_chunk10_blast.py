"""Chunk 10 blast enclosure on GeoWorld."""

from __future__ import annotations

from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.models.character import Character
from phoenix_command.models.enums import BlastModifier
from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoDoorLeaf,
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    MapLayer,
    MapState,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from phoenix_command.simulations.los_context import LosContext
from phoenix_command.simulations.map_blast import count_enclosure_rays, derive_blast_modifiers
from phoenix_command.simulations import map_route
from tests.geometry.builders import default_grid, layer_with_geometry


def _char() -> Character:
    return Character(
        name="Vic",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )


def _tok() -> TokenPlacement:
    return TokenPlacement(token_id="t1", q=2, r=2, layer_id="ground")


def _room(grid, *, door_state="closed", angle=0.0, table=False, column=False):
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    rad = 1.4 / mpp
    walls = {
        "n": GeoWall(id="n", points=[(cx - rad, cy - rad), (cx + rad, cy - rad)]),
        "e": GeoWall(
            id="e",
            points=[(cx + rad, cy - rad), (cx + rad, cy + rad)],
            openings=[
                GeoOpening(
                    kind="door",
                    s0=0.35,
                    s1=0.65,
                    state=door_state,
                    door=GeoDoorLeaf(angle_deg=angle),
                )
            ]
            if door_state is not None
            else [],
        ),
        "s": GeoWall(id="s", points=[(cx + rad, cy + rad), (cx - rad, cy + rad)]),
        "w": GeoWall(id="w", points=[(cx - rad, cy + rad), (cx - rad, cy - rad)]),
    }
    bodies = {}
    if table:
        hw = 0.3 / mpp
        bodies["tbl"] = GeoBody(
            id="tbl",
            polygon=[
                (cx - hw, cy - hw),
                (cx + hw, cy - hw),
                (cx + hw, cy + hw),
                (cx - hw, cy + hw),
            ],
            mat=GeoMaterialRef(z_low=0.0, z_high=0.75),
        )
    if column:
        hw = 0.2 / mpp
        bodies["col"] = GeoBody(
            id="col",
            polygon=[
                (cx + 0.6 / mpp, cy - hw),
                (cx + 0.6 / mpp + hw, cy - hw),
                (cx + 0.6 / mpp + hw, cy + hw),
                (cx + 0.6 / mpp, cy + hw),
            ],
            mat=GeoMaterialRef(z_low=0.0, z_high=2.5),
        )
    layer = layer_with_geometry(walls=walls, bodies=bodies)
    layer.has_ceiling = True
    return MapState(grid=grid, layers=[layer], active_layer_id="ground")


def test_geo_room_enclosure_at_least_four() -> None:
    grid = default_grid()
    ms = _room(grid, door_state="closed")
    map_route.bump_passability_revision()
    assert count_enclosure_rays(ms, _tok(), ctx=LosContext.build({"geometry.los": "on"})) >= 4


def test_table_does_not_increase_enclosure() -> None:
    grid = default_grid()
    empty = MapState(
        grid=grid,
        layers=[layer_with_geometry()],
        active_layer_id="ground",
    )
    map_route.bump_passability_revision()
    a = count_enclosure_rays(empty, _tok(), ctx=LosContext.build({"geometry.los": "on"}))
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    hw = 0.25 / mpp
    # Table sits on the north side of the token, below the 1.2 m enclosure ray.
    table = GeoBody(
        id="tbl",
        polygon=[
            (cx - hw, cy - 0.70 / mpp),
            (cx + hw, cy - 0.70 / mpp),
            (cx + hw, cy - 0.45 / mpp),
            (cx - hw, cy - 0.45 / mpp),
        ],
        mat=GeoMaterialRef(z_low=0.0, z_high=0.75),
    )
    with_table = MapState(
        grid=grid,
        layers=[layer_with_geometry(bodies={"tbl": table})],
        active_layer_id="ground",
    )
    map_route.bump_passability_revision()
    b = count_enclosure_rays(
        with_table, _tok(), ctx=LosContext.build({"geometry.los": "on"})
    )
    assert a == 0
    assert b == 0


def _south_door_map(grid, *, state: str, angle: float):
    """Wall across the flat-hex south axial ray, with a door on that ray."""
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    y = cy + 0.8 / mpp
    wall = GeoWall(
        id="sdoor",
        points=[(cx - 1.2 / mpp, y), (cx + 1.2 / mpp, y)],
        openings=[
            GeoOpening(
                kind="door",
                s0=0.3,
                s1=0.7,
                state=state,
                door=GeoDoorLeaf(angle_deg=angle),
            )
        ],
    )
    layer = layer_with_geometry(walls={"sdoor": wall})
    return MapState(grid=grid, layers=[layer], active_layer_id="ground")


def test_open_door_does_not_stop_ray() -> None:
    grid = default_grid()
    closed = _south_door_map(grid, state="closed", angle=0.0)
    map_route.bump_passability_revision()
    n_closed = count_enclosure_rays(closed, _tok(), ctx=LosContext.build({"geometry.los": "on"}))
    opened = _south_door_map(grid, state="open", angle=90.0)
    map_route.bump_passability_revision()
    n_open = count_enclosure_rays(opened, _tok(), ctx=LosContext.build({"geometry.los": "on"}))
    assert n_closed >= 1
    assert n_open < n_closed


def test_crack_leaf_stops_ray_into_leaf() -> None:
    grid = default_grid()
    cracked = _south_door_map(grid, state="closed", angle=30.0)
    map_route.bump_passability_revision()
    opened = _south_door_map(grid, state="open", angle=90.0)
    map_route.bump_passability_revision()
    n_crack = count_enclosure_rays(cracked, _tok(), ctx=LosContext.build({"geometry.los": "on"}))
    n_open = count_enclosure_rays(opened, _tok(), ctx=LosContext.build({"geometry.los": "on"}))
    assert n_crack >= 1
    assert n_open < n_crack


def test_los_off_ignores_geo_walls() -> None:
    grid = default_grid()
    ms = _room(grid, door_state="closed")
    map_route.bump_passability_revision()
    assert count_enclosure_rays(ms, _tok(), ctx=LosContext.build({"geometry.los": "off"})) == 0


def test_fuse_sees_door_opened_after_throw() -> None:
    grid = default_grid()
    ms = _south_door_map(grid, state="closed", angle=0.0)
    ctx = LosContext.build({"geometry.los": "on"}, revision=1)
    map_route.bump_passability_revision()
    before = count_enclosure_rays(ms, _tok(), ctx=ctx)
    wall = ms.layers[0].geometry["walls"]["sdoor"]
    wall.openings[0].state = "open"
    wall.openings[0].door.angle_deg = 90.0
    map_route.bump_passability_revision()
    after = count_enclosure_rays(ms, _tok(), ctx=ctx)
    assert before >= 1
    assert after < before
    mods = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    assert BlastModifier.IN_THE_OPEN in mods or after < 4


def test_legacy_only_matches_hex_walk() -> None:
    ms = MapState(
        grid=default_grid(),
        layers=[MapLayer(id="ground", name="G")],
        active_layer_id="ground",
    )
    assert count_enclosure_rays(ms, _tok(), ctx=LosContext.build()) == 0
