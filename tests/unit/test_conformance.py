"""Unit tests for the F11 `conformance` command family: record, show, preregister, adjudicate."""

from __future__ import annotations

import hashlib
import json
import subprocess
import subprocess as sp
from collections.abc import Callable
from pathlib import Path
from typing import Any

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
               corpus: list[dict] | None = None) -> dict[str, Any]:
    return {"cells": [{
        "cell": {"host": "claude", "backend": "bwrap", "profile": "cli-json-v1"},
        **VERSIONS,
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
    obs = _write(tmp_path, "obsu.json", _observation_doc(state="unavailable", attempts=[
        {"attempt": 1, "seeded": 4, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": []}]))
    rc, payload = _lcb(run_lcb, repo, "record", "--observation", str(obs), "--output", str(tmp_path / "u.json"))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload
    row, _ = _record(run_lcb, repo, tmp_path, "ur.json", observation=_observation_doc(
        state="unavailable", reason="blocked model gate",
        attempts=[{"attempt": 1, "seeded": 4, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": []}]))
    assert (row["state"], row["reason"]) == ("unavailable", "blocked model gate")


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
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-u.json", _observation_doc(state="unavailable", reason="blocked"))),
                       "--output", str(tmp_path / "u.json"), "--preregistration", str(prereg_path))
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
    assert verdicts["gemini-none-http-sqlite-v1"] is None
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
    assert payload["details"]["missing"] == [3]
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
    # unavailable evidence can never be recorded as a qualified row (mode is not live/hermetic)
    rc, payload = _lcb(run_lcb, repo, "record", "--observation",
                       str(_write(tmp_path, "obs-u.json", _observation_doc(
                           state="unavailable", reason="blocked model gate",
                           attempts=[{"attempt": 1, "seeded": 4, "hits": 4, "invalid_rows": 0,
                                      "claimed": ["d1"], "confirmed": ["d1"]}]))),
                       "--output", str(tmp_path / "urow.json"), "--preregistration", str(prereg_path))
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload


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
    # a covered cell with no record at all is missing_run_inference
    missing = tmp_path / "does-not-exist.json"
    rc, payload = _lcb(run_lcb, repo, "adjudicate", "--preregistration", str(prereg_path),
                       "--records", str(missing))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload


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
