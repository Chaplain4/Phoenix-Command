"""Stable guest identities across reconnects (BUG-23 / BUG-2026-11-19-03).

A guest persists one random ``client_id`` for the profile. The host maps that
client id to a deterministic ``player_id`` and keeps the mapping in the session
registry, so disconnecting does not lose token ownership. Display name is *not*
an identity key: two guests with the same name but different client ids get
different players. Deleting the saved client id makes the next Join a new player;
old token ownership stays on the host and can be reassigned manually.
"""

from __future__ import annotations

import hashlib
import re
import uuid


def new_guest_client_id() -> str:
    """Mint a fresh per-profile guest client id."""
    return uuid.uuid4().hex


def is_valid_guest_client_id(client_id: object) -> bool:
    """Accept the ids minted by :func:`new_guest_client_id` (32 hex chars, optional guest- prefix)."""
    if not isinstance(client_id, str):
        return False
    value = client_id.removeprefix("guest-")
    return len(value) == 32 and all(c in "0123456789abcdefABCDEF" for c in value)


def player_id_for_client_id(client_id: str) -> str:
    """Deterministic player id for a client id (known by both guest and host)."""
    digest = hashlib.sha256(client_id.encode("utf-8")).hexdigest()
    return f"guest-{digest[:12]}"


def is_current_guest_player_id(player_id: object) -> bool:
    """True for the derived guest-<12hex> player ids used by new clients."""
    return isinstance(player_id, str) and re.fullmatch(r"guest-[0-9a-fA-F]{12}", player_id) is not None


def is_legacy_guest_player_id(player_id: object) -> bool:
    """True only for pre-client-id guest ids: guest-1..999 or guest-<8hex>."""
    return (
        isinstance(player_id, str)
        and re.fullmatch(r"guest-(?:\d{1,3}|[0-9a-fA-F]{8})", player_id) is not None
    )


def normalize_display_name(name: object) -> str:
    """Canonical key for the legacy display-name map (casefold + whitespace)."""
    if not isinstance(name, str):
        return ""
    return " ".join(name.casefold().split())


def resolve_guest_client_id(known: str | None) -> tuple[str, bool]:
    """Return (client_id, created), minting a fresh one when ``known`` is empty."""
    if known and is_valid_guest_client_id(known):
        return known, False
    return new_guest_client_id(), True


def lookup_legacy_player_id(
    mapping: dict[str, object], display_name: object
) -> str | None:
    normalized = normalize_display_name(display_name)
    if not normalized:
        return None
    for key, candidate in mapping.items():
        if normalize_display_name(key) == normalized and is_legacy_guest_player_id(candidate):
            return candidate  # type: ignore[return-value]
    return None

class GuestIdentityRegistry:
    """Host-side ``client_id -> player_id`` map (session-scoped, serializable)."""

    def __init__(self, mapping: dict[str, str] | None = None) -> None:
        self._mapping: dict[str, str] = dict(mapping or {})

    def to_dict(self) -> dict[str, str]:
        return dict(self._mapping)

    @classmethod
    def from_dict(cls, data: dict | None) -> "GuestIdentityRegistry":
        if not isinstance(data, dict):
            return cls()
        return cls(
            {
                str(k): str(v)
                for k, v in data.items()
                if is_valid_guest_client_id(k) and isinstance(v, str) and v
            }
        )

    def player_id_for(self, client_id: str) -> str | None:
        return self._mapping.get(client_id)

    def has_player_id(self, player_id: str) -> bool:
        return player_id in self._mapping.values()

    def available_for_migration(self, player_id: object) -> bool:
        """Guarded one-time migration from a legacy id.

        A client-initiated claim is only plausible for pre-client-id ids that
        are still unclaimed. Derived guest-<12hex> ids are public and must never
        be claimable this way.
        """
        return (
            is_legacy_guest_player_id(player_id)
            and isinstance(player_id, str)
            and not self.has_player_id(player_id)
        )

    def register(self, client_id: str) -> str:
        """Record the deterministic player id for ``client_id`` and return it."""
        player_id = player_id_for_client_id(client_id)
        self._mapping[client_id] = player_id
        return player_id

    def register_with_player_id(self, client_id: str, player_id: str) -> str:
        """Record an explicit (legacy-migrated) player id for ``client_id``."""
        self._mapping[client_id] = player_id
        return player_id

    def validate(
        self,
        client_id: str | None,
        claimed_player_id: str | None,
        *,
        already_connected: bool = False,
    ) -> tuple[bool, str | None, str | None]:
        """Decide whether a hello is acceptable.

        Returns ``(ok, player_id, reason)``. A known client id always resolves to
        its registered player id; a mismatch is rejected. A second live slot for
        the same player id is rejected so two clients cannot share tokens.
        """
        if not client_id or not is_valid_guest_client_id(client_id):
            return False, None, "invalid guest identity"
        player_id = self._mapping.get(client_id)
        if player_id is None:
            player_id = self.register(client_id)
        if claimed_player_id and claimed_player_id != player_id:
            return False, None, "guest identity does not match registered player"
        if already_connected:
            return False, None, "guest is already connected"
        return True, player_id, None
