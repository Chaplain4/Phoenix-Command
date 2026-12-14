#!/usr/bin/env python3
"""Run the full QA gate suite and write GATES-<retest_id>.json for READY handoff.

See .cursor/rules/qa-handoff.mdc §1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_bridge_paths import bridge_root, ensure_layout  # noqa: E402

_REPO = Path(__file__).resolve().parents[1]
_BASELINE = _REPO / "tests" / "geometry" / "baselines" / "los_pf_parity_v3.json"
_BASELINE_PREFIX = "2a1abb69"
_R10_PROBES = (
    "probe_r10_targeted.py",
    "probe_r10_gizmo_esc.py",
    "probe_r10_overlays_rebuilt.py",
    "probe_r10_ruler_tokens.py",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=check,
    )


def _git_sha(short: bool = False) -> str:
    args = ["rev-parse", "--short", "HEAD"] if short else ["rev-parse", "HEAD"]
    try:
        return _git(*args).stdout.strip()
    except OSError:
        return ""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _venv_python() -> str:
    win = _REPO / ".venv" / "Scripts" / "python.exe"
    unix = _REPO / ".venv" / "bin" / "python"
    if win.is_file():
        return str(win)
    if unix.is_file():
        return str(unix)
    return sys.executable


def _ruff_cmd() -> list[str]:
    win = _REPO / ".venv" / "Scripts" / "ruff.exe"
    unix = _REPO / ".venv" / "bin" / "ruff"
    if win.is_file():
        return [str(win), "check", "."]
    if unix.is_file():
        return [str(unix), "check", "."]
    return [_venv_python(), "-m", "ruff", "check", "."]


def _tail_summary(text: str, *, max_len: int = 240) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    # Prefer pytest / SUMMARY / RESULT lines
    for ln in reversed(lines):
        if re.search(
            r"passed|failed|ERROR|SUMMARY|RESULT|BAD|All checks",
            ln,
            re.I,
        ):
            return ln[:max_len]
    return lines[-1][:max_len]


def _run_step(
    name: str,
    cmd: list[str],
    *,
    log_dir: Path,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> dict:
    log_path = log_dir / f"{name}.txt"
    started = time.perf_counter()
    merged_env = dict(os.environ)
    merged_env["QT_QPA_PLATFORM"] = "offscreen"
    if env:
        merged_env.update(env)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd or _REPO),
            env=merged_env,
            capture_output=True,
            text=True,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        rc = int(proc.returncode)
    except OSError as exc:
        out = f"OSError: {exc}\n"
        rc = 127
    secs = round(time.perf_counter() - started, 3)
    log_path.write_text(out, encoding="utf-8", errors="replace")
    # Relative path from bridge root when under bridge
    try:
        bridge = bridge_root()
        rel_log = str(log_path.relative_to(bridge)).replace("\\", "/")
    except ValueError:
        rel_log = str(log_path)
    return {
        "name": name,
        "cmd": " ".join(cmd),
        "rc": rc,
        "summary": _tail_summary(out),
        "secs": secs,
        "log": rel_log,
    }


def _parse_perf_medians(text: str) -> dict:
    """Extract median ms from pytest -m perf log lines (PERF … median=Nms)."""
    out: dict[str, float] = {}
    for m in re.finditer(
        r"PERF\s+(.+?)\s+median=([0-9.]+)ms",
        text,
    ):
        label = re.sub(r"\s+", "_", m.group(1).strip().lower())
        label = re.sub(r"[^a-z0-9_]+", "", label)
        # Prefer first rebuild_full (standalone session) over "(erase/undo session)"
        if label.startswith("rebuild_full") and "rebuild_full" not in out:
            out["rebuild_full"] = float(m.group(2))
            continue
        if label not in out:
            out[label] = float(m.group(2))
    # Canonical aliases for GATES.perf top-level keys
    if "brush25_moves" not in out and "brush25moves" in out:
        out["brush25_moves"] = out["brush25moves"]
    return out


def _discover_probe_scripts(bridge: Path) -> list[tuple[str, Path]]:
    """Return (step_name, script_path) for official + add-on probes."""
    found: list[tuple[str, Path]] = []
    run_all = bridge / "qa-probes" / "run_all.py"
    if run_all.is_file():
        found.append(("probe_run_all", run_all))

    r10 = bridge / "qa-probes-add-r10"
    for name in _R10_PROBES:
        p = r10 / name
        if p.is_file():
            found.append((name.replace(".py", ""), p))

    # Autodetect other qa-probes-add-* probe_*.py (skip _helpers / mutations)
    for add_dir in sorted(bridge.glob("qa-probes-add-*")):
        if not add_dir.is_dir():
            continue
        if add_dir.name == "qa-probes-add-r10":
            continue  # already listed explicitly
        for script in sorted(add_dir.glob("probe_*.py")):
            if script.name.startswith("_"):
                continue
            found.append((script.stem, script))
        # edge_*.py used by bug11 pack
        for script in sorted(add_dir.glob("edge_*.py")):
            found.append((script.stem, script))
    return found


def _find_base_rev(explicit: str | None) -> str:
    if explicit:
        return explicit
    retest = bridge_root() / "retest"
    ready_files = sorted(
        retest.glob("READY-retest-*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for path in ready_files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rev = data.get("branch_or_rev") or data.get("rev") or ""
        if rev:
            # Resolve short → full when possible
            full = _git("rev-parse", rev)
            if full.returncode == 0 and full.stdout.strip():
                return full.stdout.strip()
            return str(rev)
    return ""


def build_gates(
    *,
    retest_id: str,
    out_path: Path,
    base_rev: str | None = None,
    skip_probes: bool = False,
) -> dict:
    ensure_layout(bridge_root())
    bridge = bridge_root()
    safe_id = retest_id.replace(":", "-")
    log_dir = bridge / "perf-logs" / safe_id
    log_dir.mkdir(parents=True, exist_ok=True)

    py = _venv_python()
    started = _utc_now()
    rev = _git_sha(short=False)
    base = _find_base_rev(base_rev)
    steps: list[dict] = []

    # pytest default
    steps.append(
        _run_step(
            "pytest",
            [py, "-m", "pytest", "-q", "--tb=no"],
            log_dir=log_dir,
        )
    )
    # pytest perf
    perf_step = _run_step(
        "pytest_perf",
        # -s: PERF median=*ms lines are print()'d; capture would hide them from the log
        [py, "-m", "pytest", "-m", "perf", "-q", "-s", "--tb=line"],
        log_dir=log_dir,
    )
    steps.append(perf_step)
    perf_log = (bridge / perf_step["log"]).read_text(encoding="utf-8", errors="replace")
    medians = _parse_perf_medians(perf_log)
    # ratios_ok: pytest_perf rc==0 (relative + rebuild cap enforced in tests)
    perf_block = {
        "rebuild_full_ms": medians.get("rebuild_full"),
        "erase30_ms": medians.get("erase30"),
        "undo_ms": medians.get("undo"),
        "brush25_moves_ms": medians.get("brush25_moves")
        or medians.get("brush25"),
        "ratios_ok": perf_step["rc"] == 0,
        "medians": medians,
    }

    # ruff
    steps.append(_run_step("ruff", _ruff_cmd(), log_dir=log_dir))

    # baseline sha
    baseline_sha = _sha256_file(_BASELINE) if _BASELINE.is_file() else ""
    baseline_ok = baseline_sha.startswith(_BASELINE_PREFIX)
    steps.append(
        {
            "name": "baseline_sha256",
            "cmd": f"sha256 {_BASELINE.as_posix()}",
            "rc": 0 if baseline_ok else 1,
            "summary": baseline_sha[:16] + ("…" if baseline_sha else "MISSING"),
            "secs": 0.0,
            "log": "",
        }
    )

    # probes
    if not skip_probes:
        probes_root = bridge / "qa-probes"
        for name, script in _discover_probe_scripts(bridge):
            env = {"PYTHONPATH": str(probes_root)}
            steps.append(
                _run_step(
                    name,
                    [py, str(script)],
                    log_dir=log_dir,
                    env=env,
                    cwd=_REPO,
                )
            )

    # git status / commits since base
    status = _git("status", "--short")
    git_clean = status.returncode == 0 and not status.stdout.strip()
    commits_summary = ""
    if base:
        log = _git("log", "--oneline", f"{base}..HEAD")
        commits_summary = (log.stdout or "").strip()
        (log_dir / "commits_since_base.txt").write_text(
            commits_summary + "\n", encoding="utf-8"
        )
    steps.append(
        {
            "name": "git_status",
            "cmd": "git status --short",
            "rc": 0 if git_clean else 1,
            "summary": "clean" if git_clean else status.stdout.strip()[:200],
            "secs": 0.0,
            "log": "",
        }
    )

    failing = [s for s in steps if int(s.get("rc", 1)) != 0]
    # Probe BAD in summary also fails all_green even if rc==0
    for s in steps:
        summ = str(s.get("summary") or "")
        if re.search(r"\bBAD\b", summ) and "BAD: []" not in summ and "0 BAD" not in summ:
            if "SUMMARY" in summ and "BAD: []" in summ:
                continue
            if re.search(r"BAD:\s*\[.+\]", summ) or re.search(
                r"SUMMARY\s+\d+\s*/\s*\d+\s+BAD:\s*\[(?!\])", summ
            ):
                failing.append(s)
            elif re.search(r"\b[1-9]\d*\s*BAD\b", summ):
                failing.append(s)

    all_green = not failing and bool(perf_block["ratios_ok"]) and baseline_ok

    payload = {
        "retest_id": retest_id,
        "rev": rev,
        "base_rev": base,
        "started_utc": started,
        "finished_utc": _utc_now(),
        "host": platform.node() or "LAPTOP",
        "steps": steps,
        "perf": perf_block,
        "baseline_sha256": baseline_sha,
        "git_clean": git_clean,
        "commits_since_base": commits_summary.splitlines() if commits_summary else [],
        "all_green": all_green,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    # Convenience copy under perf-logs
    (log_dir / "GATES.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return payload


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--out",
        required=True,
        help="Output GATES JSON path (bridge/retest/GATES-<id>.json)",
    )
    p.add_argument("--retest-id", default="", help="Retest id (default: from --out stem)")
    p.add_argument("--base-rev", default="", help="Previous READY git rev")
    p.add_argument(
        "--skip-probes",
        action="store_true",
        help="Skip QA probe scripts (faster dry-run / unit tests)",
    )
    args = p.parse_args()
    out_path = Path(args.out)
    retest_id = args.retest_id or out_path.stem.replace("GATES-", "")
    payload = build_gates(
        retest_id=retest_id,
        out_path=out_path,
        base_rev=args.base_rev or None,
        skip_probes=args.skip_probes,
    )
    print(out_path)
    print(f"all_green={payload['all_green']} rev={payload['rev'][:12]}")
    return 0 if payload["all_green"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
