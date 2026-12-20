"""Root pytest fixtures."""

from __future__ import annotations

import os

# Must be set before any Qt import (geometry GUI tests are outside tests/gui/).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from phoenix_command.gui.widgets.edit_history import layer_edit_active


@pytest.fixture(autouse=True)
def _assert_layer_edit_guard_closed():
    """Paint/edit depth must not leak across tests."""
    yield
    assert layer_edit_active() is False


@pytest.fixture(autouse=True)
def _ui_language_en(monkeypatch, tmp_path):
    """Keep tests on English even if the developer saved Russian locally."""
    from PyQt6.QtCore import QSettings

    ini = str(tmp_path / "phoenix_i18n.ini")

    def _settings():
        return QSettings(ini, QSettings.Format.IniFormat)

    monkeypatch.setattr("phoenix_command.gui.app_settings._settings", _settings)
    from phoenix_command.gui.i18n import reload_catalogs, set_language

    reload_catalogs()
    set_language("en")
    yield
    set_language("en")
