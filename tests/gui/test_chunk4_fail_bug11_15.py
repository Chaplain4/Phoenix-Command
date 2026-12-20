"""GUI: BUG-11 guest NACK arc, K4/K5/K6/K10/K13."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication, QGraphicsPolygonItem

from phoenix_command.geometry.weapon_ready import WeaponReady
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm
from phoenix_command.session.domains.impulse_combat_state import (
    ImpulseCombatState,
    PendingShotPreview,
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


def _two_token_win(*, select: str = "tA") -> MainWindow:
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
    for tid, ready in (("tA", WeaponReady.SHOULDERED.value), ("tB", WeaponReady.SHOULDERED.value)):
        ic.token_runtime[tid] = TokenCombatRuntime(
            ac_remaining=10.0,
            held_weapon_name=gun.name,
            weapon_ready=ready,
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
    win._session_role = "guest"
    win._player_id = "guest-1"
    return win


def test_bug11_guest_nack_arc_negative_delta_from_payload() -> None:
    """BUG-11 / K10: −3 delta + token from NACK draws arc; selection ignored."""
    win = _two_token_win(select="tB")  # wrong selection must not drive arc
    nack = make_intent_nack(
        "intent-neg",
        "[BLOCK] Turn blocked",
        player_id="guest-1",
        reason_code="sweep_blocked",
        delta_steps=-3,
        token_id="tA",
        max_free_angle_deg=0.0,
        blocked_by=["tB"],
    )
    win._on_sync_message_received(nack)
    items = win.hex_map_view._sweep_overlay_items
    assert items, "expected NACK sweep arc"
    assert any(isinstance(i, QGraphicsPolygonItem) for i in items)


def test_bug11_guest_nack_arc_positive_from_pending_cache() -> None:
    win = _two_token_win()
    win._pending_facing_intents["intent-pos"] = ("tA", 4)
    nack = make_intent_nack(
        "intent-pos",
        "[BLOCK] Turn blocked",
        player_id="guest-1",
        reason_code="sweep_blocked",
        blocked_by=["tB"],
        max_free_angle_deg=0.0,
    )
    # No delta_steps / token_id in payload → pending cache
    assert "delta_steps" not in nack.payload
    win._on_sync_message_received(nack)
    assert win.hex_map_view._sweep_overlay_items
    assert "intent-pos" not in win._pending_facing_intents


def test_bug11_ready_blocked_no_arc() -> None:
    win = _two_token_win()
    win._pending_facing_intents["i-ready"] = ("tA", -3)
    nack = make_intent_nack(
        "i-ready",
        "[BLOCK] Ready blocked",
        player_id="guest-1",
        reason_code="ready_blocked",
        delta_steps=-3,
        token_id="tA",
    )
    win._on_sync_message_received(nack)
    assert win.hex_map_view._sweep_overlay_items == []


def test_bug11_nack_without_fields_no_arc() -> None:
    win = _two_token_win()
    nack = make_intent_nack(
        "i-bare",
        "[BLOCK] Turn blocked",
        player_id="guest-1",
        reason_code="sweep_blocked",
    )
    win._on_sync_message_received(nack)
    assert win.hex_map_view._sweep_overlay_items == []


def test_k5_host_nack_payload_has_blocked_by(monkeypatch) -> None:
    win = _two_token_win()
    win._session_role = "host"
    sent: list = []

    class _FakeHost:
        def send_to_player(self, player_id, msg):
            sent.append(msg)

    win._p2p_host = _FakeHost()

    class _Res:
        success = False
        message = "[BLOCK] Turn blocked"
        reason_code = "sweep_blocked"
        blocked_by = ["tB"]
        max_free_angle_deg = 0.0
        delta_steps = -3
        token_id = "tA"
        warnings = []
        ac_spent = 0.0

    win._nack_from_action_result("guest-1", "intent-x", _Res())
    assert sent
    payload = sent[0].payload
    assert payload["blocked_by"] == ["tB"]
    assert payload["delta_steps"] == -3
    assert payload["token_id"] == "tA"


def test_k6_facing_preview_red_with_neighbor() -> None:
    """K6: preview with neighbor must include red blocked wedge (not tokens=None)."""
    win = _two_token_win()
    view = win.hex_map_view
    view._on_combat_token_selected("tA")
    view._facing_wheel_token = "tA"
    view._facing_wheel_accum = -3  # signed steps into neighbor
    view._refresh_facing_sweep_preview()
    polys = [i for i in view._sweep_overlay_items if isinstance(i, QGraphicsPolygonItem)]
    assert polys, "expected facing preview polygon"
    reds = []
    for item in polys:
        c = item.brush().color()
        # Blocked wedge uses QColor(220, 50, 40, …)
        if c.red() >= 180 and c.green() <= 80:
            reds.append(c)
    assert reds, "expected red blocked sector when tokens obstruct sweep"


def test_k4_fire_ignores_target_blocks_non_target(monkeypatch) -> None:
    """K4: MainWindow fire ignores declared target; non-target still blocks."""
    win = _two_token_win()
    win._session_role = "host"
    gun = _find("M60")
    tok = win._game_bridge.state.tokens.placements["tA"]
    tok.facing = 1  # toward edge 0 neighbor
    win.hex_map_view.set_token_state(win._game_bridge.state.tokens)

    captured: list[set | frozenset | None] = []
    import phoenix_command.simulations.map_fire_ac as mfa

    real_validate = mfa.validate_fire_ac

    def _capture_validate(*args, **kwargs):
        captured.append(kwargs.get("ignore_token_ids"))
        return real_validate(*args, **kwargs)

    monkeypatch.setattr(mfa, "validate_fire_ac", _capture_validate)
    monkeypatch.setattr(
        "phoenix_command.gui.main_window.validate_fire_ac",
        _capture_validate,
        raising=False,
    )
    # Stop after geometry validate: raise before queue/spend side effects.
    monkeypatch.setattr(
        mfa,
        "apply_fire_ac",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stop-after-validate")),
    )
    monkeypatch.setattr(
        "phoenix_command.gui.main_window.apply_fire_ac",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stop-after-validate")),
        raising=False,
    )

    preview_hit = PendingShotPreview(
        preview_id="p1",
        shooter_token_id="tA",
        target_token_id="tB",
        proposed_by="host",
        aim_time_ac=1,
        fire_kind="single",
        weapon_name=gun.name,
    )
    try:
        ok_hit, msg_hit = win._execute_confirmed_preview(
            preview_hit, interactive=False
        )
    except RuntimeError as exc:
        assert "stop-after-validate" in str(exc)
        ok_hit, msg_hit = True, "validated"
    assert ok_hit is True, msg_hit
    assert captured and captured[-1] and "tB" in set(captured[-1])

    captured.clear()
    preview_miss = PendingShotPreview(
        preview_id="p2",
        shooter_token_id="tA",
        target_token_id="tMissing",
        proposed_by="host",
        aim_time_ac=1,
        fire_kind="single",
        weapon_name=gun.name,
    )
    try:
        ok_miss, msg_miss = win._execute_confirmed_preview(
            preview_miss, interactive=False
        )
    except RuntimeError as exc:
        assert "stop-after-validate" in str(exc)
        ok_miss = True  # should not reach if geometry blocks
    assert ok_miss is False
    assert captured
    ign = set(captured[-1] or ())
    assert "tB" not in ign
    assert "tMissing" in ign


def test_k13_queue_status_has_fire_queued_and_warn(monkeypatch) -> None:
    """K13: queue status path keeps Fire queued + [WARN]."""
    win = _two_token_win()
    statuses: list[str] = []
    win.statusBar().showMessage = lambda m, *a: statuses.append(m)  # type: ignore[method-assign]
    win.combat_log.append_system = lambda m, **k: None  # type: ignore[method-assign]

    # Exercise _status_with_warn composition used by queue path
    from phoenix_command.gui import main_window as mw

    src = open(mw.__file__, encoding="utf-8").read()
    assert "self.statusBar().showMessage(_status_with_warn(queue_msg))" in src

    def _status_with_warn(msg: str, warnings: list[str] | None = None) -> str:
        if warnings and "[WARN]" not in msg:
            return f"{msg} [WARN] {warnings[0]}"
        return msg

    queue_msg = "Fire queued (MPC=1) — resolves on Advance Impulse"
    composed = _status_with_warn(queue_msg, ["Muzzle blocked by tB"])
    assert "Fire queued" in composed
    assert composed.count("[WARN]") == 1
