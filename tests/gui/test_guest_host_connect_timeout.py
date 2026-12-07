"""BUG-2026-11-19-02: guest stops waiting for the host after answer."""

from phoenix_command.gui.main_window import MainWindow


class _Timer:
    def __init__(self) -> None:
        self.timeout = _Timeout()
        self.started_ms: int | None = None
        self.stopped = False

    def start(self, ms: int) -> None:
        self.started_ms = ms

    def stop(self) -> None:
        self.stopped = True

    def connect(self, fn) -> None:  # not used by the timeout helper path
        pass


class _Timeout:
    def connect(self, _fn) -> None:
        pass


class _Status:
    def showMessage(self, _msg) -> None:
        pass


class _JoinDialog:
    def set_answer_code(self, _code) -> None:
        pass


def _window() -> MainWindow:
    win = MainWindow.__new__(MainWindow)
    win._status_bar = _Status()
    win.statusBar = lambda: win._status_bar
    win._join_dialog = _JoinDialog()
    win._guest_host_connect_timer = _Timer()
    win._session_role = "guest"
    win._p2p_guest = object()
    win._real_failures = []
    win._on_connection_failed = lambda msg: win._real_failures.append(msg)
    return win


def test_answer_starts_host_connect_timeout(qapp) -> None:
    win = _window()
    win._on_answer_ready("ANSWER")
    assert win._guest_host_connect_timer.started_ms == 60_000


def test_timeout_calls_connection_failure(qapp) -> None:
    win = _window()
    win._on_guest_host_connect_timeout()
    assert win._real_failures
    assert "Host did not connect" in win._real_failures[0]


def test_ice_connected_does_not_stop_timer_channel_open_prevents_early_timeout(qapp) -> None:
    win = _window()
    win._on_guest_connected_to_host()
    assert win._guest_host_connect_timer.stopped is False

    class _Dialog:
        def close(self) -> None:
            pass

    win._join_dialog = _Dialog()
    win._p2p_guest = type("Guest", (), {"send_player_hello": lambda *a, **k: None})()
    win._player_id = "guest-1"
    win._guest_display_name = "Guest"
    win._guest_client_id = None
    win._guest_legacy_player_id = None
    win._on_guest_channel_open()
    assert win._guest_host_connect_timer.stopped is True
    assert win._join_dialog is None
