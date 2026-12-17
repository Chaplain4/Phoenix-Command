"""Guest geo open_door NACK when swing is blocked."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.geometry.world import meters_per_px
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.gui.utils.hex_geometry import axial_to_pixel
from phoenix_command.models.character import Character
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import GeoDoorLeaf, GeoOpening, GeoWall, MapState
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from tests.geometry.builders import default_grid, layer_with_geometry


def test_guest_open_door_nack_door_swing_blocked() -> None:
    _ = QApplication.instance() or QApplication([])
    win = MainWindow()
    grid = default_grid()
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    opening = GeoOpening(
        kind="door",
        s0=0.35,
        s1=0.65,
        state="closed",
        door=GeoDoorLeaf(angle_deg=0.0),
    )
    wall = GeoWall(
        id="gd",
        points=[(cx + 0.15 / mpp, cy - 1.2 / mpp), (cx + 0.15 / mpp, cy + 1.2 / mpp)],
        openings=[opening],
    )
    layer = layer_with_geometry(walls={"gd": wall})
    win.hex_map_view.set_map_state(
        MapState(grid=grid, layers=[layer], active_layer_id="ground")
    )
    char = Character(
        name="Fighter",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    win._merge_map_characters({"Fighter": char, "Ally": char})
    tokens = TokenState()
    tokens.placements["t1"] = TokenPlacement(
        token_id="t1",
        character_name="Fighter",
        q=2,
        r=2,
        facing=0,
        layer_id="ground",
        controlled_by="guest-1",
    )
    tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.35,
        offset_y=0.15,
        controlled_by="host",
    )
    win.hex_map_view.set_token_state(tokens)
    ic = ImpulseCombatState(map_mode="combat")
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=8.0, stance="standing")
    ic.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    win.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
    win._game_bridge.state.impulse_combat = ic
    win._game_bridge.state.tokens = tokens
    win._game_bridge.state.map = win.hex_map_view.get_map_state()
    win._game_bridge.state.meta.house_rules["hr.door_swing"] = "block"
    win._game_bridge.state.meta.house_rules["hr.body_footprint"] = "on"
    win._session_role = "host"
    win._player_id = "host"
    nacks: list = []

    class _FakeHost:
        def player_id_for_slot(self, slot_id):
            return "guest-1"

        def send_to_player(self, player_id, msg):
            nacks.append(msg)

        def send_message_to_slot(self, slot_id, msg):
            nacks.append(msg)

    win._p2p_host = _FakeHost()
    payload = {
        "player_id": "guest-1",
        "intent_id": "intent-door",
        "token_id": "t1",
        "action": "open_door",
        "args": {},
    }
    win._handle_player_intent("slot-1", payload)
    assert nacks, "expected INTENT_NACK"
    assert nacks[0].payload.get("reason_code") == "door_swing_blocked"
    live = win._game_bridge.state.map.layers[0].geometry["walls"]["gd"]
    op = live.openings[0]
    assert op.state == "closed"
    assert op.door is None or op.door.angle_deg == 0.0
    win.hide()
    win.deleteLater()


def test_guest_warn_open_door_logs_on_host() -> None:
    _ = QApplication.instance() or QApplication([])
    win = MainWindow()
    grid = default_grid()
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    opening = GeoOpening(
        kind="door",
        s0=0.35,
        s1=0.65,
        state="closed",
        door=GeoDoorLeaf(angle_deg=0.0),
    )
    wall = GeoWall(
        id="gd",
        points=[(cx + 0.15 / mpp, cy - 1.2 / mpp), (cx + 0.15 / mpp, cy + 1.2 / mpp)],
        openings=[opening],
    )
    layer = layer_with_geometry(walls={"gd": wall})
    win.hex_map_view.set_map_state(
        MapState(grid=grid, layers=[layer], active_layer_id="ground")
    )
    char = Character(
        name="Fighter",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    win._merge_map_characters({"Fighter": char, "Ally": char})
    tokens = TokenState()
    tokens.placements["t1"] = TokenPlacement(
        token_id="t1",
        character_name="Fighter",
        q=2,
        r=2,
        facing=0,
        layer_id="ground",
        controlled_by="guest-1",
    )
    tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        character_name="Ally",
        q=2,
        r=2,
        layer_id="ground",
        offset_x=0.35,
        offset_y=0.15,
        controlled_by="host",
    )
    win.hex_map_view.set_token_state(tokens)
    ic = ImpulseCombatState(map_mode="combat")
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=8.0, stance="standing")
    ic.token_runtime["t2"] = TokenCombatRuntime(stance="standing")
    win.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
    win._game_bridge.state.impulse_combat = ic
    win._game_bridge.state.tokens = tokens
    win._game_bridge.state.map = win.hex_map_view.get_map_state()
    win._game_bridge.state.meta.house_rules["hr.door_swing"] = "warn"
    win._game_bridge.state.meta.house_rules["hr.body_footprint"] = "on"
    win._session_role = "host"
    win._player_id = "host"

    class _FakeHost:
        def player_id_for_slot(self, slot_id):
            return "guest-1"

        def send_to_player(self, player_id, msg):
            return None

        def send_message_to_slot(self, slot_id, msg):
            return None

    win._p2p_host = _FakeHost()
    win.combat_log.clear()
    win._handle_player_intent(
        "slot-1",
        {
            "player_id": "guest-1",
            "intent_id": "intent-warn",
            "token_id": "t1",
            "action": "open_door",
            "args": {},
        },
    )
    text = win.combat_log._log_text.toPlainText()
    assert "[WARN]" in text
    assert "Door swing blocked" in text
    win.hide()
    win.deleteLater()


def test_guest_crack_door_nack_door_swing_blocked() -> None:
    _ = QApplication.instance() or QApplication([])
    win = MainWindow()
    grid = default_grid()
    cx, cy = axial_to_pixel(2, 2, grid)
    mpp = meters_per_px(grid)
    opening = GeoOpening(
        kind="door",
        s0=0.35,
        s1=0.65,
        state="closed",
        door=GeoDoorLeaf(hinge_at="s0", swing=1, angle_deg=0.0),
    )
    wall = GeoWall(
        id="gd",
        points=[(cx + 0.5 / mpp, cy - 1.2 / mpp), (cx + 0.5 / mpp, cy + 1.2 / mpp)],
        openings=[opening],
    )
    layer = layer_with_geometry(walls={"gd": wall})
    win.hex_map_view.set_map_state(
        MapState(grid=grid, layers=[layer], active_layer_id="ground")
    )
    char = Character(
        name="Fighter",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    win._merge_map_characters({"Fighter": char})
    tokens = TokenState()
    tokens.placements["t1"] = TokenPlacement(
        token_id="t1",
        character_name="Fighter",
        q=2,
        r=2,
        facing=0,
        layer_id="ground",
        controlled_by="guest-1",
    )
    win.hex_map_view.set_token_state(tokens)
    ic = ImpulseCombatState(map_mode="combat")
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=8.0, stance="standing")
    win.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
    win._game_bridge.state.impulse_combat = ic
    win._game_bridge.state.tokens = tokens
    win._game_bridge.state.map = win.hex_map_view.get_map_state()
    win._game_bridge.state.meta.house_rules["hr.door_swing"] = "off"
    win._game_bridge.state.meta.house_rules["hr.body_footprint"] = "on"
    win._session_role = "host"
    win._player_id = "host"
    nacks: list = []

    class _FakeHost:
        def player_id_for_slot(self, slot_id):
            return "guest-1"

        def send_to_player(self, player_id, msg):
            nacks.append(msg)

        def send_message_to_slot(self, slot_id, msg):
            nacks.append(msg)

    win._p2p_host = _FakeHost()
    win._handle_player_intent(
        "slot-1",
        {
            "player_id": "guest-1",
            "intent_id": "intent-crack",
            "token_id": "t1",
            "action": "crack_door",
            "args": {},
        },
    )
    assert nacks, "expected INTENT_NACK"
    assert nacks[0].payload.get("reason_code") == "door_swing_blocked"
    live = win._game_bridge.state.map.layers[0].geometry["walls"]["gd"]
    op = live.openings[0]
    assert op.state == "closed"
    assert op.door is None or abs(float(op.door.angle_deg)) < 1e-9
    win.hide()
    win.deleteLater()
