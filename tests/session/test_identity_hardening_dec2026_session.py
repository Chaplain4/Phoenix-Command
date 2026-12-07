"""BUG-2026-12-03 regression coverage: identity hardening and slot errors."""

import asyncio

from phoenix_command.session.domains.session_meta import SessionMeta
from phoenix_command.session.game_state import GameState
from phoenix_command.session.guest_identity import new_guest_client_id, player_id_for_client_id
from phoenix_command.session.p2p_host import PeerSlot, P2PSessionHost, slot_is_reusable
from phoenix_command.session.signaling_manual import (
    ANSWER_DAMAGED_MESSAGE,
    INVITE_NOT_ANSWER_MESSAGE,
    encode_signaling_payload,
)


def test_guest_identities_not_serialized_but_old_saves_still_load() -> None:
    client_id = new_guest_client_id()
    player_id = player_id_for_client_id(client_id)
    state = GameState()
    state.meta.guest_identities = {client_id: player_id}

    dumped = state.to_dict()
    assert "guest_identities" not in dumped["meta"]

    old = SessionMeta.from_dict(
        {
            "session_name": "old",
            "host_name": "Host",
            "connected_guests": [],
            "players": [],
            "guest_identities": {client_id: player_id},
            "actions": {},
        }
    )
    assert old.guest_identities == {}
    loaded = GameState.from_dict(
        {"schema_version": 1, "revision": 1, "meta": old.to_dict(), "combat": {}, "impulse_combat": {}}
    )
    assert "guest_identities" not in loaded.to_dict()["meta"]


def test_host_bad_answer_emits_slot_error_not_connection_failure() -> None:
    host = P2PSessionHost()
    slot_errors: list[tuple[str, str]] = []
    connection_failures: list[str] = []
    host.slot_error.connect(lambda slot_id, message: slot_errors.append((slot_id, message)))
    host.connection_failed.connect(connection_failures.append)

    asyncio.run(host._apply_answer("slot-1", encode_signaling_payload("v=0\nm=application 9", "offer")))
    asyncio.run(host._apply_answer("slot-1", "!!!not-a-valid-answer!!!"))
    assert connection_failures == []
    assert slot_errors == [
        ("slot-1", INVITE_NOT_ANSWER_MESSAGE),
        ("slot-1", ANSWER_DAMAGED_MESSAGE),
    ]


def test_slot_ids_for_player_ignores_closed_slots() -> None:
    class _Pc:
        iceConnectionState = "new"
        connectionState = "new"

    class _Channel:
        readyState = "closed"

    host = P2PSessionHost()
    live = PeerSlot(slot_id="live", pc=_Pc(), channel=type("Ch", (), {"readyState": "open"})())
    dead = PeerSlot(slot_id="dead", pc=_Pc(), channel=_Channel())
    host._slots = {"live": live, "dead": dead}
    host.bind_player("live", "guest-1")
    host.bind_player("dead", "guest-1")
    assert host.slot_ids_for_player("guest-1") == ["live"]


def test_legacy_player_id_migration_registers_client_to_old_player() -> None:
    from phoenix_command.session.guest_identity import GuestIdentityRegistry

    registry = GuestIdentityRegistry()
    legacy_id = "guest-0"
    client = new_guest_client_id()
    player_id = registry.register_with_player_id(client, legacy_id)
    assert player_id == legacy_id
    assert registry.player_id_for(client) == legacy_id
    assert player_id != player_id_for_client_id(client)


def test_legacy_migration_guard_accepts_only_old_unclaimed_ids() -> None:
    from phoenix_command.session.guest_identity import GuestIdentityRegistry

    registry = GuestIdentityRegistry()
    client = new_guest_client_id()
    registry.register_with_player_id(client, "guest-0")
    assert registry.available_for_migration("guest-1") is True
    assert registry.available_for_migration("guest-a1b2c3d4") is True
    assert registry.available_for_migration("guest-0") is False
    assert registry.available_for_migration(player_id_for_client_id(client)) is False
    assert registry.available_for_migration("guest-old-legacy") is False
    assert registry.available_for_migration("host") is False


def test_answer_attempt_marks_offer_spent() -> None:
    slot = PeerSlot(
        slot_id="slot-spent",
        invite_code="OFFER",
        answered=False,
        answer_attempted=True,
    )
    assert slot_is_reusable(slot) is False


def test_host_answer_error_constants_exist() -> None:
    assert INVITE_NOT_ANSWER_MESSAGE
    assert ANSWER_DAMAGED_MESSAGE


def test_legacy_regex_rejects_derived_twelve_digit_ids() -> None:
    from phoenix_command.session.guest_identity import is_legacy_guest_player_id

    derived = player_id_for_client_id(new_guest_client_id())
    assert is_legacy_guest_player_id(derived) is False
    assert is_legacy_guest_player_id("guest-0") is True
    assert is_legacy_guest_player_id("guest-123") is True
    assert is_legacy_guest_player_id("guest-1234") is False
    assert is_legacy_guest_player_id("guest-a1b2c3d4") is True
    assert is_legacy_guest_player_id("guest-a1b2c3d4ef01") is False


def test_normalize_display_name_canonicalizes_whitespace_and_case() -> None:
    from phoenix_command.session.guest_identity import normalize_display_name

    assert normalize_display_name("  Alex \t Example  ") == "alex example"
    assert normalize_display_name("ALEX") == normalize_display_name("alex")
    assert normalize_display_name(None) == ""


def test_hello_ack_carries_host_assigned_player_id_and_client() -> None:
    from phoenix_command.session.sync_protocol import MessageType, make_hello_ack

    client_id = new_guest_client_id()
    ack = make_hello_ack("guest-0", client_id)
    assert ack.type == MessageType.HELLO_ACK
    assert ack.payload["player_id"] == "guest-0"
    assert ack.payload["client_id"] == client_id


def test_discard_slot_closes_pc_and_marks_slot_spent() -> None:
    import threading

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    closed: list[str] = []

    class _Pc:
        iceConnectionState = "new"
        connectionState = "new"

        async def close(self) -> None:
            closed.append("slot-1")

    host = P2PSessionHost()
    host._loop = loop
    host._slots = {"slot-1": PeerSlot(slot_id="slot-1", pc=_Pc())}
    host.discard_slot("slot-1")
    import time

    time.sleep(0.1)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=1.0)
    loop.close()
    assert closed == ["slot-1"]
    assert "slot-1" not in host._slots


def test_create_invite_emits_immediately_and_does_not_reuse_spent_slot(monkeypatch) -> None:
    import phoenix_command.session.p2p_host as host_module

    ready: list[tuple[str, str]] = []
    gathering_calls: list[None] = []

    class _Channel:
        readyState = "connecting"

        def on(self, _event):
            def decorator(func):
                return func

            return decorator

    class _Pc:
        iceConnectionState = "new"
        connectionState = "new"
        iceGatheringState = "gathering"

        class _Offer:
            sdp = "v=0"

        class _LocalDescription:
            sdp = "v=0"

        localDescription = _LocalDescription()

        def on(self, _event):
            def decorator(func):
                return func

            return decorator

        def createDataChannel(self, _label):
            return _Channel()

        async def createOffer(self):
            return self._Offer()

        async def setLocalDescription(self, _offer):
            return None

    monkeypatch.setattr(host_module, "create_peer_connection", lambda: _Pc())
    host = P2PSessionHost()
    host.invite_ready.connect(lambda slot_id, code: ready.append((slot_id, code)))
    host._slots["slot-spent"] = PeerSlot(
        slot_id="slot-spent",
        pc=_Pc(),
        invite_code="OLD-OFFER",
        answer_attempted=True,
    )

    async def broken_wait(_pc):
        gathering_calls.append(None)
        raise AssertionError("invite must not wait for ICE gathering")

    monkeypatch.setattr(host, "_wait_ice_gathering", broken_wait)
    slot_id = asyncio.run(host._create_invite_async())
    assert slot_id != "slot-spent"
    assert ready == [(slot_id, ready[0][1])]
    assert ready[0][1] != "OLD-OFFER"
    assert gathering_calls == []
