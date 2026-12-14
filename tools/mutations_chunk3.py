"""Mutation kill table for chunk 3 READY A/B (APPLIED/NOT_APPLIED → KILLED)."""

from __future__ import annotations

import argparse
import subprocess
import sys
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
        "if not gate.allowed:\n            return ActionResult(\n                False,\n                f\"[BLOCK] {gate.message or 'Sweep blocked'}\",\n                0.0,\n                reason_code=gate.reason_code,\n            )\n        warnings = list(gate.warnings)",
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

# FAIL wave: BUG-01…05 + Q-pistol
MUTATIONS_C = [
    (
        "assume_firing_restores_ready_write",
        "phoenix_command/simulations/impulse_combat_engine.py",
        'elif action_id == "assume_firing_stance_cover":\n            w = self._held_weapon(char, rt) if char else None\n            set_firing_stance(rt, True, weapon=w)\n            rt.looking_over_cover = True',
        'elif action_id == "assume_firing_stance_cover":\n            w = self._held_weapon(char, rt) if char else None\n            from phoenix_command.geometry.weapon_ready import default_ready_for_weapon\n            aiming = default_ready_for_weapon(w)\n            rt.weapon_ready = aiming.value  # MUT restore :752\n            set_firing_stance(rt, True, weapon=w)\n            rt.looking_over_cover = True',
        [
            "tests/simulations/test_chunk3_bug01_05.py::test_assume_firing_stance_cover_refuses_non_aiming_no_ac",
            "tests/simulations/test_set_firing_stance_ast.py::test_weapon_ready_writes_allowlisted",
        ],
    ),
    (
        "pistol_extended_hip_minus6",
        "phoenix_command/simulations/map_fire_ac.py",
        "if ready in AIMING_READY:\n        if not proper_firing_stance(shooter_rt):\n            if is_pistol_class(w):\n                return [SituationStanceModifier4B.FIRING_PISTOL_WITH_ONE_HAND]\n            return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]\n        return []",
        "if ready in AIMING_READY:\n        if not proper_firing_stance(shooter_rt):\n            return [SituationStanceModifier4B.FIRING_FROM_THE_HIP]  # MUT: pistol −6\n        return []",
        [
            "tests/simulations/test_map_fire_ac_alm_golden_v2.py::test_mutation_extended_without_held_minus6_killed",
            "tests/simulations/test_ready_positions_alm.py::test_on_pistol_extended_without_held_is_one_hand_v2",
        ],
    ),
    (
        "ignore_openings_in_muzzle",
        "phoenix_command/geometry/weapon.py",
        "gaps = opening_gaps(\n            layer,\n            g.element_id,\n            g.z_low,\n            g.z_high,\n            s_along=s_along,\n        )\n        if gaps and _muzzle_in_gaps(muzzle_z, gaps, eps):\n            continue",
        "gaps = []  # MUT ignore openings\n        if gaps and _muzzle_in_gaps(muzzle_z, gaps, eps):\n            continue",
        ["tests/simulations/test_chunk3_bug01_05.py::test_muzzle_through_window_opening_not_blocked"],
    ),
    (
        "remove_validate_fire_geometry_call",
        "phoenix_command/simulations/map_fire_ac.py",
        "geom = validate_fire_geometry(\n        rt,\n        fire_kind,\n        weapon,\n        placement=placement,\n        map_state=map_state,\n        house_rules=house_rules,\n    )\n    if not geom.ok:\n        return False, geom.message or (geom.reason_code or \"Fire blocked\")\n    if warnings_out is not None and geom.warnings:\n        warnings_out.extend(geom.warnings)\n    return True, \"\"",
        "return True, \"\"  # MUT: skip fire geometry gate",
        [
            "tests/simulations/test_chunk3_bug01_05.py::test_fire_refused_holstered",
            "tests/simulations/test_chunk3_bug01_05.py::test_fire_refused_muzzle_blocked_no_ac",
            "tests/simulations/test_validate_fire_geometry_ast.py::test_fire_paths_call_validate_fire_gate",
        ],
    ),
    (
        "soft_lock_turn_away_blocked",
        "phoenix_command/geometry/weapon.py",
        "# (b) Non-worsening vs start on every sample i≥1, and no new element ids.\n    # No early exit on final-clear (removed rule a — mid-arc walls must block).\n    first_bad_i: int | None = None\n    block_ids: list[str] = []\n    for i, pens in enumerate(sample_pens):\n        if i == 0:\n            continue\n        new_ids = [eid for eid in pens if eid not in baseline]\n        worsened = [\n            eid\n            for eid, depth in pens.items()\n            if eid in baseline and depth > baseline[eid] + pen_eps\n        ]\n        if new_ids or worsened:\n            if first_bad_i is None:\n                first_bad_i = i\n                block_ids = new_ids or worsened",
        "# MUT: treat any baseline hit as forever blocked (soft-lock)\n    first_bad_i: int | None = 1 if baseline else None\n    block_ids: list[str] = list(baseline) if baseline else []\n    if False:\n        for i, pens in enumerate(sample_pens):\n            if i == 0:\n                continue\n            new_ids = [eid for eid in pens if eid not in baseline]\n            worsened = [\n                eid\n                for eid, depth in pens.items()\n                if eid in baseline and depth > baseline[eid] + pen_eps\n            ]\n            if new_ids or worsened:\n                if first_bad_i is None:\n                    first_bad_i = i\n                    block_ids = new_ids or worsened",
        [
            "tests/simulations/test_chunk3_bug01_05.py::test_turn_away_from_wall_when_muzzle_starts_inside_allowed",
        ],
    ),
    (
        "route_free_without_gate",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "if free_delta:\n                char = self.characters.get(placement.character_name or \"\")\n                weapon = self._held_weapon(char, rt) if char else None\n                gate = check_facing_sweep(\n                    placement,\n                    rt,\n                    weapon,\n                    self.map_state,\n                    free_delta,\n                    rules=self._house_rules(),\n                )\n                if gate.allowed:\n                    placement.facing = proposed\n                    if gate.warnings:\n                        warn_notes.extend(gate.warnings)\n                else:\n                    block_note = gate.message or \"Free facing blocked\"\n            else:\n                placement.facing = proposed",
        "placement.facing = proposed  # MUT: free ≤60° without gate\n            if False:\n                block_note = \"\"",
        ["tests/simulations/test_chunk3_bug01_05.py::test_route_free_facing_blocked_keeps_facing_and_block_msg"],
    ),
]

# Chunk 3b FAIL: BUG-06…08 + Q1b/Q3b/Q11
MUTATIONS_D = [
    (
        "restore_rule_a_final_clear",
        "phoenix_command/geometry/weapon.py",
        "# (b) Non-worsening vs start on every sample i≥1, and no new element ids.\n    # No early exit on final-clear (removed rule a — mid-arc walls must block).\n    first_bad_i: int | None = None",
        "# MUT restore rule (a): final clear → allow\n    end_pens = sample_pens[-1] if sample_pens else {}\n    if not end_pens:\n        return SweepResult(\n            blocked=False,\n            max_free_turn_deg=abs(math.degrees(delta)),\n        )\n    first_bad_i: int | None = None",
        [
            "tests/simulations/test_chunk3b_bug06_08.py::test_bug06_corridor_120_blocked_zero_ac",
            "tests/simulations/test_chunk3b_bug06_08.py::test_bug06_column_mid_arc_ge5cm_blocked",
            "tests/simulations/test_chunk3b_bug06_08.py::test_q11_mid_arc_obstacle_clear_end_blocked",
        ],
    ),
    (
        "map_unavailable_silent_ok_under_block",
        "phoenix_command/simulations/map_fire_ac.py",
        'if placement is not None and map_state is None:\n        if mode in ("off", "allow"):\n            return FireGeometryGate(ok=True)\n        if mode == "warn":\n            return FireGeometryGate(\n                ok=True,\n                message="map_unavailable",\n                reason_code="map_unavailable",\n                warnings=["map_unavailable"],\n            )\n        # block\n        return FireGeometryGate(\n            ok=False,\n            message="[BLOCK] Map unavailable for muzzle check",\n            reason_code="map_unavailable",\n        )',
        'if placement is not None and map_state is None:\n        return FireGeometryGate(ok=True)  # MUT: silent ok under block',
        [
            "tests/simulations/test_chunk3b_bug06_08.py::test_bug07_map_none_block_refuses_ac_unchanged",
        ],
    ),
    (
        "skip_ready_class_check",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "allowed = allowed_ready_for_weapon(weapon)\n        if new_ready not in allowed:\n            return ActionResult(\n                False,\n                f\"[BLOCK] Ready pose {new_ready.value} not legal for held weapon\",\n                0.0,\n                reason_code=\"ready_class_mismatch\",\n            )",
        "allowed = allowed_ready_for_weapon(weapon)  # MUT: skip class check\n        if False and new_ready not in allowed:\n            return ActionResult(\n                False,\n                f\"[BLOCK] Ready pose {new_ready.value} not legal for held weapon\",\n                0.0,\n                reason_code=\"ready_class_mismatch\",\n            )",
        [
            "tests/simulations/test_chunk3b_bug06_08.py::test_bug08_ready_class_table[M4A1-pistol_extended-False]",
        ],
    ),
    (
        "q1b_cost_on_proposed_facing",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "facing_after_free = placement.facing\n        if free_delta_preview:\n            char_m = self.characters.get(placement.character_name or \"\")\n            weapon_m = self._held_weapon(char_m, rt) if char_m else None\n            gate_m = check_facing_sweep(\n                placement,\n                rt,\n                weapon_m,\n                self.map_state,\n                free_delta_preview,\n                rules=self._house_rules(),\n            )\n            if gate_m.allowed:\n                facing_after_free = proposed_free\n        else:\n            facing_after_free = proposed_free",
        "facing_after_free = proposed_free  # MUT: cost on proposed even if gate blocks\n        if False:\n            facing_after_free = placement.facing",
        [
            "tests/simulations/test_chunk3b_bug06_08.py::test_q1b_move_cost_uses_actual_facing_when_free_blocked",
        ],
    ),
    (
        "q3b_skip_ready_blocked",
        "phoenix_command/simulations/impulse_combat_engine.py",
        "gate = check_ready_change(\n            placement,\n            rt,\n            weapon,\n            self.map_state,\n            new_ready,\n            rules=self._house_rules(),\n        )\n        if not gate.allowed:\n            return ActionResult(\n                False,\n                f\"[BLOCK] {gate.message or 'Ready pose blocked'}\",\n                0.0,\n                reason_code=gate.reason_code or \"ready_blocked\",\n            )",
        "gate = check_ready_change(\n            placement,\n            rt,\n            weapon,\n            self.map_state,\n            new_ready,\n            rules=self._house_rules(),\n        )\n        if False and not gate.allowed:  # MUT skip ready_blocked\n            return ActionResult(\n                False,\n                f\"[BLOCK] {gate.message or 'Ready pose blocked'}\",\n                0.0,\n                reason_code=gate.reason_code or \"ready_blocked\",\n            )",
        [
            "tests/simulations/test_chunk3b_bug06_08.py::test_q3b_corridor_face_wall_shouldered_ready_blocked",
        ],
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
    ap.add_argument("--wave", choices=("A", "B", "C", "D", "all"), default="all")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    muts = []
    if args.wave in ("A", "all"):
        muts.extend(MUTATIONS_A)
    if args.wave in ("B", "all"):
        muts.extend(MUTATIONS_B)
    if args.wave in ("C", "all"):
        muts.extend(MUTATIONS_C)
    if args.wave in ("D", "all"):
        muts.extend(MUTATIONS_D)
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
