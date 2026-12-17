"""GATES JSON schema and fail-path coverage for tools/qa_full_gates.py (qa-handoff §1)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from subprocess import CompletedProcess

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
    raw = json.dumps(sample)
    _assert_gates_schema(json.loads(raw))


def test_normalize_retest_id_adds_prefix():
    assert gates._normalize_retest_id("2026-12-14T10-10-44Z") == (
        "retest-2026-12-14T10-10-44Z"
    )
    assert gates._normalize_retest_id("retest-2026-12-14T10-10-44Z").startswith(
        "retest-"
    )


def test_summary_is_bad_formats():
    assert gates._summary_is_bad("SUMMARY 30 / 30 BAD: []") is False
    assert gates._summary_is_bad("SUMMARY ok=29 bad=0") is False
    assert gates._summary_is_bad("SUMMARY ok=27 bad=2") is True
    assert gates._summary_is_bad("SUMMARY OK=27 BAD=2") is True
    assert gates._summary_is_bad("SUMMARY 28 / 30 BAD: [x]") is True
    assert gates._summary_is_bad("RESULT: match") is False
    assert gates._summary_is_bad("BAD: P2d warn mode: route free turn proceeds with warning") is True
    assert gates._summary_is_bad("BAD3: []") is False
    tail = (
        "BAD P2b route free turn blocked\n"
        "SUMMARY ok=82 bad=3\n"
        "  BAD: P2d warn mode: route free turn proceeds with warning\n"
    )
    assert gates._tail_summary(tail) == "SUMMARY ok=82 bad=3"
    assert gates._summary_is_bad(gates._tail_summary(tail)) is True


def test_count_mutation_outcomes_allows_r5b_survived():
    body = (
        "APPLIED KILLED | R7 guest arc sign lost (matches=1)\n"
        "APPLIED SURVIVED | R5b engine stance reason -> gate code (matches=1)\n"
        "APPLIED SURVIVED | R10 host does not stamp delta from intent (matches=1)\n"
        "NOT_APPLIED | QA-N2 map None under warn -> no warning\n"
    )
    killed, survived_raw, survived_blocking, not_applied = (
        gates._count_mutation_outcomes(body)
    )
    assert killed == 1
    assert survived_raw == 2
    assert survived_blocking == 1  # R10 only; R5b allowed
    assert not_applied == 1



def test_discover_probe_scripts_picks_new_add_folder(tmp_path):
    bridge = tmp_path / "qa-bridge"
    add = bridge / "qa-probes-add-newt"
    add.mkdir(parents=True)
    script = add / "probe_newt_x.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    found = gates._discover_probe_scripts(bridge)
    names = {n for n, _ in found}
    assert "probe_newt_x" in names


def _stub_green_run(name, cmd, *, log_dir, env=None, cwd=None):
    log_path = log_dir / f"{name}.txt"
    body = {
        "pytest": "1351 passed, 7 deselected in 1.0s",
        "pytest_perf": (
            "PERF rebuild_full median=142ms\n"
            "PERF erase30 median=175ms\n"
            "PERF undo median=175ms\n"
            "PERF brush25 moves median=8ms\n"
            "7 passed in 1.0s\n"
        ),
        "ruff": "All checks passed!\n",
    }.get(name, f"{name} ok\n")
    log_path.write_text(body, encoding="utf-8")
    # Match _run_step: path relative to bridge when under perf-logs/
    rel = f"perf-logs/{log_dir.name}/{name}.txt"
    return {
        "name": name,
        "cmd": " ".join(cmd),
        "rc": 0,
        "summary": gates._tail_summary(body),
        "secs": 0.01,
        "log": rel,
    }


def _stub_qa_mutations(*, bridge, log_dir, rev, py):
    out_log = log_dir / "mutations_qa_chunk4.out.txt"
    out_log.write_text(f"rev={rev}\nKILLED | stub\n", encoding="utf-8")
    return {
        "name": "qa_mutations",
        "cmd": "stub",
        "rc": 0,
        "summary": "killed=1 survived=0 not_applied=0 total=1",
        "secs": 0.01,
        "log": f"perf-logs/{log_dir.name}/mutations_qa_chunk4.out.txt",
        "killed": 1,
        "survived": 0,
        "total": 1,
    }


def test_build_gates_skip_probes_writes_schema(tmp_path, monkeypatch):
    """Smoke: build_gates emits schema-valid GATES (steps stubbed for speed)."""
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))
    monkeypatch.setattr(gates, "_run_step", _stub_green_run)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)

    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)

    out = bridge / "retest" / "GATES-retest-unit.json"
    gates.build_gates(
        retest_id="unit",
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
    assert (bridge / "perf-logs" / "retest-unit").is_dir()
    assert all(
        str(s.get("log", "")).startswith("perf-logs/retest-unit/")
        or s.get("log") == ""
        for s in loaded["steps"]
    )
    names = {s["name"] for s in loaded["steps"]}
    assert {
        "pytest",
        "pytest_perf",
        "ruff",
        "baseline_sha256",
        "git_status",
        "qa_mutations",
    } <= names


def test_all_green_false_on_step_rc(tmp_path, monkeypatch):
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))

    def bad_ruff(name, cmd, *, log_dir, env=None, cwd=None):
        step = _stub_green_run(name, cmd, log_dir=log_dir, env=env, cwd=cwd)
        if name == "ruff":
            step["rc"] = 1
            step["summary"] = "Found 2 errors."
        return step

    monkeypatch.setattr(gates, "_run_step", bad_ruff)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)
    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)

    out = bridge / "retest" / "GATES-retest-rc.json"
    payload = gates.build_gates(
        retest_id="retest-rc", out_path=out, skip_probes=True
    )
    assert payload["all_green"] is False


def test_all_green_false_on_probe_bad_summary(tmp_path, monkeypatch):
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))

    def with_probe(name, cmd, *, log_dir, env=None, cwd=None):
        step = _stub_green_run(name, cmd, log_dir=log_dir, env=env, cwd=cwd)
        if name == "probe_fake":
            step["rc"] = 0
            step["summary"] = "SUMMARY ok=27 bad=2"
        return step

    monkeypatch.setattr(gates, "_run_step", with_probe)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)
    monkeypatch.setattr(
        gates,
        "_discover_probe_scripts",
        lambda _b: [("probe_fake", Path("probe_fake.py"))],
    )
    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)

    out = bridge / "retest" / "GATES-retest-bad.json"
    payload = gates.build_gates(
        retest_id="retest-bad", out_path=out, skip_probes=False
    )
    assert payload["all_green"] is False


def test_probe_step_bad_marks_gate_red(tmp_path, monkeypatch):
    """BUG-02: BAD summary with rc==0 must make all_green false (locks _summary_is_bad)."""
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))

    def with_probe(name, cmd, *, log_dir, env=None, cwd=None):
        step = _stub_green_run(name, cmd, log_dir=log_dir, env=env, cwd=cwd)
        if name == "probe_chunk_bad":
            step["rc"] = 0
            step["summary"] = "SUMMARY 28 / 30 BAD: [case_a, case_b]"
        return step

    monkeypatch.setattr(gates, "_run_step", with_probe)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)
    monkeypatch.setattr(
        gates,
        "_discover_probe_scripts",
        lambda _b: [("probe_chunk_bad", Path("probe_chunk_bad.py"))],
    )
    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)

    out = bridge / "retest" / "GATES-retest-probe-bad.json"
    payload = gates.build_gates(
        retest_id="probe-bad", out_path=out, skip_probes=False
    )
    assert payload["all_green"] is False
    assert any(
        gates._summary_is_bad(str(s.get("summary") or "")) for s in payload["steps"]
    )


def test_main_rewrites_gates_name_to_retest_ready_id(tmp_path, monkeypatch):
    """BUG-02: out GATES-<stamp>.json → GATES-retest-<READY id>.json."""
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    written: dict = {}
    head = "a" * 40

    def fake_build(**kw):
        written["out"] = kw["out_path"]
        written["retest_id"] = kw["retest_id"]
        return {
            "all_green": True,
            "rev": head,
            "retest_id": gates._normalize_retest_id(kw["retest_id"]),
        }

    monkeypatch.setattr(gates, "build_gates", fake_build)
    monkeypatch.setattr(gates, "_git_sha", lambda short=False: head)
    ready_id = "chunk5-2026-12-15T12-00-00Z"
    out = bridge / "retest" / f"GATES-{ready_id}.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qa_full_gates.py",
            "--out",
            str(out),
            "--retest-id",
            ready_id,
            "--skip-probes",
        ],
    )
    assert gates.main() == 0
    assert written["out"].name == f"GATES-retest-{ready_id}.json"
    assert written["retest_id"] == f"retest-{ready_id}"




def test_build_gates_rev_equals_git_head(tmp_path, monkeypatch):
    """BUG-02: GATES.rev must be the gate-run HEAD (not a later label)."""
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))
    monkeypatch.setattr(gates, "_run_step", _stub_green_run)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)
    head = "cafebabe" + "0" * 32
    monkeypatch.setattr(gates, "_git_sha", lambda short=False: head)
    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)
    out = bridge / "retest" / "GATES-retest-head.json"
    payload = gates.build_gates(
        retest_id="chunk5-ready-id", out_path=out, skip_probes=True
    )
    assert payload["rev"] == head
    assert payload["retest_id"] == "retest-chunk5-ready-id"


def test_all_green_false_on_dirty_git(tmp_path, monkeypatch):
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))
    monkeypatch.setattr(gates, "_run_step", _stub_green_run)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)
    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, " M dirty.py\n", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)
    out = bridge / "retest" / "GATES-retest-dirty.json"
    payload = gates.build_gates(
        retest_id="retest-dirty", out_path=out, skip_probes=True
    )
    assert payload["git_clean"] is False
    assert payload["all_green"] is False


def test_all_green_false_on_baseline_mismatch(tmp_path, monkeypatch):
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    (bridge / "perf-logs").mkdir(parents=True)
    monkeypatch.setenv("PC_QA_BRIDGE_ROOT", str(bridge))
    monkeypatch.setattr(gates, "_run_step", _stub_green_run)
    monkeypatch.setattr(gates, "_run_qa_mutations_step", _stub_qa_mutations)
    monkeypatch.setattr(gates, "_sha256_file", lambda _p: "deadbeef" + "0" * 56)
    real_git = gates._git

    def fake_git(*args, check=False):
        if args[:1] == ("status",) or args[:2] == ("status", "--short"):
            return CompletedProcess(["git", *args], 0, "", "")
        return real_git(*args, check=check)

    monkeypatch.setattr(gates, "_git", fake_git)
    out = bridge / "retest" / "GATES-retest-sha.json"
    payload = gates.build_gates(
        retest_id="retest-sha", out_path=out, skip_probes=True
    )
    assert payload["all_green"] is False


def test_main_returns_1_when_not_all_green(tmp_path, monkeypatch):
    bridge = tmp_path / "qa-bridge"
    (bridge / "retest").mkdir(parents=True)
    out = bridge / "retest" / "GATES-retest-main.json"
    head = "a" * 40
    monkeypatch.setattr(
        gates,
        "build_gates",
        lambda **kw: {
            "all_green": False,
            "rev": head,
            "retest_id": "retest-main",
        },
    )
    monkeypatch.setattr(gates, "_git_sha", lambda short=False: head)
    monkeypatch.setattr(
        sys,
        "argv",
        ["qa_full_gates.py", "--out", str(out), "--skip-probes"],
    )
    assert gates.main() == 1

