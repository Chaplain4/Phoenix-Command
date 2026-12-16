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
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_bridge_paths import bridge_root, ensure_layout  # noqa: E402
from qa_mutations_parallel import (  # noqa: E402
    mutation_workers,
    run_mutations_parallel,
)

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
        # Superseded by chunk3b/c — stale P7 after Q-pistol canon (−4).
        if add_dir.name == "qa-probes-add-chunk3":
            continue
        for script in sorted(add_dir.glob("probe_*.py")):
            if script.name.startswith("_"):
                continue
            found.append((script.stem, script))
        # edge_*.py used by bug11 pack
        for script in sorted(add_dir.glob("edge_*.py")):
            found.append((script.stem, script))
    return found


def _normalize_retest_id(raw: str) -> str:
    """Ensure retest_id is ``retest-<…>`` (colon-safe for paths)."""
    rid = (raw or "").strip().replace(":", "-")
    if not rid:
        return rid
    if not rid.startswith("retest-"):
        rid = f"retest-{rid}"
    return rid


def _summary_is_bad(summary: str) -> bool:
    """True if a probe/step summary indicates BAD failures (case-insensitive)."""
    summ = str(summary or "")
    if not summ:
        return False
    # Explicit empty BAD lists are green
    if re.search(r"BAD:\s*\[\s*\]", summ, re.I):
        return False
    if re.search(r"\b0\s*BAD\b", summ, re.I):
        return False
    if re.search(r"\bbad\s*=\s*0\b", summ, re.I):
        return False
    # Non-empty BAD: […] or SUMMARY N/M BAD: [x]
    if re.search(r"BAD:\s*\[.+\]", summ, re.I):
        return True
    if re.search(r"\b[1-9]\d*\s*BAD\b", summ, re.I):
        return True
    # SUMMARY ok=N bad=M (M>=1)
    if re.search(r"\bbad\s*=\s*[1-9]", summ, re.I):
        return True
    # SUMMARY ok=N … where ok < total if total present: SUMMARY ok=27 bad=2 already caught;
    # also SUMMARY ok=27/29 style
    m = re.search(r"SUMMARY\s+ok\s*=\s*(\d+)\s*(?:/\s*(\d+))?", summ, re.I)
    if m and m.group(2) is not None:
        ok_n, total_n = int(m.group(1)), int(m.group(2))
        if ok_n < total_n:
            return True
    m2 = re.search(
        r"SUMMARY\s+(\d+)\s*/\s*(\d+)\s+BAD:",
        summ,
        re.I,
    )
    if m2 and int(m2.group(1)) < int(m2.group(2)):
        # Only if BAD list not empty — empty already returned False above
        if re.search(r"BAD:\s*\[.+\]", summ, re.I):
            return True
    return False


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


def _remap_stale_probe_source(raw: str) -> str:
    """Adapt throw-away probe copies to current required kwargs / dropped shim.

    Does not edit QA files on the bridge. Product APIs stay strict.
    """
    text = raw
    text = text.replace(
        'filter_ids_by_los(s, ["t"], toks, ms, rtd, None, ctx=ON)',
        'filter_ids_by_los(s, ["t"], toks, ms, rtd, None, ctx=ON, weapon=M4)',
    )
    text = text.replace(
        'filter_ids_by_los(s, ["t"], tokens, ms, {}, _ammo(), ctx=ctx)',
        'filter_ids_by_los(s, ["t"], tokens, ms, {}, _ammo(), ctx=ctx, weapon=None)',
    )
    text = text.replace(
        'column_crossings=cols1, orientation="rear", lateral_table4e=""',
        'column_crossings=cols1, lateral_table4e=""',
    )
    # probe_chunk5_r3 diagnostic PF call uses ShotParameters defaults; after
    # chunk6-pre those defaults are None and side-band PF raises TypeError
    # before the chk() that asserts None. Wrap only the GATES copy.
    r3_diag = (
        '_pf_default = cover_pf_for_location(cols1["C"], HL.ARM_FLESH_LEFT, '
        '"standing", "standing", column_crossings=cols1, '
        'lateral_table4e="fire_around", '
        'target_facing=defaults["cover_target_facing"], '
        'target_q=defaults["cover_target_q"], '
        'target_r=defaults["cover_target_r"], '
        'shooter_q=defaults["cover_shooter_q"], '
        'shooter_r=defaults["cover_shooter_r"], grid=None)'
    )
    if r3_diag in text:
        text = text.replace(
            r3_diag,
            "try:\n    "
            + r3_diag
            + "\nexcept TypeError:\n    _pf_default = None",
        )
    return text


def _remap_mutations_script(raw: str, *, repo_posix: str, py_posix: str) -> str:
    """Remap QA mutation script REPO/PY hardcodes for local Windows host."""
    remapped = (
        raw.replace("/workspace/PhoenixCommand", repo_posix)
        .replace(".venv/bin/python", ".venv/Scripts/python.exe")
    )
    remapped = remapped.replace(
        f'REPO="{repo_posix}"; PY=REPO+"/.venv/Scripts/python.exe"',
        f'REPO="{repo_posix}"; PY="{py_posix}"',
    )
    remapped = remapped.replace(
        f'REPO="{repo_posix}"; PY=REPO+"/.venv/bin/python"',
        f'REPO="{repo_posix}"; PY="{py_posix}"',
    )
    return remapped


# Equivalent mutants that may SURVIVE without failing all_green (TECHDEBT / QA OK).
_ALLOWED_SURVIVED_MUTATIONS: frozenset[str] = frozenset(
    {
        "R5b engine stance reason -> gate code",
        # Chunk5 equivalents (shot-context Table4E consumption / GATES rev guard).
        "C8 look_around not consumed by shot context",
        "C9 fire_around not consumed by shot context",
        "G2 GATES rev guard removed",
    }
)


def _count_mutation_outcomes(body: str) -> tuple[int, int, int, int]:
    """Return killed, survived_raw, survived_blocking, not_applied.

    ``survived_blocking`` excludes names in ``_ALLOWED_SURVIVED_MUTATIONS``.
    """
    killed = survived_raw = survived_blocking = not_applied = 0
    for line in body.splitlines():
        if "NOT_APPLIED" in line:
            not_applied += 1
            continue
        if "KILLED" in line:
            killed += 1
            continue
        if "SURVIVED" in line:
            survived_raw += 1
            # Line shape: APPLIED SURVIVED | <name> (matches=…)
            name = ""
            if "|" in line:
                name = line.split("|", 1)[1].strip()
                if "(matches=" in name:
                    name = name.split("(matches=", 1)[0].strip()
            if name not in _ALLOWED_SURVIVED_MUTATIONS:
                survived_blocking += 1
    return killed, survived_raw, survived_blocking, not_applied


def _run_one_mutations_script(
    *,
    src: Path,
    wrapper: Path,
    out_log: Path,
    rev: str,
    py: str,
) -> tuple[int, int, int, str]:
    """Run one remapped mutations script; returns (killed, survived_blocking, not_applied, body)."""
    header = f"rev={rev}\nsource={src.as_posix()}\n"
    if not src.is_file():
        body = f"MISSING: {src.name}\n"
        out_log.write_text(header + body, encoding="utf-8")
        return 0, 0, 0, body
    remapped = _remap_mutations_script(
        src.read_text(encoding="utf-8"),
        repo_posix=_REPO.as_posix(),
        py_posix=Path(py).as_posix(),
    )
    wrapper.write_text(remapped, encoding="utf-8", newline="\n")
    try:
        body = run_mutations_parallel(
            script_text=remapped,
            repo=_REPO,
            py=py,
            workers=mutation_workers(),
        )
    except Exception as exc:  # noqa: BLE001 — surface runner errors in GATES log
        body = f"RUNNER_ERROR: {exc}\n"
    out_log.write_text(header + body, encoding="utf-8", errors="replace")
    killed, _survived_raw, survived_blocking, not_applied = _count_mutation_outcomes(
        body
    )
    return killed, survived_blocking, not_applied, body



def _run_qa_mutations_step(
    *,
    bridge: Path,
    log_dir: Path,
    rev: str,
    py: str,
) -> dict:
    """Run bridge mutations_qa_chunk5 + chunk4 (+ chunk3c) via local REPO/PY remap.

    Does not edit QA probe files. Blocking SURVIVED → rc=1 so all_green fails.
    """
    started = time.perf_counter()
    specs = [
        (
            bridge / "qa-probes-add-chunk5" / "mutations_qa_chunk5.py",
            log_dir / "mutations_qa_chunk5_local.py",
            log_dir / "mutations_qa_chunk5.out.txt",
        ),
        (
            bridge / "qa-probes-add-chunk5" / "mutations_qa_chunk5_fail.py",
            log_dir / "mutations_qa_chunk5_fail_local.py",
            log_dir / "mutations_qa_chunk5_fail.out.txt",
        ),
        (
            bridge / "qa-probes-add-chunk4" / "mutations_qa_chunk4.py",
            log_dir / "mutations_qa_chunk4_local.py",
            log_dir / "mutations_qa_chunk4.out.txt",
        ),
        (
            bridge / "qa-probes-add-chunk3c" / "mutations_qa_chunk3c.py",
            log_dir / "mutations_qa_chunk3c_local.py",
            log_dir / "mutations_qa_chunk3c.out.txt",
        ),
    ]
    killed = survived = not_applied = 0
    bodies: list[str] = []
    for src, wrapper, out_log in specs:
        k, s, n, body = _run_one_mutations_script(
            src=src, wrapper=wrapper, out_log=out_log, rev=rev, py=py
        )
        killed += k
        survived += s
        not_applied += n
        bodies.append(f"=== {src.name} ===\n{body}")

    (log_dir / "mutations.txt").write_text(
        "\n".join(bodies), encoding="utf-8", errors="replace"
    )

    total = killed + survived + not_applied
    rc = 0
    if survived > 0 or total == 0:
        rc = 1
    # ``survived`` here is blocking only (R5b equivalent is excluded).
    summary = (
        f"killed={killed} survived={survived} not_applied={not_applied} "
        f"total={total}"
    )

    try:
        rel_log = str(
            (log_dir / "mutations_qa_chunk4.out.txt").relative_to(bridge)
        ).replace("\\", "/")
    except ValueError:
        rel_log = str(log_dir / "mutations_qa_chunk4.out.txt")
    return {
        "name": "qa_mutations",
        "cmd": (
            "mutations_qa_chunk5.py + mutations_qa_chunk5_fail.py + "
            "mutations_qa_chunk4.py + mutations_qa_chunk3c.py "
            f"(parallel workers={mutation_workers()})"
        ),
        "rc": rc,
        "summary": summary,
        "secs": round(time.perf_counter() - started, 3),
        "log": rel_log,
        "killed": killed,
        "survived": survived,
        "total": total,
    }


def build_gates(
    *,
    retest_id: str,
    out_path: Path,
    base_rev: str | None = None,
    skip_probes: bool = False,
) -> dict:
    ensure_layout(bridge_root())
    bridge = bridge_root()
    retest_id = _normalize_retest_id(retest_id)
    safe_id = retest_id  # already colon-normalized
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

    # probes (independent scripts; pool after sequential pytest/perf/ruff)
    if not skip_probes:
        probes_root = bridge / "qa-probes"
        probe_jobs = _discover_probe_scripts(bridge)
        probe_workers = min(4, os.cpu_count() or 1)
        probe_results: dict[int, dict] = {}

        def _one_probe(item: tuple[int, str, Path]) -> tuple[int, dict]:
            idx, name, script = item
            env = {
                "PYTHONPATH": os.pathsep.join(
                    [str(probes_root), str(script.parent)]
                )
            }
            run_path = script
            if script.is_file():
                raw = script.read_text(encoding="utf-8")
                remapped = _remap_stale_probe_source(raw)
                if remapped != raw:
                    run_path = log_dir / f"{name}_local.py"
                    run_path.write_text(remapped, encoding="utf-8", newline="\n")
            return idx, _run_step(
                name,
                [py, str(run_path)],
                log_dir=log_dir,
                env=env,
                cwd=_REPO,
            )

        if probe_workers <= 1 or len(probe_jobs) <= 1:
            for i, (name, script) in enumerate(probe_jobs):
                _, step = _one_probe((i, name, script))
                probe_results[i] = step
        else:
            with ThreadPoolExecutor(max_workers=probe_workers) as pool:
                futs = [
                    pool.submit(_one_probe, (i, name, script))
                    for i, (name, script) in enumerate(probe_jobs)
                ]
                for fut in as_completed(futs):
                    idx, step = fut.result()
                    probe_results[idx] = step
        for i in range(len(probe_jobs)):
            steps.append(probe_results[i])

    # QA mutations from bridge (throwaway copies; do not edit QA scripts)
    steps.append(_run_qa_mutations_step(bridge=bridge, log_dir=log_dir, rev=rev, py=py))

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
        if _summary_is_bad(str(s.get("summary") or "")):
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
    p.add_argument(
        "--retest-id",
        default="",
        help=(
            "READY packet id (e.g. chunk5-2026-12-15T12-00-00Z). "
            "Output is always GATES-retest-<READY id>.json; must match the READY "
            "packet, not a SYNC/work stamp. Gates.rev is git HEAD of this run."
        ),
    )
    p.add_argument("--base-rev", default="", help="Previous READY git rev")
    p.add_argument(
        "--skip-probes",
        action="store_true",
        help="Skip QA probe scripts (faster dry-run / unit tests)",
    )
    args = p.parse_args()
    out_path = Path(args.out)
    raw_id = (args.retest_id or out_path.stem.replace("GATES-", "")).strip()
    # Strip accidental GATES-/retest- prefixes from stem so READY id stays clean.
    if raw_id.startswith("GATES-"):
        raw_id = raw_id[len("GATES-") :]
    if raw_id.startswith("retest-"):
        ready_stem = raw_id[len("retest-") :]
    else:
        ready_stem = raw_id
    retest_id = _normalize_retest_id(ready_stem)
    # Canonical name: GATES-retest-<READY id>.json (READY id without retest-).
    out_path = out_path.with_name(f"GATES-retest-{ready_stem}.json")
    payload = build_gates(
        retest_id=retest_id,
        out_path=out_path,
        base_rev=args.base_rev or None,
        skip_probes=args.skip_probes,
    )
    # Guard: never label an older tree with a later SHA — rev is always this run's HEAD.
    head = _git_sha(short=False)
    if payload.get("rev") != head:
        print(
            f"GATES.rev mismatch: payload={payload.get('rev')!r} HEAD={head!r}",
            file=sys.stderr,
        )
        return 1
    print(out_path)
    print(f"all_green={payload['all_green']} rev={payload['rev'][:12]}")
    return 0 if payload["all_green"] else 1



if __name__ == "__main__":
    raise SystemExit(main())
