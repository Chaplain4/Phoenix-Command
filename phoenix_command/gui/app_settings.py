"""Persistent desktop preferences (QSettings)."""

from __future__ import annotations

import json

from PyQt6.QtCore import QSettings

ORG = "PhoenixCommand"
APP = "PhoenixCommand"
KEY_SHOW_BLAST_REVIEW = "combat/show_blast_modifier_dialog"
KEY_UI_LANGUAGE = "ui/language"
KEY_GUEST_PLAYER_IDS = "session/guest_player_ids"
KEY_GUEST_PLAYER_ID = "session/guest_player_id"
KEY_HOST_GUEST_IDENTITIES = "session/host_guest_identities"
KEY_GUEST_CLIENT_ID = "session/guest_client_id"


def _settings() -> QSettings:
    return QSettings(ORG, APP)


def get_guest_client_id() -> str:
    """Persisted per-profile guest client id (host registry key)."""
    return str(_settings().value(KEY_GUEST_CLIENT_ID, "") or "")


def set_guest_client_id(client_id: str) -> None:
    s = _settings()
    s.setValue(KEY_GUEST_CLIENT_ID, str(client_id))
    s.sync()



def get_guest_player_id() -> str:
    """Persisted host-confirmed player id for the current guest client id."""
    return str(_settings().value(KEY_GUEST_PLAYER_ID, "") or "")


def set_guest_player_id(player_id: str) -> None:
    s = _settings()
    s.setValue(KEY_GUEST_PLAYER_ID, str(player_id))
    s.sync()


def get_host_guest_identities() -> dict[str, str]:
    """Host-only client_id -> player_id registry (never synced or saved)."""
    raw = _settings().value(KEY_HOST_GUEST_IDENTITIES, "")
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if k and v}


def set_host_guest_identities(mapping: dict[str, str]) -> None:
    s = _settings()
    s.setValue(KEY_HOST_GUEST_IDENTITIES, json.dumps(mapping, ensure_ascii=False))
    s.sync()

def get_guest_player_ids() -> dict[str, str]:
    """Legacy display-name → guest player_id map (BUG-23, superseded by client id)."""
    raw = _settings().value(KEY_GUEST_PLAYER_IDS, "")
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def set_guest_player_ids(mapping: dict[str, str]) -> None:
    s = _settings()
    s.setValue(KEY_GUEST_PLAYER_IDS, json.dumps(mapping, ensure_ascii=False))
    s.sync()


def get_show_blast_modifier_dialog() -> bool:
    val = _settings().value(KEY_SHOW_BLAST_REVIEW, True)
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.lower() not in ("0", "false", "no")
    return bool(val)


def set_show_blast_modifier_dialog(enabled: bool) -> None:
    s = _settings()
    s.setValue(KEY_SHOW_BLAST_REVIEW, bool(enabled))
    s.sync()


def get_ui_language() -> str:
    """Local UI language (`en` or `ru`). Never synced."""
    from phoenix_command.gui.i18n import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES

    raw = str(_settings().value(KEY_UI_LANGUAGE, DEFAULT_LANGUAGE) or DEFAULT_LANGUAGE)
    value = raw.strip().lower()
    if value not in SUPPORTED_LANGUAGES:
        return DEFAULT_LANGUAGE
    return value


def set_ui_language(lang: str) -> str:
    from phoenix_command.gui.i18n import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES, set_language

    value = str(lang or DEFAULT_LANGUAGE).strip().lower()
    if value not in SUPPORTED_LANGUAGES:
        value = DEFAULT_LANGUAGE
    s = _settings()
    s.setValue(KEY_UI_LANGUAGE, value)
    s.sync()
    return set_language(value)


def apply_saved_ui_language() -> str:
    """Load QSettings language into the process translator."""
    from phoenix_command.gui.i18n import set_language

    return set_language(get_ui_language())
