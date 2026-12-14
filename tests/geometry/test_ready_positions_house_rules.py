"""hr.ready_positions defaults, round-trip, reject (same path as weapon_sweep)."""

from __future__ import annotations

import pytest

from phoenix_command.session.domains.house_rules import (
    HOUSE_RULE_DEFAULTS,
    house_rules_from_dict,
)
from phoenix_command.session.domains.session_meta import SessionMeta
from phoenix_command.session.game_state import GameState
from phoenix_command.session.sync_protocol import apply_message_to_state, make_full_state_message


def test_ready_positions_default_on_when_missing() -> None:
    rules = house_rules_from_dict({})
    assert rules["hr.ready_positions"] == "on"
    assert HOUSE_RULE_DEFAULTS["hr.ready_positions"] == "on"
    assert HOUSE_RULE_DEFAULTS["hr.weapon_sweep"] == "block"


def test_ready_positions_round_trip_and_full_state() -> None:
    host = GameState(
        revision=2,
        meta=SessionMeta(
            house_rules=house_rules_from_dict({"hr.ready_positions": "off"})
        ),
    )
    doc = host.to_dict()
    assert doc["meta"]["house_rules"]["hr.ready_positions"] == "off"
    restored = GameState.from_dict(doc)
    assert restored.meta.house_rules["hr.ready_positions"] == "off"

    guest = GameState(revision=0, meta=SessionMeta())
    assert guest.meta.house_rules["hr.ready_positions"] == "on"
    applied = apply_message_to_state(guest, make_full_state_message(host))
    assert applied.meta.house_rules["hr.ready_positions"] == "off"


def test_ready_positions_unknown_rejected_like_weapon_sweep() -> None:
    with pytest.raises(ValueError, match="hr.ready_positions"):
        house_rules_from_dict({"hr.ready_positions": "maybe"})
    with pytest.raises(ValueError, match="hr.weapon_sweep"):
        house_rules_from_dict({"hr.weapon_sweep": "banana"})
