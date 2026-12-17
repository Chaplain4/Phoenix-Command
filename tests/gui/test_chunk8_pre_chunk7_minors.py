"""Offscreen GUI regressions for chunk 7 Minor BUG-04 and BUG-06."""

from __future__ import annotations

from PyQt6.QtWidgets import QFormLayout

from phoenix_command.gui.dialogs.map_shot_preview_dialog import MapShotPreviewDialog
from phoenix_command.models.character import Character
from phoenix_command.simulations.hex_frame import relative_azimuth_deg
from phoenix_command.session.domains.impulse_combat_state import (
    PendingShotPreview,
    TokenCombatRuntime,
)
from phoenix_command.session.domains.token_state import TokenPlacement
from tests.gui.test_chunk6_hotkeys import _combat_window, _find


def _preview(**kwargs) -> PendingShotPreview:
    data = dict(
        preview_id="p1",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
        fire_kind="single",
        fire_mode="single",
        target_token_ids=["t2"],
    )
    data.update(kwargs)
    return PendingShotPreview(**data)


def _label_visible(dlg: MapShotPreviewDialog, widget) -> bool:
    for lay in dlg.findChildren(QFormLayout):
        lab = lay.labelForField(widget)
        if lab is not None:
            return bool(lab.isVisible())
    return True


def test_bug06_off_hides_called_row_labels(qapp) -> None:
    dlg = MapShotPreviewDialog(_preview(), editable=True, aim_point_enabled=False)
    dlg.show()
    assert dlg.aim_region_combo.isVisible() is False
    assert _label_visible(dlg, dlg.aim_region_combo) is False
    assert _label_visible(dlg, dlg.called_label) is False
    assert dlg._collect().aim_region == "CENTER_MASS"
    dlg.close()


def test_bug06_burst_forces_center_mass(qapp) -> None:
    dlg = MapShotPreviewDialog(
        _preview(aim_region="HEAD", fire_mode="auto", fire_kind="burst"),
        editable=True,
        aim_point_enabled=True,
    )
    dlg.show()
    assert dlg.aim_region_combo.isEnabled() is False
    assert dlg._collect().aim_region == "CENTER_MASS"
    dlg.close()


def test_bug06_mode_switch_single_burst_single(qapp) -> None:
    dlg = MapShotPreviewDialog(
        _preview(aim_region="HEAD"),
        editable=True,
        aim_point_enabled=True,
    )
    dlg.show()
    dlg.aim_region_combo.setCurrentIndex(dlg.aim_region_combo.findData("HEAD"))
    dlg.fire_mode_combo.setCurrentIndex(dlg.fire_mode_combo.findData("auto"))
    assert dlg.aim_region_combo.isEnabled() is False
    assert dlg._collect().aim_region == "CENTER_MASS"
    dlg.fire_mode_combo.setCurrentIndex(dlg.fire_mode_combo.findData("single"))
    assert dlg.aim_region_combo.isEnabled() is True
    dlg.close()


def _prone_window():
    win, rt = _combat_window()
    win._game_bridge.state.meta.house_rules["hr.aim_point"] = "on"
    win._game_bridge.state.meta.house_rules["hr.aim_drift"] = "tables"
    tchar = Character(
        name="T",
        strength=12,
        intelligence=10,
        will=11,
        health=12,
        agility=10,
        gun_combat_skill_level=5,
    )
    win._merge_map_characters({"T": tchar})
    tokens = win.hex_map_view.get_token_state()
    tokens.placements["t2"] = TokenPlacement(
        token_id="t2",
        q=3,
        r=0,
        facing=min(range(12), key=lambda f: abs(relative_azimuth_deg(f, 3, 0, 0, 0))),
        character_name="T",
        layer_id="ground",
        side_id="bravo",
        controlled_by="host",
    )
    win.hex_map_view.set_token_state(tokens)
    win._game_bridge.state.tokens = tokens
    ic = win._game_bridge.state.impulse_combat
    ic.token_runtime["t2"] = TokenCombatRuntime(stance="prone", weapon_ready="low_ready")
    win.hex_map_view.set_impulse_combat_state(ic, rebuild=False)
    m4 = _find("M4A1")
    preview = _preview(
        aim_region="ABDOMEN",
        weapon_name=m4.name,
        ammo_name=(m4.ammunition_types[0].name if m4.ammunition_types else ""),
        range_hexes=3,
        selected_exposure="PRONE_EXPOSED",
        exposure="PRONE_EXPOSED",
    )
    preview.status = "open"
    ic.shot_preview = preview
    return win, rt


def test_bug04_host_nack_has_aim_unavailable_code(qapp) -> None:
    win, rt = _prone_window()
    ac_before = rt.ac_remaining
    win._re_enrich_shot_preview(win._game_bridge.state.impulse_combat.shot_preview)
    ok, msg, _code = win._host_confirm_shot("host")
    assert ok is False
    assert "aim_unavailable" in str(msg)
    rt_after = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt_after.ac_remaining == ac_before
    win.close()


def test_bug04_guest_confirm_same_code(qapp) -> None:
    win, rt = _prone_window()
    tokens = win.hex_map_view.get_token_state()
    tokens.placements["t1"].controlled_by = "guest-0"
    win.hex_map_view.set_token_state(tokens)
    win._session_role = "guest"
    ac_before = rt.ac_remaining
    preview = win._game_bridge.state.impulse_combat.shot_preview
    win._game_bridge.state.impulse_combat.shot_preview = win._re_enrich_shot_preview(preview)
    ok, msg, _code = win._host_confirm_shot("guest-0")
    assert ok is False
    assert "aim_unavailable" in str(msg)
    rt_after = win._game_bridge.state.impulse_combat.token_runtime["t1"]
    assert rt_after.ac_remaining == ac_before
    win.close()
