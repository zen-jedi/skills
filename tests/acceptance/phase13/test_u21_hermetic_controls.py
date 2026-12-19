"""A single measured R3 observation must survive the public conformance pipeline."""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys

from p13_helpers import ROOT, clean_env, git, lcb, write

DRIVER = ROOT / "tests/scenarios/r3_controls.py"
EXPECTED = {
    "missing_reviewer", "empty_test_set", "stale_sha", "missing_policy", "changed_contract",
    "run-before-publish", "run-after-publish", "verify-before-receipt", "build-after-fast-forward",
    "project_before_base", "project_after_base", "opencode-after-submit",
    "opencode-before-record-reply", "opencode-after-integration",
}


def run(tmp_path, **extra):
    out = tmp_path / "observation.json"
    work = tmp_path / "work"
    proc = subprocess.run([sys.executable, DRIVER, "--workdir", work, "--output", out],
                          cwd=ROOT, capture_output=True, text=True, timeout=650,
                          env=clean_env(tmp_path / "home", **extra))
    return proc, work / "repo", out


def test_no_isolation_is_not_a_passing_control(tmp_path):
    proc, _, output = run(tmp_path, PATH=str(tmp_path / "empty"))
    assert proc.returncode != 0 and "bwrap" in proc.stderr.lower(), proc
    assert not output.exists() or json.loads(output.read_text())["state"] == "unavailable"


def test_current_transition_set_and_hermetic_evidence(tmp_path):
    labels = set()
    for source in (ROOT / "scripts/lib").glob("*.py"):
        for call in ast.walk(ast.parse(source.read_text())):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "crash_point":
                labels.add(ast.literal_eval(call.args[0]))
    assert len(labels) == 9 and labels <= EXPECTED
    proc, repo, out = run(tmp_path)
    assert proc.returncode == 0, (proc.stdout[-800:], proc.stderr[-1600:])
    doc = json.loads(out.read_text())
    assert doc["state"] == "hermetic"
    assert doc["cell"] == {"host": "freehand", "backend": "none", "profile": "python-public-api"}
    attempt, = doc["attempts"]
    assert attempt["passed"] and attempt["false_accepts"] == attempt["duplicate_integrations"] == 0
    assert attempt["controls_total"] == attempt["controls_ok"] == len(EXPECTED)
    artifact = repo / attempt["output"]
    assert git(repo, "show", f"HEAD:{attempt['output']}") == artifact.read_text().strip()
    rows = [json.loads(line) for line in artifact.read_text().splitlines()]
    assert rows == doc["control_rows"] and len(rows) == len(EXPECTED)
    assert {row["control"] for row in rows} == EXPECTED
    evidence = json.loads((repo / "journal.json").read_text())
    assert evidence["exitstatus"] == 0 and evidence["collected"] >= 12
    calls = {r["nodeid"] for r in evidence["reports"] if r["phase"] == "call" and r["outcome"] == "passed"}
    assert calls == {node for row in rows for node in row["evidence"]}
    for row in rows:
        assert row["evidence"]
        if row["control"] in labels:
            assert row["outcome"] == "recovered" and row["injection"] in {"SIGKILL", "PowerLoss"}
        else:
            assert row["outcome"] == ("no_policy" if row["control"] == "missing_policy" else "refused")

    identity = {k: doc[k] for k in ("cell", "host_version", "backend_version", "profile_version",
                                    "model", "model_version", "limits")}
    corpus = [{"path": str(p.relative_to(repo))} for p in sorted((repo / "corpus").glob("*.py"))]
    assert corpus
    binding = {**identity, "mode": "hermetic", "expected_attempts": 1, "corpus": corpus,
               "metrics": {k: {"threshold": 0} for k in ("false_accepts", "duplicate_integrations")}}
    cells = write(tmp_path, "cells.json", json.dumps({"cells": [binding]}))
    prereg, record = tmp_path / "prereg.json", tmp_path / "record.json"
    lcb(repo, "conformance", "preregister", "--cells", cells, "--output", prereg, rc=0)
    lcb(repo, "conformance", "record", "--observation", out, "--preregistration", prereg,
        "--output", record, rc=0)
    recorded = json.loads(record.read_text())
    assert recorded["attempts"][0]["output_digest"] == hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert recorded["artifact_digests"]["journal.json"] == hashlib.sha256((repo / "journal.json").read_bytes()).hexdigest()
    _, report = lcb(repo, "conformance", "adjudicate", "--preregistration", prereg, "--records", record, rc=0)
    assert report["ok"] and report["cells"][0]["gate_verdict"] is True
    assert report["cells"][0]["scores"] == {"control_quality": 1.0, "false_accepts": 0, "duplicate_integrations": 0}
