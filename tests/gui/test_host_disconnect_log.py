"""BUG-19-04: host disconnect hint stays host-local, not in shared Combat Log."""

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.session.bridge import GameStateBridge
from phoenix_command.session.domains.player_info import PlayerInfo


class _Status:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def showMessage(self, msg: str) -> None:
        self.messages.append(msg)


class _Log:
    def __init__(self) -> None:
        self.appended: list[str] = []

    def append_system(self, msg: str) -> None:
        self.appended.append(msg)


class _HexView:
    def set_session_context(self, *a, **k) -> None:
        pass


class _Dialog:
    def __init__(self) -> None:
        self.statuses: list[tuple[str, str]] = []
        self.removed: list[str] = []

    def set_slot_status(self, slot_id: str, status: str, player_id=None) -> None:
        self.statuses.append((slot_id, status))

    def remove_slot(self, slot_id: str) -> None:
        self.removed.append(slot_id)


class _Host:
    def player_id_for_slot(self, slot_id: str):
        return "guest-1"

    def slot_ids_for_player(self, player_id: str):
        return ["slot-1"]

    def discard_slot(self, slot_id: str) -> None:
        pass


def test_host_disconnect_does_not_write_shared_combat_log(qapp) -> None:
    win = MainWindow.__new__(MainWindow)
    win._status_bar = _Status()
    win.statusBar = lambda: win._status_bar
    win.combat_log = _Log()
    win.hex_map_view = _HexView()
    win._host_dialog = _Dialog()
    win._p2p_host = _Host()
    win._publisher = None
    win._session_role = "host"
    win._player_id = "host"
    win._game_bridge = GameStateBridge()
    win._game_bridge.state.meta.players = [
        PlayerInfo("host", "H", True),
        PlayerInfo("guest-1", "Guest", False),
    ]
    win._game_bridge.state.meta.connected_guests = ["Guest"]

    win._on_host_guest_disconnected("slot-1")

    assert win.combat_log.appended == []
    assert any("slot-1 disconnected" in m for m in win._status_bar.messages)
    assert win._host_dialog.removed == ["slot-1"]
    assert win._game_bridge.state.meta.get_player("guest-1") is None
