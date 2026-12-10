"""Session house-rule toggles (sync via SessionMeta; never in map files)."""

from __future__ import annotations

from typing import Any

# Defaults applied when a key is missing (including old session files).
HOUSE_RULE_DEFAULTS: dict[str, str] = {
    "geometry.los": "on",
    "hr.weapon_sweep": "block",
    "hr.token_obstacles": "all",
}


def merge_house_rules(raw: dict[str, Any] | None) -> dict[str, str]:
    """Host/guest effective rules: missing keys → defaults; present values kept."""
    out = dict(HOUSE_RULE_DEFAULTS)
    if raw:
        for key, value in raw.items():
            if value is None:
                continue
            out[str(key)] = str(value)
    return out


def house_rules_to_dict(rules: dict[str, Any] | None) -> dict[str, str]:
    """Serialize only explicit overrides plus known keys (stable full_state)."""
    # Always emit the known keys so guests never invent defaults against host.
    return merge_house_rules(rules)


def house_rules_from_dict(data: dict[str, Any] | None = None) -> dict[str, str]:
    """Load from full_state / session file; host values win over defaults."""
    return merge_house_rules(data)
