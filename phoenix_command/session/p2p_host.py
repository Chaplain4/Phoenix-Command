"""P2P session host using WebRTC data channels (multi-guest slots)."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from typing import Callable

from PyQt6.QtCore import QThread, Qt, pyqtSignal

from phoenix_command.session.p2p_config import DATA_CHANNEL_LABEL, create_peer_connection
from phoenix_command.session.signaling_manual import (
    ANSWER_DAMAGED_MESSAGE,
    INVITE_NOT_ANSWER_MESSAGE,
    SDP_NOT_USABLE_ANSWER_MESSAGE,
    decode_signaling_payload,
    encode_signaling_payload,
    looks_like_sdp,
)
from phoenix_command.session.sync_protocol import MessageType, SyncMessage, make_intent_nack
from phoenix_command.session.transport import MessageTransport

logger = logging.getLogger(__name__)


@dataclass
class PeerSlot:
    """One WebRTC peer: independent PC, channel, and chunk assembler."""

    slot_id: str
    pc: object | None = None
    channel: object | None = None
    transport: MessageTransport = field(default_factory=MessageTransport)
    player_id: str | None = None
    client_id: str | None = None
    invite_code: str | None = None
    # True after host applied a guest answer — do not reuse this offer.
    answered: bool = False
    # True after any answer attempt (valid or invalid) — the offer is spent.
    answer_attempted: bool = False


def _channel_state(channel) -> str:
    return str(getattr(channel, "readyState", "") or "")


def _pc_dead(pc) -> bool:
    if pc is None:
        return True
    ice = str(getattr(pc, "iceConnectionState", "") or "").lower()
    conn = str(getattr(pc, "connectionState", "") or "").lower()
    return ice in ("closed", "failed") or conn in ("closed", "failed")


def slot_is_reusable(slot: PeerSlot) -> bool:
    """Unused invite waiting for an answer — safe to re-show the same offer."""
    if not slot.invite_code or slot.answered or slot.answer_attempted:
        return False
    if _pc_dead(slot.pc):
        return False
    ch = slot.channel
    if ch is None:
        return True
    state = _channel_state(ch)
    return state in ("", "connecting")


def slot_is_closed(slot: PeerSlot) -> bool:
    """Channel/PC finished — must not reuse invite_code."""
    if _pc_dead(slot.pc):
        return True
    ch = slot.channel
    if ch is None:
        return False
    return _channel_state(ch) in ("closed", "closing")


class P2PSessionHost(QThread):
    """WebRTC host: creates per-guest offers, accepts answers, broadcasts GameState."""

    invite_ready = pyqtSignal(str, str)  # slot_id, invite_code
    guest_connected = pyqtSignal(str)  # slot_id
    guest_disconnected = pyqtSignal(str)  # slot_id
    connection_failed = pyqtSignal(str)
    slot_error = pyqtSignal(str, str)  # slot_id, friendly_message (BUG-2026-12-03-02)
    ice_state_changed = pyqtSignal(str)
    # Worker → GUI: never call handler from the aiortc thread directly.
    message_received = pyqtSignal(str, object)  # slot_id, SyncMessage

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._slots: dict[str, PeerSlot] = {}
        self._on_message: Callable[[str, SyncMessage], None] | None = None
        self._running = False
        self._shutting_down = False
        self._invite_creation_lock = asyncio.Lock()
        import threading
        self._loop_ready_event = threading.Event()
        # Set when _close_async finishes (or cannot be scheduled).
        self._shutdown_finished = threading.Event()
        self.message_received.connect(
            self._dispatch_message, Qt.ConnectionType.QueuedConnection
        )

    def set_message_handler(self, handler: Callable[[str, SyncMessage], None]) -> None:
        self._on_message = handler

    def _dispatch_message(self, slot_id: str, message: SyncMessage) -> None:
        if self._on_message is not None:
            self._on_message(slot_id, message)

    @staticmethod
    def _is_expected_shutdown_error(exc: BaseException) -> bool:
        """True for errors caused by stop_session interrupting invite/ICE."""
        if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
            return True
        msg = str(exc).lower()
        return (
            "event loop stopped" in msg
            or "future completed" in msg
            or "loop is closed" in msg
        )

    def run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._running = True
        self._shutting_down = False
        self._shutdown_finished.clear()
        self._loop_ready_event.set()
        try:
            # Mid-invite stop cancels this task. Enter run_forever afterward so
            # stop_session's _close can finish and call loop.stop() — unless
            # _close already completed inside run_until_complete (its stop flag
            # was cleared when that nested run_forever exited; re-entering
            # blindly would hang forever).
            try:
                self._loop.run_until_complete(self._create_invite_async())
            except asyncio.CancelledError:
                pass
            if self._loop is not None and not self._loop.is_closed():
                if self._shutting_down and self._shutdown_finished.is_set():
                    pass
                else:
                    self._loop.run_forever()
        except BaseException as exc:
            if isinstance(exc, (SystemExit, KeyboardInterrupt)):
                raise
            # Suppress only during intentional stop_session; mid-session
            # "Event loop is closed" must still emit connection_failed.
            if self._shutting_down:
                logger.debug("P2P host stopped during shutdown: %s", exc)
            else:
                logger.exception("P2P host failed")
                self.connection_failed.emit(str(exc))
        finally:
            self._running = False
            try:
                asyncio.set_event_loop(None)
            except Exception:
                pass
            # Intentional stop_session owns loop.close() after join. Closing here
            # during shutdown races the concurrent Future and surfaces
            # "Task was destroyed but it is pending!".
            if not self._shutting_down and self._loop is not None and not self._loop.is_closed():
                self._loop.close()
                self._loop = None

    def create_invite(self) -> None:
        """Create a fresh invite, or re-emit an unused waiting offer."""
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._create_invite_async(), self._loop)

    def discard_slot(self, slot_id: str) -> None:
        """Drop a closed/failed slot so reconnect gets a new offer."""
        slot = self._slots.pop(slot_id, None)
        if slot is None:
            return
        slot.answer_attempted = True
        pc = slot.pc
        if pc is None or self._loop is None:
            return

        async def _close_pc() -> None:
            try:
                await pc.close()
            except Exception:
                logger.debug("PC close failed for %s", slot_id, exc_info=True)

        asyncio.run_coroutine_threadsafe(_close_pc(), self._loop)

    def _purge_dead_slots(self) -> None:
        for sid, slot in list(self._slots.items()):
            if slot_is_closed(slot):
                self._slots.pop(sid, None)

    async def _create_invite_async(self) -> str:
        async with self._invite_creation_lock:
            return await self._create_invite_once()

    async def _create_invite_once(self) -> str:
        self._purge_dead_slots()
        # Reuse only unused offers (not answered, not closed).
        for sid, existing in list(self._slots.items()):
            if slot_is_reusable(existing):
                self.invite_ready.emit(sid, existing.invite_code or "")
                return sid

        slot_id = f"slot-{uuid.uuid4().hex[:8]}"
        pc = create_peer_connection()
        slot = PeerSlot(slot_id=slot_id, pc=pc)
        self._slots[slot_id] = slot

        channel = pc.createDataChannel(DATA_CHANNEL_LABEL)
        self._wire_channel(slot, channel)

        @pc.on("iceconnectionstatechange")
        async def on_ice_state() -> None:
            state = pc.iceConnectionState
            self.ice_state_changed.emit(state)
            if str(state).lower() in ("closed", "failed"):
                # Let GUI drop the slot; do not keep a dead invite around.
                if slot_id in self._slots and self._slots[slot_id].answered:
                    pass

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        # Emit immediately after setLocalDescription. Waiting for full ICE
        # gathering made the invite feel stuck before the host could copy it.
        sdp = pc.localDescription.sdp
        code = encode_signaling_payload(sdp, "offer")
        slot.invite_code = code
        self.invite_ready.emit(slot_id, code)
        return slot_id

    async def _wait_ice_gathering(self, pc) -> None:
        if pc.iceGatheringState == "complete":
            return
        complete = asyncio.Event()

        @pc.on("icegatheringstatechange")
        async def on_gathering() -> None:
            if pc.iceGatheringState == "complete":
                complete.set()

        try:
            await asyncio.wait_for(complete.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            logger.warning("ICE gathering timed out; using partial candidates")

    def _wire_channel(self, slot: PeerSlot, channel) -> None:
        slot.channel = channel

        @channel.on("open")
        def on_open() -> None:
            self.guest_connected.emit(slot.slot_id)

        @channel.on("close")
        def on_close() -> None:
            self.guest_disconnected.emit(slot.slot_id)

        @channel.on("message")
        def on_message(message) -> None:
            if isinstance(message, str):
                data = message.encode("utf-8")
            else:
                data = message
            try:
                parsed = slot.transport.unpack(data)
            except Exception:
                logger.exception("Host failed to unpack guest message on %s", slot.slot_id)
                return
            if parsed is None:
                return
            if os.environ.get("PC_DEBUG_P2P") == "1":
                logger.debug("Host RX %s %s", slot.slot_id, parsed.type)
            if parsed.type in (
                MessageType.REQUEST_STATE,
                MessageType.PLAYER_HELLO,
                MessageType.PLAYER_INTENT,
            ):
                if parsed.type in (MessageType.PLAYER_HELLO, MessageType.PLAYER_INTENT):
                    if not isinstance(parsed.payload, dict):
                        logger.warning("Dropping non-dict %s payload on %s", parsed.type, slot.slot_id)
                        return
                    args = parsed.payload.get("args")
                    if args is not None and not isinstance(args, dict):
                        logger.warning("Dropping non-dict args on %s", slot.slot_id)
                        return
                    if parsed.type == MessageType.PLAYER_INTENT:
                        scalar_ok = all(
                            isinstance(parsed.payload.get(key), str)
                            for key in ("player_id", "intent_id", "token_id", "action")
                        )
                        if not scalar_ok:
                            self.send_message_to_slot(
                                slot.slot_id,
                                make_intent_nack(
                                    parsed.payload.get("intent_id")
                                    if isinstance(parsed.payload.get("intent_id"), str)
                                    else "",
                                    "Intent rejected: invalid protocol field type",
                                    player_id=parsed.payload.get("player_id")
                                    if isinstance(parsed.payload.get("player_id"), str)
                                    else None,
                                    reason_key="Intent rejected: invalid protocol field type",
                                ),
                            )
                            return
                elif parsed.payload is not None and not isinstance(parsed.payload, dict):
                    logger.warning("Dropping non-dict %s payload on %s", parsed.type, slot.slot_id)
                    return
                self.message_received.emit(slot.slot_id, parsed)

    def submit_answer(self, slot_id: str, answer_code: str) -> None:
        if self._loop is None:
            self.slot_error.emit(slot_id, "Host session is not running. Start a session again.")
            return
        slot = self._slots.get(slot_id)
        if slot is not None:
            slot.answer_attempted = True
        future = asyncio.run_coroutine_threadsafe(
            self._apply_answer(slot_id, answer_code), self._loop
        )

        def _done(done_future) -> None:
            if done_future.cancelled():
                self.slot_error.emit(slot_id, "Answer was discarded. Paste a new answer code.")
                return
            exc = done_future.exception()
            if exc is not None:
                logger.warning("Host answer failed for %s: %s", slot_id, exc)
                self.slot_error.emit(
                    slot_id, "Answer could not be applied. Paste a new answer code."
                )

        future.add_done_callback(_done)  # type: ignore[arg-type]

    async def _apply_answer(self, slot_id: str, answer_code: str) -> None:
        from aiortc import RTCSessionDescription

        try:
            payload_type, sdp = decode_signaling_payload(answer_code)
        except Exception as exc:  # noqa: BLE001 - friendly validation for paste errors
            logger.warning("Invalid answer code for %s: %s", slot_id, exc)
            self.slot_error.emit(slot_id, ANSWER_DAMAGED_MESSAGE)
            return
        if payload_type != "answer":
            self.slot_error.emit(slot_id, INVITE_NOT_ANSWER_MESSAGE)
            return
        if not looks_like_sdp(sdp):
            self.slot_error.emit(slot_id, SDP_NOT_USABLE_ANSWER_MESSAGE)
            return

        slot = self._slots.get(slot_id)
        if slot is None or slot.pc is None:
            self.slot_error.emit(
                slot_id, "That invite slot is no longer available. Create a new invite and ask the guest for a new answer."
            )
            return

        await slot.pc.setRemoteDescription(
            RTCSessionDescription(sdp=sdp, type="answer")
        )
        slot.answered = True

    def bind_player(
        self, slot_id: str, player_id: str, client_id: str | None = None
    ) -> None:
        slot = self._slots.get(slot_id)
        if slot is not None:
            slot.player_id = player_id
            if client_id is not None:
                slot.client_id = client_id

    def player_id_for_slot(self, slot_id: str) -> str | None:
        slot = self._slots.get(slot_id)
        return slot.player_id if slot is not None else None

    def slot_ids_for_player(self, player_id: str) -> list[str]:
        return [
            slot.slot_id
            for slot in self._slots.values()
            if slot.player_id == player_id and not slot_is_closed(slot)
        ]

    def send_message_to_slot(self, slot_id: str, message: SyncMessage) -> None:
        if self._loop is None:
            return
        slot = self._slots.get(slot_id)
        if slot is None:
            return
        asyncio.run_coroutine_threadsafe(self._send_on_slot(slot, message), self._loop)

    def reject_slot(self, slot_id: str, message: SyncMessage) -> None:
        """Send a rejection then close the peer so the guest leaves guest mode."""
        if self._loop is None:
            return
        slot = self._slots.get(slot_id)
        if slot is None:
            return

        async def _reject() -> None:
            await self._send_on_slot(slot, message)
            if slot.pc is not None:
                try:
                    await slot.pc.close()
                except Exception:  # noqa: BLE001 - guest is going away anyway
                    pass

        asyncio.run_coroutine_threadsafe(_reject(), self._loop)

    def broadcast_message(self, message: SyncMessage) -> None:
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._send_to_all(message), self._loop)

    def send_to_player(self, player_id: str, message: SyncMessage) -> None:
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(
            self._send_to_player(player_id, message), self._loop
        )

    async def _send_to_all(self, message: SyncMessage) -> None:
        for slot in list(self._slots.values()):
            await self._send_on_slot(slot, message)

    async def _send_to_player(self, player_id: str, message: SyncMessage) -> None:
        for slot in list(self._slots.values()):
            if slot.player_id == player_id:
                await self._send_on_slot(slot, message)

    async def _send_on_slot(self, slot: PeerSlot, message: SyncMessage) -> None:
        if slot.channel is None or slot.channel.readyState != "open":
            return
        packets = slot.transport.pack(message)
        for packet in packets:
            slot.channel.send(packet.decode("utf-8"))

    async def _close_async(self) -> None:
        """Cancel invite/ICE, close peers, then stop the loop (only stop site)."""
        loop = self._loop
        try:
            if loop is None:
                return
            for slot in list(self._slots.values()):
                if slot.pc:
                    try:
                        await slot.pc.close()
                    except Exception:
                        pass
            self._slots.clear()
            current = asyncio.current_task()
            pending = [
                task
                for task in asyncio.all_tasks(loop)
                if task is not current and not task.done()
            ]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            # Stop after cleanup so run_forever/run_until_complete can exit cleanly.
            # Do not close the loop here — stop_session closes after thread join.
            loop.stop()
        finally:
            self._shutdown_finished.set()

    def stop_session(self) -> None:
        """Stop the asyncio loop and join this QThread (safe for window teardown).

        Does not wait on fut.result(2.0): that hung whenever run() closed the
        loop in finally before the concurrent Future could complete (mid-ICE).
        Primary barrier is QThread.wait(); loop.close() runs only after join.
        """
        self._shutting_down = True
        if self.isRunning() and self._loop is None:
            self._loop_ready_event.wait(2.0)
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(self._close_async(), loop)
            except RuntimeError:
                try:
                    loop.call_soon_threadsafe(loop.stop)
                except Exception:
                    pass
                self._shutdown_finished.set()
        else:
            self._shutdown_finished.set()
        self._running = False
        if self.isRunning():
            self.wait(3000)
        # Owner of loop.close after the worker has left run().
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.close()
            except Exception:
                logger.debug("Host loop close failed", exc_info=True)
        self._loop = None
