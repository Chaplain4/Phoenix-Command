"""BUG-2026-11-19-03: host registry keys identity by client_id, not display name."""

from phoenix_command.session.guest_identity import (
    GuestIdentityRegistry,
    is_valid_guest_client_id,
    new_guest_client_id,
    player_id_for_client_id,
    resolve_guest_client_id,
)


def test_same_client_id_reuses_player_id_after_disconnect() -> None:
    registry = GuestIdentityRegistry()
    client_id = new_guest_client_id()
    first = registry.register(client_id)
    assert first == player_id_for_client_id(client_id)

    # Registry survives a disconnect (no roster cleanup here) and re-imports intact.
    reloaded = GuestIdentityRegistry.from_dict(registry.to_dict())
    assert reloaded.player_id_for(client_id) == first


def test_different_client_ids_with_same_display_name_get_different_players() -> None:
    """Display name is not an identity key."""
    registry = GuestIdentityRegistry()
    alice = registry.register(new_guest_client_id())
    bob = registry.register(new_guest_client_id())
    assert alice != bob


def test_deleted_client_id_mints_new_identity() -> None:
    """User-requested retest case: removing the saved token makes the next
    Join a new player; the old registry row stays for manual token reassignment."""
    registry = GuestIdentityRegistry()
    old_client = new_guest_client_id()
    old_player = registry.register(old_client)

    new_client, created = resolve_guest_client_id(None)
    assert created is True
    assert new_client != old_client
    assert player_id_for_client_id(new_client) != old_player
    # Old mapping is untouched on the host side.
    assert registry.player_id_for(old_client) == old_player


def test_registry_rejects_mismatched_claimed_player_id() -> None:
    registry = GuestIdentityRegistry()
    client_id = new_guest_client_id()
    expected = registry.register(client_id)
    ok, player_id, reason = registry.validate(client_id, "guest-wrong", already_connected=False)
    assert ok is False
    assert player_id is None
    assert "does not match" in (reason or "")


def test_registry_rejects_live_duplicate() -> None:
    registry = GuestIdentityRegistry()
    client_id = new_guest_client_id()
    expected = registry.register(client_id)
    ok, player_id, reason = registry.validate(
        client_id, expected, already_connected=True
    )
    assert ok is False
    assert "already connected" in (reason or "")


def test_client_id_validation() -> None:
    assert is_valid_guest_client_id(new_guest_client_id()) is True
    assert is_valid_guest_client_id("not-a-client-id") is False
    assert is_valid_guest_client_id(None) is False
