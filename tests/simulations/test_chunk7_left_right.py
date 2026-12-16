"""Chunk 7 Pre B: Table 1 left/right labels match anatomy; silhouettes use geometric θ."""

from __future__ import annotations

import json
from pathlib import Path

from phoenix_command.models.enums import AdvancedHitLocation
from phoenix_command.session.domains.map_state import HexGridConfig
from phoenix_command.simulations.hex_frame import (
    relative_azimuth_deg,
    relative_orientation,
)
from phoenix_command.simulations.map_cover import lateral_column_for_location

_GOLDEN = Path(__file__).with_name("orientation_labels_pre_lr_fix.json")


def test_pre_lr_golden_snapshot_not_rewritten() -> None:
    data = json.loads(_GOLDEN.read_text(encoding="utf-8"))
    assert data["labels"]["south_0_2"] == "left_side"
    assert data["labels"]["north_0_-2"] == "right_side"
    assert data["labels"]["east_2_0"] == "front"
    assert data["labels"]["west_-2_0"] == "rear"


def test_relative_orientation_south_is_right_north_is_left() -> None:
    grid = HexGridConfig()
    # Target (0,0) facing east. Shooter south opens the right flank.
    assert relative_orientation(0, 0, 0, 0, 2, grid) == "right_side"
    assert relative_orientation(0, 0, 0, 0, -2, grid) == "left_side"
    assert relative_orientation(0, 0, 0, 2, 0, grid) == "front"
    assert relative_orientation(0, 0, 0, -2, 0, grid) == "rear"


def test_fixed_labels_are_swap_of_pre_fix_golden() -> None:
    grid = HexGridConfig()
    golden = json.loads(_GOLDEN.read_text(encoding="utf-8"))["labels"]
    now = {
        "south_0_2": relative_orientation(0, 0, 0, 0, 2, grid),
        "north_0_-2": relative_orientation(0, 0, 0, 0, -2, grid),
        "east_2_0": relative_orientation(0, 0, 0, 2, 0, grid),
        "west_-2_0": relative_orientation(0, 0, 0, -2, 0, grid),
    }
    assert now["east_2_0"] == golden["east_2_0"]
    assert now["west_-2_0"] == golden["west_-2_0"]
    assert now["south_0_2"] == "right_side"
    assert now["north_0_-2"] == "left_side"
    assert now["south_0_2"] != golden["south_0_2"]
    assert now["north_0_-2"] != golden["north_0_-2"]


def test_side_pf_columns_follow_bearing_not_orientation_label() -> None:
    grid = HexGridConfig()
    # Shooter at (0,0), target at (4,0) facing toward shooter (west = 6).
    # Open anatomical side columns stay L/R from facing+bearing, independent of
    # the Table 1 left/right label.
    c_left = lateral_column_for_location(
        AdvancedHitLocation.ARM_FLESH_LEFT,
        target_facing=6,
        target_q=4,
        target_r=0,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    c_right = lateral_column_for_location(
        AdvancedHitLocation.ARM_FLESH_RIGHT,
        target_facing=6,
        target_q=4,
        target_r=0,
        shooter_q=0,
        shooter_r=0,
        grid=grid,
    )
    assert {c_left, c_right} == {"L", "R"}
    assert relative_orientation(6, 4, 0, 0, 0, grid) == "front"


def test_relative_azimuth_south_is_minus_90() -> None:
    grid = HexGridConfig()
    theta = relative_azimuth_deg(0, 0, 0, 0, 2, grid)
    assert abs(theta - (-90.0)) < 0.01
    theta_n = relative_azimuth_deg(0, 0, 0, 0, -2, grid)
    assert abs(theta_n - 90.0) < 0.01
    # Same-hex is defined as 0.
    assert relative_azimuth_deg(0, 0, 0, 0, 0, grid) == 0.0
