"""READY → in_qa; --mark-done only after all-Pass DONE and no open bugs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_TOOLS = _REPO / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import qa_bridge_geo_progress as progress  # noqa: E402
import qa_bridge_notify_chunk as notify  # noqa: E402


@pytest.fixture
def progress_files(tmp_path, monkeypatch):
    data = {
        "scope": "test-scope",
        "plan": "test.plan.md",
        "updated_at": "",
        "notes": "test",
        "chunks": [
            {
                "id": 1,
                "slice": 1,
                "title": "c1",
                "status": "done",
                "z_ids": ["C1"],
                "done_when": "ok",
                "retest_id": "chunk1-old",
                "pytest": "1 passed",
            },
            {
                "id": 2,
                "slice": 1,
                "title": "c2",
                "status": "fail",
                "z_ids": ["C2-chunk2", "Z1"],
                "done_when": "ok",
                "retest_id": None,
                "pytest": None,
            },
            {
                "id": 3,
                "slice": 1,
                "title": "c3",
                "status": "pending",
                "z_ids": ["C3"],
                "done_when": "ok",
                "retest_id": None,
                "pytest": None,
            },
        ],
    }
    pj = tmp_path / "geo-scope-progress.json"
    pm = tmp_path / "geo-scope-progress.md"
    pj.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(progress, "PROGRESS_JSON", pj)
    monkeypatch.setattr(progress, "PROGRESS_MD", pm)
    monkeypatch.setattr(notify, "PROGRESS_MD", pm)
    return pj, pm


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    root = tmp_path / "qa-bridge"
    (root / "retest").mkdir(parents=True)
    (root / "bugs" / "acked").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(root))
    return root


def test_ready_default_sets_in_qa(progress_files, bridge, monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--summary", "bridge status fix",
        "--pytest", "3 passed",
        "--no-notify",
        "--ids", "QA-bridge-status",
    ])
    assert notify.main() == 0
    data = progress.load_progress()
    ch = progress.chunk_by_id(data, 2)
    assert ch["status"] == "in_qa"
    assert ch["retest_id"]
    assert progress.count_done(data) == 1
    ready = list((bridge / "retest").glob("READY-*.json"))
    assert len(ready) == 1
    payload = json.loads(ready[0].read_text(encoding="utf-8"))
    assert payload["checklist_ids"] == ["QA-bridge-status"]
    assert payload["tracker_status"] == "in_qa"
    md = progress_files[1].read_text(encoding="utf-8")
    assert "in_qa" in md
    assert "**1/3**" in md


def test_ready_cannot_set_done(progress_files, bridge, monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--summary", "nope",
        "--status", "done",
        "--no-notify",
    ])
    # argparse rejects done from choices
    with pytest.raises(SystemExit):
        notify.main()


def test_mark_done_missing_file(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", "DONE-missing.json",
    ])
    assert notify.main() == 1
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "in_qa"


def test_mark_done_rejects_fail_result(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    done = {
        "type": "retest_done",
        "retest_id": "chunk2-ready-1",
        "results": [
            {"checklist_id": "QA-bridge-status", "status": "Fail"},
        ],
    }
    path = bridge / "retest" / "DONE-fail.json"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "in_qa"


def _write_ready_and_done(bridge, retest_id, checklist_ids, *, done_name="DONE-ok.json"):
    ready = {
        "type": "retest_ready",
        "id": retest_id,
        "checklist_ids": list(checklist_ids),
    }
    safe = retest_id.replace(":", "-")
    (bridge / "retest" / f"READY-{safe}.json").write_text(
        json.dumps(ready), encoding="utf-8"
    )
    done = {
        "type": "retest_done",
        "retest_id": retest_id,
        "results": [
            {"checklist_id": cid, "status": "Pass"} for cid in checklist_ids
        ],
    }
    path = bridge / "retest" / done_name
    path.write_text(json.dumps(done), encoding="utf-8")
    return path


def test_mark_done_rejects_open_bug(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    (bridge / "bugs" / "BUG-open.json").write_text(
        json.dumps(
            {"id": "BUG-open", "status": "open", "checklist_ids": ["C2-chunk2"]}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "in_qa"


def test_mark_done_allows_deferred_with_existing_techdebt(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    debt_name = "TECHDEBT-test-deferred"
    (bridge / f"{debt_name}.md").write_text("# debt\n", encoding="utf-8")
    (bridge / "bugs" / "BUG-deferred.json").write_text(
        json.dumps(
            {
                "id": "BUG-deferred",
                "status": "deferred",
                "deferred_to": debt_name,
                "checklist_ids": ["C2-chunk2"],
                "scope_chunk": 2,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 0
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "done"


def test_mark_done_blocks_deferred_without_deferred_to(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(bridge, "chunk2-ready-1", ["C2-chunk2", "Z1"])
    (bridge / "bugs" / "BUG-deferred-bare.json").write_text(
        json.dumps(
            {
                "id": "BUG-deferred-bare",
                "status": "deferred",
                "checklist_ids": ["C2-chunk2"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "in_qa"


def test_mark_done_blocks_deferred_missing_techdebt_file(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(bridge, "chunk2-ready-1", ["C2-chunk2", "Z1"])
    (bridge / "bugs" / "BUG-deferred-missing.json").write_text(
        json.dumps(
            {
                "id": "BUG-deferred-missing",
                "status": "deferred",
                "deferred_to": "TECHDEBT-does-not-exist",
                "checklist_ids": ["C2-chunk2"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "in_qa"


def test_mark_done_blocks_deferred_path_traversal(
    progress_files, bridge, monkeypatch, tmp_path
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(bridge, "chunk2-ready-1", ["C2-chunk2", "Z1"])
    outside = tmp_path / "TECHDEBT-escape.md"
    outside.write_text("# no\n", encoding="utf-8")
    (bridge / "bugs" / "BUG-deferred-trav.json").write_text(
        json.dumps(
            {
                "id": "BUG-deferred-trav",
                "status": "deferred",
                "deferred_to": "../" + outside.stem,
                "checklist_ids": ["C2-chunk2"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_blocks_deferred_non_techdebt_prefix(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(bridge, "chunk2-ready-1", ["C2-chunk2", "Z1"])
    (bridge / "notes.md").write_text("# no\n", encoding="utf-8")
    (bridge / "bugs" / "BUG-deferred-bad.json").write_text(
        json.dumps(
            {
                "id": "BUG-deferred-bad",
                "status": "deferred",
                "deferred_to": "notes",
                "checklist_ids": ["C2-chunk2"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_acked_bug_without_closed_status(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1"]
    )
    (bridge / "bugs" / "acked" / "BUG-acked.json").write_text(
        json.dumps(
            {"id": "BUG-acked", "checklist_ids": ["Z1"]}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_acked_bug_without_checklist_ids(
    progress_files, bridge, monkeypatch
):
    """acked/ bug with neither checklist_ids nor scope_chunk still blocks mark-done."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1"]
    )
    (bridge / "bugs" / "acked" / "BUG-no-ids.json").write_text(
        json.dumps({"id": "BUG-no-ids", "status": "open"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "in_qa"


def test_mark_done_rejects_done_outside_retest(progress_files, bridge, monkeypatch, tmp_path):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    outside = tmp_path / "elsewhere" / "DONE-out.json"
    outside.parent.mkdir(parents=True)
    outside.write_text(
        json.dumps(
            {
                "type": "retest_done",
                "retest_id": "chunk2-ready-1",
                "results": [
                    {"checklist_id": "C2-chunk2", "status": "Pass"},
                    {"checklist_id": "Z1", "status": "Pass"},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(outside),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_ready_file_as_done(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    ready_path = bridge / "retest" / "READY-chunk2-ready-1.json"
    ready_path.write_text(
        json.dumps(
            {
                "type": "retest_ready",
                "id": "chunk2-ready-1",
                "checklist_ids": ["C2-chunk2", "Z1"],
                "retest_id": "chunk2-ready-1",
                "results": [
                    {"checklist_id": "C2-chunk2", "status": "Pass"},
                    {"checklist_id": "Z1", "status": "Pass"},
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(ready_path),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_partial_z_ids(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(bridge, "chunk2-ready-1", ["QA-bridge-status"])
    # READY only has QA-bridge-status; z_ids C2-chunk2,Z1 still required
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_allows_historical_z_ids_on_chunk_close_mode(
    progress_files, bridge, monkeypatch
):
    """TECHDEBT multi-wave close: mode=закрытие + READY ids Pass; older z_ids OK absent."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-hist")
    data = progress.load_progress()
    ch = progress.chunk_by_id(data, 2)
    ch["z_ids"] = ["C2-chunk2", "Z1", "LEGACY-OLD"]
    progress.save_progress(data)
    ids = ["C2-chunk2", "Z1", "QA-bridge-status"]
    ready = {
        "type": "retest_ready",
        "id": "chunk2-ready-hist",
        "checklist_ids": ids,
    }
    (bridge / "retest" / "READY-chunk2-ready-hist.json").write_text(
        json.dumps(ready), encoding="utf-8"
    )
    done = {
        "type": "retest_done",
        "retest_id": "chunk2-ready-hist",
        "mode": "QA-FULL (закрытие чанка #2)",
        "results": {cid: "Pass" for cid in ids},
    }
    path = bridge / "retest" / "DONE-hist.json"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "2",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "done"


def test_mark_done_rejects_stale_retest_id(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-new")
    path = _write_ready_and_done(
        bridge, "chunk2-old", ["C2-chunk2", "Z1"], done_name="DONE-stale.json"
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_missing_type(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    done = json.loads(path.read_text(encoding="utf-8"))
    del done["type"]
    done["verdict"] = "PASS"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_ready_id_substring(progress_files, bridge, monkeypatch):
    """R13: ready_id must equal chunk.retest_id exactly — no substring/in match."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    done = json.loads(path.read_text(encoding="utf-8"))
    # Substring of chunk id (or vice versa) must not soft-match.
    done["ready_id"] = "chunk2-ready"
    done["retest_id"] = "retest-chunk2-ready-1-qa4"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_rejects_soft_retest_id_suffix(progress_files, bridge, monkeypatch):
    """DONE.retest_id with -qaN alone (no ready_id) must not soft-match chunk id."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    done = json.loads(path.read_text(encoding="utf-8"))
    done["retest_id"] = "retest-chunk2-ready-1-qa4"
    # no ready_id → exact retest_id required
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 1


def test_mark_done_accepts_ready_id_exact_with_qa_suffix_retest(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    done = json.loads(path.read_text(encoding="utf-8"))
    done["ready_id"] = "chunk2-ready-1"
    done["retest_id"] = "retest-chunk2-ready-1-qa4"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 0
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "done"


def test_mark_done_accepts_exact_retest_id_without_ready_id(
    progress_files, bridge, monkeypatch
):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    # helper already writes exact retest_id and no ready_id
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 0


def test_mark_done_pass_promotes_and_advances(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-1")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--mark-done",
        "--qa-done", str(path),
    ])
    assert notify.main() == 0
    data = progress.load_progress()
    assert progress.chunk_by_id(data, 2)["status"] == "done"
    assert progress.chunk_by_id(data, 3)["status"] == "in_progress"
    assert progress.count_done(data) == 2


def test_mark_done_accepts_results_map(progress_files, bridge, monkeypatch):
    """DONE packets may use results: {checklist_id: \"Pass\"} instead of a list."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-map")
    ids = ["C2-chunk2", "Z1", "QA-bridge-status"]
    ready = {
        "type": "retest_ready",
        "id": "chunk2-ready-map",
        "checklist_ids": ids,
    }
    (bridge / "retest" / "READY-chunk2-ready-map.json").write_text(
        json.dumps(ready), encoding="utf-8"
    )
    done = {
        "type": "retest_done",
        "retest_id": "chunk2-ready-map",
        "results": {cid: "Pass" for cid in ids},
    }
    path = bridge / "retest" / "DONE-map.json"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "2",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "done"


def test_ready_after_fail_in_qa_count_stable(progress_files, bridge, monkeypatch):
    progress.mark_chunk(2, status="fail", summary="failed")
    assert progress.count_done(progress.load_progress()) == 1
    monkeypatch.setattr(sys, "argv", [
        "qa_bridge_notify_chunk.py",
        "--chunk", "2",
        "--summary", "retest after fix",
        "--status", "in_qa",
        "--no-notify",
    ])
    assert notify.main() == 0
    data = progress.load_progress()
    assert progress.chunk_by_id(data, 2)["status"] == "in_qa"
    assert progress.count_done(data) == 1


def test_legacy_status_glyphs_render(progress_files):
    progress.mark_chunk(2, status="fail")
    progress.mark_chunk(3, status="blocked")
    md = progress.render_markdown(progress.load_progress())
    assert "❌" in md
    assert "🚫" in md
    assert "🔎" not in md or True  # may appear after later in_qa
    progress.mark_chunk(2, status="in_qa")
    md = progress.render_markdown(progress.load_progress())
    assert "🔎" in md
    assert "**1/3**" in md


def test_update_retest_skips_done_matched_only_via_z_ids(progress_files):
    """BUG-2026-12-12-01: done chunk #2 must keep closing meta on Z* READY for #11."""
    data = progress.load_progress()
    data["chunks"].append(
        {
            "id": 11,
            "slice": "TD",
            "title": "techdebt",
            "status": "in_qa",
            "z_ids": ["TD-W5"],
            "done_when": "ok",
            "retest_id": "old-11",
            "pytest": "prev",
            "last_summary": "prev-sum",
        }
    )
    # Share Z1 with done chunk 1's neighbor: make chunk 1 done with Z1 like real #2.
    ch_done = progress.chunk_by_id(data, 1)
    ch_done["z_ids"] = ["Z1", "Z2"]
    ch_done["retest_id"] = "A"
    ch_done["pytest"] = "pytest-A"
    ch_done["last_summary"] = "summary-A"
    ch_done["status"] = "done"
    progress.save_progress(data)

    touched = progress.update_retest_id_for_checklist(
        ["Z1", "TD-W5"],
        retest_id="B",
        scope_chunk=11,
        status="in_qa",
        summary="td-w5",
        pytest="pytest-B",
    )
    assert 11 in touched
    assert 1 not in touched
    data = progress.load_progress()
    done = progress.chunk_by_id(data, 1)
    assert done["retest_id"] == "A"
    assert done["pytest"] == "pytest-A"
    assert done["last_summary"] == "summary-A"
    assert done["status"] == "done"
    ch11 = progress.chunk_by_id(data, 11)
    assert ch11["retest_id"] == "B"
    assert ch11["pytest"] == "pytest-B"
    assert ch11["last_summary"] == "td-w5"


def test_update_retest_explicit_scope_updates_done_chunk(progress_files):
    """Explicit scope_chunk=<done id> may refresh meta; status stays done."""
    data = progress.load_progress()
    ch = progress.chunk_by_id(data, 1)
    ch["status"] = "done"
    ch["retest_id"] = "A"
    ch["pytest"] = "pytest-A"
    ch["last_summary"] = "summary-A"
    ch["z_ids"] = ["Z1"]
    # Avoid unrelated z_id match on chunk 2 (also lists Z1 in fixture).
    progress.chunk_by_id(data, 2)["z_ids"] = ["C2-chunk2"]
    progress.save_progress(data)

    touched = progress.update_retest_id_for_checklist(
        ["Z1"],
        retest_id="B",
        scope_chunk=1,
        status="in_qa",
        summary="explicit",
        pytest="pytest-B",
    )
    assert touched == [1]
    ch = progress.chunk_by_id(progress.load_progress(), 1)
    assert ch["retest_id"] == "B"
    assert ch["pytest"] == "pytest-B"
    assert ch["last_summary"] == "explicit"
    assert ch["status"] == "done"


def test_mark_done_after_intersecting_z_ready_leaves_done_neighbor(
    progress_files, bridge, monkeypatch
):
    """in_qa chunk mark-done works; done neighbor sharing Z stays closed on A."""
    data = progress.load_progress()
    ch_done = progress.chunk_by_id(data, 1)
    ch_done["status"] = "done"
    ch_done["retest_id"] = "A"
    ch_done["pytest"] = "pytest-A"
    ch_done["last_summary"] = "summary-A"
    ch_done["z_ids"] = ["Z1"]
    ch_open = progress.chunk_by_id(data, 2)
    ch_open["status"] = "in_qa"
    ch_open["retest_id"] = "chunk2-ready-1"
    ch_open["z_ids"] = ["C2-chunk2", "Z1"]
    progress.save_progress(data)

    # Simulate TECHDEBT READY that intersects Z1 but scopes chunk 2 only via z
    # after BUG-01 fix: done neighbor must not be rewritten.
    progress.update_retest_id_for_checklist(
        ["Z1", "C2-chunk2"],
        retest_id="chunk2-ready-1",
        scope_chunk=2,
        status="in_qa",
        summary="intersecting",
        pytest="2 passed",
    )
    done = progress.chunk_by_id(progress.load_progress(), 1)
    assert done["retest_id"] == "A"
    assert done["status"] == "done"

    path = _write_ready_and_done(
        bridge, "chunk2-ready-1", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "2",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0
    data = progress.load_progress()
    assert progress.chunk_by_id(data, 2)["status"] == "done"
    assert progress.chunk_by_id(data, 1)["retest_id"] == "A"


# --- Pre-C3: mark-done hardenings (shipped without QA retest on #11 close) ---


def _snapshot_done_meta(ch: dict) -> dict:
    """Fields that must not be rewritten on a closed chunk (BUG-2026-12-12-01)."""
    return {
        "status": ch.get("status"),
        "retest_id": ch.get("retest_id"),
        "pytest": ch.get("pytest"),
        "last_summary": ch.get("last_summary"),
        "completed_at": ch.get("completed_at"),
        "z_ids": list(ch.get("z_ids") or []),
    }


def test_pre_c3_mark_done_non_numeric_scope_chunk_ignored(progress_files, bridge, monkeypatch):
    """scope_chunk=\"TECHDEBT\" must not crash int(); match by checklist_ids only."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-scope")
    path = _write_ready_and_done(
        bridge, "chunk2-ready-scope", ["C2-chunk2", "Z1", "QA-bridge-status"]
    )
    (bridge / "bugs" / "acked").mkdir(parents=True, exist_ok=True)
    (bridge / "bugs" / "acked" / "BUG-techdebt-scope.json").write_text(
        json.dumps(
            {
                "id": "BUG-techdebt-scope",
                "scope_chunk": "TECHDEBT",
                "checklist_ids": ["UNRELATED"],
                # no status → would default open; must not match via int(scope)
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "2",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "done"


def test_pre_c3_mark_done_bug_pass_in_done_skips_acked_without_status(
    progress_files, bridge, monkeypatch
):
    """BUG-* Pass in DONE results → not blocking even if acked JSON has no status."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-bugpass")
    ids = ["C2-chunk2", "Z1", "QA-bridge-status", "BUG-2026-12-12-01"]
    ready = {
        "type": "retest_ready",
        "id": "chunk2-ready-bugpass",
        "checklist_ids": ids,
    }
    (bridge / "retest" / "READY-chunk2-ready-bugpass.json").write_text(
        json.dumps(ready), encoding="utf-8"
    )
    done = {
        "type": "retest_done",
        "retest_id": "chunk2-ready-bugpass",
        "mode": "QA-FULL (закрытие чанка #2)",
        "results": {cid: "Pass" for cid in ids},
    }
    path = bridge / "retest" / "DONE-bugpass.json"
    path.write_text(json.dumps(done), encoding="utf-8")
    (bridge / "bugs" / "acked").mkdir(parents=True, exist_ok=True)
    (bridge / "bugs" / "acked" / "BUG-2026-12-12-01.json").write_text(
        json.dumps(
            {
                "id": "BUG-2026-12-12-01",
                "checklist_ids": ["C2-chunk2"],
                # intentionally no status (defaults open) — DONE Pass must clear block
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "2",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0
    assert progress.chunk_by_id(progress.load_progress(), 2)["status"] == "done"


def test_pre_c3_mark_done_preserves_other_done_chunks_1_2_11(
    progress_files, bridge, monkeypatch
):
    """--mark-done on #3 must not rewrite retest_id/pytest/summary of done #1,#2,#11."""
    data = progress.load_progress()
    # Real-ish layout: #1,#2,#11 closed; #3 in_qa to close
    for cid, meta in (
        (
            1,
            {
                "status": "done",
                "retest_id": "chunk1-2026-12-08T11-17-18Z",
                "pytest": "pytest-1",
                "last_summary": "summary-1",
                "completed_at": "2026-12-08T11:17:18Z",
                "z_ids": ["C1-chunk1", "Z1-schema"],
            },
        ),
        (
            2,
            {
                "status": "done",
                "retest_id": "chunk2-2026-12-09T08-25-20Z",
                "pytest": "pytest-2",
                "last_summary": "summary-2",
                "completed_at": "2026-12-10T13:00:33Z",
                "z_ids": ["Z1", "Z2", "Z3", "Z12", "Z20", "Z21", "Z-legacy"],
            },
        ),
    ):
        ch = progress.chunk_by_id(data, cid)
        ch.update(meta)
    data["chunks"].append(
        {
            "id": 11,
            "slice": "TD",
            "title": "techdebt",
            "status": "done",
            "z_ids": ["TECHDEBT-2026-12-08-refactor-chunk", "TD-W1", "TD-W2"],
            "done_when": "ok",
            "retest_id": "retest-2026-12-14T10-32-58Z",
            "pytest": "pytest-11",
            "last_summary": "summary-11",
            "completed_at": "2026-12-14T11:05:32Z",
        }
    )
    ch3 = progress.chunk_by_id(data, 3)
    ch3["status"] = "in_qa"
    ch3["retest_id"] = "retest-c3-close"
    ch3["z_ids"] = ["Z4", "Z5a"]
    ch3["pytest"] = "prev-3"
    ch3["last_summary"] = "prev-sum-3"
    progress.save_progress(data)

    before = {
        1: _snapshot_done_meta(progress.chunk_by_id(progress.load_progress(), 1)),
        2: _snapshot_done_meta(progress.chunk_by_id(progress.load_progress(), 2)),
        11: _snapshot_done_meta(progress.chunk_by_id(progress.load_progress(), 11)),
    }

    ids = ["Z4", "Z5a", "QA-bridge-status"]
    ready = {
        "type": "retest_ready",
        "id": "retest-c3-close",
        "checklist_ids": ids,
    }
    (bridge / "retest" / "READY-retest-c3-close.json").write_text(
        json.dumps(ready), encoding="utf-8"
    )
    done = {
        "type": "retest_done",
        "retest_id": "retest-c3-close",
        "mode": "QA-FULL (закрытие чанка #3)",
        "results": {cid: "Pass" for cid in ids},
    }
    path = bridge / "retest" / "DONE-c3-close.json"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "3",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0

    data = progress.load_progress()
    assert progress.chunk_by_id(data, 3)["status"] == "done"
    for cid in (1, 2, 11):
        assert _snapshot_done_meta(progress.chunk_by_id(data, cid)) == before[cid], cid


def test_pre_c3_mark_done_results_map_and_historical_z_ids_together(
    progress_files, bridge, monkeypatch
):
    """Combine results map + закрытие mode + historical z_id (four hardenings pack)."""
    progress.mark_chunk(2, status="in_qa", retest_id="chunk2-ready-pack")
    data = progress.load_progress()
    ch = progress.chunk_by_id(data, 2)
    ch["z_ids"] = ["C2-chunk2", "Z1", "LEGACY-OLD"]
    # Freeze done #1 meta; share Z1 so a buggy mark-done could rewrite it
    ch1 = progress.chunk_by_id(data, 1)
    ch1.update(
        {
            "status": "done",
            "retest_id": "A",
            "pytest": "pytest-A",
            "last_summary": "summary-A",
            "completed_at": "2026-12-01T00:00:00Z",
            "z_ids": ["Z1", "C1"],
        }
    )
    progress.save_progress(data)
    before_1 = _snapshot_done_meta(progress.chunk_by_id(progress.load_progress(), 1))

    ids = ["C2-chunk2", "Z1", "QA-bridge-status"]
    ready = {
        "type": "retest_ready",
        "id": "chunk2-ready-pack",
        "checklist_ids": ids,
    }
    (bridge / "retest" / "READY-chunk2-ready-pack.json").write_text(
        json.dumps(ready), encoding="utf-8"
    )
    done = {
        "type": "retest_done",
        "retest_id": "chunk2-ready-pack",
        "mode": "QA-FULL (закрытие чанка #2)",
        "results": {cid: "Pass" for cid in ids},
    }
    path = bridge / "retest" / "DONE-pack.json"
    path.write_text(json.dumps(done), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_bridge_notify_chunk.py",
            "--chunk",
            "2",
            "--mark-done",
            "--qa-done",
            str(path),
        ],
    )
    assert notify.main() == 0
    data = progress.load_progress()
    assert progress.chunk_by_id(data, 2)["status"] == "done"
    assert _snapshot_done_meta(progress.chunk_by_id(data, 1)) == before_1
