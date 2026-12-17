"""Chunk 10 commit 1: door leaf schema and hr.door_swing defaults. LOS unchanged."""

from __future__ import annotations

from phoenix_command.session.domains.house_rules import (
    HOUSE_RULE_DEFAULTS,
    house_rules_from_dict,
)
from phoenix_command.session.domains.map_state import (
    GeoDoorLeaf,
    GeoOpening,
    GeoWall,
    default_door_leaf,
)


def test_missing_door_swing_defaults_off_and_stays_before_lateral() -> None:
    assert HOUSE_RULE_DEFAULTS["hr.door_swing"] == "off"
    keys = list(HOUSE_RULE_DEFAULTS)
    assert keys[-1] == "hr.lateral_occlusion"
    assert keys.index("hr.friendly_fire") < keys.index("hr.door_swing")
    merged = house_rules_from_dict({})
    assert merged["hr.door_swing"] == "off"
    assert merged["hr.friendly_fire"] == "confirm"


def test_opening_without_door_key_round_trip_omits_null() -> None:
    opening = GeoOpening(kind="door", s0=0.2, s1=0.5, state="closed")
    payload = opening.to_dict()
    assert "door" not in payload
    loaded = GeoOpening.from_dict(payload)
    assert loaded.door is None
    window = GeoOpening.from_dict(
        {"kind": "window", "s0": 0.1, "s1": 0.3, "state": "closed"}
    )
    assert "door" not in window.to_dict()


def test_door_leaf_round_trip() -> None:
    leaf = GeoDoorLeaf(hinge_at="s1", swing=-1, angle_deg=30.0)
    opening = GeoOpening(kind="door", s0=0.2, s1=0.6, state="closed", door=leaf)
    loaded = GeoOpening.from_dict(opening.to_dict())
    assert loaded.door is not None
    assert loaded.door.hinge_at == "s1"
    assert loaded.door.swing == -1
    assert loaded.door.angle_deg == 30.0


def test_default_leaf_helper_does_not_mutate_saved_opening() -> None:
    wall = GeoWall(id="w", points=[(0.0, 0.0), (10.0, 0.0)])
    opening = GeoOpening(kind="door", state="closed")
    leaf = default_door_leaf(wall.mat.material, head_height=opening.head_height)
    assert leaf.angle_deg == 0.0
    assert opening.door is None
    assert "door" not in opening.to_dict()
