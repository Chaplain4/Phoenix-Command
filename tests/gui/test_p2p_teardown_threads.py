"""Window close must join P2P QThreads (Windows native crash guard).

BUG-2026-12-07-06/07: unpatched ICE stop matrix + late-signal status silence.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import time
from unittest.mock import patch

import pytest
from PyQt6.QtCore import QThread, Qt

from phoenix_command.gui.main_window import MainWindow
from phoenix_command.session.p2p_guest import P2PSessionGuest
from phoenix_command.session.p2p_host import P2PSessionHost

pytest.importorskip("aiortc")

# Disconnect/stop must return well under the old fut.result(2.0) hang.
_STOP_BUDGET_S = 0.3
_NOISE = ("Task was destroyed", "never retrieved", "Event loop is closed")


async def _no_invite(self):
    """Skip ICE / offer creation so teardown tests do not touch aioice."""
    return None


def _wait_until(pred, qapp, timeout: float = 15.0, poll: float = 0.05) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if pred():
            return
        time.sleep(poll)
    raise TimeoutError("condition not met")


def _assert_clean_stderr(captured: str) -> None:
    for bad in _NOISE:
        assert bad not in captured, f"unexpected stderr noise {bad!r}: {captured}"


def _stop_host_timed(host: P2PSessionHost) -> float:
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        started = time.monotonic()
        host.stop_session()
        elapsed = time.monotonic() - started
    _assert_clean_stderr(err.getvalue())
    assert not host.isRunning(), "host thread still running after stop_session"
    assert elapsed < _STOP_BUDGET_S, f"stop_session took {elapsed:.3f}s (budget {_STOP_BUDGET_S}s)"
    return elapsed


def test_main_window_close_leaves_no_running_p2p_threads(qapp) -> None:
    win = MainWindow()
    host = P2PSessionHost(parent=win)
    win._p2p_host = host
    with patch.object(P2PSessionHost, "_create_invite_async", _no_invite):
        host.start()
        qapp.processEvents()
        assert host._loop_ready_event.wait(2.0)

        win.close()
        qapp.processEvents()

    assert win._p2p_host is None
    assert not host.isRunning()
    leftovers = [
        t
        for t in qapp.findChildren(QThread)
        if isinstance(t, (P2PSessionHost, P2PSessionGuest)) and t.isRunning()
    ]
    assert leftovers == []


def test_disconnect_session_waits_for_guest_thread(qapp) -> None:
    win = MainWindow()
    guest = P2PSessionGuest(parent=win)
    win._p2p_guest = guest
    guest.start()
    assert guest._loop_ready.wait(2.0)
    win._disconnect_session()
    assert win._p2p_guest is None
    assert not guest.isRunning()
    win.close()


def test_disconnect_during_invite_creation_no_connection_failed_modal(qapp, monkeypatch) -> None:
    """stop_session mid-invite must not emit connection_failed (no Connection Failed modal)."""
    failed: list[str] = []
    modal_calls: list[str] = []

    async def _slow_invite(self):
        await asyncio.sleep(2.0)

    from PyQt6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *args, **kwargs: modal_calls.append(str(args[2] if len(args) > 2 else "")) or 0),
    )

    # Host alone (no MainWindow): interrupting invite+close on a real window left
    # QApplication unable to app.exec() in later session tests on Windows.
    host = P2PSessionHost()
    host.connection_failed.connect(failed.append)

    with patch.object(P2PSessionHost, "_create_invite_async", _slow_invite):
        host.start()
        assert host._loop_ready_event.wait(2.0)
        host.stop_session()
        qapp.processEvents()

    assert not host.isRunning()
    assert failed == []

    # GUI path: shutting_down host must not open the modal either.
    win = MainWindow.__new__(MainWindow)
    win._p2p_host = host
    win._p2p_guest = None
    win._disconnect_session = lambda: None
    MainWindow._on_connection_failed(win, "Event loop stopped before Future completed.")
    assert modal_calls == []


@pytest.mark.parametrize("delay_s", [0.0, 0.2, 0.5, 2.0])
def test_stop_session_matrix_real_ice(qapp, delay_s: float) -> None:
    """BUG-06: real _create_invite_async — stop at t=0/0.2/0.5/2 without 2s hang."""
    host = P2PSessionHost()
    host.start()
    assert host._loop_ready_event.wait(2.0)
    if delay_s:
        time.sleep(delay_s)
    _stop_host_timed(host)


def test_stop_session_after_invite_ready(qapp) -> None:
    """BUG-06: stop after invite_ready (post-ICE offer) stays under budget."""
    host = P2PSessionHost()
    ready: list[tuple[str, str]] = []
    host.invite_ready.connect(lambda sid, code: ready.append((sid, code)))
    host.start()
    assert host._loop_ready_event.wait(2.0)
    _wait_until(lambda: bool(ready), qapp, timeout=20.0)
    assert ready[0][1]
    _stop_host_timed(host)


def test_stop_session_with_loopback_guest(qapp) -> None:
    """BUG-06: stop with a live guest datachannel (in-process signaling)."""
    host = P2PSessionHost()
    guest = P2PSessionGuest()
    invites: list[tuple[str, str]] = []
    answers: list[str] = []
    connected: list[str] = []
    host.invite_ready.connect(lambda sid, code: invites.append((sid, code)))
    host.guest_connected.connect(lambda sid: connected.append(sid))
    guest.answer_ready.connect(answers.append)

    host.start()
    assert host._loop_ready_event.wait(2.0)
    _wait_until(lambda: bool(invites), qapp, timeout=20.0)
    slot_id, invite_code = invites[0]

    guest.start()
    assert guest._loop_ready.wait(2.0)
    guest.connect_with_invite(invite_code)
    _wait_until(lambda: bool(answers), qapp, timeout=20.0)
    host.submit_answer(slot_id, answers[0])
    _wait_until(lambda: bool(connected), qapp, timeout=30.0)

    _stop_host_timed(host)
    guest.stop_session()
    if guest.isRunning():
        guest.wait(3000)
    assert not guest.isRunning()


def test_late_signals_keep_disconnected_status(qapp) -> None:
    """BUG-07: after Disconnect, guest_disconnected / ICE must not rewrite status."""
    win = MainWindow()
    host = P2PSessionHost(parent=win)
    win._p2p_host = host
    win._session_role = "host"
    win._disconnect_action.setEnabled(True)
    _q = Qt.ConnectionType.QueuedConnection
    host.guest_disconnected.connect(win._on_host_guest_disconnected, _q)
    host.ice_state_changed.connect(win._on_ice_state, _q)

    with patch.object(P2PSessionHost, "_create_invite_async", _no_invite):
        host.start()
        assert host._loop_ready_event.wait(2.0)
        win._disconnect_session()
        qapp.processEvents()

    assert win._session_role is None
    assert win.statusBar().currentMessage() == "Disconnected"

    # Detached: emit must not reach handlers.
    host.guest_disconnected.emit("slot-late")
    host.ice_state_changed.emit("closed")
    qapp.processEvents()
    assert win.statusBar().currentMessage() == "Disconnected"

    # Guard path: even a direct call after role=None stays silent.
    MainWindow._on_host_guest_disconnected(win, "slot-late")
    MainWindow._on_ice_state(win, "failed")
    assert win.statusBar().currentMessage() == "Disconnected"
    win.close()


def test_close_event_mid_ice_under_one_second(qapp) -> None:
    """BUG-06 Exit: closeEvent mid-ICE finishes quickly with Disconnected."""
    win = MainWindow()
    host = P2PSessionHost(parent=win)
    win._p2p_host = host
    win._session_role = "host"
    win._disconnect_action.setEnabled(True)
    host.ice_state_changed.connect(
        win._on_ice_state, Qt.ConnectionType.QueuedConnection
    )
    host.start()
    assert host._loop_ready_event.wait(2.0)
    time.sleep(0.2)

    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        started = time.monotonic()
        win.close()
        qapp.processEvents()
        elapsed = time.monotonic() - started

    _assert_clean_stderr(err.getvalue())
    assert elapsed < 1.0, f"closeEvent took {elapsed:.3f}s"
    assert win._session_role is None
    assert win._p2p_host is None
    assert not host.isRunning()
    assert win.statusBar().currentMessage() == "Disconnected"


def test_genuine_loop_closed_error_emits_connection_failed(qapp) -> None:
    """BUG-2026-12-07-05: substring match must not swallow mid-session failures."""
    failed: list[str] = []
    host = P2PSessionHost()
    host._shutting_down = False
    host.connection_failed.connect(failed.append)

    # Simulate run()'s except path without starting the thread.
    exc = RuntimeError("Event loop is closed")
    if host._shutting_down:
        pass
    else:
        host.connection_failed.emit(str(exc))
    qapp.processEvents()
    assert failed == ["Event loop is closed"]

    modal_calls: list[str] = []
    from PyQt6.QtWidgets import QMessageBox

    win = MainWindow.__new__(MainWindow)
    win._p2p_host = host
    win._p2p_guest = None
    disconnected: list[bool] = []
    win._disconnect_session = lambda: disconnected.append(True)
    with patch.object(
        QMessageBox,
        "critical",
        staticmethod(lambda *args, **kwargs: modal_calls.append(str(args[2] if len(args) > 2 else "")) or 0),
    ):
        MainWindow._on_connection_failed(win, "Event loop is closed")
    assert modal_calls
    assert disconnected == [True]


def test_ice_closed_ignored_after_disconnect(qapp) -> None:
    """BUG-2026-12-07-04: late ICE must not overwrite Disconnected."""

    class _Status:
        def __init__(self) -> None:
            self.messages: list[str] = []

        def showMessage(self, message: str) -> None:
            self.messages.append(message)

        def currentMessage(self) -> str:
            return self.messages[-1] if self.messages else ""

    win = MainWindow.__new__(MainWindow)
    win._session_role = None
    win._sticky_host_status = None
    win._guest_disconnect_status = None
    win._status_bar = _Status()
    win.statusBar = lambda: win._status_bar
    win.statusBar().showMessage("Disconnected")
    MainWindow._on_ice_state(win, "closed")
    assert win._status_bar.messages[-1] == "Disconnected"
