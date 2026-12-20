"""Wave 2: keyed combat log / nack / preview render on the local language."""

from __future__ import annotations

from phoenix_command.gui.i18n import render_keyed, set_language, tr
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.gui.widgets.combat_log import CombatLogWidget
from phoenix_command.session.domains.combat_state import CombatLogEntry
from phoenix_command.session.game_state import GameState
from phoenix_command.session.serialization import game_state_from_json, game_state_to_json
from phoenix_command.session.sync_protocol import make_intent_nack
from phoenix_command.simulations.note_keys import phrase_key


def test_same_log_entry_renders_en_on_host_and_ru_on_guest() -> None:
    entry = CombatLogEntry(
        message="Fire queued for end of impulse at MPC=1 (Alpha)",
        category="system",
        msg_key="Fire queued for end of impulse at MPC={mpc} ({name})",
        msg_args={"mpc": "1", "name": "Alpha"},
    )
    set_language("en")
    host = render_keyed(entry.message, entry.msg_key, entry.msg_args)
    set_language("ru")
    guest = render_keyed(entry.message, entry.msg_key, entry.msg_args)
    set_language("en")
    assert host == "Fire queued for end of impulse at MPC=1 (Alpha)"
    assert "очеред" in guest.lower() or "Выстрел" in guest
    assert "Alpha" in guest
    assert guest != host


def test_guest_ru_nack_friendly_fire_and_door_swing(qapp) -> None:
    win = MainWindow()
    win._session_role = "guest"
    win._player_id = "guest-1"
    set_language("ru")

    ff = make_intent_nack(
        "i-ff",
        "friendly_fire_unconfirmed",
        player_id="guest-1",
        reason_code="friendly_fire_unconfirmed",
        reason_key="Friendly fire not confirmed",
    )
    win._on_sync_message_received(ff)
    status = win.statusBar().currentMessage()
    assert "friendly_fire_unconfirmed" not in status
    assert "своим" in status.lower() or "подтвержд" in status.lower()

    door = make_intent_nack(
        "i-door",
        "Door swing blocked by Bravo",
        player_id="guest-1",
        reason_code="door_swing_blocked",
        reason_key="Door swing blocked by {who}",
        reason_args={"who": "Bravo"},
    )
    win._on_sync_message_received(door)
    status = win.statusBar().currentMessage()
    assert "Распах" in status or "двери" in status.lower()
    assert "Bravo" in status
    assert door.payload.get("reason_code") == "door_swing_blocked"
    win.close()
    set_language("en")


def test_old_nack_without_reason_key_shows_stored_reason(qapp) -> None:
    set_language("en")
    win = MainWindow()
    win._session_role = "guest"
    win._player_id = "guest-1"
    nack = make_intent_nack(
        "i-old",
        "Token not found",
        player_id="guest-1",
    )
    assert "reason_key" not in (nack.payload or {})
    win._on_sync_message_received(nack)
    assert "Token not found" in win.statusBar().currentMessage()
    win.close()


def test_old_log_without_msg_key_shows_stored_message(qapp) -> None:
    set_language("ru")
    widget = CombatLogWidget()
    widget.set_log_entries(
        [CombatLogEntry(message="Fire queued (legacy)", category="system")]
    )
    assert "Fire queued (legacy)" in widget._log_text.toPlainText()
    set_language("en")


def test_save_round_trip_keeps_msg_key() -> None:
    state = GameState()
    state.combat.combat_log.append(
        CombatLogEntry(
            message="Token not found",
            category="system",
            msg_key="Token not found",
        )
    )
    raw = game_state_to_json(state)
    loaded = game_state_from_json(raw)
    entry = loaded.combat.combat_log[0]
    assert entry.msg_key == "Token not found"
    assert entry.message == "Token not found"


def test_save_without_keys_keeps_plain_message() -> None:
    state = GameState()
    state.combat.combat_log.append(
        CombatLogEntry(message="Fire queued (legacy)", category="system")
    )
    loaded = game_state_from_json(game_state_to_json(state))
    entry = loaded.combat.combat_log[0]
    assert entry.message == "Fire queued (legacy)"
    assert not entry.msg_key


def test_language_switch_redraws_combat_log(qapp) -> None:
    set_language("en")
    win = MainWindow()
    win.combat_log.append_keyed(
        "system",
        "Fire queued for end of impulse at MPC={mpc} ({name})",
        mpc="2",
        name="Alpha",
    )
    assert "Fire queued" in win.combat_log._log_text.toPlainText()
    win._on_ui_language("ru")
    text = win.combat_log._log_text.toPlainText()
    assert "Fire queued" not in text
    assert "Alpha" in text
    win._on_ui_language("en")
    assert "Fire queued" in win.combat_log._log_text.toPlainText()
    win.close()


def test_empty_friendly_fire_names_and_unknown_key() -> None:
    set_language("ru")
    assert tr("Shot may hit {names}. Continue?", names="") 
    assert tr("no.such.wave2.key") == "no.such.wave2.key"
    key, args = phrase_key("friendly_fire_unconfirmed")
    assert key == "Friendly fire not confirmed"
    assert args == {}
    set_language("en")


def test_preview_notes_follow_language(qapp) -> None:
    from phoenix_command.gui.dialogs.map_shot_preview_dialog import MapShotPreviewDialog
    from phoenix_command.session.domains.impulse_combat_state import PendingShotPreview

    preview = PendingShotPreview(
        preview_id="p1",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        notes=["Friendly fire: Alpha, Bravo"],
        note_keys=[{"key": "Friendly fire: {names}", "args": {"names": "Alpha, Bravo"}}],
        cover_notes=["Clear silhouette"],
        cover_note_keys=[{"key": "Clear silhouette", "args": {}}],
    )
    set_language("en")
    dlg = MapShotPreviewDialog(preview, parent=None)
    assert "Friendly fire: Alpha, Bravo" in dlg.notes.toPlainText()
    set_language("ru")
    dlg.retranslate()
    text = dlg.notes.toPlainText()
    assert "Alpha" in text and "Bravo" in text
    assert "Friendly fire:" not in text
    assert "Силуэт" in dlg.cover_notes.toPlainText()
    dlg.close()
    set_language("en")
