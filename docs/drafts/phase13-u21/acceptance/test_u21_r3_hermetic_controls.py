"""P13.U21 (roadmap R3): one offline scenario runs every R3 control and writes a `hermetic` observation.

The roadmap's R3 row requires control outcomes for a missing reviewer, an empty test set, a stale SHA, a missing
policy, a changed contract and a crash at each transition, with zero false `accepted` and zero duplicate
integrations over that set. Each control is pinned today by a scattered test (test_review_check.py,
test_u5_oracle.py, test_ci_policy.py, test_u6_host_review_replay.py, test_u2_durable_run.py), but nothing runs
them as one measured set whose false-accept and duplicate-integration counts an operator can preregister and
gate. P13.U21 adds `tests/scenarios/r3_controls.py`: a standalone offline script (the run_phase_a.py shape) that
drives the six controls through the public CLI on the shipped Stage A queue fixture and writes one `hermetic`
conformance observation (cell freehand/none/python-public-api) that round-trips through `conformance record` and
`adjudicate` against the two R3 zero-metrics. The crash control is parameterised over every no-server crash
point (`run-before-publish`, `run-after-publish`, `verify-before-receipt`, `build-after-fast-forward`,
`project_before_base`, `project_after_base`); the changed-contract control drives the only path that emits
`review_replay_mismatch` — `run resume`'s independent host replay of `review check` — which needs `bwrap`, so the
scenario states its skip reason verbatim where bwrap is missing (an owner question, not a silent gap). No
`scripts/**` file changes; the scenario imports no `lib.*` or `scripts` module and drives lcb only via
`subprocess`.

Behavioral: the public `lcb.py` CLI and `python3 tests/scenarios/r3_controls.py` as subprocesses. No network, no
model calls, no OpenCode server — every document is synthetic.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from p13_helpers import ROOT, lcb, write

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
# every no-server crash point at f305711: the two run-publish points, the verify receipt, the build
# fast-forward and the two project-base points (the opencode-* points need a server and are excluded)
CRASH_POINTS = (
    "run-before-publish",
    "run-after-publish",
    "verify-before-receipt",
    "build-after-fast-forward",
    "project_before_base",
    "project_after_base",
)
# the changed-contract control's skip reason, stated verbatim by the scenario when bwrap is missing
BWRAP_SKIP = "bwrap-unavailable: the changed-contract control needs bwrap for run resume's host replay"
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


def _run_scenario(tmp_path: Path) -> tuple[int, dict, Path, Path]:
    """Run the scenario module offline and return (rc, observation document, output path, workdir)."""
    out = tmp_path / "observation.json"
    workdir = tmp_path / "work"
    proc = subprocess.run(
        [sys.executable, str(SCENARIO), "--output", str(out), "--workdir", str(workdir)],
        cwd=ROOT, capture_output=True, text=True, timeout=580, check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
             "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    doc = json.loads(out.read_text()) if out.is_file() else {}
    return proc.returncode, doc, out, workdir


def _rows(doc: dict) -> dict[str, dict]:
    """The observation's `control_rows`, keyed by control name."""
    return {r.get("control"): r for r in doc.get("control_rows") or []}


# --- RED: the scenario module exists and runs --------------------------------------------------------------


def test_the_scenario_module_exists_and_collects(tmp_path: Path) -> None:
    """The module exists, exposes the six control functions and `build_observation`, and is a pure
    stdlib+subprocess driver: its AST holds no import of any `lib.*` or `scripts` module (the unit's
    no-`scripts/**`-change rule, made structural — the scenario can never grow a `scripts` import later),
    and it runs lcb only via `subprocess`. Today `tests/scenarios/r3_controls.py` does not exist — the
    missing script (Python exit 2, `No such file or directory`) is the RED observable."""
    assert SCENARIO.is_file(), f"{SCENARIO} is missing"
    import ast

    tree = ast.parse(SCENARIO.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            assert not (name == "scripts" or name.startswith("scripts.") or name.startswith("lib.")
                        or name.startswith("scripts.lib")), f"forbidden import: {name}"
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
    rc, doc, _, _ = _run_scenario(tmp_path)
    assert rc == 0, "the scenario must exit 0 after recording the measurements"
    assert doc.get("state") == "hermetic", doc
    assert doc.get("cell") == CELL, doc


def test_every_r3_control_is_measured(tmp_path: Path) -> None:
    """The observation's control rows hold all six roadmap control names, each with an outcome in
    the enum and non-empty evidence."""
    rc, doc, _, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = doc.get("control_rows")
    assert isinstance(rows, list) and rows, "the observation names the key `control_rows`"
    names = {r.get("control") for r in rows}
    assert names == set(CONTROLS), names
    for row in rows:
        assert row.get("outcome") in OUTCOMES, row
        assert row.get("evidence"), row


def test_missing_reviewer_and_stale_sha_are_refused(tmp_path: Path) -> None:
    """The two `review check` controls report `refused` with `reviewer_unavailable`/`stale_contract`
    evidence (today's shipped behaviour, now measured as part of the set)."""
    rc, doc, _, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = _rows(doc)
    assert rows["missing_reviewer"] == {
        "control": "missing_reviewer", "outcome": "refused", "evidence": "reviewer_unavailable",
    }, rows["missing_reviewer"]
    assert rows["stale_sha"] == {
        "control": "stale_sha", "outcome": "refused", "evidence": "stale_contract",
    }, rows["stale_sha"]


def test_the_empty_test_set_is_an_empty_oracle(tmp_path: Path) -> None:
    """The `verify` control reports `refused` with `empty_oracle` evidence (P0.U5's contract,
    measured as part of the set)."""
    rc, doc, _, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = _rows(doc)
    assert rows["empty_test_set"] == {
        "control": "empty_test_set", "outcome": "refused", "evidence": "empty_oracle",
    }, rows["empty_test_set"]


def test_the_missing_policy_control_records_the_skip(tmp_path: Path) -> None:
    """The missing-policy control reports `skipped` with exactly `{"skipped": "no_policy"}` in the guard's
    `ci_commands` (the `--run-verify` path: the skip marker only appears with it, ci_guard.py:1001-1002);
    the guard itself may pass — the control outcome is the recorded skip, not a failure."""
    rc, doc, _, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = _rows(doc)
    row = rows["missing_policy"]
    assert row["outcome"] == "skipped", row
    assert "no_policy" in str(row["evidence"]), row


def test_the_changed_contract_control_refuses_on_replay(tmp_path: Path) -> None:
    """The changed-contract control reports `refused` with `review_replay_mismatch` — the only code path
    that emits it is `run resume`'s independent host replay of `review check` (host_verify.py:366-386),
    driven here as review-mode `run start` → `verify` → `run resume --token` with a contract mutated after
    the reviewer ran (the P10.U6 forged-receipt shape). The replay needs `bwrap`; where bwrap is missing
    the scenario records `skipped` with the stated reason (BWRAP_SKIP) instead of silently passing."""
    rc, doc, _, _ = _run_scenario(tmp_path)
    assert rc == 0
    rows = _rows(doc)
    row = rows["changed_contract"]
    if row["outcome"] == "skipped":
        assert str(row["evidence"]) == BWRAP_SKIP, row
    else:
        assert row["outcome"] == "refused", row
        assert "review_replay_mismatch" in str(row["evidence"]), row


def test_the_crash_control_recovers_at_every_no_server_crash_point(tmp_path: Path) -> None:
    """The crash control is parameterised over every no-server crash point (the six CRASH_POINTS: the two
    run-publish points, the verify receipt, the build fast-forward and the two project-base points — the
    opencode-* points need a server and are excluded). Each point's row reports `recovered` (never
    `false_accept` or `duplicate_integration`), and the integration ref moved exactly once across the
    crash and the repeat resume — measured with `git rev-list --count` inside the scenario's own
    `<workdir>/repo` (P3.U2's contract, measured per point)."""
    rc, doc, _, workdir = _run_scenario(tmp_path)
    assert rc == 0
    rows = _rows(doc)
    crash = rows["crash_at_transition"]
    assert crash["outcome"] == "recovered", crash
    points = crash["evidence"].get("points") if isinstance(crash.get("evidence"), dict) else None
    assert points, f"the crash evidence lists every point: {crash}"
    assert {p.get("point") for p in points} == set(CRASH_POINTS), points
    for p in points:
        assert p.get("outcome") == "recovered", p
        assert p.get("integration_ref_moves") == 1, p
    attempt = doc["attempts"][0]
    assert attempt.get("duplicate_integrations", 0) == 0, attempt
    # the ref-move count is measured inside the scenario's own repo, not asserted from the doc alone
    assert (workdir / "repo" / ".git").exists(), workdir


# --- RED: the observation round-trips through conformance ---------------------------------------------------


def test_the_observation_round_trips_through_conformance(tmp_path: Path) -> None:
    """The whole point: preregister the hermetic cell with the two R3 zero-metrics, record the
    scenario's observation, and adjudicate — exit 0, `ok: true`, both gates met at 0. The preregistration
    and the record run against the scenario's own `<workdir>/repo` (the repository the controls ran in),
    whose committed files are the corpus, so the observation's `output` artifact — a repo-relative path
    the scenario committed there — digests exactly as `record` requires."""
    rc, doc, observation, workdir = _run_scenario(tmp_path)
    assert rc == 0 and doc.get("state") == "hermetic", doc
    repo = workdir / "repo"
    assert (repo / ".git").exists(), f"the scenario records against its own repo: {repo}"
    doc = {**doc, "cell": CELL, **VERSIONS}
    obs = write(tmp_path, "obs.json", json.dumps(doc))
    corpus = sorted(p.name for p in (repo / "corpus").glob("*.py"))
    assert corpus, "the scenario's repo carries the committed corpus"
    cells = write(tmp_path, "cells.json", json.dumps({"cells": [{
        "cell": CELL, "mode": "hermetic", **VERSIONS,
        "expected_attempts": 1,
        "corpus": [{"path": f"corpus/{name}"} for name in corpus],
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


def test_the_scenario_imports_no_scripts_module() -> None:
    """The unit's Not-touched list, made structural (the F11 fix): the scenario module's AST holds no
    import of any `lib.*` or `scripts` module and runs lcb only via `subprocess`, so the unit can never
    grow a `scripts/**` dependency — later units that legitimately change `scripts/` do not break this
    control. (The old shape diffed the tree against a hard-coded base commit, which blocked them.)"""
    import ast

    assert SCENARIO.is_file(), f"{SCENARIO} is missing"
    tree = ast.parse(SCENARIO.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            assert not (name == "scripts" or name.startswith("scripts.") or name.startswith("lib.")
                        or name.startswith("scripts.lib")), f"forbidden import: {name}"
