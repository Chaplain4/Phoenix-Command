"""Parallel runner for QA mutation scripts (does not edit bridge files).

Loads ``MUT`` from a remapped QA script, then for each mutant: copytree → patch
→ ``pytest -x``. Worker count: ``QA_MUTATION_WORKERS`` (default 3).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

_IGNORE = shutil.ignore_patterns(".git", ".venv", "__pycache__", ".ruff_cache", "qa-bridge")


def mutation_workers() -> int:
    raw = os.environ.get("QA_MUTATION_WORKERS", "3").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 3
    return max(1, n)


def load_mut_table(script_text: str) -> list:
    """Execute the QA script prefix and return its ``MUT`` list."""
    cut = script_text.find("\nonly=")
    if cut < 0:
        cut = script_text.find("\nonly =")
    head = script_text if cut < 0 else script_text[:cut]
    ns: dict = {"__name__": "qa_mut_loader"}
    exec(compile(head, "<qa_mutations>", "exec"), ns, ns)  # noqa: S102
    mut = ns.get("MUT")
    if not isinstance(mut, list) or not mut:
        raise ValueError("QA mutations script has no MUT list")
    return mut


def _run_one_mutant(
    *,
    repo: Path,
    py: str,
    row: tuple,
) -> str:
    name, rel, old, new = row[:4]
    extra = list(row[4]) if len(row) > 4 else []
    tmp = Path(tempfile.mkdtemp(prefix="qa-mut-"))
    dest = tmp / "r"
    try:
        shutil.copytree(repo, dest, ignore=_IGNORE)
        path = dest / rel
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        n = text.count(old)
        if n == 0:
            return f"NOT_APPLIED | {name}"
        path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
        parse = subprocess.run(
            [
                py,
                "-c",
                "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())",
                str(path),
            ],
            capture_output=True,
            text=True,
        )
        if parse.returncode:
            err = (parse.stderr or "")[-200:]
            return f"SYNTAX_ERROR | {name} {err}"
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        proc = subprocess.run(
            [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x", "--tb=no"]
            + extra,
            cwd=str(dest),
            env=env,
            capture_output=True,
            text=True,
        )
        out_lines = (proc.stdout or "").strip().splitlines()
        fails = [ln for ln in out_lines if ln.startswith(("FAILED", "ERROR"))][:3]
        verdict = "KILLED" if proc.returncode else "SURVIVED"
        tail = out_lines[-1] if out_lines else ""
        return (
            f"APPLIED {verdict} | {name} (matches={n}) => {tail} | "
            + " ; ".join(fails)
        )[:800]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_mutations_parallel(
    *,
    script_text: str,
    repo: Path,
    py: str,
    workers: int | None = None,
) -> str:
    """Run all mutants; return newline-separated outcome lines in MUT order."""
    mut = load_mut_table(script_text)
    n_workers = mutation_workers() if workers is None else max(1, int(workers))
    results: dict[int, str] = {}
    if n_workers == 1 or len(mut) == 1:
        for i, row in enumerate(mut):
            results[i] = _run_one_mutant(repo=repo, py=py, row=tuple(row))
    else:
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            futs = {
                pool.submit(_run_one_mutant, repo=repo, py=py, row=tuple(row)): i
                for i, row in enumerate(mut)
            }
            for fut in as_completed(futs):
                results[futs[fut]] = fut.result()
    return "\n".join(results[i] for i in range(len(mut))) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 1:
        print("usage: qa_mutations_parallel.py <mutations_script.py> [workers]")
        return 2
    src = Path(args[0])
    workers = int(args[1]) if len(args) > 1 else None
    repo = Path(__file__).resolve().parents[1]
    py = sys.executable
    text = src.read_text(encoding="utf-8")
    body = run_mutations_parallel(
        script_text=text, repo=repo, py=py, workers=workers
    )
    sys.stdout.write(body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
