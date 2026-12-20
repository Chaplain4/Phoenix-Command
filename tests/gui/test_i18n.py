"""EN/RU UI language: catalogs, live retranslate, leftover Russian guards."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from PyQt6.QtWidgets import QApplication, QMenu

from phoenix_command.gui.app_settings import get_ui_language, set_ui_language
from phoenix_command.gui.i18n import reload_catalogs, set_language, tr
from phoenix_command.gui.main_window import MainWindow
from phoenix_command.gui.widgets.combat_zone import CombatZoneWidget
from phoenix_command.models.character import Character
from phoenix_command.models.gear import Weapon
import phoenix_command.item_database.weapons as wm

ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "phoenix_command" / "gui"
CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def _find(name: str) -> Weapon:
    for attr in dir(wm):
        obj = getattr(wm, attr)
        if isinstance(obj, Weapon) and obj.name == name:
            return obj
    raise AssertionError(name)


def test_catalog_key_parity() -> None:
    reload_catalogs()
    en = json.loads((GUI / "i18n" / "en.json").read_text(encoding="utf-8"))
    ru = json.loads((GUI / "i18n" / "ru.json").read_text(encoding="utf-8"))
    assert set(en) == set(ru)
    assert en["&File"] == "&File"
    assert ru["&File"] == "&Файл"
    assert ru["Shot may hit {names}. Continue?"] == "Выстрел может поразить {names}. Продолжить?"


def test_default_language_is_english() -> None:
    assert get_ui_language() == "en"
    set_language("en")
    assert tr("Disconnected") == "Disconnected"
    assert tr("Select a character") == "Select a character"


def test_unknown_key_falls_back_to_english_then_key() -> None:
    set_language("ru")
    assert tr("no.such.i18n.key") == "no.such.i18n.key"
    set_language("en")


def test_russian_friendly_fire_and_called_tooltip(qapp, monkeypatch) -> None:
    set_ui_language("ru")
    win = MainWindow()
    captured: dict[str, str] = {}

    def fake_question(parent, title, text, *args, **kwargs):
        captured["title"] = title
        captured["text"] = text
        from PyQt6.QtWidgets import QMessageBox

        return QMessageBox.StandardButton.No

    monkeypatch.setattr(
        "PyQt6.QtWidgets.QMessageBox.question", fake_question
    )
    assert win._ask_friendly_fire(["Alpha", "Bravo"]) is False
    assert "выстрел" in captured["text"].lower() or "поразить" in captured["text"]
    assert "Alpha" in captured["text"] and "Bravo" in captured["text"]
    from phoenix_command.gui.dialogs.map_shot_preview_dialog import MapShotPreviewDialog
    from phoenix_command.session.domains.impulse_combat_state import PendingShotPreview

    preview = PendingShotPreview(
        preview_id="p1",
        shooter_token_id="t1",
        target_token_id="t2",
        proposed_by="host",
    )
    dlg = MapShotPreviewDialog(preview, aim_point_enabled=True, parent=win)
    dlg.fire_mode_combo.setCurrentIndex(dlg.fire_mode_combo.findData("auto"))
    dlg._sync_called_controls()
    assert "одиночного" in dlg.aim_region_combo.toolTip()
    dlg.close()
    win.close()
    set_ui_language("en")


def test_live_retranslate_updates_file_menu(qapp) -> None:
    win = MainWindow()
    assert win._file_menu.title() == "&File"
    win._on_ui_language("ru")
    assert win._file_menu.title() == "&Файл"
    assert win.statusBar().currentMessage() in ("Готово", "Ready")
    win._on_ui_language("en")
    assert win._file_menu.title() == "&File"
    win.close()


def test_combat_zone_dispatches_russian_single_shot(qapp, monkeypatch) -> None:
    set_language("ru")
    zone = CombatZoneWidget()
    shooter = Character(
        name="S",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=5,
    )
    shooter.add_gear(_find("M4A1"))
    target = Character(
        name="T",
        strength=10,
        intelligence=10,
        will=10,
        health=10,
        agility=10,
        gun_combat_skill_level=5,
    )
    zone.shooter_zone.set_character(shooter)
    zone.target_zones[0].set_character(target)

    called = {"single": False}

    class FakeWin:
        def _single_shot(self) -> None:
            called["single"] = True

    monkeypatch.setattr(zone, "window", lambda: FakeWin())

    def fake_exec(self, pos):
        for act in self.actions():
            if act.data() == "single_shot":
                return act
        return None

    monkeypatch.setattr(QMenu, "exec", fake_exec)
    zone._simulate()
    assert called["single"] is True
    set_language("en")


def test_gui_python_has_no_cyrillic_outside_comments() -> None:
    offenders: list[str] = []
    for path in GUI.rglob("*.py"):
        if "i18n" in path.parts:
            continue
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if CYRILLIC.search(node.value):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []


def test_combat_zone_does_not_dispatch_on_action_text() -> None:
    src = (GUI / "widgets" / "combat_zone.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    hits = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "text"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "action"
        ):
            hits.append(node.lineno)
    assert hits == []
    assert "action.data()" in src
    _ = QApplication.instance()
