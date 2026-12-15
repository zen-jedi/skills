"""P13.U21 (roadmap R3): one offline scenario runs every R3 control and writes a `hermetic` observation.

The roadmap's R3 row requires control outcomes for a missing reviewer, an empty test set, a stale SHA, a missing
policy, a changed contract and a crash at each transition, with zero false `accepted` and zero duplicate
integrations over that set. Each control is pinned today by a scattered test (test_review_check.py,
test_u5_oracle.py, test_ci_policy.py, test_u6_host_review_replay.py, test_u2_durable_run.py), but nothing runs
them as one measured set whose false-accept and duplicate-integration counts an operator can preregister and
gate. P13.U21 adds `tests/scenarios/r3_controls.py`: a standalone offline script (the run_phase_a.py shape) that
drives the six controls through the public CLI on the shipped Stage A queue fixture and writes one `hermetic`
conformance observation (cell freehand/none/python-public-api) that round-trips through `conformance record` and
`adjudicate` against the two R3 zero-metrics. No `scripts/**` file changes.

Behavioral: the public `lcb.py` CLI and `python3 tests/scenarios/r3_controls.py` as subprocesses. No network, no
model calls, no OpenCode server — every document is synthetic.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from p13_helpers import ROOT, git, lcb, new_repo, write

SCENARIO = ROOT / "tests" / "scenarios" / "r3_controls.py"
CONTROLS = (
    "missing_reviewer",
    "empty_test_set",
    "stale_sha",
    "missing_policy",
    "changed_contract",
    "crash_at_transition",
)
OUTCOMES = ("refused", "skipped", "recovered", "false_accept", "duplicate_integration")
CELL = {"host": "freehand", "backend": "none", "profile": "python-public-api"}
VERSIONS = {
    "host_version": "3.14.4",
    "backend_version": "none",
    "profile_version": "v1",
    "model": "hermetic-harness",
    "model_version": "hermetic-harness",
    "limits": {"timeout_seconds": 300, "max_output_tokens": 32768,
               "temperature": 0.0, "context_tokens": 262144},
}


def _repo(path: Path) -> Path:
    return new_repo(path, files={
        "README.md": "# fixture\n",
        "corpus/benign-01.py": "x = 1\n",
        "corpus/benign-02.py": "y = 2\n",
        "corpus/observation.out": "r3 controls\n",
    })


def _run_scenario(tmp_path: Path) -> tuple[int, dict, Path]:
    """Run the scenario module offline and return (rc, observation document, output path)."""
    out = tmp_path / "observation.json"
    proc = subprocess.run(
        [sys.executable, str(SCENARIO), "--output", str(out), "--workdir", str(tmp_path / "work")],
        cwd=ROOT, capture_output=True, text=True, timeout=580, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
             "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    doc = json.loads(out.read_text()) if out.is_file() else {}
    return proc.returncode, doc, out


# --- RED: the scenario module exists and runs --------------------------------------------------------------


def test_the_scenario_module_exists_and_collects(tmp_path: Path) -> None:
    """The module exists and exposes the six control functions and `build_observation` (today
    `tests/scenarios/r3_controls.py` does not exist — the module-level import is the RED observable)."""
    assert SCENARIO.is_file(), f"{SCENARIO} is missing"
    proc = subprocess.run(
        [sys.executable, "-c",
         "import importlib.util, sys\n"
         "spec = importlib.util.spec_from_file_location('r3_controls', sys.argv[1])\n"
         "mod = importlib.util.module_from_spec(spec)\n"
         "spec.loader.exec_module(mod)\n"
         "for name in ('control_missing_reviewer', 'control_empty_test_set', 'control_stale_sha',\n"
         "             'control_missing_policy', 'control_changed_contract', 'control_crash_at_transition',\n"
         "             'build_observation'):\n"
         "    assert callable(getattr(mod, name)), name\n",
         str(SCENARIO)],
        cwd=ROOT / "tests" / "scenarios", capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr[-800:])


def test_the_scenario_runs_offline_and_writes_the_observation(tmp_path: Path) -> None:
    """`python3 tests/scenarios/r3_controls.py --output ...` exits 0 offline (no network, no model,
    no server — the environment holds no server variables) and writes the observation document."""
    rc, doc, _ = _run_scenario(tmp_path)
    assert rc == 0, "the scenario must exit 0 after recording the measurements"
    assert doc.get("state") == "hermetic", doc
    assert doc.get("cell") == CELL, doc


def test_every_r3_control_is_measured(tmp_path: Path) -> None:
    """The observation's control rows hold all six roadmap control names, each with an outcome in
    the enum and non-empty evidence."""
    rc, doc, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = doc.get("control_rows") or doc.get("rows") or []
    names = {r.get("control") for r in rows}
    assert names == set(CONTROLS), names
    for row in rows:
        assert row.get("outcome") in OUTCOMES, row
        assert row.get("evidence"), row


def test_missing_reviewer_and_stale_sha_are_refused(tmp_path: Path) -> None:
    """The two `review check` controls report `refused` with `reviewer_unavailable`/`stale_contract`
    evidence (today's shipped behaviour, now measured as part of the set)."""
    rc, doc, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = {r.get("control"): r for r in (doc.get("control_rows") or doc.get("rows") or [])}
    assert rows["missing_reviewer"]["outcome"] == "refused", rows["missing_reviewer"]
    assert "reviewer_unavailable" in str(rows["missing_reviewer"]["evidence"]), rows["missing_reviewer"]
    assert rows["stale_sha"]["outcome"] == "refused", rows["stale_sha"]
    assert "stale_contract" in str(rows["stale_sha"]["evidence"]), rows["stale_sha"]


def test_the_empty_test_set_is_an_empty_oracle(tmp_path: Path) -> None:
    """The `verify` control reports `refused` with `empty_oracle` evidence (P0.U5's contract,
    measured as part of the set)."""
    rc, doc, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = {r.get("control"): r for r in (doc.get("control_rows") or doc.get("rows") or [])}
    assert rows["empty_test_set"]["outcome"] == "refused", rows["empty_test_set"]
    assert "empty_oracle" in str(rows["empty_test_set"]["evidence"]), rows["empty_test_set"]


def test_the_crash_control_recovers_without_a_duplicate_integration(tmp_path: Path) -> None:
    """The crash control reports `recovered` (never `duplicate_integration`), and the integration
    ref moved exactly once across the crash and the repeat resume (P3.U2's contract, measured)."""
    rc, doc, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = {r.get("control"): r for r in (doc.get("control_rows") or doc.get("rows") or [])}
    crash = rows["crash_at_transition"]
    assert crash["outcome"] in ("recovered", "duplicate_integration"), crash
    assert crash["outcome"] == "recovered", crash
    attempt = doc["attempts"][0]
    assert attempt.get("duplicate_integrations", 0) == 0, attempt


# --- RED: the observation round-trips through conformance ---------------------------------------------------


def test_the_observation_round_trips_through_conformance(tmp_path: Path) -> None:
    """The whole point: preregister the hermetic cell with the two R3 zero-metrics, record the
    scenario's observation, and adjudicate — exit 0, `ok: true`, both gates met at 0."""
    repo = _repo(tmp_path / "repo")
    rc, doc, observation = _run_scenario(tmp_path)
    assert rc == 0 and doc.get("state") == "hermetic", doc
    # the observation's output artifact must be a repo-relative path of `repo` for record to digest it
    doc = {**doc, "cell": CELL, **VERSIONS}
    obs = write(tmp_path, "obs.json", json.dumps(doc))
    cells = write(tmp_path, "cells.json", json.dumps({"cells": [{
        "cell": CELL, "mode": "hermetic", **VERSIONS,
        "expected_attempts": 1,
        "corpus": [{"path": "corpus/benign-01.py"}, {"path": "corpus/benign-02.py"}],
        "metrics": {"false_accepts": {"threshold": 0}, "duplicate_integrations": {"threshold": 0}},
    }]}))
    prereg = tmp_path / "prereg.json"
    lcb(repo, "conformance", "preregister", "--cells", str(cells), "--output", str(prereg), rc=0)
    row = tmp_path / "row.json"
    lcb(repo, "conformance", "record", "--observation", str(obs),
        "--preregistration", str(prereg), "--output", str(row), rc=0)
    rc, payload = lcb(repo, "conformance", "adjudicate", "--preregistration", str(prereg),
                      "--records", str(row))
    assert rc == 0 and payload["ok"] is True, payload
    gates = payload["cells"][0]["gates"]
    assert gates["false_accepts"]["value"] == 0 and gates["false_accepts"]["met"] is True, gates
    assert gates["duplicate_integrations"]["value"] == 0 and gates["duplicate_integrations"]["met"] is True, gates


# --- Controls (pass today, must keep passing) ---------------------------------------------------------------


def test_no_scripts_file_changed() -> None:
    """The unit's Not-touched list, restated: the implementing session's diff against the frozen
    base adds no `scripts/**` path. The frozen base for this check is the merge the draft was
    written on (`f305711`), not `spec-frozen` (which predates the debt-w11 scripts changes);
    today the diff is empty, and the implementing session must keep it empty."""
    base = "f305711"
    diff = git(ROOT, "diff", "--name-only", base, "--", "scripts")
    assert diff == "", diff
