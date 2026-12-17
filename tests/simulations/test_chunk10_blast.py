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


def _fuse_room(grid, *, door_state: str, angle: float, no_east: bool):
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    rad = 1.4 / mpp
    walls = {
        "n": GeoWall(id="n", points=[(cx - rad, cy - rad), (cx + rad, cy - rad)]),
        "e": GeoWall(id="e", points=[(cx + rad, cy - rad), (cx + rad, cy + rad)]),
        "s": GeoWall(
            id="s",
            points=[(cx + rad, cy + rad), (cx - rad, cy + rad)],
            openings=[
                GeoOpening(
                    kind="door",
                    s0=0.3,
                    s1=0.7,
                    state=door_state,
                    door=GeoDoorLeaf(angle_deg=angle),
                )
            ],
        ),
        "w": GeoWall(id="w", points=[(cx - rad, cy + rad), (cx - rad, cy - rad)]),
    }
    if no_east:
        walls.pop("e")
    layer = layer_with_geometry(walls=walls)
    layer.has_ceiling = True
    return MapState(grid=grid, layers=[layer], active_layer_id="ground")


def _resolve_fuse(ms, *, overrides, derived=None, open_door=None, crack=False):
    from phoenix_command.item_database.grenades import m67
    from phoenix_command.models.character import Character
    from phoenix_command.session.domains.impulse_combat_state import PendingGrenadeExplosion
    from phoenix_command.session.domains.token_state import TokenState
    from phoenix_command.simulations.combat_simulator import CombatSimulator
    from phoenix_command.simulations.grenade_fuse import lookup_grenade_by_name
    from phoenix_command.simulations.map_fire_dispatch import (
        resolve_pending_grenade_explosion,
        serialize_blast_mod_overrides,
    )

    tokens = TokenState()
    tokens.placements["thr"] = TokenPlacement(
        token_id="thr", character_name="T", q=6, r=2, layer_id="ground"
    )
    tokens.placements["v"] = TokenPlacement(
        token_id="v", character_name="V", q=2, r=2, layer_id="ground"
    )
    chars = {
        "T": Character(
            name="T",
            strength=12,
            intelligence=10,
            will=11,
            health=12,
            agility=10,
            gun_combat_skill_level=5,
        ),
        "V": _char(),
    }
    chars["V"].name = "V"
    ctx = LosContext.build({"geometry.los": "on"})
    wall = ms.layers[0].geometry["walls"]["s"]
    if open_door is True:
        wall.openings[0].state = "open"
        wall.openings[0].door.angle_deg = 90.0
    elif open_door is False:
        wall.openings[0].state = "closed"
        wall.openings[0].door.angle_deg = 0.0
    if crack:
        wall.openings[0].state = "closed"
        wall.openings[0].door.angle_deg = 30.0
    map_route.bump_passability_revision()
    live = derive_blast_modifiers(ms, 2, 2, tokens.placements["v"], chars["V"], ctx=ctx)
    pend = PendingGrenadeExplosion(
        explosion_id="e1",
        resolve_phase=1,
        resolve_impulse=0,
        shooter_token_id="thr",
        preview_snapshot={
            "aim_q": 2,
            "aim_r": 2,
            "weapon_name": m67.name,
            "aim_layer_id": "ground",
        },
        explosive_results=[
            {
                "hit": True,
                "eal": 0,
                "odds": 100,
                "roll": 0,
                "scatter_hexes": 0,
                "center_q": 2,
                "center_r": 2,
            }
        ],
        weapon_name=m67.name,
        ammo_name=m67.name,
        blast_mod_overrides=serialize_blast_mod_overrides(overrides) if overrides else {},
        blast_mod_derived=derived or {},
    )
    captured: dict = {}
    orig = CombatSimulator.explosion_damage

    def spy(ammo, targets, ranges, exps, sps, fronts, mods):
        captured["mods"] = [list(m) for m in mods]
        return []

    CombatSimulator.explosion_damage = staticmethod(spy)
    g = lookup_grenade_by_name(m67.name)
    try:
        outcome = resolve_pending_grenade_explosion(
            pend, chars["T"], g, g, tokens, chars, ms, {}, abs_impulse=1, ctx=ctx
        )
    finally:
        CombatSimulator.explosion_damage = orig
    used = captured.get("mods", [[]])[0]
    return live, used, outcome


def test_fuse_review_three_wall_room_matches_live_after_open() -> None:
    grid = default_grid()
    ms = _fuse_room(grid, door_state="closed", angle=0.0, no_east=True)
    ctx = LosContext.build({"geometry.los": "on"})
    throw = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    live, used, _outcome = _resolve_fuse(
        ms,
        overrides={"v": list(throw)},
        open_door=True,
    )
    assert [m.name for m in used] == [m.name for m in live]
    assert BlastModifier.IN_THE_OPEN in live


def test_fuse_review_full_room_stays_small_room() -> None:
    grid = default_grid()
    ms = _fuse_room(grid, door_state="closed", angle=0.0, no_east=False)
    ctx = LosContext.build({"geometry.los": "on"})
    throw = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    live, used, _outcome = _resolve_fuse(
        ms,
        overrides={"v": list(throw)},
        derived={"v": [m.name for m in throw]},
        open_door=True,
    )
    assert [m.name for m in used] == [m.name for m in live]
    assert BlastModifier.IN_SMALL_ROOM in live


def test_fuse_review_door_closed_after_throw_matches_live() -> None:
    grid = default_grid()
    ms = _fuse_room(grid, door_state="open", angle=90.0, no_east=True)
    ctx = LosContext.build({"geometry.los": "on"})
    throw = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    live, used, _outcome = _resolve_fuse(
        ms,
        overrides={"v": list(throw)},
        derived={"v": [m.name for m in throw]},
        open_door=False,
    )
    assert [m.name for m in used] == [m.name for m in live]


def test_fuse_review_manual_mod_kept_and_env_live() -> None:
    grid = default_grid()
    ms = _fuse_room(grid, door_state="closed", angle=0.0, no_east=True)
    ctx = LosContext.build({"geometry.los": "on"})
    throw = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    chosen = list(throw) + [BlastModifier.PRONE]
    live, used, _outcome = _resolve_fuse(
        ms,
        overrides={"v": chosen},
        derived={"v": [m.name for m in throw]},
        open_door=True,
    )
    assert BlastModifier.PRONE in used
    live_env = [m for m in live if m.name in {"IN_THE_OPEN", "IN_SMALL_ROOM", "IN_OPEN_TRENCH", "UNDERWATER"}]
    used_env = [m for m in used if m.name in {"IN_THE_OPEN", "IN_SMALL_ROOM", "IN_OPEN_TRENCH", "UNDERWATER"}]
    assert [m.name for m in used_env] == [m.name for m in live_env]


def test_fuse_review_manual_environment_kept() -> None:
    grid = default_grid()
    ms = _fuse_room(grid, door_state="closed", angle=0.0, no_east=True)
    ctx = LosContext.build({"geometry.los": "on"})
    throw = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    chosen = [BlastModifier.IN_THE_OPEN] + [
        m for m in throw if m.name not in {"IN_THE_OPEN", "IN_SMALL_ROOM", "IN_OPEN_TRENCH", "UNDERWATER"}
    ]
    _live, used, _outcome = _resolve_fuse(
        ms,
        overrides={"v": chosen},
        derived={"v": [m.name for m in throw]},
        open_door=False,
    )
    assert BlastModifier.IN_THE_OPEN in used
    assert BlastModifier.IN_SMALL_ROOM not in used


def test_fuse_review_crack_after_throw_matches_live() -> None:
    grid = default_grid()
    ms = _fuse_room(grid, door_state="closed", angle=0.0, no_east=True)
    ctx = LosContext.build({"geometry.los": "on"})
    throw = derive_blast_modifiers(ms, 2, 2, _tok(), _char(), ctx=ctx)
    live, used, _outcome = _resolve_fuse(
        ms,
        overrides={"v": list(throw)},
        derived={"v": [m.name for m in throw]},
        crack=True,
    )
    assert [m.name for m in used] == [m.name for m in live]


def test_fuse_blast_snapshot_and_empty_overrides_round_trip() -> None:
    from phoenix_command.session.domains.impulse_combat_state import PendingGrenadeExplosion
    from phoenix_command.simulations.map_fire_dispatch import _deserialize_blast_mod_overrides

    pend = PendingGrenadeExplosion(
        explosion_id="e1",
        resolve_phase=1,
        resolve_impulse=0,
        shooter_token_id="thr",
        blast_mod_overrides={"v": []},
        blast_mod_derived={"v": ["IN_SMALL_ROOM"]},
    )
    back = PendingGrenadeExplosion.from_dict(pend.to_dict())
    assert back.blast_mod_overrides == {"v": []}
    assert back.blast_mod_derived == {"v": ["IN_SMALL_ROOM"]}
    restored = _deserialize_blast_mod_overrides({"v": []})
    assert restored == {"v": []}


def test_legacy_only_matches_hex_walk() -> None:
    ms = MapState(
        grid=default_grid(),
        layers=[MapLayer(id="ground", name="G")],
        active_layer_id="ground",
    )
    assert count_enclosure_rays(ms, _tok(), ctx=LosContext.build()) == 0
