"""Corridor golden Z4/Z5a/Z5b — frozen before W3c/d wire."""

from __future__ import annotations

import json
from pathlib import Path

from phoenix_command.geometry.weapon_ready import (
    WeaponReady,
    corridor_blocks_90deg_turn,
    ready_pose,
)
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm

GOLDEN = Path(__file__).with_name("corridor_sweep_golden.json")


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def test_corridor_golden_unchanged() -> None:
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for case in data["cases"]:
        w = _find(case["weapon"])
        pose = ready_pose(w, WeaponReady(case["ready"]))
        assert pose is not None
        assert corridor_blocks_90deg_turn(pose.reach_m) is case["block_90"]
