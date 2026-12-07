"""Guest shot path: noninteractive gear pick and nack keep-open."""

from __future__ import annotations

from phoenix_command.gui.dialogs.map_shot_preview_dialog import MapShotPreviewDialog
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.item_database.grenades import m67
from phoenix_command.models.gear import Weapon
from phoenix_command.session.bridge import GameStateBridge
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)


def test_prompt_fire_gear_noninteractive_prefers_held_weapon(qapp, rifle_pair):
    win = MainWindow()
    char = rifle_pair[0]
    char.add_gear(m67)
    weapons = [i for i in char.equipment if isinstance(i, Weapon)]
    assert weapons
    held = weapons[0].name
    rt = TokenCombatRuntime(held_weapon_name=held)
    weapon, grenade = win._prompt_fire_gear(char, rt, interactive=False)
    assert grenade is None
    assert weapon is not None
    assert weapon.name == held
    win.close()


def test_prompt_fire_gear_noninteractive_first_weapon_without_held(qapp, rifle_pair):
    win = MainWindow()
    char = rifle_pair[0]
    char.add_gear(m67)
    rt = TokenCombatRuntime()
    weapon, grenade = win._prompt_fire_gear(char, rt, interactive=False)
    assert grenade is None
    assert isinstance(weapon, Weapon)
    win.close()


def test_prompt_fire_gear_noninteractive_fire_with_grenade(qapp, rifle_pair):
    from phoenix_command.models.gear import Grenade

    win = MainWindow()
    char = rifle_pair[0]
    char.add_gear(m67)
    rt = TokenCombatRuntime()
    weapon, grenade = win._prompt_fire_gear(
        char, rt, interactive=False, fire_with="grenade", gear_name=m67.name
    )
    assert grenade is not None
    assert isinstance(weapon, Grenade)
    assert weapon.name == m67.name
    win.close()


def test_prompt_fire_gear_noninteractive_fire_with_weapon_name(qapp, rifle_pair):
    win = MainWindow()
    char = rifle_pair[0]
    char.add_gear(m67)
    weapons = [i for i in char.equipment if isinstance(i, Weapon)]
    assert weapons
    name = weapons[0].name
    rt = TokenCombatRuntime()
    weapon, grenade = win._prompt_fire_gear(
        char, rt, interactive=False, fire_with="weapon", gear_name=name
    )
    assert grenade is None
    assert weapon is not None
    assert weapon.name == name
    win.close()


def test_reject_confirm_keep_open_leaves_dialog(qapp):
    preview = PendingShotPreview(
        preview_id="p1",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="guest-1",
        fire_kind="single",
        fire_mode="single",
        status="confirmed",
    )
    dlg = MapShotPreviewDialog(preview, editable=True)
    dlg.reject_confirm_keep_open("Not enough AC")
    assert preview.status == "open"
    assert "Not enough AC" in dlg.windowTitle()
    assert dlg.confirm_btn.isEnabled()
    dlg.close()


def test_cancel_shot_idempotent_when_preview_gone(qapp, rifle_pair):
    """Late guest cancel after Confirm must not nack (S21)."""
    win = MainWindow.__new__(MainWindow)
    nacks: list[str] = []
    win._send_nack = lambda player_id, intent_id, reason: nacks.append(reason)  # type: ignore[method-assign]
    win._game_bridge = GameStateBridge()
    win._game_bridge.state.impulse_combat.shot_preview = None
    win._p2p_host = type("StubHost", (), {"player_id_for_slot": lambda self, sid: "guest-1"})()  # type: ignore[assignment]
    win._handle_player_intent(
        "slot-1",
        {
            "player_id": "guest-1",
            "intent_id": "i-late-cancel",
            "token_id": "s",
            "action": "cancel_shot",
            "args": {},
        },
    )
    assert nacks == []


def test_prompt_select_grenade_single_skips_dialog(qapp, rifle_pair):
    from phoenix_command.models.gear import Grenade
    from phoenix_command.session.domains.token_state import TokenPlacement

    win = MainWindow()
    char = rifle_pair[0]
    # Template may already include a grenade; keep exactly one for no-dialog path.
    char.equipment = [i for i in char.equipment if not isinstance(i, Grenade)]
    char.add_gear(m67)
    win.characters = [char]
    tokens = win.hex_map_view.get_token_state()
    tokens.placements["t1"] = TokenPlacement(
        token_id="t1", character_name=char.name, q=0, r=0
    )
    assert win._prompt_select_grenade("t1") == m67.name
    win.close()
