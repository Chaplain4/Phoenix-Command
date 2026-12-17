"""Session house-rule toggles (sync via SessionMeta; never in map files)."""

from __future__ import annotations

from typing import Any

# Defaults applied when a key is missing (including old session files).
HOUSE_RULE_DEFAULTS: dict[str, str] = {
    "geometry.los": "on",
    "hr.weapon_sweep": "block",
    "hr.token_obstacles": "all",
    "hr.ready_positions": "on",
    # Slice 2 defaults stay off until QA of chunk 7 and a later Arthur decision.
    "hr.aim_point": "off",
    "hr.aim_drift": "off",
    "hr.aim_drift_sigma": "rho",
    "hr.aim_drift_bins": "geometric",
    "hr.stray_rounds": "off",
    "hr.body_footprint": "off",
    "hr.hex_capacity": "off",
    "hr.friendly_fire": "confirm",
    "hr.door_swing": "off",
    "hr.lateral_occlusion": "on",
}

# Allowed values per known key (unknown → ValueError, same path for sweep/ready).
HOUSE_RULE_ALLOWED: dict[str, frozenset[str]] = {
    "geometry.los": frozenset({"on", "off"}),
    "hr.weapon_sweep": frozenset({"off", "warn", "block", "allow"}),
    "hr.token_obstacles": frozenset({"all", "none"}),
    "hr.ready_positions": frozenset({"on", "off"}),
    "hr.lateral_occlusion": frozenset({"on", "off"}),
    "hr.aim_point": frozenset({"on", "off"}),
    "hr.aim_drift": frozenset({"off", "tables"}),
    "hr.aim_drift_sigma": frozenset({"rho"}),
    "hr.aim_drift_bins": frozenset({"geometric", "table1"}),
    "hr.stray_rounds": frozenset({"off", "simple"}),
    "hr.body_footprint": frozenset({"on", "off"}),
    "hr.hex_capacity": frozenset({"off", "geometric"}),
    "hr.friendly_fire": frozenset({"off", "confirm"}),
    "hr.door_swing": frozenset({"off", "warn", "block"}),
}


def _validate_value(key: str, value: str) -> str:
    if key == "hr.aim_drift_sigma":
        if value == "rho":
            return value
        if value.startswith("fixed:"):
            try:
                sigma = float(value.split(":", 1)[1])
            except ValueError as exc:
                raise ValueError(
                    f"Invalid house_rules[{key!r}]={value!r}; "
                    "expected rho or fixed:<sigma>"
                ) from exc
            if sigma <= 0:
                raise ValueError(
                    f"Invalid house_rules[{key!r}]={value!r}; sigma must be > 0"
                )
            return value
        raise ValueError(
            f"Invalid house_rules[{key!r}]={value!r}; expected rho or fixed:<sigma>"
        )
    allowed = HOUSE_RULE_ALLOWED.get(key)
    if allowed is not None and value not in allowed:
        raise ValueError(
            f"Invalid house_rules[{key!r}]={value!r}; "
            f"allowed: {sorted(allowed)}"
        )
    return value


def merge_house_rules(raw: dict[str, Any] | None) -> dict[str, str]:
    """Host/guest effective rules: missing keys → defaults; present values kept."""
    out = dict(HOUSE_RULE_DEFAULTS)
    if raw:
        for key, value in raw.items():
            if value is None:
                continue
            k = str(key)
            v = str(value)
            if k in HOUSE_RULE_ALLOWED:
                v = _validate_value(k, v)
            out[k] = v
    return out


def house_rules_to_dict(rules: dict[str, Any] | None) -> dict[str, str]:
    """Serialize only explicit overrides plus known keys (stable full_state)."""
    # Always emit the known keys so guests never invent defaults against host.
    return merge_house_rules(rules)


def house_rules_from_dict(data: dict[str, Any] | None = None) -> dict[str, str]:
    """Load from full_state / session file; host values win over defaults."""
    return merge_house_rules(data)
