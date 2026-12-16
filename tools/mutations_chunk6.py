"""Mutation kill table for Chunk #6 Pre / Z25 / Z5c / hotkeys."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

MUTATIONS = [
    (
        "pre_defaults_back_to_zero",
        "phoenix_command/models/hit_result_advanced.py",
        "    cover_target_facing: Optional[int] = None\n    cover_target_q: Optional[int] = None\n    cover_target_r: Optional[int] = None\n    cover_shooter_q: Optional[int] = None\n    cover_shooter_r: Optional[int] = None",
        "    cover_target_facing: Optional[int] = 0  # MUT\n    cover_target_q: Optional[int] = 0\n    cover_target_r: Optional[int] = 0\n    cover_shooter_q: Optional[int] = 0\n    cover_shooter_r: Optional[int] = 0",
        [
            "tests/simulations/test_chunk5_fail_bug08_11.py::test_shot_parameters_side_pf_coords_default_none",
            "tests/simulations/test_chunk5_fail_bug08_11.py::test_process_hit_side_pf_missing_coords_raises",
        ],
    ),
    (
        "pre_process_hit_or_zero",
        "phoenix_command/simulations/combat_simulator_utils.py",
        "                    target_facing=shot_params.cover_target_facing,\n                    target_q=shot_params.cover_target_q,\n                    target_r=shot_params.cover_target_r,\n                    shooter_q=shot_params.cover_shooter_q,\n                    shooter_r=shot_params.cover_shooter_r,",
        "                    target_facing=shot_params.cover_target_facing or 0,  # MUT\n                    target_q=shot_params.cover_target_q or 0,\n                    target_r=shot_params.cover_target_r or 0,\n                    shooter_q=shot_params.cover_shooter_q or 0,\n                    shooter_r=shot_params.cover_shooter_r or 0,",
        [
            "tests/simulations/test_chunk5_fail_bug08_11.py::test_process_hit_side_pf_missing_coords_raises",
        ],
    ),
    (
        "z25_aim_gate_skipped",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "        if not can_accumulate_aim(rt, weapon):\n            ready = current_weapon_ready(rt, weapon)\n            return ActionResult(\n                False,\n                f\"Cannot Aim from {ready.value}; change_weapon_ready to aiming ready first\",\n                0.0,\n                reason_code=REASON_READY_NOT_AIMING,\n            )",
        "        if False and not can_accumulate_aim(rt, weapon):  # MUT\n            ready = current_weapon_ready(rt, weapon)\n            return ActionResult(\n                False,\n                f\"Cannot Aim from {ready.value}; change_weapon_ready to aiming ready first\",\n                0.0,\n                reason_code=REASON_READY_NOT_AIMING,\n            )",
        [
            "tests/simulations/test_chunk6_z25.py::test_z25_aim_refused_outside_aiming_ready",
        ],
    ),
    (
        "z25_plan_fire_ac_keeps_bank",
        "phoenix_command/simulations/map_fire_ac.py",
        "    elif not can_accumulate_aim(\n        shooter_rt, weapon if isinstance(weapon, Weapon) else None\n    ):",
        "    elif False and not can_accumulate_aim(  # MUT\n        shooter_rt, weapon if isinstance(weapon, Weapon) else None\n    ):",
        [
            "tests/simulations/test_chunk6_z25.py::test_z25_old_session_confirm_aim_time_1",
        ],
    ),
    (
        "z25_preview_keeps_bank",
        "phoenix_command/simulations/map_shot_context.py",
        "    if not can_accumulate_aim(shooter_rt, weapon):\n        aim_ac = 1",
        "    if False and not can_accumulate_aim(shooter_rt, weapon):  # MUT\n        aim_ac = 1",
        [
            "tests/simulations/test_chunk6_z25.py::test_z25_old_session_confirm_aim_time_1",
        ],
    ),
    (
        "z5c_draw_skips_ready_write",
        "phoenix_command/simulations/catalog_side_effects.py",
        "    if holster_draw or is_pistol_class(held):\n        on_weapon_ready_changed(rt, WeaponReady.PISTOL_COMPRESSED)\n    else:\n        on_weapon_ready_changed(rt, WeaponReady.COMPRESSED)",
        "    if False and (holster_draw or is_pistol_class(held)):  # MUT\n        on_weapon_ready_changed(rt, WeaponReady.PISTOL_COMPRESSED)\n    else:\n        pass",
        [
            "tests/simulations/test_chunk6_z5c_z26.py::test_z5c_draw_holster_sets_pistol_compressed",
            "tests/simulations/test_7b_mpc_free.py::test_draw_modern_holster",
        ],
    ),
    (
        "hotkey_a_not_emitted",
        "phoenix_command/gui/widgets/hex_map_view.py",
        "        if key == Qt.Key.Key_A:\n            self.combat_action_requested.emit(tid, \"aim\", {\"ac\": 1})",
        "        if False and key == Qt.Key.Key_A:  # MUT\n            self.combat_action_requested.emit(tid, \"aim\", {\"ac\": 1})",
        [
            "tests/gui/test_chunk6_hotkeys.py::test_chunk6_hotkeys_ready_and_aim",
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
