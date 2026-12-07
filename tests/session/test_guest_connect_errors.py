"""BUG-24/2026-11-19-02: bad invite / failed connect must reach the UI."""

import asyncio
from concurrent.futures import Future

from phoenix_command.session.p2p_guest import P2PSessionGuest
from phoenix_command.session.signaling_manual import (
    ANSWER_NOT_INVITE_MESSAGE,
    INVITE_DAMAGED_MESSAGE,
    SDP_NOT_USABLE_MESSAGE,
    encode_signaling_payload,
)


def test_garbage_invite_emits_connection_failed() -> None:
    guest = P2PSessionGuest()
    errors: list[str] = []
    guest.connection_failed.connect(errors.append)

    asyncio.run(guest._connect("!!!not-a-valid-invite!!!"))

    assert errors == [INVITE_DAMAGED_MESSAGE]
    assert "padding" not in errors[0].lower()


def test_done_callback_forwards_exception() -> None:
    guest = P2PSessionGuest()
    errors: list[str] = []
    guest.connection_failed.connect(errors.append)

    fut: Future = Future()
    fut.set_exception(ValueError("boom"))
    guest._on_connect_done(fut)

    assert errors == ["Could not connect. Check the invite and host answer."]


def test_done_callback_ignores_success_and_cancel() -> None:
    guest = P2PSessionGuest()
    errors: list[str] = []
    guest.connection_failed.connect(errors.append)

    ok: Future = Future()
    ok.set_result(None)
    guest._on_connect_done(ok)

    cancelled: Future = Future()
    cancelled.cancel()
    guest._on_connect_done(cancelled)

    assert errors == []


def test_answer_code_as_invite_is_rejected() -> None:
    guest = P2PSessionGuest()
    errors: list[str] = []
    guest.connection_failed.connect(errors.append)

    asyncio.run(guest._connect(encode_signaling_payload("v=0\nm=application 9", "answer")))

    assert errors == [ANSWER_NOT_INVITE_MESSAGE]


def test_well_formed_envelope_with_junk_sdp_is_rejected() -> None:
    guest = P2PSessionGuest()
    errors: list[str] = []
    guest.connection_failed.connect(errors.append)

    asyncio.run(guest._connect(encode_signaling_payload("v=0\r\nfoo", "offer")))

    assert errors == [SDP_NOT_USABLE_MESSAGE]
