"""Mutation kill table for Chunk #7 Pre / called / drift."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

MUTATIONS = [
    (
        "pre_interrupt_aim_dropped",
        "phoenix_command/simulations/impulse_combat_engine.py",
        '            label=f"{name}: Ready → {new_ready.value}",\n            interrupt_aim=True,',
        '            label=f"{name}: Ready → {new_ready.value}",\n            interrupt_aim=False,  # MUT',
        [
            "tests/simulations/test_chunk6_z25.py::test_z25_high_ready_bank_clears_on_enter_shouldered",
        ],
    ),
    (
        "pre_left_right_swapped_back",
        "phoenix_command/simulations/hex_frame.py",
        '        return "right_side" if rel > 0 else "left_side"',
        '        return "left_side" if rel > 0 else "right_side"  # MUT',
        [
            "tests/simulations/test_chunk7_left_right.py::test_relative_orientation_south_is_right_north_is_left",
        ],
    ),
    (
        "aim_point_default_on",
        "phoenix_command/session/domains/house_rules.py",
        '    "hr.aim_point": "off",',
        '    "hr.aim_point": "on",  # MUT',
        [
            "tests/simulations/test_chunk7_called_shot.py::test_missing_house_rule_keys_default_off",
            "tests/simulations/test_chunk7_z43_z54.py::test_default_enrich_stays_center_mass",
        ],
    ),
    (
        "called_ignores_aim_point_off",
        "phoenix_command/simulations/called_shot.py",
        '    if str(getattr(shot_params, "hr_aim_point", "off") or "off") != "on":\n        return False',
        '    if False and str(getattr(shot_params, "hr_aim_point", "off") or "off") != "on":  # MUT\n        return False',
        [
            "tests/simulations/test_chunk7_called_shot.py::test_a15_center_mass_raw_log_parity",
        ],
    ),
    (
        "z51_mid_belt_hits",
        "phoenix_command/simulations/combat_simulator.py",
        "        elif drift_mode != \"tables\":",
        "        elif False and drift_mode != \"tables\":  # MUT",
        [
            "tests/simulations/test_chunk7_z43_z54.py::test_z51_drift_off_mid_belt_miss",
            "tests/simulations/test_chunk7_called_shot.py::test_z51_called_without_drift_mid_belt_is_miss",
        ],
    ),
    (
        "a11_w_lt_3_not_mid",
        "phoenix_command/simulations/aim_drift.py",
        "    if width < 3:\n        return \"mid\"",
        "    if False and width < 3:  # MUT\n        return \"mid\"",
        [
            "tests/simulations/test_chunk7_aim_drift.py::test_a11_bands",
        ],
    ),
    (
        "z54_bin_edge_inclusive_wrong",
        "phoenix_command/simulations/aim_drift.py",
        "    if a < 22.5:\n        az = 0",
        "    if a <= 22.6:  # MUT\n        az = 0",
        [
            "tests/simulations/test_chunk7_aim_drift.py::test_a7_azimuth_bin_edges",
            "tests/simulations/test_chunk7_z43_z54.py::test_z54_silhouette_changes_at_22_5",
        ],
    ),
    (
        "z53_mismatch_keeps_drift",
        "phoenix_command/session/game_state.py",
        '                rules["hr.aim_drift"] = "off"',
        '                rules["hr.aim_drift"] = "tables"  # MUT',
        [
            "tests/simulations/test_chunk7_z43_z54.py::test_z53_session_schema_mismatch_disables_drift",
        ],
    ),
    (
        "t_part_clamp_removed",
        "phoenix_command/simulations/called_shot.py",
        "    if t_part is not None and t_body is not None and t_part > t_body:\n        t_part = t_body",
        "    if False and t_part is not None and t_body is not None and t_part > t_body:  # MUT\n        t_part = t_body",
        [
            "tests/simulations/test_chunk7_called_shot.py::test_t_part_clamped_when_table_would_exceed_body",
        ],
    ),
]


def _run(nodeids: list[str]) -> int:
    cmd = [sys.executable, "-m", "pytest", "-q", "--tb=no", *nodeids]
    env = dict(**{k: v for k, v in __import__("os").environ.items()})
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(cmd, cwd=_REPO, env=env, capture_output=True, text=True)
    return int(proc.returncode)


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
            lines.append(f"NOT_APPLIED | {name}")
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
