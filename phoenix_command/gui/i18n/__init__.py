"""Local EN/RU UI strings. Language is never synced."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

SUPPORTED_LANGUAGES = ("en", "ru")
DEFAULT_LANGUAGE = "en"

_language = DEFAULT_LANGUAGE
_catalogs: dict[str, dict[str, str]] | None = None


def _catalog_path(lang: str) -> Path | None:
    try:
        root = resources.files("phoenix_command.gui.i18n")
        with resources.as_file(root.joinpath(f"{lang}.json")) as path:
            if path.is_file():
                return Path(path)
    except (FileNotFoundError, ModuleNotFoundError, TypeError, AttributeError, OSError):
        pass
    fallback = Path(__file__).resolve().parent / f"{lang}.json"
    if fallback.is_file():
        return fallback
    return None


def _load_catalogs() -> dict[str, dict[str, str]]:
    global _catalogs
    if _catalogs is not None:
        return _catalogs
    loaded: dict[str, dict[str, str]] = {}
    for lang in SUPPORTED_LANGUAGES:
        path = _catalog_path(lang)
        if path is None:
            loaded[lang] = {}
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            loaded[lang] = {}
            continue
        loaded[lang] = {str(k): str(v) for k, v in raw.items()}
    _catalogs = loaded
    return loaded


def reload_catalogs() -> None:
    """Drop cached catalogs (tests)."""
    global _catalogs
    _catalogs = None


def current_language() -> str:
    return _language


def set_language(lang: str) -> str:
    """Set process language. Invalid values fall back to English."""
    global _language
    value = str(lang or DEFAULT_LANGUAGE).strip().lower()
    if value not in SUPPORTED_LANGUAGES:
        value = DEFAULT_LANGUAGE
    _language = value
    return _language


def catalog_values(key: str) -> set[str]:
    """All catalog translations for *key*, plus the key itself."""
    catalogs = _load_catalogs()
    values = {key}
    for table in catalogs.values():
        text = table.get(key)
        if text:
            values.add(text)
    return values


def tr(key: str, **kwargs: object) -> str:
    """Translate *key* for the current language.

    Missing keys fall back to English, then to the key itself.
    """
    catalogs = _load_catalogs()
    lang = current_language()
    text = catalogs.get(lang, {}).get(key)
    if text is None:
        text = catalogs.get(DEFAULT_LANGUAGE, {}).get(key)
    if text is None:
        text = key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, ValueError, IndexError):
            return text
    return text


def tr_enum(name: str) -> str:
    """Display label for an enum / protocol identifier."""
    return tr(str(name))


_GEO_PREFIXES = (
    ("blocked by furniture ", "blocked by furniture {bid}", "bid"),
    ("blocked by wall ", "blocked by wall {eid}", "eid"),
    ("no room: overlaps ", "no room: overlaps {tid}", "tid"),
)


def localize_en_phrase(text: str) -> str:
    """Translate a stored English phrase when it is a catalog key or known template."""
    raw = str(text or "")
    if not raw:
        return ""
    if current_language() == DEFAULT_LANGUAGE:
        return raw
    translated = tr(raw)
    if translated != raw:
        return translated
    from phoenix_command.simulations.note_keys import phrase_key

    key, args = phrase_key(raw)
    if key and (key != raw or args):
        packed = dict(args)
        for name, value in list(packed.items()):
            if isinstance(value, str):
                packed[name] = tr(value) if tr(value) != value else value
        return tr(key, **packed)
    for prefix, key, arg in _GEO_PREFIXES:
        if raw.startswith(prefix):
            return tr(key, **{arg: raw[len(prefix) :]})
    return raw


def render_keyed(
    message: str,
    key: str | None = None,
    args: dict | None = None,
) -> str:
    """Render a synced string: local ``tr`` when *key* is set, else *message*."""
    if key:
        packed = dict(args or {})
        for name, value in list(packed.items()):
            if isinstance(value, str):
                packed[name] = localize_en_phrase(value)
        return tr(key, **packed)
    return localize_en_phrase(message or "")


def render_parts(message: str, parts: list[dict] | None) -> str:
    """Join keyed fragments; fall back to the stored English *message*."""
    rows = [row for row in (parts or []) if isinstance(row, dict)]
    if not rows:
        return message or ""
    bits: list[str] = []
    for row in rows:
        bits.append(
            render_keyed(
                str(row.get("en") or ""),
                row.get("key"),
                row.get("args") if isinstance(row.get("args"), dict) else {},
            )
        )
    return " ".join(bit for bit in bits if bit)
