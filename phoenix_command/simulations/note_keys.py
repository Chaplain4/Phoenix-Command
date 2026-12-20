"""English notes plus machine keys. Simulations never import GUI / tr()."""

from __future__ import annotations

import re
from typing import Any, Callable

from phoenix_command.msg_format import format_en, json_args

_CODE_PHRASES = {
    "friendly_fire_unconfirmed": "Friendly fire not confirmed",
}

_TEMPLATES: tuple[tuple[re.Pattern[str], str, tuple[str, ...]], ...] = (
    (
        re.compile(r"^Need ([0-9.]+) AC recover \+ ([0-9.]+) AC fire, have ([0-9.]+)$"),
        "Need {owed} AC recover + {fire} AC fire, have {have}",
        ("owed", "fire", "have"),
    ),
    (
        re.compile(r"^Need ([0-9.]+) AC aim, have ([0-9.]+)$"),
        "Need {aim} AC aim, have {have}",
        ("aim", "have"),
    ),
    (
        re.compile(r"^Need ([0-9.]+) AC, have ([0-9.]+)$"),
        "Need {need} AC, have {have}",
        ("need", "have"),
    ),
    (
        re.compile(
            r"^MPC: need ([0-9.]+) Aim AC rebuild this impulse before Aim Time ([0-9.]+)$"
        ),
        "MPC: need {owed} Aim AC rebuild this impulse before Aim Time {aim}",
        ("owed", "aim"),
    ),
    (
        re.compile(r"^aim_unavailable: (.+)$"),
        "aim_unavailable: {reason}",
        ("reason",),
    ),
    (
        re.compile(r"^Door swing blocked by (.+)$"),
        "Door swing blocked by {who}",
        ("who",),
    ),
    (
        re.compile(r"^(.+) — incapable of offensive action \(§5\.13\)$"),
        "{label} — incapable of offensive action (§5.13)",
        ("label",),
    ),
    (
        re.compile(r"^(.+) — fire cancelled$"),
        "{label} — fire cancelled",
        ("label",),
    ),
    (
        re.compile(r"^Disabled/KO > ([0-9.]+) MPC before fire — fire cancelled$"),
        "Disabled/KO > {window} MPC before fire — fire cancelled",
        ("window",),
    ),
    (
        re.compile(r"^(.+) — cannot act$"),
        "{label} — cannot act",
        ("label",),
    ),
    (
        re.compile(r"^no LOS → (.+)$"),
        "no LOS → {name}",
        ("name",),
    ),
    (
        re.compile(r"^no LOS \(pattern\) → (.+)$"),
        "no LOS (pattern) → {sn}",
        ("sn",),
    ),
    (
        re.compile(r"^token (.+) gone$"),
        "token {tid} gone",
        ("tid",),
    ),
    (
        re.compile(r"^character for (.+) missing$"),
        "character for {tid} missing",
        ("tid",),
    ),
)


def note_row(key: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"key": str(key), "args": json_args(args)}


def keyed_text(key: str, args: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    packed = json_args(args)
    return format_en(key, packed), note_row(key, packed)


def append_keyed_note(
    notes: list[str],
    note_keys: list[dict],
    key: str,
    **args: Any,
) -> str:
    text, row = keyed_text(key, args)
    notes.append(text)
    note_keys.append(row)
    return text


def filter_keyed_notes(
    notes: list[str] | None,
    note_keys: list[dict] | None,
    keep: Callable[[str], bool],
) -> tuple[list[str], list[dict]]:
    src_notes = list(notes or [])
    src_keys = list(note_keys or [])
    if src_keys and len(src_keys) == len(src_notes):
        kept_n: list[str] = []
        kept_k: list[dict] = []
        for text, row in zip(src_notes, src_keys):
            if keep(str(text)):
                kept_n.append(text)
                kept_k.append(dict(row) if isinstance(row, dict) else {})
        return kept_n, kept_k
    return [n for n in src_notes if keep(str(n))], []


def extend_keyed_notes(
    notes: list[str],
    note_keys: list[dict],
    more_notes: list[str] | None,
    more_keys: list[dict] | None,
) -> None:
    extra_n = list(more_notes or [])
    extra_k = list(more_keys or [])
    notes.extend(extra_n)
    if extra_n and extra_k and len(extra_k) == len(extra_n):
        note_keys.extend(dict(row) for row in extra_k if isinstance(row, dict))
    elif extra_n:
        note_keys.clear()


def infer_geometry_key(message: str) -> tuple[str, dict[str, Any]]:
    """Map a formatted geometry / block phrase to a catalog key + args."""
    text = str(message or "")
    prefixes = (
        ("blocked by furniture ", "blocked by furniture {bid}", "bid"),
        ("blocked by wall ", "blocked by wall {eid}", "eid"),
        ("no room: overlaps ", "no room: overlaps {tid}", "tid"),
    )
    for prefix, key, arg in prefixes:
        if text.startswith(prefix):
            return key, {arg: text[len(prefix) :]}
    if text:
        return text, {}
    return "", {}


def phrase_key(message: str) -> tuple[str, dict[str, Any]]:
    """Map a stored English user phrase (or protocol code) to key + args."""
    text = str(message or "")
    if not text:
        return "", {}
    mapped = _CODE_PHRASES.get(text)
    if mapped:
        return mapped, {}
    geo_key, geo_args = infer_geometry_key(text)
    if geo_key != text:
        return geo_key, geo_args
    for pattern, key, names in _TEMPLATES:
        match = pattern.match(text)
        if match:
            return key, {name: match.group(i + 1) for i, name in enumerate(names)}
    return text, {}
