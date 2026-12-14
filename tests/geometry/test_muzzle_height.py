"""Z15/Z16: muzzle blocked by height band, not only blocks_movement."""

from __future__ import annotations

from phoenix_command.geometry.primitives import Segment, Vec2
from phoenix_command.geometry.weapon import muzzle_blocked
from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.geometry.world import GeoSegment, GeoWorld
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.map_state import HexGridConfig
from phoenix_command.simulations.map_cover import muzzle_height


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _world(*segs: GeoSegment) -> GeoWorld:
    return GeoWorld(revision=0, grid=HexGridConfig(), segments=list(segs), eps_m=1e-4)


def test_low_furniture_does_not_block_shouldered_muzzle() -> None:
    m4 = _find("M4A1")
    # Standing shouldered muzzle ~1.5 m; furniture z_high=0.75
    wall = GeoSegment(
        "desk",
        Segment(Vec2(0.2, -0.5), Vec2(0.2, 0.5)),
        blocks_movement=True,
        z_low=0.0,
        z_high=0.75,
    )
    res = muzzle_blocked(
        Vec2(0, 0), 0.0, m4, WeaponReady.SHOULDERED, _world(wall), "standing"
    )
    assert res.blocked is False


def test_full_wall_blocks_muzzle() -> None:
    m4 = _find("M4A1")
    wall = GeoSegment(
        "wall",
        Segment(Vec2(0.2, -1.0), Vec2(0.2, 1.0)),
        blocks_movement=True,
        z_low=0.0,
        z_high=2.5,
    )
    res = muzzle_blocked(
        Vec2(0, 0), 0.0, m4, WeaponReady.SHOULDERED, _world(wall), "standing"
    )
    assert res.blocked is True
    assert res.reason_code == "muzzle_blocked"


def test_window_sill_eps_boundary() -> None:
    m4 = _find("M4A1")
    z = muzzle_height("standing")  # 1.5
    # Window opening: solid only below sill / above head — model as slab under sill.
    sill = 1.5
    below = GeoSegment(
        "sill_body",
        Segment(Vec2(0.25, -1.0), Vec2(0.25, 1.0)),
        blocks_movement=True,
        z_low=0.0,
        z_high=sill - 0.02,
    )
    assert (
        muzzle_blocked(
            Vec2(0, 0), 0.0, m4, WeaponReady.SHOULDERED, _world(below), "standing"
        ).blocked
        is False
    )
    through = GeoSegment(
        "glass_band",
        Segment(Vec2(0.25, -1.0), Vec2(0.25, 1.0)),
        blocks_movement=True,
        z_low=sill - 0.02,
        z_high=sill + 0.02,
    )
    assert (
        muzzle_blocked(
            Vec2(0, 0), 0.0, m4, WeaponReady.SHOULDERED, _world(through), "standing"
        ).blocked
        is True
    )


def test_ignore_height_mutation_would_block_low_furniture() -> None:
    m4 = _find("M4A1")
    desk = GeoSegment(
        "desk",
        Segment(Vec2(0.2, -0.5), Vec2(0.2, 0.5)),
        blocks_movement=True,
        z_low=0.0,
        z_high=0.75,
    )
    assert (
        muzzle_blocked(
            Vec2(0, 0),
            0.0,
            m4,
            WeaponReady.SHOULDERED,
            _world(desk),
            "standing",
            ignore_height=True,
        ).blocked
        is True
    )
