"""Chunk 8: TokenPlacement offset round-trip, save/load, full_state."""

from __future__ import annotations

from phoenix_command.session.domains.token_state import TokenPlacement, TokenState
from phoenix_command.session.game_state import GameState
from phoenix_command.session.persistence import load_game_state, save_game_state
from phoenix_command.session.sync_protocol import (
    apply_message_to_state,
    make_full_state_message,
)


def test_offset_missing_keys_default_zero() -> None:
    tok = TokenPlacement.from_dict({"token_id": "t1", "q": 1, "r": 2})
    assert tok.offset_x == 0.0
    assert tok.offset_y == 0.0


def test_offset_round_trip() -> None:
    tok = TokenPlacement(token_id="t1", q=2, r=-1, offset_x=0.12, offset_y=-0.07)
    restored = TokenPlacement.from_dict(tok.to_dict())
    assert restored.offset_x == 0.12
    assert restored.offset_y == -0.07
    assert restored.q == 2
    assert restored.r == -1


def test_offset_save_load_and_full_state(tmp_path) -> None:
    state = GameState()
    state.tokens = TokenState()
    state.tokens.placements["t1"] = TokenPlacement(
        token_id="t1", q=0, r=0, offset_x=0.2, offset_y=0.1
    )
    path = tmp_path / "sess.json"
    save_game_state(path, state)
    loaded = load_game_state(path)
    tok = loaded.tokens.placements["t1"]
    assert tok.offset_x == 0.2
    assert tok.offset_y == 0.1

    guest = GameState()
    msg = make_full_state_message(state)
    applied = apply_message_to_state(guest, msg)
    gtok = applied.tokens.placements["t1"]
    assert gtok.offset_x == 0.2
    assert gtok.offset_y == 0.1


def test_combat_leave_hex_resets_offset() -> None:
    from phoenix_command.models.character import Character
    from phoenix_command.session.domains.impulse_combat_state import (
        ImpulseCombatState,
        TokenCombatRuntime,
    )
    from phoenix_command.session.domains.map_state import MapState
    from phoenix_command.simulations.impulse_combat_engine import ImpulseCombatEngine

    ic = ImpulseCombatState(map_mode="combat", impulse=0)
    tokens = TokenState()
    tok = TokenPlacement(
        token_id="t1",
        character_name="Fighter",
        q=0,
        r=0,
        facing=0,
        offset_x=0.18,
        offset_y=-0.06,
    )
    tokens.placements["t1"] = tok
    ic.token_runtime["t1"] = TokenCombatRuntime(ac_remaining=2.0, stance="standing")
    char = Character(
        name="Fighter",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    engine = ImpulseCombatEngine(ic, tokens, MapState(), {"Fighter": char})
    result = engine.apply_action("t1", "move", {"target_q": 1, "target_r": 0})
    assert result.success
    assert tok.q == 1
    assert tok.r == 0
    assert tok.offset_x == 0.0
    assert tok.offset_y == 0.0
