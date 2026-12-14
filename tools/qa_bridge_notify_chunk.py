#!/usr/bin/env python3
"""Notify QA of a free-geometry chunk (READY → in_qa) or mark done after QA Pass."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qa_bridge_geo_progress import (
    PROGRESS_MD,
    VALID_STATUSES,
    chunk_by_id,
    load_progress,
    mark_chunk,
)
from qa_bridge_paths import bridge_root, ensure_layout
from qa_bridge_webhook import notify_webhook

_CLOSED_BUG_STATUSES = frozenset({"closed", "verified", "fixed", "done"})
_TECHDEBT_ID_RE = re.compile(r"^TECHDEBT-[A-Za-z0-9._-]+$")


def _resolved_techdebt_file(bridge: Path, deferred_to: str) -> Path | None:
    """Return TECHDEBT markdown path if id is safe and file is under bridge."""
    name = deferred_to.strip()
    # QA may set deferred_to to bare id or already-suffixed *.md
    if name.lower().endswith(".md"):
        stem = name[:-3]
        candidates = [name, f"{stem}.md"]
        match_name = stem
    else:
        candidates = [f"{name}.md"]
        match_name = name
    if not _TECHDEBT_ID_RE.match(match_name):
        return None
    bridge_res = bridge.resolve()
    for cand in candidates:
        debt = (bridge_res / cand).resolve()
        try:
            if not debt.is_relative_to(bridge_res):
                continue
        except AttributeError:
            if bridge_res not in debt.parents and debt != bridge_res:
                continue
        if debt.is_file():
            return debt
    return None


def _utc_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")


def _git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parents[1],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return ""


def _tree_hash_fallback() -> str:
    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha1()
    for rel in (
        "agents/geo-scope-progress.json",
        "phoenix_command/geometry/world.py",
        "agents/manual-test-map-combat.md",
    ):
        path = root / rel
        if path.is_file():
            h.update(path.read_bytes())
            h.update(rel.encode())
    return f"tree-{h.hexdigest()[:10]}"


def _ready_path(retest_dir: Path, retest_id: str) -> Path | None:
    safe = str(retest_id).replace(":", "-")
    for name in (f"READY-{safe}.json", f"READY-{retest_id}.json"):
        path = retest_dir / name
        if path.is_file():
            return path
    # Fallback: scan for matching id field
    for path in sorted(retest_dir.glob("READY-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("id") == retest_id:
            return path
    return None


def _blocking_bug_ids(
    bugs_root: Path,
    *,
    chunk_z_ids: set[str],
    ready_ids: set[str],
    chunk_id: int,
) -> list[str]:
    """Open bugs in bugs/ and bugs/acked/ that touch this chunk (status field)."""
    interest = set(chunk_z_ids) | set(ready_ids) | {f"C{chunk_id}", f"C{chunk_id}-chunk{chunk_id}"}
    paths: list[Path] = []
    if bugs_root.is_dir():
        paths.extend(bugs_root.glob("BUG-*.json"))
    acked = bugs_root / "acked"
    if acked.is_dir():
        paths.extend(acked.glob("BUG-*.json"))
    blocking: list[str] = []
    for path in sorted(paths):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            blocking.append(path.stem)
            continue
        st = str(data.get("status") or "open").lower()
        if st in _CLOSED_BUG_STATUSES:
            continue
        # deferred is non-blocking only with a safe, in-bridge TECHDEBT file.
        if st == "deferred":
            deferred_to = str(data.get("deferred_to") or "").strip()
            if deferred_to:
                bridge = bugs_root.parent if bugs_root.name == "bugs" else bugs_root
                if _resolved_techdebt_file(bridge, deferred_to) is not None:
                    continue
            # Missing/unsafe deferred_to or missing TECHDEBT file → still blocks.
        bug_ids = set(data.get("checklist_ids") or data.get("ids") or [])
        scope = data.get("scope_chunk")
        touches = bool(bug_ids & interest)

        if scope is not None:
            try:
                if int(scope) == int(chunk_id):
                    touches = True
            except (TypeError, ValueError):
                # Non-numeric scope_chunk (e.g. "TECHDEBT") — match by checklist only.
                pass
        # Bugs without checklist_ids and without scope_chunk always block
        # (open in bugs/ or acked/) — checklist_ids is required for scoping.
        if not bug_ids and not scope:
            touches = True
        if touches:
            blocking.append(str(data.get("id") or path.stem))
    return blocking


def mark_done_from_qa(chunk_id: int, done_path: Path) -> int:
    """Promote chunk to done only if DONE is all Pass and no open bugs."""
    root = bridge_root()
    retest_dir = (root / "retest").resolve()
    done_path = Path(done_path)
    if not done_path.is_file():
        alt = retest_dir / done_path.name
        if alt.is_file():
            done_path = alt
        else:
            print(f"mark-done: DONE file not found: {done_path}", file=sys.stderr)
            return 1
    done_path = done_path.resolve()
    if done_path.parent != retest_dir:
        print(
            f"mark-done: DONE must live under {retest_dir}, got {done_path.parent}",
            file=sys.stderr,
        )
        return 1
    try:
        done = json.loads(done_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"mark-done: cannot read DONE: {exc}", file=sys.stderr)
        return 1

    done_type = done.get("type")
    verdict = str(done.get("verdict") or "").strip().lower()
    if done_type != "retest_done":
        # QA packets sometimes omit type but carry verdict PASS (Arthur-approved close).
        if done_type is None and verdict.startswith("pass"):
            done_type = "retest_done"
        else:
            print(
                f"mark-done: expected type=retest_done, got {done.get('type')!r}",
                file=sys.stderr,
            )
            return 1

    data = load_progress()
    ch = chunk_by_id(data, chunk_id)
    last_ready = ch.get("retest_id")
    retest_id = done.get("retest_id")
    ready_id = done.get("ready_id")
    if not last_ready:
        print("mark-done: chunk has no retest_id (no prior READY)", file=sys.stderr)
        return 1

    def _retest_matches(done_rid: object, ready: object, chunk_rid: str) -> bool:
        """Match READY id, DONE.retest_id, or QA suffix like …-qa3c / retest- prefix."""
        cr = str(chunk_rid or "").strip()
        candidates = [str(x).strip() for x in (done_rid, ready) if x]
        for c in candidates:
            if c == cr:
                return True
            if c.endswith(cr) or cr.endswith(c):
                return True
            # retest-<id> vs <id>
            if c.removeprefix("retest-") == cr.removeprefix("retest-"):
                return True
            # …T14-44-13Z-qa3c contains chunk3-…T14-44-13Z
            if cr and cr in c:
                return True
        return False

    if not _retest_matches(retest_id, ready_id, str(last_ready)):
        print(
            f"mark-done: DONE.retest_id={retest_id!r} ready_id={ready_id!r} "
            f"!= chunk.retest_id={last_ready!r}",
            file=sys.stderr,
        )
        return 1

    results_raw = done.get("results") or []
    # Accept list[{checklist_id, result|status}] or map {checklist_id: "Pass"|{status,note}}
    if isinstance(results_raw, dict):
        results = [
            {"checklist_id": str(k), "result": v}
            for k, v in results_raw.items()
        ]
    elif isinstance(results_raw, list):
        results = results_raw
    else:
        results = []
    if not results:
        print("mark-done: DONE has no results[]", file=sys.stderr)
        return 1

    def _outcome(row: dict) -> str:
        # Bot DONE rows use "result"; older packets may use "status".
        # Nested {status, note} from QA map form.
        raw = row.get("status") if row.get("status") not in (None, "") else row.get("result")
        if isinstance(raw, dict):
            nested = raw.get("status") or raw.get("result") or ""
            return str(nested).strip().lower()
        return str(raw or "").strip().lower()

    def _is_pass(outcome: str) -> bool:
        # Closed BUG rows in DONE count as satisfied for mark-done.
        if outcome in _CLOSED_BUG_STATUSES:
            return True
        return outcome == "pass" or outcome.startswith("pass ")

    def _is_deferred(outcome: str) -> bool:
        return outcome.startswith("deferred")

    z_ids = set(ch.get("z_ids") or [])
    ready_ids: set[str] = set()
    ready_file = _ready_path(retest_dir, str(last_ready))
    if ready_file is not None:
        try:
            ready_payload = json.loads(ready_file.read_text(encoding="utf-8"))
            ready_ids = set(ready_payload.get("checklist_ids") or [])
        except (OSError, json.JSONDecodeError):
            ready_ids = set()
    required = z_ids | ready_ids

    fails = [
        r.get("checklist_id")
        for r in results
        if not _is_pass(_outcome(r)) and not _is_deferred(_outcome(r))
    ]
    if fails:
        print(
            f"mark-done: checklist not all Pass: {fails}",
            file=sys.stderr,
        )
        return 1
    # Deferred rows are non-blocking only when not required for this chunk.
    deferred_required = [
        r.get("checklist_id")
        for r in results
        if _is_deferred(_outcome(r)) and str(r.get("checklist_id") or "") in required
    ]
    if deferred_required:
        print(
            f"mark-done: required checklist still Deferred: {deferred_required}",
            file=sys.stderr,
        )
        return 1

    passed = {
        str(r.get("checklist_id"))
        for r in results
        if _is_pass(_outcome(r)) and r.get("checklist_id")
    }
    missing = sorted(required - passed)
    # Multi-wave TECHDEBT close: DONE must Pass every READY id; leftover chunk
    # z_ids may have been closed in earlier waves. Only when DONE.mode says
    # chunk close (QA-FULL закрытие чанка) — not for incomplete READY packets.
    closing = "закрытие" in str(done.get("mode") or "").lower()
    if missing and closing and ready_ids and ready_ids <= passed:
        hist_only = sorted(set(missing) - ready_ids)
        if hist_only == missing:
            print(
                "mark-done: warning historical z_ids not in this DONE "
                f"(prior waves): {hist_only}",
                file=sys.stderr,
            )
            missing = []
    if missing:
        print(
            f"mark-done: DONE results missing checklist ids: {missing}",
            file=sys.stderr,
        )
        return 1

    open_bugs = _blocking_bug_ids(
        root / "bugs",
        chunk_z_ids=z_ids,
        ready_ids=ready_ids,
        chunk_id=chunk_id,
    )
    # DONE may Pass/Closed a BUG-* id while acked JSON still lacks status=closed.
    passed_bug_ids = {p for p in passed if str(p).upper().startswith("BUG-")}
    earlier = done.get("earlier_bugs") or {}
    if isinstance(earlier, dict):
        for bug_id, note in earlier.items():
            if "closed" in str(note).lower() or str(note).lower() in _CLOSED_BUG_STATUSES:
                passed_bug_ids.add(str(bug_id))
    open_bugs = [b for b in open_bugs if b not in passed_bug_ids]
    if open_bugs:
        print(
            f"mark-done: open bugs remain (bugs/ or bugs/acked/): {open_bugs}",
            file=sys.stderr,
        )
        return 1

    mark_chunk(
        chunk_id,
        status="done",
        advance_next=True,
        summary=f"QA approved via {done_path.name}",
    )
    print(PROGRESS_MD)
    print(f"mark-done: chunk {chunk_id} → done")
    return 0


def write_ready(
    chunk_id: int,
    *,
    summary: str,
    verify: list[str],
    files: list[str],
    pytest: str,
    rev: str,
    checklist_ids: list[str] | None,
    status: str,
    no_notify: bool,
) -> int:
    if status == "done":
        print(
            "error: READY path cannot set status=done; use --mark-done after QA Pass",
            file=sys.stderr,
        )
        return 1
    if status not in ("in_qa", "in_progress", "fail", "pending", "blocked"):
        print(f"error: invalid READY status {status!r}", file=sys.stderr)
        return 1

    data = load_progress()
    ch = chunk_by_id(data, chunk_id)
    z_ids = list(checklist_ids) if checklist_ids else list(ch.get("z_ids") or [f"C{chunk_id}"])
    verify_lines = list(verify) or [
        f"{zid}: verify per chunk {chunk_id} acceptance / {ch.get('done_when', '')}"
        for zid in z_ids
    ]
    rev = rev or _git_sha() or _tree_hash_fallback()
    packet_id = f"chunk{chunk_id}-{_utc_id()}"

    payload = {
        "type": "retest_ready",
        "id": packet_id,
        "checklist_ids": z_ids,
        "summary": f"[Chunk {chunk_id}] {summary}",
        "files_touched": list(files),
        "how_to_verify": verify_lines,
        "pytest": pytest,
        "branch_or_rev": rev,
        "checklist_doc": "agents/geo-scope-progress.md",
        "status": "open",
        "scope_chunk": chunk_id,
        "scope": data.get("scope"),
        "progress_doc": "agents/geo-scope-progress.md",
        "tracker_status": status,
    }

    root = ensure_layout(bridge_root())
    retest_dir = root / "retest"
    safe = packet_id.replace(":", "-")
    json_path = retest_dir / f"READY-{safe}.json"
    md_path = retest_dir / f"READY-{safe}.md"

    json_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    md_lines = [
        f"# Chunk {chunk_id} ready: {packet_id}",
        "",
        summary,
        "",
        f"**Tracker status:** `{status}` (not done until QA --mark-done)",
        "",
        f"**Scope:** {data.get('scope')}",
        "",
        "## Checklist / Z ids",
        "",
        ", ".join(z_ids),
        "",
        "## How to verify",
        "",
    ]
    for line in verify_lines:
        md_lines.append(f"- {line}")
    if payload["files_touched"]:
        md_lines.extend(["", "## Files", ""])
        for f in payload["files_touched"]:
            md_lines.append(f"- `{f}`")
    if pytest:
        md_lines.extend(["", f"**Pytest:** {pytest}"])
    md_lines.extend(
        [
            "",
            f"**Rev:** `{rev}`",
            "",
            f"Progress: `{PROGRESS_MD.as_posix()}`",
            "",
        ]
    )
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    mark_chunk(
        chunk_id,
        status=status,
        retest_id=packet_id,
        pytest=pytest or None,
        summary=summary,
        advance_next=False,
    )

    print(json_path)
    print(md_path)
    print(PROGRESS_MD)

    if not no_notify:
        if notify_webhook(payload, json_path):
            payload["notified_at"] = datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            json_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            print(f"webhook: stamped notified_at={payload['notified_at']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--chunk", type=int, required=True, help="Chunk number (1–10)")
    p.add_argument("--summary", default="", help="Required unless --mark-done")
    p.add_argument("--verify", action="append", default=[])
    p.add_argument("--file", action="append", default=[], dest="files")
    p.add_argument("--pytest", default="")
    p.add_argument("--rev", default="")
    p.add_argument(
        "--ids",
        default="",
        help="Comma-separated checklist ids (default: chunk z_ids)",
    )
    p.add_argument(
        "--status",
        default="in_qa",
        choices=[s for s in VALID_STATUSES if s != "done"],
        help="Tracker status after READY (default in_qa; never done)",
    )
    p.add_argument(
        "--no-notify",
        action="store_true",
        help="Skip webhook even if PC_QA_WEBHOOK_URL is set",
    )
    p.add_argument(
        "--no-ready",
        action="store_true",
        help="Only update tracker status (no READY file / webhook)",
    )
    p.add_argument(
        "--mark-done",
        action="store_true",
        help="Promote chunk to done after validating QA DONE file",
    )
    p.add_argument(
        "--qa-done",
        default="",
        help="Path to DONE-*.json under bridge retest/ (required with --mark-done)",
    )
    args = p.parse_args()

    if args.mark_done:
        if not args.qa_done:
            p.error("--mark-done requires --qa-done PATH")
        return mark_done_from_qa(args.chunk, Path(args.qa_done))

    if not args.summary:
        p.error("--summary is required unless --mark-done")

    if args.no_ready:
        mark_chunk(
            args.chunk,
            status=args.status,
            pytest=args.pytest or None,
            summary=args.summary,
        )
        print(PROGRESS_MD)
        return 0

    ids = [x.strip() for x in args.ids.split(",") if x.strip()] or None
    return write_ready(
        args.chunk,
        summary=args.summary,
        verify=list(args.verify),
        files=list(args.files),
        pytest=args.pytest,
        rev=args.rev,
        checklist_ids=ids,
        status=args.status,
        no_notify=args.no_notify,
    )


if __name__ == "__main__":
    raise SystemExit(main())
