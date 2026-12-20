"""English fallback formatting for synced user strings (no GUI / no tr)."""

from __future__ import annotations

from typing import Any


def format_en(key: str, args: dict[str, Any] | None = None) -> str:
    """Format an English catalog key. Failures return the key unchanged."""
    if not args:
        return key
    try:
        return key.format(**args)
    except (KeyError, ValueError, IndexError):
        return key


def json_args(args: dict[str, Any] | None) -> dict[str, Any]:
    """Keep JSON-safe scalar args for sync / save."""
    out: dict[str, Any] = {}
    for key, value in dict(args or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[str(key)] = value
        else:
            out[str(key)] = str(value)
    return out
