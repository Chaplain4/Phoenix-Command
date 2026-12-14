"""Z4/Z5a/Z5b unit numbers: ready reach, corridor 90°, margin R8, unknown→long."""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from phoenix_command.geometry.primitives import Segment, Vec2
from phoenix_command.geometry.weapon import muzzle_blocked, sweep_weapon, weapon_segment
from phoenix_command.geometry.weapon_ready import (
    CORRIDOR_HALF_WIDTH_M,
    READY_MARGIN_R8_M,
    WeaponReady,
    corridor_blocks_90deg_turn,
    is_long_class,
    is_pistol_class,
    ready_pose,
    sector_radius_m,
    weapon_length_m,
)
from phoenix_command.geometry.world import GeoSegment, GeoWorld
from phoenix_command.models.enums import WeaponType
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.map_state import HexGridConfig


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _synth(*, length_deployed: float = 33.0) -> Weapon:
    return Weapon(
        name="SynthRifle",
        weight=1.0,
        description="",
        caliber="CAL_556_NATO",
        weapon_type=WeaponType.ASSAULT_RIFLE,
        country="",
        length_deployed=length_deployed,
        length_folded=0.0,
    )


def _corridor_world() -> GeoWorld:
    return GeoWorld(
        revision=0,
        grid=HexGridConfig(),
        segments=[
            GeoSegment("wall_L", Segment(Vec2(-0.45, -2.0), Vec2(-0.45, 2.0))),
            GeoSegment("wall_R", Segment(Vec2(0.45, -2.0), Vec2(0.45, 2.0))),
        ],
        eps_m=1e-6,
    )


@pytest.mark.parametrize(
    "name,ready,expect_block",
    [
        ("M4A1", WeaponReady.SHOULDERED, True),
        ("M4A1", WeaponReady.HIGH_READY, False),
        ("AKM 47", WeaponReady.SHOULDERED, True),
        ("M16A2", WeaponReady.SHOULDERED, True),
        ("Heckler & Koch MP5", WeaponReady.SHOULDERED, False),
        ("M1911A1", WeaponReady.PISTOL_EXTENDED, True),
        ("M1911A1", WeaponReady.PISTOL_COMPRESSED, False),
        ("Glock 17", WeaponReady.PISTOL_EXTENDED, True),
        ("Glock 17", WeaponReady.PISTOL_COMPRESSED, False),
    ],
)
def test_corridor_90_table(name: str, ready: WeaponReady, expect_block: bool) -> None:
    w = _find(name)
    pose = ready_pose(w, ready)
    assert pose is not None
    assert corridor_blocks_90deg_turn(pose.reach_m) is expect_block


def test_section_53_check_radii() -> None:
    m4 = _find("M4A1")
    pose = ready_pose(m4, WeaponReady.SHOULDERED)
    assert pose is not None
    assert abs(pose.reach_m - (weapon_length_m(m4) - 0.30)) < 1e-9
    r = sector_radius_m(pose.reach_m)
    assert abs(r - math.hypot(0.15, pose.reach_m)) < 1e-9
    assert r > CORRIDOR_HALF_WIDTH_M


def test_unknown_weapon_type_is_long_and_sweep_counts() -> None:
    w = SimpleNamespace(
        name="UnknownTypeGun",
        weapon_type="totally_unknown",
        length_deployed=40.0,
        length_folded=0.0,
    )
    assert is_pistol_class(w) is False  # type: ignore[arg-type]
    assert is_long_class(w) is True  # type: ignore[arg-type]
    assert weapon_length_m(w) == pytest.approx(40.0 * 0.0254)  # type: ignore[arg-type]
    pose = ready_pose(w, WeaponReady.SHOULDERED)  # type: ignore[arg-type]
    assert pose is not None
    assert corridor_blocks_90deg_turn(pose.reach_m) is True

    rifle = _synth(length_deployed=40.0)
    # Radius vs corridor half-width still blocks 90° for long unknown types.
    pose = ready_pose(rifle, WeaponReady.SHOULDERED)
    assert pose is not None
    assert corridor_blocks_90deg_turn(pose.reach_m) is True
    # Soft-lock rule (a): final clear can allow a turn that starts in a wall;
    # use a turn that ends still penetrating (worsening) so sweep blocks.
    world = _corridor_world()
    res = sweep_weapon(
        Vec2(0.0, 0.0),
        math.radians(40),
        math.radians(5),
        rifle,
        WeaponReady.SHOULDERED,
        world,
    )
    assert res.blocked is True
    assert res.reason_code == "sweep_blocked"


def test_holstered_no_segment_no_sweep_no_muzzle() -> None:
    pistol = _find("M1911A1")
    ws = weapon_segment(Vec2(0, 0), 0.0, pistol, WeaponReady.HOLSTERED)
    assert ws.segment is None
    world = GeoWorld(revision=0, grid=HexGridConfig(), segments=[], eps_m=1e-6)
    assert (
        sweep_weapon(
            Vec2(0, 0), 0.0, math.pi / 2, pistol, WeaponReady.HOLSTERED, world
        ).blocked
        is False
    )
    assert (
        muzzle_blocked(
            Vec2(0, 0), 0.0, pistol, WeaponReady.HOLSTERED, world
        ).blocked
        is False
    )


def test_margin_r8_constant_is_nonzero() -> None:
    """Mutation guard: R8 margin must stay > 0 (not weakened to 0)."""
    assert READY_MARGIN_R8_M >= 0.05


def test_margin_r8_pistols_under_0327m() -> None:
    """Extended blocks with margin; compressed clears with margin (not barely)."""
    pistols = [
        obj
        for attr in dir(wm)
        for obj in [getattr(wm, attr)]
        if isinstance(obj, Weapon)
        and obj.weapon_type == WeaponType.AUTOMATIC_PISTOL
        and weapon_length_m(obj) < 0.327
    ]
    assert pistols
    for p in pistols:
        ext = ready_pose(p, WeaponReady.PISTOL_EXTENDED)
        comp = ready_pose(p, WeaponReady.PISTOL_COMPRESSED)
        assert ext and comp
        r_ext = sector_radius_m(ext.reach_m)
        r_comp = sector_radius_m(comp.reach_m)
        assert r_ext > CORRIDOR_HALF_WIDTH_M + READY_MARGIN_R8_M
        assert r_comp < CORRIDOR_HALF_WIDTH_M - READY_MARGIN_R8_M


def test_length_inches_to_meters() -> None:
    m4 = _find("M4A1")
    assert weapon_length_m(m4) == pytest.approx(33 * 0.0254)
