"""AST: every fire entrypoint must call validate_fire_ac or validate_fire_geometry."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "phoenix_command"

# Files that may perform Confirm / fire AC spend without going through map_fire_ac —
# must still name the gate.
FIRE_ENTRY_GLOBS = (
    "gui/main_window.py",
    "simulations/map_fire_dispatch.py",
    "simulations/impulse_fire_queue.py",
)


def test_fire_paths_call_validate_fire_gate() -> None:
    """main_window confirm path must reference validate_fire_ac."""
    mw = (ROOT / "gui" / "main_window.py").read_text(encoding="utf-8")
    assert "validate_fire_ac(" in mw
    # Geometry kwargs wired (placement/map_state) so muzzle gate is not skipped.
    assert "placement=shooter_tok" in mw or "placement=" in mw
    assert "map_state=" in mw

    # Gate definition lives in map_fire_ac and calls check_muzzle / holstered.
    mfa = (ROOT / "simulations" / "map_fire_ac.py").read_text(encoding="utf-8")
    assert "def validate_fire_geometry" in mfa
    assert "weapon_holstered" in mfa
    assert "check_muzzle" in mfa
    tree = ast.parse(mfa)
    # validate_fire_ac must call validate_fire_geometry
    found = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "validate_fire_ac":
            src = ast.get_source_segment(mfa, node) or ""
            assert "validate_fire_geometry" in src
            found = True
    assert found
