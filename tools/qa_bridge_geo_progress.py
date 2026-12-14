"""Read/update free-geometry chunk progress tracker + render markdown."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
PROGRESS_JSON = _REPO / "agents" / "geo-scope-progress.json"
PROGRESS_MD = _REPO / "agents" / "geo-scope-progress.md"

VALID_STATUSES = (
    "pending",
    "in_progress",
    "in_qa",
    "fail",
    "blocked",
    "done",
)

_STATUS_GLYPH = {
    "pending": "⏳",
    "in_progress": "🔧",
    "in_qa": "🔎",
    "fail": "❌",
    "done": "✅",
    "blocked": "🚫",
}


def load_progress() -> dict:
    return json.loads(PROGRESS_JSON.read_text(encoding="utf-8"))


def save_progress(data: dict) -> None:
    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    PROGRESS_JSON.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    PROGRESS_MD.write_text(render_markdown(data), encoding="utf-8")


def chunk_by_id(data: dict, chunk_id: int) -> dict:
    for ch in data["chunks"]:
        if int(ch["id"]) == int(chunk_id):
            return ch
    raise KeyError(f"Unknown chunk id {chunk_id}")


def mark_chunk(
    chunk_id: int,
    *,
    status: str,
    retest_id: str | None = None,
    pytest: str | None = None,
    summary: str | None = None,
    advance_next: bool = False,
) -> dict:
    if status not in VALID_STATUSES:
        raise ValueError(f"Unknown status {status!r}; expected one of {VALID_STATUSES}")
    data = load_progress()
    ch = chunk_by_id(data, chunk_id)
    ch["status"] = status
    if status == "done":
        ch["completed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if retest_id is not None:
        ch["retest_id"] = retest_id
    if pytest is not None:
        ch["pytest"] = pytest
    if summary is not None:
        ch["last_summary"] = summary
    # Only after QA-approved --mark-done: next pending → in_progress
    if advance_next and status == "done":
        nxt = int(chunk_id) + 1
        try:
            nxt_ch = chunk_by_id(data, nxt)
            if nxt_ch.get("status") == "pending":
                nxt_ch["status"] = "in_progress"
        except KeyError:
            pass
    save_progress(data)
    return data


def count_done(data: dict) -> int:
    return sum(1 for ch in data["chunks"] if ch.get("status") == "done")


def update_retest_id_for_checklist(
    checklist_ids: list[str],
    *,
    retest_id: str,
    scope_chunk: int | None = None,
    status: str | None = "in_qa",
    summary: str | None = None,
    pytest: str | None = None,
) -> list[int]:
    """Update retest_id on chunks matching scope_chunk or intersecting z_ids."""
    data = load_progress()
    ids = set(checklist_ids or [])
    touched: list[int] = []
    for ch in data["chunks"]:
        cid = int(ch["id"])
        z = set(ch.get("z_ids") or [])
        match = False
        if scope_chunk is not None and cid == int(scope_chunk):
            match = True
        elif ids & z:
            match = True
        if not match:
            continue
        # Done chunks matched only via z_ids must keep closing retest_id/pytest/summary
        # (TD READY with Z* overwrote chunk #2 metadata while status stayed done).
        if ch.get("status") == "done" and not (
            scope_chunk is not None and cid == int(scope_chunk)
        ):
            continue
        ch["retest_id"] = retest_id
        # Never demote a closed chunk via READY status=in_qa (even explicit scope).
        if (
            status is not None
            and status in VALID_STATUSES
            and status != "done"
            and ch.get("status") != "done"
        ):
            ch["status"] = status
        if summary is not None:
            ch["last_summary"] = summary
        if pytest is not None:
            ch["pytest"] = pytest
        touched.append(cid)
    if touched:
        save_progress(data)
    return touched


def render_markdown(data: dict) -> str:
    lines = [
        "# Free-geometry / aim-drift — progress",
        "",
        f"Plan: `{data.get('plan', '')}`  ",
        f"Updated: `{data.get('updated_at') or '—'}`",
        "",
        data.get("notes", ""),
        "",
    ]
    side = [
        ch
        for ch in data["chunks"]
        if str(ch.get("slice", "")).upper() in {"TD", "TECHDEBT"}
        or "TECHDEBT" in str(ch.get("title", "")).upper()
    ]
    if side:
        lines.append("## Side tracks (TECHDEBT)")
        lines.append("")
        for ch in side:
            st = ch.get("status", "pending")
            glyph = _STATUS_GLYPH.get(st, st)
            lines.append(
                f"- **#{ch['id']}** {glyph} `{st}` — {ch.get('title', '')} "
                f"(retest `{ch.get('retest_id') or '—'}`)"
            )
        lines.append("")
    lines.extend(
        [
            "| # | Slice | Status | Title | Z / ids | Done when | Retest |",
            "|---|-------|--------|-------|---------|-----------|--------|",
        ]
    )
    done = 0
    for ch in data["chunks"]:
        st = ch.get("status", "pending")
        if st == "done":
            done += 1
        glyph = _STATUS_GLYPH.get(st, st)
        z = ", ".join(ch.get("z_ids") or [])
        retest = ch.get("retest_id") or "—"
        lines.append(
            f"| **{ch['id']}** | {ch.get('slice', '—')} | {glyph} `{st}` | "
            f"{ch.get('title', '')} | {z} | {ch.get('done_when', '')} | `{retest}` |"
        )
    total = len(data["chunks"])
    lines.extend(
        [
            "",
            f"**{done}/{total}** chunks done (only `done`; in_qa/fail do not count).",
            "",
            "## How to bump",
            "",
            "```bash",
            '# After implement → READY (sets in_qa, does NOT mark done)',
            'python tools/qa_bridge_notify_chunk.py --chunk N --summary "…" --verify "…" --pytest "…"',
            "",
            "# After QA DONE with all Pass and no open bugs:",
            "python tools/qa_bridge_notify_chunk.py --chunk N --mark-done --qa-done path/to/DONE-….json",
            "```",
            "",
            "Statuses: pending → in_progress → in_qa → done | fail. READY never sets `done`.",
            "",
        ]
    )
    return "\n".join(lines) + "\n"
