"""Vitest reporter transport and guard evidence at the T3 source anchor."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests/scenarios"))
import run_eval  # noqa: E402

SPEC = "packages/experimental/cua/tests/guard.spec.ts"
ASSERTION = "AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:"


def _report(message):
    return json.dumps({
        "success": False, "numTotalTests": 1, "numFailedTests": 1,
        "testResults": [{"name": SPEC, "status": "failed", "assertionResults": [
            {"fullName": "guard stops", "status": "failed", "failureMessages": [message]},
        ]}],
    })


@pytest.mark.parametrize(("error", "accepted"), [
    (ASSERTION, True), ("AssertionError: expected true to be false", True),
    ("AssertionError [ERR_MODULE_NOT_FOUND]: missing", False),
    ("TypeError: AssertionError [ERR_ASSERTION]: false", False),
    ("Error: invalid setup", False), ("", False),
])
def test_only_recognized_assertions_count(tmp_path, error, accepted):
    cases = run_eval._vitest_cases(_report(error), tmp_path, [SPEC], green=False)
    assert cases == ({(SPEC, "guard stops")} if accepted else set())


@pytest.mark.parametrize("report", [_report(ASSERTION), "", "{broken"])
def test_report_file_is_authoritative_even_if_stdout_looks_valid(monkeypatch, tmp_path, report):
    created = []

    def vitest(cmd, **kwargs):
        assert "--reporter=json" in cmd
        dest = Path(next(arg.partition("=")[2] for arg in cmd if arg.startswith("--outputFile=")))
        assert not dest.is_relative_to(tmp_path)
        created.append(dest)
        dest.write_text(report)
        return 1, _report("AssertionError: from stdout"), "config loaded", False

    monkeypatch.setattr(run_eval, "run_cmd", vitest)
    rc, out, _, timeout = run_eval._run_vitest([SPEC], cwd=tmp_path, env={}, timeout=123)
    assert rc == 1 and not timeout and out == report
    assert created and not created[0].exists()


SOURCE = """yield ctx.on('tools/result', (execution, result) => {
    const id = execution.id
    const owner = this.owners.get(id)
    if (!owner) return
    if (result.isError) this.stop(owner)
    trace(result)
})
yield ctx.on('session/event', (session, event) => {
    if (event.data.reason.kind === 'aborted' || event.data.reason.kind === 'error') this.stop(owner)
})
"""
CLAIM = "tools/result stops the owner if result.isError"


@pytest.mark.parametrize(("loc", "text", "expected"), [
    ("1-7", CLAIM, True),
    ("1-4", CLAIM, False),
    ("1-10", CLAIM, False),
    ("1-99", CLAIM, False),
    ("5", CLAIM + "; it never blocks the next turn", True),
    ("5", CLAIM + ", even if the batch retries", True),
    ("5", "tools/result never stops the owner if result.isError", False),
    ("5", "tools/result stops the owner even if result.isError is false", False),
    ("5", CLAIM + "; actually it never stops the owner", False),
])
def test_guard_evidence_must_identify_one_handler(loc, text, expected):
    claim = f"[held-inputs.ts:{loc}] {text}."
    assert run_eval._guard_coverage(claim, SOURCE)["tools_result"] is expected
