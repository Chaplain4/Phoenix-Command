"""Mutation kill table for chunk 3 READY A/B (APPLIED/NOT_APPLIED → KILLED)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

# (name, relative_path, find, replace, pytest_nodeids)
MUTATIONS_A = [
    (
        "length_without_in_to_m",
        "phoenix_command/geometry/weapon_ready.py",
        "return raw * INCH_TO_M",
        "return raw  # MUT: skip in→m",
        ["tests/geometry/test_weapon_ready_geometry.py::test_length_inches_to_meters"],
    ),
    (
        "margin_r8_to_zero",
        "phoenix_command/geometry/weapon_ready.py",
        "READY_MARGIN_R8_M = 0.05",
        "READY_MARGIN_R8_M = 0.0  # MUT",
        [
            "tests/geometry/test_weapon_ready_geometry.py::test_margin_r8_constant_is_nonzero",
            "tests/geometry/test_weapon_ready_geometry.py::test_margin_r8_pistols_under_0327m",
        ],
    ),
    (
        "unknown_as_pistol",
        "phoenix_command/geometry/weapon_ready.py",
        "if weapon is None:\n        return False\n    return getattr(weapon, \"weapon_type\", None) == WeaponType.AUTOMATIC_PISTOL",
        "if weapon is None:\n        return True  # MUT unknown→pistol\n    return True",
        ["tests/geometry/test_weapon_ready_geometry.py::test_unknown_weapon_type_is_long_and_sweep_counts"],
    ),
    (
        "default_weapon_sweep_warn",
        "phoenix_command/session/domains/house_rules.py",
        '"hr.weapon_sweep": "block"',
        '"hr.weapon_sweep": "warn"  # MUT',
        ["tests/simulations/test_weapon_sweep_facing.py::test_z31_default_weapon_sweep_is_block"],
    ),
    (
        "ready_positions_reject_disabled",
        "phoenix_command/session/domains/house_rules.py",
        'if allowed is not None and value not in allowed:\n        raise ValueError(\n            f"Invalid house_rules[{key!r}]={value!r}; "\n            f"allowed: {sorted(allowed)}"\n        )\n    return value',
        "return value  # MUT: no reject",
        ["tests/geometry/test_ready_positions_house_rules.py::test_ready_positions_unknown_rejected_like_weapon_sweep"],
    ),
]

MUTATIONS_B = [
    (
        "facing_check_after_ac",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "if not gate.allowed:\n            return ActionResult(\n                False,\n                gate.message or \"Sweep blocked\",\n                0.0,\n                reason_code=gate.reason_code,\n            )\n        warnings = list(gate.warnings)",
        "warnings = list(gate.warnings)  # MUT: skip pre-AC block",
        ["tests/simulations/test_weapon_sweep_facing.py::test_block_facing_no_ac_no_facing_change"],
    ),
    (
        "change_ready_no_aim_clear",
        "phoenix_command/simulations/firing_stance.py",
        "if r not in AIMING_READY:\n        rt.firing_stance_held = False\n        from phoenix_command.simulations.map_fire_ac import clear_aim_state\n\n        clear_aim_state(rt)",
        "if r not in AIMING_READY:\n        rt.firing_stance_held = False  # MUT: no Aim clear",
        [
            "tests/simulations/test_firing_stance_helper.py::test_on_weapon_ready_changed_clears_aim_directly",
            "tests/simulations/test_firing_stance_helper.py::test_change_weapon_ready_clears_held_and_aim",
        ],
    ),
    (
        "off_still_applies_4b",
        "phoenix_command/simulations/map_fire_ac.py",
        'if mode == "off":\n        if not proper_firing_stance(shooter_rt):\n            return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]\n        return []',
        'if mode == "off":\n        pose = ready_pose(w, current_weapon_ready(shooter_rt, w))\n        if pose is not None and pose.alm_mod is not None:\n            return [pose.alm_mod]  # MUT: 4B even when off\n        if not proper_firing_stance(shooter_rt):\n            return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]\n        return []',
        ["tests/simulations/test_ready_positions_alm.py::test_off_matches_golden_for_any_weapon_ready"],
    ),
    (
        "ignore_barrier_height",
        "phoenix_command/geometry/weapon.py",
        "if not ignore_height:\n            if muzzle_z < g.z_low - eps or muzzle_z > g.z_high + eps:\n                continue",
        "if False and not ignore_height:  # MUT height ignored\n            if muzzle_z < g.z_low - eps or muzzle_z > g.z_high + eps:\n                continue",
        ["tests/geometry/test_muzzle_height.py::test_low_furniture_does_not_block_shouldered_muzzle"],
    ),
    (
        "preview_skips_check",
        "phoenix_command/simulations/weapon_sweep.py",
        "def preview_facing_sweep(\n    placement: TokenPlacement,\n    rt: TokenCombatRuntime,\n    weapon: Weapon | None,\n    map_state: MapState | None,\n    delta_steps: int,\n    *,\n    rules: dict[str, Any] | None = None,\n) -> SweepGateResult:\n    \"\"\"Same verdict as confirm path (no AC).\"\"\"\n    return check_facing_sweep(\n        placement, rt, weapon, map_state, delta_steps, rules=rules\n    )",
        "def preview_facing_sweep(\n    placement: TokenPlacement,\n    rt: TokenCombatRuntime,\n    weapon: Weapon | None,\n    map_state: MapState | None,\n    delta_steps: int,\n    *,\n    rules: dict[str, Any] | None = None,\n) -> SweepGateResult:\n    return SweepGateResult(allowed=True, blocked=False, mode=\"off\")  # MUT",
        ["tests/simulations/test_weapon_sweep_facing.py::test_preview_matches_confirm_verdict"],
    ),
]


def _run_mut(name: str, rel: str, find: str, repl: str, nodes: list[str], out_lines: list[str]) -> None:
    src = _REPO / rel
    original = src.read_text(encoding="utf-8")
    if find not in original:
        out_lines.append(f"{name}: NOT_APPLIED (pattern missing)")
        return
    src.write_text(original.replace(find, repl, 1), encoding="utf-8")
    out_lines.append(f"{name}: APPLIED")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", *nodes, "-q", "--tb=no"],
            cwd=_REPO,
            capture_output=True,
            text=True,
            env={**dict(**{k: v for k, v in __import__("os").environ.items()}), "PYTHONPATH": str(_REPO)},
        )
        if proc.returncode == 0:
            out_lines.append(f"{name}: SURVIVED")
        else:
            out_lines.append(f"{name}: KILLED")
    finally:
        src.write_text(original, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wave", choices=("A", "B", "all"), default="all")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    muts = []
    if args.wave in ("A", "all"):
        muts.extend(MUTATIONS_A)
    if args.wave in ("B", "all"):
        muts.extend(MUTATIONS_B)
    lines = [f"chunk3 mutations wave={args.wave}", ""]
    for m in muts:
        _run_mut(*m, lines)
        lines.append("")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    survived = [ln for ln in lines if ln.endswith("SURVIVED")]
    print(args.out.read_text(encoding="utf-8"))
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
