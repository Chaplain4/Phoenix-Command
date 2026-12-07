"""Encode/decode WebRTC SDP for manual Discord signaling."""

from __future__ import annotations

import base64
import json
import zlib


def encode_signaling_payload(sdp: str, payload_type: str = "offer") -> str:
    """Compress and base64-encode SDP for pasting into Discord."""
    data = json.dumps({"type": payload_type, "sdp": sdp}).encode("utf-8")
    compressed = zlib.compress(data, level=9)
    return base64.urlsafe_b64encode(compressed).decode("ascii")


INVITE_DAMAGED_MESSAGE = "Invite code is damaged or incomplete. Ask the host for a new invite."
ANSWER_NOT_INVITE_MESSAGE = "This is an answer code, not a host invite. Paste the host invite code."
SDP_NOT_USABLE_MESSAGE = "The invite code does not contain a usable WebRTC offer. Ask the host for a new invite."
INVITE_NOT_ANSWER_MESSAGE = "This is a host invite, not a guest answer. Paste the guest answer code."
ANSWER_DAMAGED_MESSAGE = "Answer code is damaged or incomplete. Ask the guest for a new answer."
SDP_NOT_USABLE_ANSWER_MESSAGE = "The answer code does not contain a usable WebRTC answer. Ask the guest for a new answer."


def looks_like_sdp(sdp: str) -> bool:
    """Minimal WebRTC SDP sanity check to reject junk envelopes early."""
    if not sdp or "\x00" in sdp:
        return False
    lines = [
        line.strip()
        for line in sdp.replace("\r", "").split("\n")
        if line.strip()
    ]
    if not lines or lines[0] != "v=0":
        return False
    return any(line.startswith("m=") for line in lines)


def decode_signaling_payload(code: str) -> tuple[str, str]:
    """Decode invite or answer code. Returns (payload_type, sdp)."""
    raw = base64.urlsafe_b64decode(code.strip().encode("ascii"))
    data = json.loads(zlib.decompress(raw).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("signaling payload is not an object")
    payload_type = data.get("type")
    sdp = data.get("sdp")
    if payload_type not in ("offer", "answer"):
        raise ValueError("signaling payload type is not offer/answer")
    if not isinstance(sdp, str) or not sdp.strip():
        raise ValueError("signaling payload has no SDP")
    return payload_type, sdp
