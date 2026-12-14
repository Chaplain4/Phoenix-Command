"""AST: firing_stance_held = True and weapon_ready writes only on allowlist."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "phoenix_command"
HELPER = (ROOT / "simulations" / "firing_stance.py").resolve()
ENGINE = (ROOT / "simulations" / "impulse_combat_engine.py").resolve()
SELECT_WEAPON_FN = "_apply_select_weapon"


def test_firing_stance_held_true_only_in_helper() -> None:
    offenders: list[str] = []
    for path in ROOT.rglob("*.py"):
        if path.resolve() == HELPER:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            for tgt in node.targets:
                if (
                    isinstance(tgt, ast.Attribute)
                    and tgt.attr == "firing_stance_held"
                    and isinstance(node.value, ast.Constant)
                    and node.value.value is True
                ):
                    offenders.append(f"{path}:{node.lineno}")
    assert offenders == []


def _enclosing_function(tree: ast.AST, lineno: int) -> str | None:
    best: tuple[int, str] | None = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", None) or node.lineno
            if node.lineno <= lineno <= end:
                if best is None or node.lineno >= best[0]:
                    best = (node.lineno, node.name)
    return best[1] if best else None


def test_weapon_ready_writes_allowlisted() -> None:
    """Forbid .weapon_ready = outside firing_stance + select_weapon."""
    offenders: list[str] = []
    for path in ROOT.rglob("*.py"):
        resolved = path.resolve()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            for tgt in node.targets:
                if not (isinstance(tgt, ast.Attribute) and tgt.attr == "weapon_ready"):
                    continue
                if resolved == HELPER:
                    continue
                if resolved == ENGINE:
                    fn = _enclosing_function(tree, node.lineno)
                    if fn == SELECT_WEAPON_FN:
                        continue
                offenders.append(f"{path}:{node.lineno}")
    assert offenders == []
