"""GATES JSON schema for tools/qa_full_gates.py (qa-handoff §1)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_TOOLS = _REPO / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import qa_full_gates as gates  # noqa: E402

REQUIRED_TOP = {
    "retest_id",
    "rev",
    "base_rev",
    "started_utc",
    "host",
    "steps",
    "perf",
    "baseline_sha256",
    "git_clean",
    "all_green",
}
REQUIRED_STEP = {"name", "cmd", "rc", "summary", "secs", "log"}
REQUIRED_PERF = {
    "rebuild_full_ms",
    "erase30_ms",
    "undo_ms",
    "brush25_moves_ms",
    "ratios_ok",
}


def _assert_gates_schema(payload: dict) -> None:
    missing = REQUIRED_TOP - set(payload)
    assert not missing, f"missing top keys: {missing}"
    assert isinstance(payload["steps"], list) and payload["steps"], "steps empty"
    for step in payload["steps"]:
        assert REQUIRED_STEP <= set(step), step
        assert isinstance(step["rc"], int)
        assert isinstance(step["secs"], (int, float))
    assert REQUIRED_PERF <= set(payload["perf"]), payload["perf"]
    assert isinstance(payload["all_green"], bool)
    assert isinstance(payload["git_clean"], bool)


def test_gates_schema_fixture():
    sample = {
        "retest_id": "retest-test",
        "rev": "a" * 40,
        "base_rev": "b" * 40,
        "started_utc": "2026-12-14T00:00:00Z",
        "host": "LAPTOP",
        "steps": [
            {
                "name": "pytest",
                "cmd": "pytest -q",
                "rc": 0,
                "summary": "1330 passed, 7 deselected",
                "secs": 47.5,
                "log": "perf-logs/retest-test/pytest.txt",
            }
        ],
        "perf": {
            "rebuild_full_ms": 142,
            "erase30_ms": 175,
            "undo_ms": 175,
            "brush25_moves_ms": 8,
            "ratios_ok": True,
        },
        "baseline_sha256": "2a1abb69" + "0" * 56,
        "git_clean": True,
        "all_green": True,
    }
    _assert_gates_schema(sample)
    # Round-trip JSON
    raw = json.dumps(sample)
    _assert_gates_schema(json.loads(raw))


def test_build_gates_skip_probes_writes_schema(tmp_path, monkeypatch):
    """Smoke: build_gates emits schema-valid GATES (steps stubbed for speed)."""
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))

    def fake_run(name, cmd, *, log_dir, env=None, cwd=None):
        log_path = log_dir / f"{name}.txt"
        body = {
            "pytest": "1349 passed, 7 deselected in 1.0s",
            "pytest_perf": (
                "PERF rebuild_full median=142ms\n"
                "PERF erase30 median=175ms\n"
                "PERF undo median=175ms\n"
                "PERF brush25_moves median=8ms\n"
                "7 passed in 1.0s\n"
            ),
            "ruff": "All checks passed!\n",
        }.get(name, f"{name} ok\n")
        log_path.write_text(body, encoding="utf-8")
        return {
            "name": name,
            "cmd": " ".join(cmd),
            "rc": 0,
            "summary": gates._tail_summary(body),
            "secs": 0.01,
            "log": f"perf-logs/retest-unit/{name}.txt",
        }

    monkeypatch.setattr(gates, "_run_step", fake_run)

    real_git = gates._git

    def fake_git(*args, check=False):
        from subprocess import CompletedProcess

        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)

    out = bridge / "retest" / "GATES-retest-unit.json"
    gates.build_gates(
        retest_id="retest-unit",
        out_path=out,
        base_rev=None,
        skip_probes=True,
    )
    assert out.is_file()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    _assert_gates_schema(loaded)
    assert loaded["retest_id"] == "retest-unit"
    assert loaded["git_clean"] is True
    assert loaded["all_green"] is True
    assert loaded["perf"]["ratios_ok"] is True
    assert loaded["perf"]["rebuild_full_ms"] == 142
    names = {s["name"] for s in loaded["steps"]}
    assert {"pytest", "pytest_perf", "ruff", "baseline_sha256", "git_status"} <= names
