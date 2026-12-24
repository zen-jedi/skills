"""Unit tests for the F11 `conformance` command family: record, show, preregister, adjudicate."""

from __future__ import annotations

import hashlib
import json
import subprocess
import subprocess as sp
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo

Runner = Callable[..., subprocess.CompletedProcess[str]]  # noqa: F821 guard not needed; imported above

LIMITS = {"timeout_seconds": 300, "max_output_tokens": 32768, "temperature": 0.7, "context_tokens": 262144}
VERSIONS = {
    "host_version": "2.1.335",
    "backend_version": "0.11",
    "profile_version": "v1",
    "model": "glm-5.3",
    "model_version": "glm-5.3",
    "limits": LIMITS,
}
ATTEMPTS = [
    {"attempt": 1, "seeded": 4, "hits": 3, "invalid_rows": 1, "claimed": ["d1", "d2", "d3"],
     "confirmed": ["d1", "d2", "d3"], "output": "corpus/attempt-1.out"},
    {"attempt": 2, "seeded": 4, "hits": 2, "invalid_rows": 0, "claimed": ["d1", "d2"],
     "confirmed": ["d1", "d2"], "output": "corpus/attempt-2.out"},
]


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={
        "README.md": "# r\n",
        "corpus/benign-01.py": "x = 1\n",
        "corpus/benign-02.py": "y = 2\n",
        "corpus/attempt-1.out": "attempt one\n",
        "corpus/attempt-2.out": "attempt two\n",
    })


def _lcb(run_lcb: Runner, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "conformance", *args)
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    return res.returncode, (json.loads(lines[-1]) if lines else {})


def _write(tmp_path: Path, name: str, doc: Any) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _cells_doc(*, metrics: dict | None = None, attempts: int = 2,
               corpus: list[dict] | None = None, cell: dict | None = None) -> dict[str, Any]:
    return {"cells": [{
        "cell": cell or {"host": "claude", "backend": "bwrap", "profile": "cli-json-v1"},
        **VERSIONS,
        "mode": "live",
        "expected_attempts": attempts,
        "corpus": corpus or [{"path": "corpus/benign-01.py"}, {"path": "corpus/benign-02.py"}],
        "metrics": metrics or {"recall": {"threshold": 0.5}},
    }]}


def _observation_doc(*, state: str = "live", attempts: list[dict] | None = None,
                     reason: str | None = None) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "cell": {"host": "claude", "backend": "bwrap", "profile": "cli-json-v1"},
        "state": state,
        **VERSIONS,
        "attempts": attempts if attempts is not None else ATTEMPTS,
        "artifacts": ["corpus/benign-01.py"],
    }
    if reason:
        doc["reason"] = reason
    return doc


def _preregister(run_lcb: Runner, repo: Path, tmp_path: Path, name: str = "prereg.json",
                 **kwargs) -> tuple[dict[str, Any], Path]:
    cells = _write(tmp_path, f"cells-{name}", _cells_doc(**kwargs))
    out = tmp_path / name
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells", str(cells), "--output", str(out))
    assert (rc, payload.get("ok")) == (0, True), payload
    return json.loads(out.read_text(encoding="utf-8")), out


def _record(run_lcb: Runner, repo: Path, tmp_path: Path, name: str = "row.json", *,
            preregistration: Path | None = None, observation: dict | None = None) -> tuple[dict[str, Any], Path]:
    obs = _write(tmp_path, f"obs-{name}", observation or _observation_doc())
    out = tmp_path / name
    args = ["record", "--observation", str(obs), "--output", str(out)]
    if preregistration is not None:
        args += ["--preregistration", str(preregistration)]
    rc, payload = _lcb(run_lcb, repo, *args)
    assert (rc, payload.get("ok")) == (0, True), payload
    return json.loads(out.read_text(encoding="utf-8")), out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(repo: Path, *args: str) -> str:
    return sp.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


# --- record ---------------------------------------------------------------------------------------------------------


def test_record_binds_sha_literal_tree_oid_and_actual_file_digests(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    row, _ = _record(run_lcb, repo, tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    tree = _git(repo, "rev-parse", "HEAD^{tree}")
    assert row["identity"]["sha"] == sha
    assert row["identity"]["tree"] == tree  # the literal Git tree object, not a working-state hash
    assert row["identity"]["mode"] == "live"
    assert row["attempts"][0]["output_digest"] == _sha(repo / "corpus" / "attempt-1.out")
    assert row["artifact_digests"]["corpus/benign-01.py"] == _sha(repo / "corpus" / "benign-01.py")
    assert row["qualified"] is False


def test_record_rejects_unknown_inventory_names(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    doc = _observation_doc()
    doc["cell"]["host"] = "totally-new-host"
    obs = _write(tmp_path, "obs.json", doc)
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs),
                       "--output", str(tmp_path / "out.json"))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload


def test_record_refuses_output_inside_source_tree(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    obs = _write(tmp_path, "obs.json", _observation_doc())
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs),
                       "--output", str(repo / "scripts" / "row.json"))
    assert (rc, payload["code"]) == (2, "invalid_output_path"), payload


def test_record_refuses_untrusted_paths(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    for bad in ("../outside.json", "/etc/passwd", "corpus/../../x", "corpus/."):
        doc = _observation_doc()
        doc["artifacts"] = [bad]
        obs = _write(tmp_path, "obs.json", doc)
        rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs),
                           "--output", str(tmp_path / "out.json"))
        assert rc == 2, (bad, payload)


def test_record_is_idempotent_and_never_overwrites(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    row_path = tmp_path / "row.json"
    _record(run_lcb, repo, tmp_path)
    before = row_path.read_bytes()
    _record(run_lcb, repo, tmp_path)  # same identity: idempotent
    assert row_path.read_bytes() == before
    (repo / "corpus" / "attempt-1.out").write_text("different\n")
    obs = _write(tmp_path, "obs2.json", _observation_doc())
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs), "--output", str(row_path))
    assert (rc, payload["code"]) == (3, "immutable_evidence"), payload
    assert row_path.read_bytes() == before


@pytest.mark.parametrize("suffix", [b"\r\n", b"\xff", b"\n "], ids=["crlf", "binary", "extra-byte"])
def test_record_requires_byte_identical_evidence(tmp_path: Path, run_lcb: Runner, suffix: bytes) -> None:
    repo = _repo(tmp_path)
    _, output = _record(run_lcb, repo, tmp_path)
    original = output.read_bytes()
    assert original.endswith(b"\n") and not original.endswith(b"\r\n")
    different = original[:-1] + suffix
    output.write_bytes(different)

    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(tmp_path / "obs-row.json"),
                       "--output", str(output))
    assert (rc, payload.get("code")) == (3, "immutable_evidence"), payload
    assert output.read_bytes() == different


def test_evidence_sync_failure_removes_staging_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import conformance

    def fail_sync(fd: int) -> None:
        raise OSError("failed to sync evidence")

    monkeypatch.setattr(conformance.os, "fsync", fail_sync)
    with pytest.raises(OSError, match="failed to sync evidence"):
        conformance._atomic_write(tmp_path / "row.json", {"state": "live"})
    assert not list(tmp_path.iterdir())


def test_record_rejects_bool_counts_overclaims_and_missing_reasons(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    cases = [
        ({"attempt": 1, "seeded": 4, "hits": 1, "invalid_rows": True, "claimed": [], "confirmed": []},
         "invalid_counts"),
        ({"attempt": 1, "seeded": 4, "hits": 5, "invalid_rows": 0, "claimed": [], "confirmed": []},
         "overclaimed_hits"),
        ({"attempt": 1, "seeded": 4, "hits": 2, "invalid_rows": 0, "claimed": ["d1"], "confirmed": ["d1", "d2"]},
         "overclaimed_hits"),
    ]
    for i, (bad, code) in enumerate(cases):
        rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                           str(_write(tmp_path, f"obs{i}.json", _observation_doc(attempts=[bad]))),
                           "--output", str(tmp_path / f"out{i}.json"))
        assert (rc, payload["code"]) == (2, code), payload
    # unavailable must carry zero attempts (no invented seeded counts) and a reason
    obs = _write(tmp_path, "obsu.json", _observation_doc(state="unavailable", attempts=[
        {"attempt": 1, "seeded": 4, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": []}]))
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs), "--output", str(tmp_path / "u.json"))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload
    row, _ = _record(run_lcb, repo, tmp_path, "ur.json", observation=_observation_doc(
        state="unavailable", reason="blocked model gate", attempts=[]))
    assert (row["state"], row["reason"], row["attempts"]) == ("unavailable", "blocked model gate", [])


# --- record --preregistration (qualified rows) ----------------------------------------------------------------------


def test_qualified_record_binds_registration_corpus_and_mode(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path)
    row, _ = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    assert row["qualified"] is True
    assert row["registration_digest"] == prereg["registration_digest"]
    assert row["corpus_digests"] == {
        "corpus/benign-01.py": _sha(repo / "corpus" / "benign-01.py"),
        "corpus/benign-02.py": _sha(repo / "corpus" / "benign-02.py"),
    }
    assert row["attempts"][0]["output_digest"] == _sha(repo / "corpus" / "attempt-1.out")


def test_qualified_record_refuses_sha_tree_and_corpus_drift(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path)
    # record the row first, then move HEAD: the preregistration now binds another commit
    _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    (repo / "corpus" / "benign-01.py").write_text("changed\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "drift")
    obs = _write(tmp_path, "obs-d.json", _observation_doc())
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs), "--output", str(tmp_path / "d.json"),
                       "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload
    # a changed corpus at the same commit cannot be called observed
    repo2 = _repo(tmp_path / "second")
    _, prereg2 = _preregister(run_lcb, repo2, tmp_path / "second")
    (repo2 / "corpus" / "benign-01.py").write_text("mutated\n")
    rc, payload = _lcb(run_lcb, repo2, "record", "--observation",
                       str(_write(tmp_path / "second", "obs.json", _observation_doc())),
                       "--output", str(tmp_path / "second" / "r.json"), "--preregistration", str(prereg2))
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload


def test_qualified_record_requires_output_artifacts_and_measured_mode(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path)
    no_output = [{k: v for k, v in a.items() if k != "output"} for a in ATTEMPTS]
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-n.json", _observation_doc(attempts=no_output))),
                       "--output", str(tmp_path / "n.json"), "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (2, "invalid_counts"), payload
    # an `unavailable` row (reason, zero attempts) records as the unmeasured bound state (frozen
    # phase-13 record table); carrying attempts alongside `unavailable` under a preregistration
    # bound to a measured mode is data for another mode and is refused identity_mismatch
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-u.json", _observation_doc(state="unavailable", reason="blocked",
                                                                          attempts=[]))),
                       "--output", str(tmp_path / "u.json"), "--preregistration", str(prereg_path))
    assert rc == 0 and payload["ok"] is True, payload
    unmeasured = json.loads((tmp_path / "u.json").read_text(encoding="utf-8"))
    assert (unmeasured["state"], unmeasured["reason"], unmeasured["attempts"]) == (
        "unavailable", "blocked", [])
    # data for the other measured mode is refused on ingestion, not silently re-labeled
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-h.json", _observation_doc(state="hermetic"))),
                       "--output", str(tmp_path / "h.json"), "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload


def test_preregistration_with_uncovered_cell_is_refused(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path)
    doc = _observation_doc()
    doc["cell"] = {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(_write(tmp_path, "o.json", doc)),
                       "--output", str(tmp_path / "r.json"), "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload


# --- show -----------------------------------------------------------------------------------------------------------


def test_show_reports_states_read_only(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, row_path = _record(run_lcb, repo, tmp_path)
    before = row_path.read_bytes()
    rc, payload = _lcb(run_lcb, repo, "show", "--input", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    assert payload["cells"] == [{"cell": "claude-bwrap-cli-json-v1", "state": "live", "qualified": False}]
    assert payload["states"] == ["live", "hermetic", "unavailable"]
    assert row_path.read_bytes() == before


# --- preregister ----------------------------------------------------------------------------------------------------


def test_registration_digest_is_order_and_date_independent(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    first, _ = _preregister(run_lcb, repo, tmp_path, "p1.json")
    doc = _cells_doc()
    doc["cells"][0]["corpus"].reverse()
    out = tmp_path / "p2.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-rev.json", doc)), "--output", str(out))
    assert rc == 0, payload
    assert json.loads(out.read_text())["registration_digest"] == first["registration_digest"]
    other, _ = _preregister(run_lcb, repo, tmp_path, "p3.json", metrics={"recall": {"threshold": 0.9}})
    assert other["registration_digest"] != first["registration_digest"]


def test_two_preregistrations_same_host_different_content_are_not_interchangeable(
        tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    loose, loose_path = _preregister(run_lcb, repo, tmp_path, "loose.json",
                                     metrics={"recall": {"threshold": 0.1}})
    strict, _ = _preregister(run_lcb, repo, tmp_path, "strict.json",
                             metrics={"recall": {"threshold": 0.99}})
    other_corpus, _ = _preregister(run_lcb, repo, tmp_path, "corpus.json",
                                   corpus=[{"path": "corpus/benign-01.py"}])
    assert len({loose["registration_digest"], strict["registration_digest"],
                other_corpus["registration_digest"]}) == 3
    # a row qualified against the loose preregistration does not satisfy the strict one
    _, row_path = _record(run_lcb, repo, tmp_path, "loose-row.json", preregistration=loose_path)
    strict_path = tmp_path / "strict.json"
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(strict_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "identity_drift"), payload
    assert "registration_digest" in payload["details"]["fields"]


def test_preregister_rejects_missing_corpus_attempts_and_bad_thresholds(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = _cells_doc()["cells"][0]
    cases = {
        "no corpus": {**base, "corpus": []},
        "no attempts": {**base, "expected_attempts": 0},
        "bool threshold": {**base, "metrics": {"recall": {"threshold": True}}},
        "missing corpus file": {**base, "corpus": [{"path": "corpus/missing.py"}]},
        "outside corpus file": {**base, "corpus": [{"path": "../outside.py"}]},
    }
    for name, cell in cases.items():
        rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                           str(_write(tmp_path, "cells-bad.json", {"cells": [cell]})),
                           "--output", str(tmp_path / "p.json"))
        assert (rc, payload["code"]) == (2, "invalid_preregistration"), (name, payload)


# --- adjudicate -----------------------------------------------------------------------------------------------------


def test_adjudicate_reports_counts_variability_and_passes_thresholds(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, metrics={"recall": {"threshold": 0.5}})
    _, row_path = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert (cell["numerator"], cell["denominator"]) == (5, 8)
    assert (cell["attempts"], cell["expected_attempts"]) == (2, 2)
    assert cell["gate_verdict"] is True and cell["failures"] == []
    assert cell["variation"]["per_attempt_recall"] == [0.75, 0.5]
    assert cell["variation"]["recall_spread"] == 0.25
    assert cell["scores"]["recall"] == 0.625
    assert cell["registration_digest"] == prereg["registration_digest"]


def test_adjudicate_threshold_failure_exits_four(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, metrics={"recall": {"threshold": 0.99}})
    _, row_path = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert "claude-bwrap-cli-json-v1" in payload["details"]["cells"], payload


def test_adjudicate_per_cell_verdict_survives_another_cells_failed_threshold(
        tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    # two cells in one preregistration: one passes, one fails its threshold
    cells = {"cells": [
        {**_cells_doc()["cells"][0]},
        {**_cells_doc()["cells"][0],
         "cell": {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}},
    ]}
    # different metrics per cell: claude passes (0.625 >= 0.5), gemini fails (0.625 < 0.99)
    cells["cells"][0]["metrics"] = {"recall": {"threshold": 0.5}}
    cells["cells"][1]["metrics"] = {"recall": {"threshold": 0.99}}
    (repo / "corpus" / "gemini-1.out").write_text("gemini one\n")
    (repo / "corpus" / "gemini-2.out").write_text("gemini two\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "gemini outputs")
    prereg_path = tmp_path / "two.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-two.json", cells)), "--output", str(prereg_path))
    assert rc == 0, payload
    _, row1 = _record(run_lcb, repo, tmp_path, "claude.json", preregistration=prereg_path)
    doc = _observation_doc()
    doc["cell"] = {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}
    doc["attempts"] = [{**ATTEMPTS[0], "output": "corpus/gemini-1.out"},
                       {**ATTEMPTS[1], "output": "corpus/gemini-2.out"}]
    _, row2 = _record(run_lcb, repo, tmp_path, "gemini.json", preregistration=prereg_path, observation=doc)
    report_path = tmp_path / "report.json"
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row1), str(row2), "--output", str(report_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    report = json.loads(report_path.read_text(encoding="utf-8"))
    verdicts = {c["cell"]: c["gate_verdict"] for c in report["cells"]}
    assert verdicts["claude-bwrap-cli-json-v1"] is True  # independent of the other cell
    assert verdicts["gemini-none-http-sqlite-v1"] is False  # measured, below its threshold
    assert report["ok"] is False
    assert payload["details"]["cells"] == ["gemini-none-http-sqlite-v1"]


def test_adjudicate_refuses_missing_attempts_and_duplicate_attempt_numbers(
        tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, attempts=3)
    _, row_path = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)  # 2 of 3
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "insufficient_attempts"), payload
    cell = payload["cells"][0]
    assert (cell["attempt_gaps"], cell["gate_verdict"], cell["measured"]) == ([3], None, False)
    # duplicate attempt numbers across two records for the same cell
    second, row2 = _record(run_lcb, repo, tmp_path, "row2.json", preregistration=prereg_path)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path), str(row2))
    assert (rc, payload["code"]) == (3, "cross_cell_reuse"), payload


def test_adjudicate_refuses_unavailable_and_unqualified_evidence(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path)
    # unbound observation: readable via show, cannot qualify
    row, row_path = _record(run_lcb, repo, tmp_path)  # no --preregistration
    assert row["qualified"] is False
    rc, payload = _lcb(run_lcb, repo, "show", "--input", str(row_path))
    assert rc == 0 and payload["cells"][0]["qualified"] is False, payload
    # an unbound observation cannot qualify: its missing registration binding is identity drift
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "identity_drift"), payload
    assert "registration_digest" in payload["details"]["fields"]
    # an `unavailable` row records as the unmeasured bound state (frozen phase-13): it never
    # yields a verdict and never carries counts; the cell reports gate_verdict null, not a failure
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-u.json", _observation_doc(
                           state="unavailable", reason="blocked model gate", attempts=[]))),
                       "--output", str(tmp_path / "urow.json"), "--preregistration", str(prereg_path))
    assert rc == 0 and payload["ok"] is True, payload
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(tmp_path / "urow.json"))
    cell = payload["cells"][0]
    # the recorded unmeasured bound state is a complete outcome: no refusal, no verdict, ok stays
    # true only because no other covered cell lacks evidence and no gate failed
    assert rc == 0 and cell["gate_verdict"] is None and cell["measured"] is False, payload
    assert cell["failures"] == ["unavailable_run"]


def test_adjudicate_refuses_missing_run_and_extra_cells(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path)
    doc = _observation_doc()
    doc["cell"] = {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}
    _, other = _record(run_lcb, repo, tmp_path, "other.json", observation=doc)
    # a record naming a cell outside the preregistration is refused, not ignored
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(other))
    assert (rc, payload["code"]) == (3, "identity_drift"), payload
    assert payload["details"]["cells"] == ["gemini-none-http-sqlite-v1"]
    # a covered cell with no record at all is reported unmeasured with its gaps, exit 3, one JSON object
    missing = tmp_path / "does-not-exist.json"
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(missing))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload
    no_record = tmp_path / "no-record-dir"
    no_record.mkdir()
    two_cells = {"cells": [_cells_doc()["cells"][0],
                           {**_cells_doc()["cells"][0],
                            "cell": {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}}]}
    only = tmp_path / "only-claude.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-two.json", two_cells)), "--output", str(only))
    assert rc == 0, payload
    _, claude_row = _record(run_lcb, repo, tmp_path, "claude-only.json", preregistration=only)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(only),
                       "--records", str(claude_row))
    # a covered cell with no recorded run refuses as missing_run_inference (frozen phase-13)
    assert (rc, payload["code"]) == (3, "missing_run_inference"), payload
    cells = {c["cell"]: c for c in payload["cells"]}
    # the good cell keeps its own true verdict; the missing one is unmeasured, not a failure
    assert cells["claude-bwrap-cli-json-v1"]["gate_verdict"] is True
    assert cells["gemini-none-http-sqlite-v1"]["gate_verdict"] is None
    assert cells["gemini-none-http-sqlite-v1"]["failures"] == ["missing_run_inference"]
    assert cells["gemini-none-http-sqlite-v1"]["attempt_gaps"] == [1, 2]
    assert cells["gemini-none-http-sqlite-v1"]["attempts"] == 0


def test_adjudicate_refuses_reused_output_bytes(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path)
    attempts = [dict(ATTEMPTS[0]), dict(ATTEMPTS[1])]
    attempts[1]["output"] = "corpus/attempt-1.out"  # the same bytes counted twice
    # the same bytes counted twice is refused at record time (invalid_counts), so it can never
    # reach adjudication; two distinct rows for the same cell reusing one output are cross_cell_reuse
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-reuse.json", _observation_doc(attempts=attempts))),
                       "--output", str(tmp_path / "reuse.json"), "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (2, "invalid_counts"), payload
    _, row_path = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    doc = _observation_doc()
    (repo / "corpus" / "attempt-3.out").write_text("attempt three\n")
    doc["attempts"] = [{**ATTEMPTS[0]}, {**ATTEMPTS[1], "output": "corpus/attempt-3.out",
                                            "attempt": 3, "hits": 2, "claimed": ["d1"], "confirmed": ["d1"]}]
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-reuse2.json", doc)),
                       "--output", str(tmp_path / "reuse2.json"), "--preregistration", str(prereg_path))
    assert rc == 0, payload
    row2_path = tmp_path / "reuse2.json"
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path), str(row2_path))
    assert (rc, payload["code"]) == (3, "cross_cell_reuse"), payload


def test_adjudicate_refuses_identity_drift_and_tampered_digest(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, row_path = _record(run_lcb, repo, tmp_path)  # unbound, for the digest test only
    (repo / "corpus" / "benign-01.py").write_text("x = 3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "drift")
    _, prereg_path = _preregister(run_lcb, repo, tmp_path)  # binds the new SHA
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "identity_drift"), payload
    tampered = json.loads(prereg_path.read_text())
    tampered["cells"][0]["metrics"]["recall"]["threshold"] = 0.01
    tampered_path = _write(tmp_path, "tampered.json", tampered)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(tampered_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "preregistration_digest_mismatch"), payload


def test_adjudicate_writes_report_via_repo_relative_output(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path)
    _, row_path = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    out = tmp_path / "report.json"
    res = run_lcb("--repo", str(repo), "conformance", "adjudicate", "--preregistration", str(prereg_path),
                  "--records", str(row_path), "--output", str(out))
    assert res.returncode == 0, res.stdout
    report = json.loads(out.read_text())
    assert report["ok"] is True and report["cells"][0]["gate_verdict"] is True


# --- corrected scoring contract: tri-state, unavailable cells, controls, freehand, malformed input ----


def test_unavailable_cell_is_reported_not_fatal_and_keeps_other_cells_true(
        tmp_path: Path, run_lcb: Runner) -> None:
    """An unavailable cell stays in the report with its reason and zero attempts; a good measured cell
    in the same invocation keeps its own true verdict (no contamination, no global pass)."""
    repo = _repo(tmp_path)
    cells = {"cells": [
        _cells_doc()["cells"][0],
        {**_cells_doc()["cells"][0], "cell": {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}},
    ]}
    prereg_path = tmp_path / "two.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-two.json", cells)), "--output", str(prereg_path))
    assert rc == 0, payload
    _, good = _record(run_lcb, repo, tmp_path, "good.json", preregistration=prereg_path)
    blocked = _observation_doc(state="unavailable", reason="blocked model gate", attempts=[])
    blocked["cell"] = {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}
    unbound = _record(run_lcb, repo, tmp_path, "blocked.json", observation=blocked)[1]
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(good), str(unbound))
    assert (rc, payload["code"]) == (3, "insufficient_attempts"), payload
    cells_out = {c["cell"]: c for c in payload["cells"]}
    assert cells_out["claude-bwrap-cli-json-v1"]["gate_verdict"] is True  # survives the other cell
    gemini = cells_out["gemini-none-http-sqlite-v1"]
    assert (gemini["gate_verdict"], gemini["measured"], gemini["attempts"]) == (None, False, 0)
    # unqualified is expected: an unavailable row never carries a preregistration binding; the cell
    # still reports only its own failures and never contaminates the passing cell
    assert gemini["failures"] == ["unavailable_run", "unqualified_observation", "insufficient_attempts"]
    assert payload["ok"] is False


def test_recall_only_cell_with_undefined_precision_still_passes(tmp_path: Path, run_lcb: Runner) -> None:
    """A cell that preregistered only recall and produced no confirmed claims is not failed by an
    unrequested, undefined precision."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, metrics={"recall": {"threshold": 0.5}})
    doc = _observation_doc()
    doc["attempts"] = [
        {"attempt": 1, "seeded": 4, "hits": 3, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/attempt-1.out"},
        {"attempt": 2, "seeded": 4, "hits": 3, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/attempt-2.out"},
    ]
    _, row_path = _record(run_lcb, repo, tmp_path, "recall-only.json", preregistration=prereg_path,
                          observation=doc)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is True and cell["failures"] == []
    assert "precision" not in cell["scores"]


def test_controls_are_scored_separately_from_the_defect_rate(tmp_path: Path, run_lcb: Runner) -> None:
    """Observed controls feed control_quality only; they never enter the recall numerator."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path,
                                  metrics={"recall": {"threshold": 0.5}, "control_quality": {"threshold": 0.5}})
    doc = _observation_doc()
    doc["attempts"] = [
        {**ATTEMPTS[0], "controls_total": 3, "controls_ok": 1},
        {**ATTEMPTS[1], "controls_total": 3, "controls_ok": 3},
    ]
    _, row_path = _record(run_lcb, repo, tmp_path, "controls.json", preregistration=prereg_path,
                          observation=doc)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert (cell["numerator"], cell["denominator"]) == (5, 8)  # unchanged by controls
    assert (cell["controls_total"], cell["controls_ok"]) == (6, 4)
    assert cell["scores"]["control_quality"] == 4 / 6
    assert cell["gate_verdict"] is True


def test_preregistration_refuses_unsupported_and_nonfinite_metrics(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = _cells_doc()["cells"][0]
    for name, cell in {
        "unsupported metric": {**base, "metrics": {"f1": {"threshold": 0.5}}},
        "nan threshold": {**base, "metrics": {"recall": {"threshold": float("nan")}}},
        "bool threshold": {**base, "metrics": {"control_quality": {"threshold": True}}},
    }.items():
        rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                           str(_write(tmp_path, f"cells-{name}.json", {"cells": [cell]})),
                           "--output", str(tmp_path / f"p-{name}.json"))
        assert (rc, payload["code"]) == (2, {"unsupported metric": "unsupported_metric",
                                             "nan threshold": "invalid_preregistration",
                                             "bool threshold": "invalid_preregistration"}[name]), (name, payload)


def test_hermetic_preregistration_accepts_only_hermetic_rows(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    doc = _cells_doc()
    doc["cells"][0]["mode"] = "hermetic"
    prereg_path = tmp_path / "hermetic.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-herm.json", doc)), "--output", str(prereg_path))
    assert rc == 0, payload
    _, row = _record(run_lcb, repo, tmp_path, "herm-row.json", preregistration=prereg_path,
                     observation=_observation_doc(state="hermetic"))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path), "--records", str(row))
    assert rc == 0 and payload["cells"][0]["gate_verdict"] is True, payload
    # live data for a hermetic cell is refused on ingestion, not relabeled
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-live.json", _observation_doc(state="live"))),
                       "--output", str(tmp_path / "live-row.json"), "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload


def test_freehand_host_identity_without_interactive_policy_claim(tmp_path: Path, run_lcb: Runner) -> None:
    """`freehand` is a genuine runner identity for evidence; recording it claims nothing about
    interactive policy support (that stays pack.py's separate verification surface)."""
    repo = _repo(tmp_path)
    doc = _observation_doc()
    doc["cell"] = {"host": "freehand", "backend": "none", "profile": "cli-json-v1"}
    row, row_path = _record(run_lcb, repo, tmp_path, "freehand.json", observation=doc)
    assert row["cell"]["host"] == "freehand"
    rc, payload = _lcb(run_lcb, repo, "show", "--input", str(row_path))
    assert payload["cells"] == [{"cell": "freehand-none-cli-json-v1", "state": "live", "qualified": False}]
    # and it is not a pack target with a policy-support implication
    rc, payload = run_lcb("--repo", str(repo), "pack", "--target", "freehand"), None
    assert rc.returncode == 2, rc.stdout  # not a shipped pack target at all


def test_malformed_inputs_fail_without_traceback(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    for args in (("record", "--observation", str(bad), "--output", str(tmp_path / "o.json")),
                 ("preregister", "--cells", str(bad), "--output", str(tmp_path / "p.json")),
                 ("show", "--input", str(bad)),
                 ("adjudicate", "--preregistration", str(bad), "--records", str(bad))):
        res = run_lcb("--repo", str(repo), "conformance", *args)
        assert res.returncode == 2, (args, res.stdout, res.stderr)
        payload = json.loads(res.stdout.strip().splitlines()[-1])
        assert payload["code"] in ("invalid_observation", "invalid_preregistration", "invalid_conformance_row")
        assert "Traceback" not in res.stderr, res.stderr


def test_adjudicate_emits_exactly_one_json_result(tmp_path: Path, run_lcb: Runner) -> None:
    """Exit 4 (measured gate failure) still prints exactly one machine-readable JSON object."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, metrics={"recall": {"threshold": 0.99}})
    _, row_path = _record(run_lcb, repo, tmp_path, preregistration=prereg_path)
    res = run_lcb("--repo", str(repo), "conformance", "adjudicate", "--preregistration", str(prereg_path),
                  "--records", str(row_path))
    assert res.returncode == 4, res.stdout
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, lines
    payload = json.loads(lines[0])
    assert payload["ok"] is False and payload["cells"][0]["gate_verdict"] is False


def test_incomplete_cell_reports_measured_zero_distinct_from_missing_evidence(tmp_path: Path, run_lcb: Runner) -> None:
    """Partial evidence keeps the same report shape in both comparisons: a measured zero on the
    available attempts is reported as 0, not None; only entirely missing evidence (no attempt
    rows) keeps the null of true absence."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, "partial.json")
    zero_hits = [{**ATTEMPTS[0], "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": []}]
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-z.json", _observation_doc(attempts=zero_hits))),
                       "--output", str(tmp_path / "z.json"), "--preregistration", str(prereg_path))
    assert rc == 0, payload
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(tmp_path / "z.json"))
    assert (rc, payload["code"]) == (3, "insufficient_attempts"), payload
    cell = payload["cells"][0]
    assert cell["measured"] is False and cell["gate_verdict"] is None
    assert (cell["numerator"], cell["denominator"]) == (0, 4)  # measured zero, not absence
    # true absence: an unavailable row contributes no attempt rows at all
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-u.json", _observation_doc(
                           state="unavailable", reason="blocked", attempts=[]))),
                       "--output", str(tmp_path / "u.json"), "--preregistration", str(prereg_path))
    assert rc == 0, payload
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(tmp_path / "u.json"))
    cell = payload["cells"][0]
    assert "numerator" not in cell and "denominator" not in cell  # entirely missing evidence


# --- frozen phase-12/13 corrections: precedence, bound unmeasured state, control-only attempts ----


def test_incomplete_evidence_takes_precedence_over_a_measured_failure(tmp_path: Path, run_lcb: Runner) -> None:
    """Exit 3 (insufficient_attempts) when any covered cell lacks complete measured evidence, even
    when another cell also measured below its threshold (frozen phase-13 precedence rule)."""
    repo = _repo(tmp_path)
    cells = {"cells": [
        _cells_doc()["cells"][0],
        {**_cells_doc()["cells"][0], "cell": {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}},
    ]}
    cells["cells"][0]["metrics"] = {"recall": {"threshold": 0.5}}       # passes at 0.625
    cells["cells"][1]["metrics"] = {"recall": {"threshold": 0.99}}      # measured failure
    (repo / "corpus" / "gemini-1.out").write_text("g1\n")
    (repo / "corpus" / "gemini-2.out").write_text("g2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "gemini outputs")
    prereg_path = tmp_path / "two.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-two.json", cells)), "--output", str(prereg_path))
    assert rc == 0, payload
    # the claude cell is missing its second attempt: incomplete evidence
    partial = [ATTEMPTS[0]]
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-partial.json", _observation_doc(attempts=partial))),
                       "--output", str(tmp_path / "partial.json"), "--preregistration", str(prereg_path))
    assert rc == 0, payload
    doc = _observation_doc()
    doc["cell"] = {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}
    doc["attempts"] = [{**ATTEMPTS[0], "output": "corpus/gemini-1.out"},
                       {**ATTEMPTS[1], "output": "corpus/gemini-2.out"}]
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-gemini.json", doc)),
                       "--output", str(tmp_path / "gemini.json"), "--preregistration", str(prereg_path))
    assert rc == 0, payload
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(tmp_path / "partial.json"), str(tmp_path / "gemini.json"))
    # NOT exit 4: the incomplete cell forces exit 3 while the measured failure stays visible
    assert (rc, payload["code"]) == (3, "insufficient_attempts"), payload
    assert payload["details"]["cells"] == ["claude-bwrap-cli-json-v1"]
    assert payload["details"]["missing"] == [2], payload["details"]
    verdicts = {c["cell"]: c["gate_verdict"] for c in payload["cells"]}
    assert verdicts["claude-bwrap-cli-json-v1"] is None
    assert verdicts["gemini-none-http-sqlite-v1"] is False  # its own measured outcome retained


def test_missing_run_is_reported_as_missing_run_inference(tmp_path: Path, run_lcb: Runner) -> None:
    """A covered cell with no recorded run refuses as exit 3 missing_run_inference (frozen
    phase-13 refusal code), with the report still emitted and no fabricated verdict."""
    repo = _repo(tmp_path)
    cells = {"cells": [
        _cells_doc()["cells"][0],
        {**_cells_doc()["cells"][0], "cell": {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}},
    ]}
    prereg_path = tmp_path / "two.json"
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "cells-two.json", cells)), "--output", str(prereg_path))
    assert rc == 0, payload
    _, claude_row = _record(run_lcb, repo, tmp_path, "claude.json", preregistration=prereg_path)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(claude_row))
    assert (rc, payload["code"]) == (3, "missing_run_inference"), payload
    assert payload["details"]["cells"] == ["gemini-none-http-sqlite-v1"]
    assert payload["details"]["missing"] == [1, 2], payload["details"]


def test_control_only_attempt_is_observed_without_a_recall_denominator(tmp_path: Path, run_lcb: Runner) -> None:
    """A correctly recorded control-only attempt has seeded 0 and reports as observed; a cell whose
    every attempt seeds zero refuses as typed zero_denominator (never fabricated counts)."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, "ctrl.json",
                                  metrics={"recall": {"threshold": 0.5}, "control_quality": {"threshold": 0.5}})
    control_only = [
        {"attempt": 1, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/attempt-1.out", "controls_total": 2, "controls_ok": 2},
        {"attempt": 2, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/attempt-2.out", "controls_total": 2, "controls_ok": 2},
    ]
    row, row_path = _record(run_lcb, repo, tmp_path, "ctrl-row.json", preregistration=prereg_path,
                            observation=_observation_doc(attempts=control_only))
    assert [(a["seeded"], a["hits"], a["controls_ok"]) for a in row["attempts"]] == [(0, 0, 2), (0, 0, 2)]
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (2, "zero_denominator"), payload
    # a mixed cell scores only its defined attempts; the control-only attempt is null, not 0
    mixed = [dict(ATTEMPTS[0], controls_total=2, controls_ok=2), dict(control_only[1])]
    _, mixed_row = _record(run_lcb, repo, tmp_path, "mixed.json", preregistration=prereg_path,
                           observation=_observation_doc(attempts=mixed))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(mixed_row))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert (cell["numerator"], cell["denominator"]) == (3, 4)  # only the defined attempt counts
    assert cell["variation"]["per_attempt_recall"] == [0.75, None]  # undefined stays null, not 0
    assert cell["scores"]["control_quality"] == 1.0 and cell["gate_verdict"] is True


def test_registered_metric_without_data_is_reported_not_crashed(tmp_path: Path, run_lcb: Runner) -> None:
    """A preregistered metric with no supporting data reports value/met null and a named failure;
    no KeyError, no traceback, no silently passed or failed gate."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, "nodata.json",
                                  metrics={"precision": {"threshold": 0.5}, "control_quality": {"threshold": 0.5}})
    no_data = [
        {"attempt": 1, "seeded": 4, "hits": 3, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/attempt-1.out"},
        {"attempt": 2, "seeded": 4, "hits": 3, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/attempt-2.out"},
    ]
    _, row_path = _record(run_lcb, repo, tmp_path, "nodata-row.json", preregistration=prereg_path,
                          observation=_observation_doc(attempts=no_data))
    res = run_lcb("--repo", str(repo), "conformance", "adjudicate", "--preregistration", str(prereg_path),
                  "--records", str(row_path))
    assert res.returncode == 4, (res.stdout, res.stderr)
    assert "Traceback" not in res.stderr, res.stderr
    payload = json.loads(res.stdout.strip().splitlines()[-1])
    cell = payload["cells"][0]
    assert cell["gates"]["control_quality"] == {"value": None, "threshold": 0.5, "met": None}
    assert cell["gates"]["precision"] == {"value": None, "threshold": 0.5, "met": None}
    assert "metric_not_measured:control_quality" in cell["failures"]
    assert "metric_not_measured:precision" in cell["failures"]
    assert cell["gate_verdict"] is False


def test_explicit_zero_control_score_stays_zero_not_null(tmp_path: Path, run_lcb: Runner) -> None:
    """Observed controls scoring 0 keep the explicit 0.0 (met false); only absent data is null."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, "zero.json",
                                  metrics={"recall": {"threshold": 0.5}, "control_quality": {"threshold": 0.5}})
    zero_controls = [dict(ATTEMPTS[0], controls_total=2, controls_ok=0),
                     dict(ATTEMPTS[1], controls_total=2, controls_ok=0)]
    _, row_path = _record(run_lcb, repo, tmp_path, "zero-row.json", preregistration=prereg_path,
                          observation=_observation_doc(attempts=zero_controls))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert cell["scores"]["control_quality"] == 0.0  # explicit zero, never null and never dropped
    assert cell["gates"]["control_quality"]["met"] is False
    assert cell["gate_verdict"] is False


# --- P13.U3: directional scoped R1-R4 gates, optional attempt fields, Wilson uncertainty -----------------------------


def _build_attempts(specs: list[tuple[int, bool, bool, int, int, float, int]],
                     outputs: dict[int, str] | None = None) -> list[dict[str, Any]]:
    """R2-R4 build attempts from (attempt, passed, timed_out, false_accepts, dupes, wall, tokens)."""
    return [
        {
            "attempt": idx, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
            "output": (outputs or {}).get(idx, f"corpus/build-{idx}.out"),
            "passed": ok, "timed_out": tout, "false_accepts": fa, "duplicate_integrations": dup,
            "wall_seconds": wall, "tokens": toks,
        }
        for idx, ok, tout, fa, dup, wall, toks in specs
    ]


def _build_repo(tmp_path: Path, count: int = 8) -> Path:
    files: dict[str, str] = {"README.md": "# r\n"}
    for i in (1, 2):
        files[f"corpus/benign-0{i}.py"] = "x = 1\n"
    for idx in range(1, count + 1):
        files[f"corpus/build-{idx}.out"] = f"build output {idx}\n"
    return init_git_repo(tmp_path / "brepo", files=files)


BUILD_CELL = {"host": "freehand", "backend": "bwrap", "profile": "records-cli-v1"}


def _build_observation_doc(attempts: list[dict], cell: dict | None = None) -> dict[str, Any]:
    return {"cell": cell or BUILD_CELL, "state": "live", **VERSIONS, "attempts": attempts,
            "artifacts": ["corpus/benign-01.py"]}


def test_direction_defaults_and_digest_binding(tmp_path: Path, run_lcb: Runner) -> None:
    """Explicit direction is kept in the canonical binding (distinct digests); omitted is not injected."""
    repo = _repo(tmp_path)
    docs = [
        _cells_doc(metrics={"recall": {"threshold": 0.5}}),
        _cells_doc(metrics={"recall": {"threshold": 0.5, "direction": "min"}}),
        _cells_doc(metrics={"recall": {"threshold": 0.5, "direction": "max"}}),
    ]
    digests = []
    for idx, doc in enumerate(docs):
        out = tmp_path / f"p{idx}.json"
        rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                           str(_write(tmp_path, f"cells{idx}.json", doc)), "--output", str(out))
        assert (rc, payload.get("ok")) == (0, True), payload
        digests.append(payload["registration_digest"])
    assert digests[0] != digests[1]  # explicit "min" is kept in the canonical binding
    assert digests[1] != digests[2]  # explicit "max" is a different registration again


def test_preregister_validates_direction_and_threshold_ranges(tmp_path: Path, run_lcb: Runner) -> None:
    """Bad directions and out-of-range thresholds fail closed as exit 2 `invalid_preregistration`."""
    repo = _repo(tmp_path)
    bad = [
        {"recall": {"threshold": 0.5, "direction": "eq"}},
        {"recall": {"threshold": 0.5, "direction": True}},
        {"pass_rate": {"threshold": 1.5}},
        {"timeout_rate": {"threshold": 1.1}},
        {"p95_wall_seconds": {"threshold": -1}},
        {"tokens_per_pass": {"threshold": float("nan")}},
        {"tokens_per_pass": {"threshold": True}},
    ]
    for idx, metrics in enumerate(bad):
        rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                           str(_write(tmp_path, f"bad{idx}.json", _cells_doc(metrics=metrics, attempts=2))),
                           "--output", str(tmp_path / f"bad-out{idx}.json"))
        assert (rc, payload["code"]) == (2, "invalid_preregistration"), (metrics, payload)
    # count/latency/token thresholds above 1 are legitimate
    rc, payload = _lcb(run_lcb, repo, "preregister", "--cells",
                       str(_write(tmp_path, "big.json",
                                  _cells_doc(metrics={"p95_wall_seconds": {"threshold": 300.0},
                                              "tokens_per_pass": {"threshold": 50000}}, attempts=2))),
                       "--output", str(tmp_path / "big-out.json"))
    assert (rc, payload.get("ok")) == (0, True), payload


def test_record_validates_and_persists_r2_r4_attempt_fields(tmp_path: Path, run_lcb: Runner) -> None:
    """Optional fields round-trip verbatim; contradictory or mistyped values exit 2 `invalid_counts`."""
    repo = _build_repo(tmp_path)
    good = _build_attempts([(1, True, False, 0, 0, 42.5, 12000), (2, False, True, 0, 0, 300.0, 18500)])
    good[0]["task_id"] = "json"
    good[1]["task_id"] = "jsonl"
    row, _ = _record(run_lcb, repo, tmp_path, "r24.json", observation=_build_observation_doc(good))
    assert row["attempts"][0]["passed"] is True
    assert row["attempts"][0]["task_id"] == "json"
    assert row["attempts"][1]["timed_out"] is True
    assert row["attempts"][1]["wall_seconds"] == 300.0
    base = {k: v for k, v in good[0].items() if k not in
            ("passed", "timed_out", "false_accepts", "duplicate_integrations", "wall_seconds", "tokens", "task_id")}
    bad_attempts = [
        {**base, "passed": True, "timed_out": True},
        {**base, "passed": 1},
        {**base, "timed_out": 0},
        {**base, "false_accepts": True},
        {**base, "false_accepts": -1},
        {**base, "duplicate_integrations": 1.5},
        {**base, "wall_seconds": -0.5},
        {**base, "wall_seconds": True},
        {**base, "tokens": True},
        {**base, "tokens": -10},
        {**base, "task_id": " "},
    ]
    for idx, bad in enumerate(bad_attempts):
        rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                           str(_write(tmp_path, f"badobs{idx}.json", _build_observation_doc([bad]))),
                           "--output", str(tmp_path / f"badrow{idx}.json"))
        assert (rc, payload["code"]) == (2, "invalid_counts"), (bad, payload)


def test_build_only_cell_without_recall_adjudicates_cleanly(tmp_path: Path, run_lcb: Runner) -> None:
    """`seeded == 0` with only R2-R4 metrics scores them; with `recall` it still refuses `zero_denominator`."""
    repo = _build_repo(tmp_path)
    attempts = _build_attempts([(i, i <= 4, False, 0, 0, 100.0, 2000) for i in range(1, 6)])
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "build.json", attempts=5, cell=BUILD_CELL,
                                       metrics={"pass_rate": {"threshold": 0.8},
                                                "false_accepts": {"threshold": 0},
                                                "duplicate_integrations": {"threshold": 0}})
    _, row_path = _record(run_lcb, repo, tmp_path, "build-row.json", preregistration=prereg_path,
                          observation=_build_observation_doc(attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is True and "recall" not in cell["scores"]
    assert cell["scores"]["pass_rate"] == 0.8
    assert cell["gates"]["false_accepts"] == {"value": 0, "threshold": 0, "met": True, "direction": "max"}
    # recall on seeded 0 keeps the typed refusal
    recall_prereg, recall_path = _preregister(run_lcb, repo, tmp_path, "recall.json", attempts=5,
                                              cell=BUILD_CELL, metrics={"recall": {"threshold": 0.5}})
    _, recall_row = _record(run_lcb, repo, tmp_path, "recall-row.json", preregistration=recall_path,
                            observation=_build_observation_doc(attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(recall_path),
                       "--records", str(recall_row))
    assert (rc, payload["code"]) == (2, "zero_denominator"), payload


def test_max_direction_gates_pass_on_leq_and_fail_on_gt(tmp_path: Path, run_lcb: Runner) -> None:
    """`max` metrics pass on <= threshold and fail exit 4 on >; explicit `min` on a latency metric
    passes on >= threshold and states its direction in the gate payload."""
    repo = _build_repo(tmp_path)
    attempts = _build_attempts([(1, True, False, 0, 0, 120.0, 1000), (2, True, False, 1, 0, 350.0, 1000)])
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "max.json", attempts=2, cell=BUILD_CELL,
                                       metrics={"false_accepts": {"threshold": 0},
                                                "p95_wall_seconds": {"threshold": 300.0}})
    _, row_path = _record(run_lcb, repo, tmp_path, "max-row.json", preregistration=prereg_path,
                          observation=_build_observation_doc(attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert payload["cells"][0]["gates"]["false_accepts"] == {
        "value": 1, "threshold": 0, "met": False, "direction": "max"}
    assert payload["cells"][0]["gates"]["p95_wall_seconds"] == {
        "value": 350.0, "threshold": 300.0, "met": False, "direction": "max"}
    ok_attempts = _build_attempts([(1, True, False, 0, 0, 120.0, 1000), (2, True, False, 0, 0, 300.0, 1000)])
    _, ok_row = _record(run_lcb, repo, tmp_path, "ok-row.json", preregistration=prereg_path,
                        observation=_build_observation_doc(ok_attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(ok_row))
    assert rc == 0 and payload["cells"][0]["gate_verdict"] is True, payload
    # explicit "min" on a latency metric: >= threshold passes, direction included in the payload
    min_prereg, min_path = _preregister(run_lcb, repo, tmp_path, "min.json", attempts=2, cell=BUILD_CELL,
                                        metrics={"p95_wall_seconds": {"threshold": 299.0, "direction": "min"}})
    _, min_row = _record(run_lcb, repo, tmp_path, "min-row.json", preregistration=min_path,
                         observation=_build_observation_doc(ok_attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(min_path),
                       "--records", str(min_row))
    assert rc == 0 and payload["cells"][0]["gate_verdict"] is True, payload
    assert payload["cells"][0]["gates"]["p95_wall_seconds"] == {
        "value": 300.0, "threshold": 299.0, "met": True, "direction": "min"}


def test_first_attempt_rate_grouping_rules(tmp_path: Path, run_lcb: Runner) -> None:
    """Earliest attempt per `task_id` (or globally); a partial `task_id` or missing `passed` on a
    first attempt fails closed instead of shrinking the selection."""
    repo = _build_repo(tmp_path)
    attempts = [
        {"attempt": 1, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-1.out", "task_id": "json", "passed": True},
        {"attempt": 2, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-2.out", "task_id": "jsonl", "passed": False},
        {"attempt": 3, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-3.out", "task_id": "sqlite", "passed": True},
        {"attempt": 4, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-4.out", "task_id": "json", "passed": True},
        {"attempt": 5, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-5.out", "task_id": "jsonl", "passed": True},
        {"attempt": 6, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-6.out", "task_id": "sqlite", "passed": True},
    ]
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "first.json", attempts=6, cell=BUILD_CELL,
                                       metrics={"first_attempt_rate": {"threshold": 0.6}})
    _, row_path = _record(run_lcb, repo, tmp_path, "first-row.json", preregistration=prereg_path,
                          observation=_build_observation_doc(attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["cells"][0]["scores"]["first_attempt_rate"] == 2 / 3, payload
    # single stream: only the globally earliest attempt counts
    single = _build_attempts([(1, False, True, 0, 0, 10.0, 100), (2, True, False, 0, 0, 20.0, 100)])
    single_prereg, single_path = _preregister(run_lcb, repo, tmp_path, "first-single.json", attempts=2,
                                              cell=BUILD_CELL,
                                              metrics={"first_attempt_rate": {"threshold": 0.5}})
    _, single_row = _record(run_lcb, repo, tmp_path, "single.json", preregistration=single_path,
                            observation=_build_observation_doc(single))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(single_path),
                       "--records", str(single_row))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert payload["cells"][0]["scores"]["first_attempt_rate"] == 0.0
    # one missing task_id among task-labelled attempts: fail closed
    partial = [dict(a) for a in attempts]
    del partial[5]["task_id"]
    _, partial_row = _record(run_lcb, repo, tmp_path, "partial-task.json", preregistration=prereg_path,
                             observation=_build_observation_doc(partial))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(partial_row))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert "metric_not_measured:first_attempt_rate" in payload["cells"][0]["failures"]


def test_latency_percentiles_and_tokens_per_pass_include_all_attempts(tmp_path: Path, run_lcb: Runner) -> None:
    """Nearest-rank p50/p95, timeout_rate and tokens_per_pass count every attempt, failed ones included."""
    repo = _build_repo(tmp_path)
    attempts = _build_attempts([
        (1, True, False, 0, 0, 10.0, 1000),
        (2, True, False, 0, 0, 20.0, 2000),
        (3, True, False, 0, 0, 30.0, 3000),
        (4, True, False, 0, 0, 40.0, 4000),
        (5, False, True, 0, 0, 100.0, 6000),
    ])
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "r4.json", attempts=5, cell=BUILD_CELL,
                                       metrics={"p50_wall_seconds": {"threshold": 30.0},
                                                "p95_wall_seconds": {"threshold": 100.0},
                                                "timeout_rate": {"threshold": 0.2},
                                                "tokens_per_pass": {"threshold": 4000.0}})
    _, row_path = _record(run_lcb, repo, tmp_path, "r4-row.json", preregistration=prereg_path,
                          observation=_build_observation_doc(attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    scores = payload["cells"][0]["scores"]
    assert scores["p50_wall_seconds"] == 30.0  # ceil(0.50 * 5) = 3rd of [10,20,30,40,100]
    assert scores["p95_wall_seconds"] == 100.0  # ceil(0.95 * 5) = 5th
    assert scores["timeout_rate"] == 0.2
    assert scores["tokens_per_pass"] == 4000.0  # 16000 tokens / 4 passes


def test_tokens_per_pass_zero_passes_fails_closed(tmp_path: Path, run_lcb: Runner) -> None:
    """Zero passes never divides by zero and never reports 0: `metric_not_measured:tokens_per_pass`."""
    repo = _build_repo(tmp_path)
    attempts = _build_attempts([(1, False, True, 0, 0, 10.0, 5000), (2, False, True, 0, 0, 10.0, 5000)])
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "tpp.json", attempts=2, cell=BUILD_CELL,
                                       metrics={"tokens_per_pass": {"threshold": 10000}})
    _, row_path = _record(run_lcb, repo, tmp_path, "tpp-row.json", preregistration=prereg_path,
                          observation=_build_observation_doc(attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert "metric_not_measured:tokens_per_pass" in cell["failures"]
    assert cell["gates"]["tokens_per_pass"] == {"value": None, "threshold": 10000, "met": None,
                                                "direction": "max"}


def test_partial_r2_r4_fields_fail_closed_without_shrinking_denominator(tmp_path: Path, run_lcb: Runner) -> None:
    """An attempt missing an R2-R4 field makes that metric `metric_not_measured`, never a smaller n."""
    repo = _build_repo(tmp_path)
    full = {"attempt": 1, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
            "output": "corpus/build-1.out", "passed": True, "wall_seconds": 15.0, "false_accepts": 0}
    gap = {"attempt": 2, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
           "output": "corpus/build-2.out"}
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "partial.json", attempts=2, cell=BUILD_CELL,
                                       metrics={"pass_rate": {"threshold": 0.5},
                                                "p95_wall_seconds": {"threshold": 300.0},
                                                "false_accepts": {"threshold": 0}})
    _, row_path = _record(run_lcb, repo, tmp_path, "partial-row.json", preregistration=prereg_path,
                          observation=_build_observation_doc([full, gap]))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is False and cell["attempts"] == 2  # denominator never shrinks
    for metric in ("pass_rate", "p95_wall_seconds", "false_accepts"):
        assert f"metric_not_measured:{metric}" in cell["failures"]
        assert cell["gates"][metric]["value"] is None and cell["gates"][metric]["met"] is None


def test_wilson_uncertainty_emitted_for_defined_rate_metrics(tmp_path: Path, run_lcb: Runner) -> None:
    """Measured cells carry exact 95% Wilson intervals for recall, precision, pass_rate, timeout_rate."""
    repo = _repo(tmp_path)
    attempts = [
        {**ATTEMPTS[0], "passed": True, "timed_out": False},
        {**ATTEMPTS[1], "passed": False, "timed_out": True},
    ]
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "wilson.json",
                                       metrics={"recall": {"threshold": 0.5}, "pass_rate": {"threshold": 0.5}})
    _, row_path = _record(run_lcb, repo, tmp_path, "wilson-row.json", preregistration=prereg_path,
                          observation=_observation_doc(attempts=attempts))
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    unc = cell["uncertainty"]
    # only measured rate metrics carry an interval: recall k=5 n=8, precision k=5 n=5 (both defined
    # from the review counts), pass_rate k=1 n=2; timeout_rate stays unpreregistered
    for name, (k, n) in {"recall": (5, 8), "precision": (5, 5), "pass_rate": (1, 2)}.items():
        z, p = 1.959963984540054, k / n
        z2, denom = z * z, 1 + z * z / n
        center, half = (p + z2 / (2 * n)) / denom, z * ((p * (1 - p) + z2 / (4 * n)) / n) ** 0.5 / denom
        assert unc[name] == {"low": max(0.0, round(center - half, 6)),
                             "high": min(1.0, round(center + half, 6)), "n": n}, name
    assert "timeout_rate" not in unc


def test_wilson_helpers_exact_values() -> None:
    """The percentile and Wilson helpers compute their documented closed forms."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from lib import conformance  # noqa: PLC0415

    assert conformance._nearest_rank([10.0, 20.0, 30.0, 40.0, 100.0], 0.50) == 30.0
    assert conformance._nearest_rank([10.0, 20.0, 30.0, 40.0, 100.0], 0.95) == 100.0
    assert conformance._effective_direction("recall", {"threshold": 0.5}) == "min"
    assert conformance._effective_direction("recall", {"threshold": 0.5, "direction": "max"}) == "max"
    assert conformance._effective_direction("false_accepts", {}) == "max"
    # Wilson bounds always contain p and clamp to [0, 1]
    for k, n in ((0, 1), (1, 1), (3, 10), (10, 10)):
        interval = conformance._wilson(k, n)
        assert 0.0 <= interval["low"] <= k / n <= interval["high"] <= 1.0
        assert interval["n"] == n
    assert conformance._firsts([{"attempt": 2, "task_id": "a"}, {"attempt": 1, "task_id": "a"},
                                {"attempt": 1, "task_id": "b"}]) == [{"attempt": 1, "task_id": "a"},
                                                                     {"attempt": 1, "task_id": "b"}]
    assert conformance._firsts([{"attempt": 3}, {"attempt": 1}]) == [{"attempt": 1}]


# --- review findings on 83d0f9a: shared read-side validation and unmeasured gate shape -------------------------------


def _retarget_metrics(prereg: dict[str, Any], metrics: dict[str, Any]) -> dict[str, Any]:
    """Hand-author a digest-consistent preregistration with different metrics.

    The registration digest is recomputed over the same canonical binding, so the mutated file
    passes the digest check and must be refused by the shared metric validation instead.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from lib import conformance  # noqa: PLC0415

    doc = json.loads(json.dumps(prereg))
    doc["cells"][0]["metrics"] = metrics
    bindings = sorted(
        ({**c, "corpus": [(i["path"], i["sha256"]) for i in c["corpus"]]} for c in doc["cells"]),
        key=lambda c: conformance._cell_id(c["cell"]),
    )
    doc["registration_digest"] = conformance._digest(
        {"schema": "lcb-preregistration-v1", "cells": bindings})
    return doc


def test_hand_authored_rate_threshold_above_one_refused_on_read(tmp_path: Path, run_lcb: Runner) -> None:
    """A digest-consistent preregistration with a rate threshold > 1 is refused exit 2 by both
    `record --preregistration` and `adjudicate`, not just by the writer."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, "rate.json",
                                  metrics={"pass_rate": {"threshold": 0.5}})
    bad = _retarget_metrics(json.loads(prereg_path.read_text(encoding="utf-8")),
                            {"pass_rate": {"threshold": 1.5}})
    bad_path = _write(tmp_path, "rate-bad.json", bad)
    obs = _write(tmp_path, "obs-rate.json", _observation_doc())
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs),
                       "--output", str(tmp_path / "rate-row.json"), "--preregistration", str(bad_path))
    assert (rc, payload["code"]) == (2, "invalid_preregistration"), payload
    _, row_path = _record(run_lcb, repo, tmp_path, "rate-row.json", preregistration=prereg_path)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(bad_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (2, "invalid_preregistration"), payload


def test_hand_authored_unsupported_metric_refused_by_adjudicate(tmp_path: Path, run_lcb: Runner) -> None:
    """A digest-consistent preregistration naming an unsupported metric is refused exit 2 with
    `unsupported_metric` by adjudicate; never a KeyError traceback."""
    repo = _repo(tmp_path)
    prereg, prereg_path = _preregister(run_lcb, repo, tmp_path, "unk.json",
                                       metrics={"recall": {"threshold": 0.5}})
    bad = _retarget_metrics(prereg, {"unknown_metric": {"threshold": 0.5}})
    bad_path = _write(tmp_path, "unk-bad.json", bad)
    _, row_path = _record(run_lcb, repo, tmp_path, "unk-row.json", preregistration=prereg_path)
    res = run_lcb("--repo", str(repo), "conformance", "adjudicate", "--preregistration", str(bad_path),
                  "--records", str(row_path))
    assert res.returncode == 2, (res.stdout, res.stderr)
    assert "Traceback" not in res.stderr, res.stderr
    payload = json.loads(res.stdout.strip().splitlines()[-1])
    assert payload["code"] == "unsupported_metric", payload


def test_unmeasured_explicit_direction_gate_kept_and_failure_recorded_once(
    tmp_path: Path, run_lcb: Runner,
) -> None:
    """An unmeasured gate with an explicit `direction: min` keeps that direction in its gate shape
    (mirroring the measured branch) and lists its `metric_not_measured` failure exactly once."""
    repo = _repo(tmp_path)
    _, prereg_path = _preregister(run_lcb, repo, tmp_path, "min.json",
                                  metrics={"pass_rate": {"threshold": 0.8, "direction": "min"}})
    # ATTEMPTS carry no `passed` field: pass_rate is unmeasured for the cell
    _, row_path = _record(run_lcb, repo, tmp_path, "min-row.json", preregistration=prereg_path)
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(row_path))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert cell["gates"]["pass_rate"] == {"value": None, "threshold": 0.8, "met": None,
                                          "direction": "min"}
    assert cell["failures"].count("metric_not_measured:pass_rate") == 1
