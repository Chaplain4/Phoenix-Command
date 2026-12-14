"""Mutation kill table for Chunk #4 token obstacles / NACK / race."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

MUTATIONS = [
    (
        "token_obstacles_always_none",
        "phoenix_command/simulations/weapon_sweep.py",
        'def token_obstacles_mode(rules: dict[str, Any] | None) -> str:\n    if rules and "hr.token_obstacles" in rules and rules["hr.token_obstacles"] is not None:\n        return str(rules["hr.token_obstacles"]).lower()\n    return str(HOUSE_RULE_DEFAULTS.get("hr.token_obstacles", "all")).lower()',
        'def token_obstacles_mode(rules: dict[str, Any] | None) -> str:\n    return "none"  # MUT',
        [
            "tests/simulations/test_chunk4_token_obstacles.py::test_z23_turn_into_neighbor_blocked_with_ally_label",
        ],
    ),
    (
        "skip_token_segments",
        "phoenix_command/simulations/weapon_sweep.py",
        "    if token_obstacles_mode(rules) == \"none\":\n        return world\n    if not tokens:\n        return world",
        "    if True:  # MUT: never inject tokens\n        return world\n    if not tokens:\n        return world",
        [
            "tests/simulations/test_chunk4_token_obstacles.py::test_z23_engine_facing_0_ac",
        ],
    ),
    (
        "facing_block_after_ac",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "        if not gate.allowed:\n            return ActionResult(\n                False,\n                f\"[BLOCK] {gate.message or 'Sweep blocked'}\",\n                0.0,\n                reason_code=gate.reason_code or \"sweep_blocked\",\n                blocked_by=list(gate.blocked_by),\n                max_free_angle_deg=gate.max_free_turn_deg,\n            )\n        warnings = list(gate.warnings)",
        "        warnings = list(gate.warnings)  # MUT: skip pre-AC token/wall block",
        [
            "tests/simulations/test_chunk4_token_obstacles.py::test_z23_engine_facing_0_ac",
            "tests/simulations/test_chunk4_token_obstacles.py::test_z32_race_preview_clear_then_block_0_ac",
        ],
    ),
    (
        "nack_drops_reason_code",
        "phoenix_command/session/sync_protocol.py",
        "    if reason_code is not None:\n        payload[\"reason_code\"] = str(reason_code)\n    if blocked_by:\n        payload[\"blocked_by\"] = [str(x) for x in blocked_by]",
        "    if False and reason_code is not None:  # MUT\n        payload[\"reason_code\"] = str(reason_code)\n    if False and blocked_by:\n        payload[\"blocked_by\"] = [str(x) for x in blocked_by]",
        [
            "tests/simulations/test_chunk4_token_obstacles.py::test_z19_nack_optional_fields_old_guest_text",
        ],
    ),
    (
        "ignore_same_hex_kept",
        "phoenix_command/simulations/weapon_sweep.py",
        "        # Same hex (incl. self already ignored)\n        if int(tok.q) == int(shooter.q) and int(tok.r) == int(shooter.r):\n            continue",
        "        # MUT: do not skip same hex\n        if False and int(tok.q) == int(shooter.q) and int(tok.r) == int(shooter.r):\n            continue",
        [
            "tests/simulations/test_chunk4_token_obstacles.py::test_exception_same_hex_ignored",
        ],
    ),
    (
        "holstered_still_obstructs",
        "phoenix_command/simulations/weapon_sweep.py",
        "        if rt is not None:\n            ready = parse_weapon_ready(getattr(rt, \"weapon_ready\", None))\n            if ready == WeaponReady.HOLSTERED:\n                continue",
        "        if rt is not None:\n            ready = parse_weapon_ready(getattr(rt, \"weapon_ready\", None))\n            if False and ready == WeaponReady.HOLSTERED:  # MUT\n                continue",
        [
            "tests/simulations/test_chunk4_token_obstacles.py::test_exception_holstered_does_not_obstruct",
        ],
    ),
]


def _run(nodeids: list[str]) -> int:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--tb=no",
        *nodeids,
    ]
    env = dict(**{k: v for k, v in __import__("os").environ.items()})
    env["QT_QPA_PLATFORM"] = "offscreen"
    p = subprocess.run(cmd, cwd=_REPO, env=env, capture_output=True, text=True)
    return int(p.returncode)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    lines: list[str] = []
    all_killed = True
    for name, rel, old, new, nodes in MUTATIONS:
        path = _REPO / rel
        original = path.read_text(encoding="utf-8")
        if old not in original:
            lines.append(f"SURVIVED | {name} => PATTERN MISSING")
            all_killed = False
            continue
        path.write_text(original.replace(old, new, 1), encoding="utf-8")
        try:
            rc = _run(nodes)
            if rc == 0:
                lines.append(f"SURVIVED | {name} => tests still green")
                all_killed = False
            else:
                lines.append(f"KILLED | {name}")
        finally:
            path.write_text(original, encoding="utf-8")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if all_killed else 1


if __name__ == "__main__":
    raise SystemExit(main())
