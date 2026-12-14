"""AST: firing_stance_held = True only inside set_firing_stance helper."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "phoenix_command"
HELPER = ROOT / "simulations" / "firing_stance.py"


def test_firing_stance_held_true_only_in_helper() -> None:
    offenders: list[str] = []
    for path in ROOT.rglob("*.py"):
        if path.resolve() == HELPER.resolve():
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
