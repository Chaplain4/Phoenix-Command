"""Chunk #5 Pre: BUG-2026-12-15-01 — kill R7/R9/R10/R11 (+ edge deltas)."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.map_state import (
    HexGridConfig,
    MapLayer,
    MapState,
    empty_layer_geometry,
)
from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.sync_protocol import make_intent_nack
from phoenix_command.simulations.hex_frame import neighbor_hex



def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _two_token_win(*, select: str = "tA", role: str = "guest") -> MainWindow:
    _app()
    win = MainWindow()
    gun = _find("M60")
    chars = {}
    for name in ("A", "B"):
        c = Character(
            name=name,
            strength=10,
            intelligence=10,
            will=10,
            health=10,
            agility=10,
            gun_combat_skill_level=4,
        )
        c.add_gear(gun)
        chars[name] = c
    win._merge_map_characters(chars)

    ms = MapState(
        grid=HexGridConfig(size=60.0, meters_per_hex=0.75),
        layers=[MapLayer(id="ground", name="G", geometry=empty_layer_geometry())],
        active_layer_id="ground",
    )
    win.hex_map_view.set_map_state(ms)
    nq, nr = neighbor_hex(0, 0, 0, "flat")
    tokens = TokenState()
    tokens.placements["tA"] = TokenPlacement(
        token_id="tA",
        q=0,
        r=0,
        facing=1 + 3,
        character_name="A",
        layer_id="ground",
        side_id="A",
    )
    tokens.placements["tB"] = TokenPlacement(
        token_id="tB",
        q=nq,
        r=nr,
        facing=(1 + 6) % 12,
        character_name="B",
        layer_id="ground",
        side_id="B",
    )
    win.hex_map_view.set_token_state(tokens)

    ic = ImpulseCombatState(map_mode="combat")
    for tid in ("tA", "tB"):
        ic.token_runtime[tid] = TokenCombatRuntime(
            ac_remaining=10.0,
            held_weapon_name=gun.name,
            weapon_ready=WeaponReady.SHOULDERED.value,
            weapon_cycled=True,
            stance="standing",
        )
    win.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
    win._game_bridge.state.impulse_combat = ic
    win._game_bridge.state.tokens = tokens
    win._game_bridge.state.meta.house_rules["hr.weapon_sweep"] = "block"
    win._game_bridge.state.meta.house_rules["hr.token_obstacles"] = "all"
    win._game_bridge.state.map = None
    win.hex_map_view._on_combat_token_selected(select)
    win._session_role = role
    win._player_id = "guest-1" if role == "guest" else "host"
    return win


def test_r7_nack_arc_preserves_signed_delta(monkeypatch) -> None:
    """R7: delta_i = int(delta) must keep sign (−3 / +2)."""
    win = _two_token_win(select="tB")
    captured: list[tuple] = []

    def _spy(token_id, delta_steps, *, max_free_deg=None, blocked=False):
        captured.append((token_id, delta_steps, max_free_deg, blocked))

    monkeypatch.setattr(win.hex_map_view, "_draw_facing_sweep_arc", _spy)

    for delta in (-3, 2):
        captured.clear()
        nack = make_intent_nack(
            f"i{delta}",
            "[BLOCK] Turn blocked",
            player_id="guest-1",
            reason_code="sweep_blocked",
            delta_steps=delta,
            token_id="tA",
            max_free_angle_deg=0.0,
        )
        win._on_sync_message_received(nack)
        assert captured, f"expected arc for delta={delta}"
        tid, steps, _, blocked = captured[0]
        assert tid == "tA"
        assert steps == delta
        assert blocked is True


def test_r7_delta_zero_and_pm1_edges(monkeypatch) -> None:
    win = _two_token_win()
    captured: list[tuple] = []
    monkeypatch.setattr(
        win.hex_map_view,
        "_draw_facing_sweep_arc",
        lambda *a, **k: captured.append((a, k)),
    )
    # delta 0 → no arc
    nack0 = make_intent_nack(
        "i0",
        "x",
        player_id="guest-1",
        reason_code="sweep_blocked",
        delta_steps=0,
        token_id="tA",
    )
    win._on_sync_message_received(nack0)
    assert not captured
    # ±1 still draws
    for d in (-1, 1, -3, 3):
        captured.clear()
        nack = make_intent_nack(
            f"id{d}",
            "x",
            player_id="guest-1",
            reason_code="sweep_blocked",
            delta_steps=d,
            token_id="tA",
            max_free_angle_deg=0.0,
        )
        win._on_sync_message_received(nack)
        assert captured
        assert captured[0][0][1] == d


def test_r9_guest_send_stores_pending_facing_cache(monkeypatch) -> None:
    """R9: real guest send path must store (token_id, delta) in pending map."""
    win = _two_token_win(role="guest")
    sent: list = []

    class _FakeGuest:
        def send_message(self, msg):
            sent.append(msg)

    win._p2p_guest = _FakeGuest()
    win._pending_facing_intents.clear()
    win._on_combat_action_requested(
        "tA", "facing_change_60_120", {"delta_steps": -3}
    )
    assert sent
    intent_id = sent[0].payload["intent_id"]
    assert win._pending_facing_intents[intent_id] == ("tA", -3)


def test_r9_old_host_nack_uses_cache_only() -> None:
    """Old host without delta → arc from pending cache only."""
    win = _two_token_win()
    win._pending_facing_intents["legacy"] = ("tA", 2)
    nack = make_intent_nack(
        "legacy",
        "[BLOCK]",
        player_id="guest-1",
        reason_code="sweep_blocked",
    )
    assert "delta_steps" not in nack.payload
    win._on_sync_message_received(nack)
    assert win.hex_map_view._sweep_overlay_items
    assert "legacy" not in win._pending_facing_intents


def test_r10_r11_host_intent_nack_has_delta_and_token(monkeypatch) -> None:
    """R10+R11: host intent → engine → NACK carries delta_steps and token_id."""
    win = _two_token_win(role="host")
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
    tok = win._game_bridge.state.tokens.placements["tA"]
    tok.controlled_by = "guest-1"

    payload = {
        "player_id": "guest-1",
        "intent_id": "intent-face",
        "token_id": "tA",
        "action": "facing_change_60_120",
        "args": {"delta_steps": -3},
    }
    win._handle_player_intent("slot-1", payload)
    assert nacks, "expected INTENT_NACK"
    p = nacks[0].payload
    assert p.get("reason_code") == "sweep_blocked"
    assert p.get("delta_steps") == -3
    assert p.get("token_id") == "tA"


def test_r10_host_stamps_delta_when_engine_omits_it(monkeypatch) -> None:
    """R10: when ActionResult.delta_steps is None, host stamps from intent args."""
    from phoenix_command.simulations.impulse_combat_engine import ActionResult

    win = _two_token_win(role="host")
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
    tok = win._game_bridge.state.tokens.placements["tA"]
    tok.controlled_by = "guest-1"

    def _omit_delta(token_id, action, args, player_id, is_host=False):
        return ActionResult(
            False,
            "[BLOCK] Turn blocked",
            reason_code="sweep_blocked",
            delta_steps=None,
            token_id=None,
        )

    monkeypatch.setattr(win, "_apply_combat_action", _omit_delta)
    payload = {
        "player_id": "guest-1",
        "intent_id": "intent-r10",
        "token_id": "tA",
        "action": "facing_change_60_120",
        "args": {"delta_steps": -3},
    }
    win._handle_player_intent("slot-1", payload)
    assert nacks, "expected INTENT_NACK"
    p = nacks[0].payload
    assert p.get("delta_steps") == -3
    assert p.get("token_id") == "tA"



def test_pending_facing_not_cleared_on_ack_only_nack() -> None:
    """Contract: pending map popped on NACK, not on arbitrary ACK-less success path."""
    win = _two_token_win()
    win._pending_facing_intents["keep"] = ("tA", -3)
    # Non-sweep NACK still pops if intent_id matches (INTENT_NACK handler always pops)
    nack = make_intent_nack(
        "keep",
        "ready",
        player_id="guest-1",
        reason_code="ready_blocked",
        delta_steps=-3,
        token_id="tA",
    )
    win._on_sync_message_received(nack)
    assert "keep" not in win._pending_facing_intents
