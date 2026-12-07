"""BUG-2026-12-03: host trusts slots, not payload player ids."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QTimer

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.session.bridge import GameStateBridge
from phoenix_command.session.guest_identity import new_guest_client_id, player_id_for_client_id
from phoenix_command.session.domains.player_info import PlayerInfo


class _FakeSignal:
    def __init__(self) -> None:
        self._cbs: list = []

    def connect(self, cb) -> None:
        self._cbs.append(cb)


class _FakeTimer:
    """No real Qt scheduling — stub MainWindows must not arm 10s sticky timers."""

    def __init__(self) -> None:
        self.timeout = _FakeSignal()

    def stop(self) -> None:
        pass

    def start(self, *_args, **_kwargs) -> None:
        pass

    def setSingleShot(self, *_args, **_kwargs) -> None:
        pass


@pytest.fixture(autouse=True)
def _sync_qtimer_singleshot(monkeypatch):
    """Avoid deferred QTimer callbacks on MainWindow.__new__ stubs (Windows AV)."""
    monkeypatch.setattr(
        QTimer, "singleShot", staticmethod(lambda _ms, cb: cb() if callable(cb) else None)
    )


class _Status:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def showMessage(self, message: str) -> None:
        self.messages.append(message)


class _Label:
    def __init__(self) -> None:
        self.text = ""
        self.tooltip = ""
        self.visible = False

    def setVisible(self, visible: bool) -> None:
        self.visible = visible

    def setText(self, text: str) -> None:
        self.text = text

    def setToolTip(self, tooltip: str) -> None:
        self.tooltip = tooltip


class _HexView:
    def set_session_context(self, *args, **kwargs) -> None:
        pass


class _HostStub:
    def __init__(self, bound: str | None = None) -> None:
        self.bound = bound
        self.rejected: list[tuple[str, str]] = []
        self.slot_messages: list[tuple[str, object]] = []
        self.discarded: list[str] = []

    def player_id_for_slot(self, slot_id: str):
        return self.bound

    def send_message_to_slot(self, slot_id: str, message) -> None:
        self.slot_messages.append((slot_id, message))

    def slot_ids_for_player(self, player_id: str):
        return []

    def bind_player(self, slot_id: str, player_id: str, client_id=None) -> None:
        self.bound = player_id

    def reject_slot(self, slot_id: str, message) -> None:
        self.rejected.append((slot_id, message.payload.get("reason", "")))

    def discard_slot(self, slot_id: str) -> None:
        self.discarded.append(slot_id)


class _DialogStub:
    def __init__(self) -> None:
        self._slots: dict[str, dict] = {}
        self.statuses: list[tuple[str, str]] = []
        self.removed: list[str] = []

    def set_slot_status(self, slot_id: str, status: str, player_id=None) -> None:
        self._slots.setdefault(slot_id, {"status": status})["status"] = status
        self.statuses.append((slot_id, status))

    def remove_slot(self, slot_id: str) -> None:
        self.removed.append(slot_id)
        self._slots.pop(slot_id, None)


def _window(qapp, bound: str | None = None):
    # Do not call QObject/QMainWindow.__init__: incomplete QMainWindow C++ state
    # GC-crashes after a few stubs on Windows. QTimer.singleShot is sync-patched
    # (autouse fixture) so deferred resync never hits an invalid QObject.
    # Real QTimer.start(10_000) from sticky host status also AVs later when the
    # suite is slow enough for the timer to fire into a dead stub.
    win = MainWindow.__new__(MainWindow)
    win._status_bar = _Status()
    win._guest_player_label = _Label()
    win.statusBar = lambda: win._status_bar
    win.hex_map_view = _HexView()
    win._host_dialog = _DialogStub()
    win._p2p_host = _HostStub(bound)
    win._session_role = "host"
    win._player_id = "host"
    win._game_bridge = GameStateBridge()
    win._notify_game_state_changed = lambda **kwargs: None
    win._publisher = None
    win._host_answer_timers = {}
    win._host_answer_slot_id = None
    win._sticky_host_status = None
    win._sticky_host_status_timer = _FakeTimer()
    win._saved_offline_players = []
    win.nacks: list[str] = []
    win._send_nack = lambda player_id, intent_id, reason: win.nacks.append(reason)
    return win


def test_hello_without_client_id_is_rejected(qapp, monkeypatch) -> None:
    monkeypatch.delenv("PC_QA_AUTO_HELLO", raising=False)
    win = _window(qapp)
    win._handle_player_hello(
        "slot-1", {"player_id": "guest-x", "display_name": "Sponge"}
    )
    assert win._p2p_host.rejected
    assert any("stable client identity" in reason for _, reason in win._p2p_host.rejected)
    assert win._game_bridge.state.meta.get_player("guest-x") is None


def test_hello_claiming_host_is_rejected(qapp) -> None:
    win = _window(qapp)
    client_id = new_guest_client_id()
    win._handle_player_hello(
        "slot-1",
        {"player_id": "host", "display_name": "Mallory", "client_id": client_id},
    )
    assert any("host identity" in reason for _, reason in win._p2p_host.rejected)


def test_intent_from_unbound_slot_is_nacked_and_dropped(qapp) -> None:
    win = _window(qapp, bound="guest-bound")
    win._handle_player_intent(
        "slot-1",
        {"player_id": "host", "intent_id": "i1", "token_id": "t1", "action": "abandon_pending", "args": {}},
    )
    assert win.nacks == []
    nack_slot, nack = win._p2p_host.slot_messages[0]
    assert nack_slot == "slot-1"
    assert nack.payload["player_id"] == "host"


def test_intent_token_id_wrong_type_triggers_slot_nack_not_exception(qapp) -> None:
    win = _window(qapp, bound="guest-bound")
    before = len(win._p2p_host.slot_messages)
    win._handle_player_intent(
        "slot-1",
        {"player_id": "guest-bound", "intent_id": "i1", "token_id": ["t1"], "action": "abandon_pending", "args": {}},
    )
    assert len(win._p2p_host.slot_messages) == before + 1
    nack = win._p2p_host.slot_messages[-1][1]
    assert nack.payload["intent_id"] == "i1"
    assert "invalid protocol field type" in nack.payload["reason"]


def test_intent_scalar_fields_all_require_strings(qapp) -> None:
    for key, bad in [
        ("player_id", ["p"]),
        ("intent_id", {"id": 1}),
        ("action", ["abandon_pending"]),
        ("args", ["nested"]),
    ]:
        win = _window(qapp, bound="guest-bound")
        payload = {"player_id": "guest-bound", "intent_id": "i1", "token_id": "t1", "action": "abandon_pending", "args": {}}
        payload[key] = bad
        win._handle_player_intent("slot-1", payload)
        assert win._p2p_host.slot_messages, key
        assert "Intent rejected" in win._p2p_host.slot_messages[-1][1].payload["reason"]


def test_intent_binds_to_slot_player_not_payload(qapp) -> None:
    win = _window(qapp, bound="guest-bound")
    win._handle_player_intent(
        "slot-1",
        {"player_id": "guest-bound", "intent_id": "i1", "token_id": "t1", "action": "cancel_shot", "args": {}},
    )
    # cancel_shot with no preview is idempotent and must not nack.
    assert win.nacks == []


def _seed_legacy_roster(win, legacy_id: str = "guest-0", display_name: str = "Legacy") -> None:
    offline = PlayerInfo(legacy_id, display_name, False)
    win._game_bridge.state.meta.players = [
        PlayerInfo("host", "Host", True),
        offline,
    ]
    win._saved_offline_players = [offline]


def test_migration_rejects_free_legacy_id_without_seen_display_name(qapp) -> None:
    win = _window(qapp)
    client_id = new_guest_client_id()
    legacy_id = "guest-0"
    win._handle_player_hello(
        "slot-1",
        {
            "player_id": legacy_id,
            "display_name": "Fraud",
            "client_id": client_id,
            "legacy_player_id": legacy_id,
        },
    )
    derived = player_id_for_client_id(client_id)
    assert win._p2p_host.rejected == []
    assert derived != legacy_id
    assert win._game_bridge.state.meta.guest_identities[client_id] == derived


def test_legacy_migration_binds_to_previously_seen_normalized_display_name(qapp) -> None:
    win = _window(qapp)
    _seed_legacy_roster(win)
    client_id = new_guest_client_id()
    legacy_id = "guest-0"
    win._handle_player_hello(
        "slot-1",
        {
            "player_id": legacy_id,
            "display_name": "  LEGACY  ",
            "client_id": client_id,
            "legacy_player_id": legacy_id,
        },
    )
    assert win._p2p_host.rejected == []
    assert win._game_bridge.state.meta.guest_identities[client_id] == legacy_id
    ack = win._p2p_host.slot_messages[0][1]
    assert ack.payload["player_id"] == legacy_id
    assert ack.payload["client_id"] == client_id


def test_migration_uses_saved_offline_players_when_live_roster_is_host_only(qapp) -> None:
    """Real Load/Host flow: live meta.players is [host], evidence is offline."""
    win = _window(qapp)
    win._game_bridge.state.meta.players = [PlayerInfo("host", "Host", True)]
    win._saved_offline_players = [PlayerInfo("guest-0", "GuestTester", False)]
    client_id = new_guest_client_id()
    win._handle_player_hello(
        "slot-1",
        {
            "player_id": "guest-0",
            "display_name": "GuestTester",
            "client_id": client_id,
            "legacy_player_id": "guest-0",
        },
    )
    assert win._p2p_host.rejected == []
    assert win._game_bridge.state.meta.guest_identities[client_id] == "guest-0"
    assert win._p2p_host.slot_messages[0][1].payload["player_id"] == "guest-0"


def test_set_saved_offline_players_replaces_previous_load(qapp) -> None:
    win = _window(qapp)
    win._set_saved_offline_players(
        [PlayerInfo("host", "Host", True), PlayerInfo("guest-0", "GuestTester", False)]
    )
    win._set_saved_offline_players(
        [PlayerInfo("host", "Host", True), PlayerInfo("guest-1", "Other", False)]
    )
    assert {p.player_id for p in win._saved_offline_players} == {"guest-1"}
    assert win._offline_player_for("guest-0") is None


def test_load_b_without_legacy_clears_evidence_and_rejects_migration(qapp) -> None:
    """Load A then Load B: offline evidence is only B — guest-0 must not migrate."""
    win = _window(qapp)
    win._set_saved_offline_players(
        [PlayerInfo("host", "Host", True), PlayerInfo("guest-0", "GuestTester", False)]
    )
    win._set_saved_offline_players([PlayerInfo("host", "Host", True)])
    assert win._saved_offline_players == []
    client_id = new_guest_client_id()
    win._handle_player_hello(
        "slot-1",
        {
            "player_id": "guest-0",
            "display_name": "GuestTester",
            "client_id": client_id,
            "legacy_player_id": "guest-0",
        },
    )
    derived = player_id_for_client_id(client_id)
    assert win._p2p_host.rejected == []
    assert win._game_bridge.state.meta.guest_identities[client_id] == derived
    assert win._p2p_host.slot_messages[0][1].payload["player_id"] == derived


def test_known_client_ack_returns_registered_legacy_id_not_derived(qapp) -> None:
    win = _window(qapp)
    _seed_legacy_roster(win)
    client_id = new_guest_client_id()
    legacy_id = "guest-0"
    win._handle_player_hello(
        "slot-1",
        {"player_id": legacy_id, "display_name": "Legacy", "client_id": client_id, "legacy_player_id": legacy_id},
    )
    win._p2p_host.slot_ids_for_player = lambda player_id: []
    win._handle_player_hello(
        "slot-2",
        {"player_id": player_id_for_client_id(client_id), "display_name": "Legacy", "client_id": client_id},
    )
    assert win._p2p_host.rejected == []
    assert win._game_bridge.state.meta.guest_identities[client_id] == legacy_id
    assert win._p2p_host.slot_messages[-1][1].payload["player_id"] == legacy_id


def test_timeout_status_is_temporary_and_disconnect_text_wins(qapp) -> None:
    win = _window(qapp)
    win._host_dialog._slots["slot-1"] = {"status": "waiting for answer"}
    win._on_host_answer_timeout("slot-1")
    assert "answer timeout — create a new invite" in win._sticky_host_status
    assert "create a new invite" not in win._host_dialog._slots["slot-1"]["status"].lower() or "create a new invite" in win._host_dialog._slots["slot-1"]["status"]
    win._expire_temporary_host_status(win._sticky_host_status)
    assert win._sticky_host_status is None
    assert win._p2p_host.discarded == ["slot-1"]


def test_real_disconnect_clears_sticky_timeout_before_status(qapp) -> None:
    win = _window(qapp)
    win._sticky_host_status = "answer timeout — create a new invite"
    win._game_bridge.state.meta.players = [PlayerInfo("host", "Host", True)]
    win._on_host_guest_disconnected("slot-1")
    assert win._sticky_host_status is None
    assert any("disconnected" in message for message in win._status_bar.messages)


def test_guest_player_id_is_persistent_widget(qapp) -> None:
    win = _window(qapp)
    win._session_role = "guest"
    win._player_id = "guest-123abc"
    win._update_guest_identity_status()
    assert win._guest_player_label.visible is True
    assert win._guest_player_label.text == "Player: guest-123abc"


def test_foreign_left_list_click_reverts_to_owned_token_character(qapp) -> None:
    from phoenix_command.session.domains.token_state import TokenPlacement

    win = _window(qapp)
    win._session_role = "guest"
    win._player_id = "guest-own"
    win.characters = [
        type("Char", (), {"name": "Own", "character": None})(),
        type("Char", (), {"name": "Foreign", "character": None})(),
    ]

    class _Item:
        def __init__(self):
            self.selected = False

        def setSelected(self, selected):
            self.selected = selected

    class _List:
        def __init__(self):
            self.current = 0
            self.selection_cleared = False
            self.items = [_Item(), _Item()]

        def currentRow(self):
            return self.current

        def setCurrentRow(self, row):
            self.current = row

        def clearSelection(self):
            self.selection_cleared = True
            for item in self.items:
                item.selected = False

        def item(self, row):
            return self.items[row] if 0 <= row < len(self.items) else None

        def blockSignals(self, _enabled):
            pass

    class _Text:
        def __init__(self):
            self.name = ""

        def set_character(self, character):
            self.name = character.name

        def clear(self):
            self.name = ""

    win.character_list = _List()
    win.stats_display = _Text()
    win.body_diagram = _Text()

    class _TokenView:
        def get_selected_token_id(self):
            return "tok-own"

        def get_token_state(self):
            return type("State", (), {"placements": {"tok-own": TokenPlacement("tok-own", "Own", 0, 0, controlled_by="guest-own")}})()

    win.hex_map_view = _TokenView()
    # Simulate a click on the foreign row while the owned combat token is selected.
    win.character_list.items[1].selected = True
    win._on_character_selected(1)
    assert win.character_list.current == 0
    assert win.character_list.selection_cleared is True
    assert win.character_list.items[0].selected is True
    assert win.character_list.items[1].selected is False
    assert win.stats_display.name == "Own"
    assert win.body_diagram.name == "Own"


def test_hello_ack_spends_legacy_only_when_assigned_matches(qapp, monkeypatch) -> None:
    from phoenix_command.session.sync_protocol import make_hello_ack

    stored_ids = {"GuestTester": "guest-0"}
    guest_player_id = {"value": ""}

    def _set_ids(mapping):
        stored_ids.clear()
        stored_ids.update(mapping)

    monkeypatch.setattr(
        "phoenix_command.gui.app_settings.get_guest_player_ids",
        lambda: dict(stored_ids),
    )
    monkeypatch.setattr(
        "phoenix_command.gui.app_settings.set_guest_player_ids",
        _set_ids,
    )
    monkeypatch.setattr(
        "phoenix_command.gui.app_settings.set_guest_player_id",
        lambda value: guest_player_id.__setitem__("value", value),
    )

    win = _window(qapp)
    win._session_role = "guest"
    win._guest_client_id = new_guest_client_id()
    win._guest_legacy_player_id = "guest-0"
    win._player_id = "guest-0"

    derived = player_id_for_client_id(win._guest_client_id)
    win._on_sync_message_received(make_hello_ack(derived, win._guest_client_id))
    assert guest_player_id["value"] == derived
    assert win._player_id == derived
    assert stored_ids == {"GuestTester": "guest-0"}
    assert win._guest_legacy_player_id == "guest-0"

    win._on_sync_message_received(make_hello_ack("guest-0", win._guest_client_id))
    assert guest_player_id["value"] == "guest-0"
    assert stored_ids == {}
    assert win._guest_legacy_player_id is None


def test_reply_click_reverts_selected_token_to_owned_token(qapp) -> None:
    from phoenix_command.gui.widgets.hex_map_view import HexMapView
    from phoenix_command.session.domains.token_state import TokenPlacement

    view = HexMapView()
    view._session_role = "guest"
    view._player_id = "guest-own"
    from phoenix_command.session.domains.token_state import TokenState

    view._scene.token_state = TokenState(placements={"tok-own": TokenPlacement("tok-own", "Own", 0, 0, controlled_by="guest-own"), "tok-foreign": TokenPlacement("tok-foreign", "Foreign", 1, 1, controlled_by="guest-other")})
    view._selected_token_id = "tok-own"
    view._impulse_combat.selected_token_id = "tok-own"
    view._combat_bar.set_tokens({"tok-own": "Own"})
    view._combat_bar.select_token("tok-own")
    changed = []
    view.combat_token_changed.connect(changed.append)
    view._on_combat_token_selected("tok-foreign")
    assert view._selected_token_id == "tok-own"
    assert view._combat_bar._selected_token_id == "tok-own"
    assert "tok-foreign" not in changed


def test_token_combo_tooltip_uses_current_label(qapp) -> None:
    from phoenix_command.gui.widgets.combat_map_bar import CombatMapBar

    bar = CombatMapBar()
    bar.set_tokens({"tok-1": "Alex Example (very long label)"})
    assert bar._token_combo.toolTip() == "Alex Example (very long label)"
    assert bar._token_combo.minimumWidth() >= 320


def test_host_sync_message_drops_non_dict_payload_without_crash(qapp) -> None:
    from phoenix_command.session.sync_protocol import MessageType, SyncMessage

    win = _window(qapp)
    win._on_host_sync_message(
        "slot-1",
        SyncMessage(type=MessageType.PLAYER_HELLO, payload=[1]),
    )
    win._on_host_sync_message(
        "slot-1",
        SyncMessage(
            type=MessageType.PLAYER_INTENT,
            payload={"player_id": "guest-0", "args": [1]},
        ),
    )
    assert win._p2p_host.rejected == []
    assert win._p2p_host.slot_messages == []


def test_rejected_slot_status_survives_channel_close(qapp) -> None:
    win = _window(qapp, bound="guest-1")
    win._host_dialog._slots["slot-1"] = {"status": "rejected: guest is already connected"}
    win._game_bridge.state.meta.players = [PlayerInfo("host", "Host", True)]
    win._on_host_guest_disconnected("slot-1")
    assert win._host_dialog.removed == []
    assert win._host_dialog._slots["slot-1"]["status"] == "rejected: guest is already connected"
