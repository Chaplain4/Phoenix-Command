"""Sync message encoding/decoding over session transport."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import Any

from phoenix_command.session.game_state import GameState
from phoenix_command.session.patch import apply_patch


class MessageType(str, Enum):
    FULL_STATE = "full_state"
    DOMAIN_DELTA = "domain_delta"
    DOMAIN_FULL = "domain_full"
    REQUEST_STATE = "request_state"
    PLAYER_HELLO = "player_hello"
    HELLO_ACK = "hello_ack"
    PLAYER_INTENT = "player_intent"
    INTENT_NACK = "intent_nack"
    ACK = "ack"
    PING = "ping"
    PONG = "pong"
    CHUNK = "chunk"


# Inner payload size before chunk wrapper. Must stay well under SCTP 64 KiB
# after json.dumps wrapping + unicode escaping (\\uXXXX doubling).
CHUNK_SIZE = 32_000


@dataclass
class SyncMessage:
    type: MessageType
    revision: int = 0
    payload: dict | None = None
    domain: str | None = None
    patch: list[dict] | None = None
    since_revision: int = 0
    chunk_id: int | None = None
    chunk_index: int | None = None
    chunk_total: int | None = None

    def to_dict(self) -> dict:
        result: dict[str, Any] = {"type": self.type.value}
        if self.revision:
            result["revision"] = self.revision
        if self.payload is not None:
            result["payload"] = self.payload
        if self.domain is not None:
            result["domain"] = self.domain
        if self.patch is not None:
            result["patch"] = self.patch
        if self.since_revision:
            result["since_revision"] = self.since_revision
        if self.chunk_id is not None:
            result["chunk_id"] = self.chunk_id
            result["chunk_index"] = self.chunk_index
            result["chunk_total"] = self.chunk_total
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "SyncMessage":
        return cls(
            type=MessageType(data["type"]),
            revision=data.get("revision", 0),
            payload=data.get("payload"),
            domain=data.get("domain"),
            patch=data.get("patch"),
            since_revision=data.get("since_revision", 0),
            chunk_id=data.get("chunk_id"),
            chunk_index=data.get("chunk_index"),
            chunk_total=data.get("chunk_total"),
        )


def encode_message(message: SyncMessage) -> bytes:
    return json.dumps(message.to_dict()).encode("utf-8")


def decode_message(data: bytes) -> SyncMessage:
    return SyncMessage.from_dict(json.loads(data.decode("utf-8")))


def make_player_hello(
    player_id: str,
    display_name: str,
    client_id: str | None = None,
    legacy_player_id: str | None = None,
) -> SyncMessage:
    payload: dict[str, Any] = {"player_id": player_id, "display_name": display_name}
    if client_id:
        payload["client_id"] = client_id
    if legacy_player_id:
        payload["legacy_player_id"] = legacy_player_id
    return SyncMessage(type=MessageType.PLAYER_HELLO, payload=payload)


def make_hello_ack(player_id: str, client_id: str | None = None) -> SyncMessage:
    payload: dict[str, Any] = {"player_id": player_id}
    if client_id:
        payload["client_id"] = client_id
    return SyncMessage(type=MessageType.HELLO_ACK, payload=payload)


def make_player_intent(
    player_id: str,
    intent_id: str,
    token_id: str,
    action: str,
    args: dict | None = None,
) -> SyncMessage:
    return SyncMessage(
        type=MessageType.PLAYER_INTENT,
        payload={
            "player_id": player_id,
            "intent_id": intent_id,
            "token_id": token_id,
            "action": action,
            "args": args or {},
        },
    )


def make_intent_nack(
    intent_id: str,
    reason: str,
    player_id: str | None = None,
    *,
    reason_code: str | None = None,
    blocked_by: list[str] | None = None,
    suggestion: str | None = None,
    max_free_angle_deg: float | None = None,
    delta_steps: int | None = None,
    token_id: str | None = None,
    reason_key: str | None = None,
    reason_args: dict[str, Any] | None = None,
) -> SyncMessage:
    """INTENT_NACK; optional machine fields ignored by old guests (text-only)."""
    payload: dict[str, Any] = {"intent_id": intent_id, "reason": reason}
    if player_id is not None:
        payload["player_id"] = player_id
    if reason_code is not None:
        payload["reason_code"] = str(reason_code)
    if blocked_by:
        payload["blocked_by"] = [str(x) for x in blocked_by]
    if suggestion is not None:
        payload["suggestion"] = str(suggestion)
    if max_free_angle_deg is not None:
        payload["max_free_angle_deg"] = float(max_free_angle_deg)
    # Use is not None so negative delta_steps is preserved.
    if delta_steps is not None:
        payload["delta_steps"] = int(delta_steps)
    if token_id is not None:
        payload["token_id"] = str(token_id)
    if reason_key:
        payload["reason_key"] = str(reason_key)
        if reason_args:
            payload["reason_args"] = dict(reason_args)
    return SyncMessage(
        type=MessageType.INTENT_NACK,
        payload=payload,
    )


def make_full_state_message(state: GameState) -> SyncMessage:
    return SyncMessage(
        type=MessageType.FULL_STATE,
        revision=state.revision,
        payload=state.to_dict(),
    )


def make_domain_delta(
    revision: int,
    domain: str,
    patch: list[dict],
) -> SyncMessage:
    return SyncMessage(
        type=MessageType.DOMAIN_DELTA,
        revision=revision,
        domain=domain,
        patch=patch,
    )


def apply_message_to_state(state: GameState, message: SyncMessage) -> GameState:
    """Apply incoming sync message; returns updated GameState."""
    # Reject equal-or-older revisions (including revision 0 overwriting a live state).
    # Use explicit int compare — do not treat 0 as "unset" via truthiness.
    if message.revision <= state.revision and message.type in (
        MessageType.FULL_STATE,
        MessageType.DOMAIN_DELTA,
        MessageType.DOMAIN_FULL,
    ):
        # Allow the very first apply when both sides are still at 0.
        if not (message.revision == 0 and state.revision == 0):
            return state

    if message.type == MessageType.FULL_STATE and message.payload:
        return GameState.from_dict(message.payload)

    if message.type == MessageType.DOMAIN_DELTA and message.patch:
        doc = state.to_dict()
        if message.domain:
            domain_doc = {message.domain: doc.get(message.domain)}
            patched = apply_patch(domain_doc, message.patch)
            doc[message.domain] = patched[message.domain]
        else:
            doc = apply_patch(doc, message.patch)
        new_state = GameState.from_dict(doc)
        new_state.revision = message.revision
        return new_state

    if message.type == MessageType.DOMAIN_FULL and message.domain and message.payload:
        doc = state.to_dict()
        doc[message.domain] = message.payload
        new_state = GameState.from_dict(doc)
        new_state.revision = message.revision
        return new_state

    return state


def chunk_payload(data: bytes) -> list[SyncMessage]:
    """Split large payload into base64-encoded chunk messages."""
    if len(data) <= CHUNK_SIZE:
        return []
    import base64
    import uuid

    chunk_id = hash(uuid.uuid4().hex) & 0xFFFFFFFF
    total = (len(data) + CHUNK_SIZE - 1) // CHUNK_SIZE
    messages = []
    for i in range(total):
        start = i * CHUNK_SIZE
        end = start + CHUNK_SIZE
        messages.append(
            SyncMessage(
                type=MessageType.CHUNK,
                chunk_id=chunk_id,
                chunk_index=i,
                chunk_total=total,
                payload={
                    "encoding": "base64",
                    "data": base64.b64encode(data[start:end]).decode("ascii"),
                },
            )
        )
    return messages


class ChunkAssembler:
    """Reassemble chunked sync payloads (base64 or legacy latin-1)."""

    def __init__(self) -> None:
        self._buffers: dict[int, dict[int, bytes]] = {}
        self._totals: dict[int, int] = {}

    def feed(self, message: SyncMessage) -> bytes | None:
        import base64

        if message.type != MessageType.CHUNK:
            return None
        if message.chunk_id is None or message.chunk_index is None or message.chunk_total is None:
            return None
        cid = message.chunk_id
        self._buffers.setdefault(cid, {})
        self._totals[cid] = message.chunk_total
        payload = message.payload or {}
        chunk_data = payload.get("data", "")
        if payload.get("encoding") == "base64":
            self._buffers[cid][message.chunk_index] = base64.b64decode(chunk_data)
        else:
            # Legacy latin-1 chunks from older peers.
            self._buffers[cid][message.chunk_index] = chunk_data.encode("latin-1")
        if len(self._buffers[cid]) < self._totals[cid]:
            return None
        parts = [self._buffers[cid][i] for i in range(self._totals[cid])]
        del self._buffers[cid]
        del self._totals[cid]
        return b"".join(parts)
