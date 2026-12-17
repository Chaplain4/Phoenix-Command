"""Z18 confirm: guest ack, NACK code, AC and preview stay put."""

from __future__ import annotations

from phoenix_command.models.character import Character
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from tests.gui.test_chunk6_hotkeys import _combat_window, _find


def _armed(name: str) -> Character:
    char = Character(
        name=name,
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    char.add_gear(_find("M4A1"))
    return char


def _window_with_ally():
    win, rt = _combat_window()
    win._merge_map_characters({"Ally": _armed("Ally"), "Foe": _armed("Foe")})
    tokens = win.hex_map_view.get_token_state()
    tokens.placements["ally"] = TokenPlacement(
        token_id="ally",
        character_name="Ally",
        q=1,
        r=0,
        facing=0,
        layer_id="ground",
        side_id="alpha",
    )
    tokens.placements["foe"] = TokenPlacement(
        token_id="foe",
        character_name="Foe",
        q=2,
        r=0,
        facing=6,
        layer_id="ground",
        side_id="bravo",
    )
    win.hex_map_view.set_token_state(tokens)
    ic = win._game_bridge.state.impulse_combat
    ic.token_runtime["ally"] = TokenCombatRuntime(stance="standing")
    ic.token_runtime["foe"] = TokenCombatRuntime(stance="standing")
    m4 = _find("M4A1")
    preview = PendingShotPreview(
        preview_id="p",
        shooter_token_id="t1",
        target_token_id="foe",
        proposed_by="host",
        status="open",
        fire_mode="single",
        weapon_name=m4.name,
        ammo_name=m4.ammunition_types[0].name if m4.ammunition_types else "",
    )
    ic.shot_preview = preview
    win._game_bridge.state.meta.house_rules["hr.friendly_fire"] = "confirm"
    return win, rt


def test_guest_confirm_without_ack_nacks_and_keeps_preview(qapp) -> None:
    win, rt = _window_with_ally()
    ac = rt.ac_remaining
    ok, msg, code = win._host_confirm_shot("host", {})
    assert ok is False
    assert code == "friendly_fire_unconfirmed"
    assert "friendly_fire_unconfirmed" in msg
    assert rt.ac_remaining == ac
    assert win._game_bridge.state.impulse_combat.shot_preview is not None
    win.close()


def test_guest_confirm_with_ack_resolves(qapp) -> None:
    win, rt = _window_with_ally()
    ok, msg, code = win._host_confirm_shot("host", {"friendly_fire_ack": True})
    assert ok is True, msg
    assert code == ""
    win.close()
