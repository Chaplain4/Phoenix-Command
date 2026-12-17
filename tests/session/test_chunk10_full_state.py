"""Chunk 10 full_state keeps door leaf, furniture, and hr.door_swing."""

from __future__ import annotations

from phoenix_command.session.domains.map_state import (
    GeoBody,
    GeoDoorLeaf,
    GeoMaterialRef,
    GeoOpening,
    GeoWall,
    MapState,
)
from phoenix_command.session.game_state import GameState
from phoenix_command.session.sync_protocol import make_full_state_message
from tests.geometry.builders import default_grid, layer_with_geometry


def test_full_state_keeps_leaf_furniture_and_door_swing() -> None:
    opening = GeoOpening(
        kind="door",
        s0=0.2,
        s1=0.5,
        state="closed",
        door=GeoDoorLeaf(angle_deg=30.0),
    )
    wall = GeoWall(id="gd", points=[(0.0, 0.0), (100.0, 0.0)], openings=[opening])
    body = GeoBody(
        id="tbl",
        polygon=[(10.0, 10.0), (40.0, 10.0), (40.0, 30.0), (10.0, 30.0)],
        mat=GeoMaterialRef(z_high=0.75),
        climbable=True,
    )
    layer = layer_with_geometry(walls={"gd": wall}, bodies={"tbl": body})
    state = GameState()
    state.map = MapState(grid=default_grid(), layers=[layer], active_layer_id="ground")
    state.meta.house_rules["hr.door_swing"] = "block"
    msg = make_full_state_message(state)
    restored = GameState.from_dict(msg.payload["state"] if "state" in msg.payload else msg.payload)
    # Protocol helper may wrap state; accept either shape.
    if restored.map is None and isinstance(msg.payload.get("state"), dict):
        restored = GameState.from_dict(msg.payload["state"])
    if restored.map is None:
        restored = GameState.from_dict(msg.payload)
    assert restored.meta.house_rules["hr.door_swing"] == "block"
    geo = restored.map.layers[0].geometry
    door = geo["walls"]["gd"].openings[0]
    assert door.door is not None
    assert abs(door.door.angle_deg - 30.0) < 1e-6
    assert geo["bodies"]["tbl"].climbable is True
