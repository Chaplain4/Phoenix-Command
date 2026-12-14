"""Done chunks #1/#2/#11 metadata must not change during chunk 3 work."""

from __future__ import annotations

import json
from pathlib import Path

PROGRESS = Path(__file__).resolve().parents[2] / "agents" / "geo-scope-progress.json"

# Frozen snapshot of done-chunk identity fields (status/completed_at/retest_id/z_ids).
FROZEN = {
    1: {
        "status": "done",
        "completed_at": "2026-12-08T11:17:18Z",
        "retest_id": "chunk1-2026-12-08T11-17-18Z",
        "z_ids": ["C1-chunk1", "Z1-schema"],
    },
    2: {
        "status": "done",
        "completed_at": "2026-12-10T13:00:33Z",
        "retest_id": "chunk2-2026-12-09T08-25-20Z",
        "z_ids": ["Z1", "Z2", "Z3", "Z12", "Z20", "Z21", "Z-legacy"],
    },
    11: {
        "status": "done",
        "completed_at": "2026-12-14T11:05:32Z",
        "retest_id": "retest-2026-12-14T10-32-58Z",
        "z_ids": [
            "TECHDEBT-2026-12-08-refactor-chunk",
            "TD-W1",
            "TD-W2",
            "BUG-2026-12-09-09",
            "BUG-2026-12-09-10",
        ],
    },
}


def test_done_chunks_1_2_11_immutable() -> None:
    data = json.loads(PROGRESS.read_text(encoding="utf-8"))
    by_id = {int(c["id"]): c for c in data["chunks"]}
    for cid, expect in FROZEN.items():
        chunk = by_id[cid]
        assert chunk["status"] == expect["status"]
        assert chunk["completed_at"] == expect["completed_at"]
        assert chunk["retest_id"] == expect["retest_id"]
        assert list(chunk["z_ids"]) == list(expect["z_ids"])
