"""P13.U1/P13.U2 (F11): `conformance preregister` and `conformance adjudicate`.

Behavioral: the normal CLI as a subprocess on a benign synthetic committed
corpus and per-attempt output files. No network, no model calls — every
document is synthetic. The workflow under test is preregister -> record
(qualified) -> adjudicate.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from p13_helpers import git, lcb, new_repo, write

CELL = {"host": "claude", "backend": "bwrap", "profile": "cli-json-v1"}
OTHER_CELL = {"host": "gemini", "backend": "none", "profile": "http-sqlite-v1"}
VERSIONS = {
    "host_version": "2.1.335",
    "backend_version": "0.11",
    "profile_version": "v1",
    "model": "glm-5.3",
    "model_version": "glm-5.3",
    "limits": {"timeout_seconds": 300, "max_output_tokens": 32768,
               "temperature": 0.7, "context_tokens": 262144},
}
ATTEMPTS = [
    {"attempt": 1, "seeded": 4, "hits": 3, "invalid_rows": 1,
     "claimed": ["d1", "d2", "d3"], "confirmed": ["d1", "d2", "d3"],
     "output": "corpus/attempt-1.out"},
    {"attempt": 2, "seeded": 4, "hits": 2, "invalid_rows": 0,
     "claimed": ["d1", "d2"], "confirmed": ["d1", "d2"],
     "output": "corpus/attempt-2.out"},
]


def _repo(path: Path) -> Path:
    return new_repo(path, files={
        "README.md": "# fixture\n",
        "corpus/benign-01.py": "x = 1\n",
        "corpus/benign-02.py": "y = 2\n",
        "corpus/attempt-1.out": "attempt one\n",
        "corpus/attempt-2.out": "attempt two\n",
    })


def _cells_doc(*, metrics: dict | None = None, attempts: int = 2,
               corpus: list[dict] | None = None, cell: dict | None = None,
               mode: str = "live") -> dict[str, Any]:
    return {"cells": [{
        "cell": cell or CELL,
        "mode": mode,
        **VERSIONS,
        "expected_attempts": attempts,
        "corpus": corpus or [{"path": "corpus/benign-01.py"}, {"path": "corpus/benign-02.py"}],
        "metrics": metrics or {"recall": {"threshold": 0.5}},
    }]}


def _observation(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"cell": CELL, "state": "live", **VERSIONS,
                           "attempts": ATTEMPTS, "artifacts": ["corpus/benign-01.py"]}
    doc.update(overrides)
    return doc


def _preregister(repo: Path, tmp: Path, name: str = "prereg.json", **kw) -> tuple[dict, Path]:
    cells = write(tmp, f"cells-{name}", json.dumps(_cells_doc(**kw)))
    out = tmp / name
    rc, payload = lcb(repo, "conformance", "preregister", "--cells", str(cells), "--output", str(out))
    assert rc == 0 and payload["ok"] is True, payload
    return json.loads(out.read_text()), out


def _record(repo: Path, tmp: Path, name: str, *, preregistration: Path | None = None,
            observation: dict | None = None, check: bool = True) -> tuple[int, dict, Path]:
    obs = write(tmp, f"obs-{name}", json.dumps(observation or _observation()))
    out = tmp / name
    args = ["record", "--observation", str(obs), "--output", str(out)]
    if preregistration is not None:
        args += ["--preregistration", str(preregistration)]
    rc, payload = lcb(repo, "conformance", *args)
    if check:
        assert rc == 0 and payload["ok"] is True, payload
    return rc, payload, out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _adjudicate(repo: Path, *args: object) -> tuple[int, dict]:
    """Run adjudicate and return (rc, final JSON object); on a refusal whose stdout
    also carries the per-cell report line, prefer the report line's `cells`."""
    import subprocess

    from p13_helpers import LCB, PY, clean_env

    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "conformance", "adjudicate",
                           *map(str, args)], cwd=repo, env=clean_env(repo.parent / ".p13-run"),
                          capture_output=True, text=True, timeout=240, check=False)
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    final = json.loads(lines[-1]) if lines else {}
    if len(lines) > 1 and "cells" not in final and "cells" in lines[0]:
        report = json.loads(lines[0])
        final = {**final, "cells": report["cells"], "registration_digest": report.get("registration_digest")}
    return proc.returncode, final


# --- preregister ----------------------------------------------------------------------------------------------------


def test_registration_digest_is_stable_across_cell_and_corpus_order(tmp_path: Path) -> None:
    """The portable, stable registration digest: a pure function of the bound content,
    so cell order, corpus order and recording date never change it."""
    repo = _repo(tmp_path / "repo")
    first, _ = _preregister(repo, tmp_path, "p1.json")
    doc = _cells_doc()
    doc["cells"][0]["corpus"].reverse()  # corpus order must not matter
    out = tmp_path / "p2.json"
    rc, payload = lcb(repo, "conformance", "preregister",
                      "--cells", str(write(tmp_path, "cells-rev.json", json.dumps(doc))),
                      "--output", str(out))
    assert rc == 0, payload
    assert json.loads(out.read_text())["registration_digest"] == first["registration_digest"]
    # different thresholds are a different registration
    other, _ = _preregister(repo, tmp_path, "p3.json", metrics={"recall": {"threshold": 0.9}})
    assert other["registration_digest"] != first["registration_digest"]


def test_preregister_rejects_incomplete_cells_and_bad_thresholds(tmp_path: Path) -> None:
    """A cell without a corpus, without attempts, with a boolean threshold, a missing
    corpus file or an outside-the-repo corpus path is exit 2 `invalid_preregistration`."""
    repo = _repo(tmp_path / "repo")
    base = _cells_doc()["cells"][0]
    cases = {
        "no corpus": {**base, "corpus": []},
        "no attempts": {**base, "expected_attempts": 0},
        "bool threshold": {**base, "metrics": {"recall": {"threshold": True}}},
        "missing corpus file": {**base, "corpus": [{"path": "corpus/missing.py"}]},
        "outside corpus file": {**base, "corpus": [{"path": "../outside.py"}]},
        "missing identity field": {k: v for k, v in base.items() if k != "model"},
    }
    for name, cell in cases.items():
        rc, payload = lcb(repo, "conformance", "preregister",
                          "--cells", str(write(tmp_path, "cells-bad.json", json.dumps({"cells": [cell]}))),
                          "--output", str(tmp_path / "p.json"))
        assert (rc, payload["code"]) == (2, "invalid_preregistration"), (name, payload)


def test_preregistration_is_immobile_once_written(tmp_path: Path) -> None:
    """Re-writing identical content is idempotent; a tampered threshold under the same
    path is refused and the file keeps its bytes."""
    repo = _repo(tmp_path / "repo")
    _, prereg_path = _preregister(repo, tmp_path, "prereg.json")
    before = prereg_path.read_bytes()
    _, _ = _preregister(repo, tmp_path, "prereg.json")  # idempotent
    assert prereg_path.read_bytes() == before
    tampered = json.loads(before)
    tampered["cells"][0]["metrics"]["recall"]["threshold"] = 0.01
    rc, payload = lcb(repo, "conformance", "preregister",
                      "--cells", str(write(tmp_path, "cells-tamper.json", json.dumps(tampered))),
                      "--output", str(prereg_path))
    assert (rc, payload["code"]) == (3, "immutable_evidence"), payload
    assert prereg_path.read_bytes() == before


# --- record --preregistration (qualified rows) ----------------------------------------------------------------------


def test_qualified_record_binding(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    prereg, prereg_path = _preregister(repo, tmp_path)
    rc, _, out = _record(repo, tmp_path, "row.json", preregistration=prereg_path)
    assert rc == 0
    row = json.loads(out.read_text())
    assert row["qualified"] is True
    assert row["registration_digest"] == prereg["registration_digest"]
    assert row["corpus_digests"] == {
        "corpus/benign-01.py": _sha(repo / "corpus/benign-01.py"),
        "corpus/benign-02.py": _sha(repo / "corpus/benign-02.py"),
    }
    assert row["attempts"][0]["output_digest"] == _sha(repo / "corpus/attempt-1.out")
    assert row["identity"]["sha"] == prereg["cells"][0]["sha"]


def test_qualified_record_refuses_sha_and_corpus_drift(tmp_path: Path) -> None:
    """A row recorded at a different commit than the preregistered one, or with changed
    corpus bytes, is exit 3 `identity_mismatch`."""
    repo = _repo(tmp_path / "repo")
    _, prereg_path = _preregister(repo, tmp_path)
    _record(repo, tmp_path, "first.json", preregistration=prereg_path)
    # move HEAD: the preregistration now binds another commit
    write(repo, "corpus/benign-01.py", "changed\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "drift")
    rc, payload, _ = _record(repo, tmp_path, "drift.json", preregistration=prereg_path, check=False)
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload
    # changed corpus bytes at the same commit cannot be called observed
    repo2 = _repo(tmp_path / "second")
    _, prereg2 = _preregister(repo2, tmp_path / "second")
    write(repo2, "corpus/benign-01.py", "mutated\n")
    rc, payload, _ = _record(repo2, tmp_path / "second", "m.json", preregistration=prereg2, check=False)
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload


def test_unqualified_row_cannot_qualify_and_unavailable_never_qualifies(tmp_path: Path) -> None:
    """An unbound observation records fine but adjudication refuses it; an `unavailable`
    observation records as the bound unmeasured row and never qualifies as a measured cell."""
    repo = _repo(tmp_path / "repo")
    _, prereg_path = _preregister(repo, tmp_path)
    rc, _, row_path = _record(repo, tmp_path, "unbound.json")  # no --preregistration
    assert rc == 0 and json.loads(row_path.read_text())["qualified"] is False
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "identity_drift"), payload
    assert "registration_digest" in payload["details"]["fields"], payload
    rc, payload, row_path = _record(repo, tmp_path, "u.json", preregistration=prereg_path,
                                    observation=_observation(state="unavailable", reason="blocked gate", attempts=[]),
                                    check=False)
    # The prereg/bound F11 contract: an unavailable row carries a reason and zero
    # attempts, records OK as the unmeasured bound state ...
    row = json.loads(row_path.read_text())
    assert (payload.get("ok"), row["state"], row["reason"], row["attempts"]) == (
        True, "unavailable", "blocked gate", []), payload
    # ... but it never qualifies as a measured green cell: adjudication reports the
    # unmeasured bound outcome with a null gate verdict, never a measured pass.
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                              "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    assert payload["cells"][0]["gate_verdict"] is None, payload


# --- adjudicate -----------------------------------------------------------------------------------------------------


def test_adjudicate_reports_per_cell_counts_spread_and_gates(tmp_path: Path) -> None:
    """Per cell: attempts, expected attempts, numerator/denominator (invalid rows count
    in the denominator), per-attempt spread and threshold verdicts."""
    repo = _repo(tmp_path / "repo")
    prereg, prereg_path = _preregister(repo, tmp_path, metrics={"recall": {"threshold": 0.5}})
    _, _, row_path = _record(repo, tmp_path, "row.json", preregistration=prereg_path)
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(row_path))
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert (cell["numerator"], cell["denominator"]) == (5, 8)  # invalid rows never shrink it
    assert (cell["attempts"], cell["expected_attempts"]) == (2, 2)
    assert cell["gate_verdict"] is True and cell["failures"] == []
    assert cell["variation"]["per_attempt_recall"] == [0.75, 0.5]
    assert cell["variation"]["recall_spread"] == 0.25
    assert cell["scores"]["recall"] == 0.625
    assert cell["registration_digest"] == prereg["registration_digest"]


def test_adjudicate_threshold_failure_exits_four_per_cell(tmp_path: Path) -> None:
    """A failed preregistered threshold is exit 4 `threshold_not_met`; one cell's
    verdict stays independent of another cell's failure."""
    repo = _repo(tmp_path / "repo")
    doc = _cells_doc()
    doc["cells"][0]["metrics"] = {"recall": {"threshold": 0.5}}
    other = _cells_doc(cell=OTHER_CELL)
    other["cells"][0]["metrics"] = {"recall": {"threshold": 0.99}}
    doc["cells"].append(other["cells"][0])
    prereg_path = tmp_path / "two.json"
    rc, payload = lcb(repo, "conformance", "preregister",
                      "--cells", str(write(tmp_path, "cells-two.json", json.dumps(doc))),
                      "--output", str(prereg_path))
    assert rc == 0, payload
    # distinct output bytes per cell, so no cross-cell reuse fires
    write(repo, "corpus/other-1.out", "gemini attempt one\n")
    write(repo, "corpus/other-2.out", "gemini attempt two\n")
    other_attempts = [
        {**ATTEMPTS[0], "output": "corpus/other-1.out"},
        {**ATTEMPTS[1], "output": "corpus/other-2.out"},
    ]
    _, _, row1 = _record(repo, tmp_path, "claude.json", preregistration=prereg_path)
    _, _, row2 = _record(repo, tmp_path, "gemini.json", preregistration=prereg_path,
                         observation=_observation(cell=OTHER_CELL, attempts=other_attempts))
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(row1), str(row2))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    verdicts = {c["cell"]: c["gate_verdict"] for c in payload["cells"]}
    assert verdicts["claude-bwrap-cli-json-v1"] is True
    # spec: a fully measured cell that misses its numeric threshold is False
    # (None is reserved for insufficient/unavailable evidence), and the failing
    # cell id plus its numeric gate facts are reported verbatim.
    assert verdicts["gemini-none-http-sqlite-v1"] is False
    assert verdicts["gemini-none-http-sqlite-v1"] is not None  # negative control
    assert payload["details"]["cells"] == ["gemini-none-http-sqlite-v1"]


def test_adjudicate_refuses_missing_and_reused_attempts(tmp_path: Path) -> None:
    """Fewer recorded attempts than preregistered is `insufficient_attempts` (never
    rescaled); repeated attempt numbers and reused output bytes are `cross_cell_reuse`."""
    repo = _repo(tmp_path / "repo")
    _, prereg_path = _preregister(repo, tmp_path, attempts=3)
    _, _, row_path = _record(repo, tmp_path, "row.json", preregistration=prereg_path)  # 2 of 3
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "insufficient_attempts"), payload
    assert payload["details"]["missing"] == [3], payload
    # duplicate attempt numbers across two records of one cell
    _, _, row2 = _record(repo, tmp_path, "row2.json", preregistration=prereg_path)
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(row_path), str(row2))
    assert (rc, payload["code"]) == (3, "cross_cell_reuse"), payload
    # the same output bytes counted twice inside one row are refused at record time
    attempts = [dict(ATTEMPTS[0]), dict(ATTEMPTS[1])]
    attempts[1]["output"] = "corpus/attempt-1.out"
    rc, payload, _ = _record(repo, tmp_path, "reused.json", preregistration=prereg_path,
                             observation=_observation(attempts=attempts), check=False)
    assert (rc, payload["code"]) == (2, "invalid_counts"), payload


def test_adjudicate_refuses_missing_run_and_extra_cells(tmp_path: Path) -> None:
    """A covered cell with no recorded run is `missing_run_inference`; a record naming
    an uncovered cell is `identity_drift`, never silently ignored."""
    repo = _repo(tmp_path / "repo")
    _, prereg_path = _preregister(repo, tmp_path)
    _, _, other = _record(repo, tmp_path, "other.json", observation=_observation(cell=OTHER_CELL))
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(other))
    assert (rc, payload["code"]) == (3, "identity_drift"), payload
    assert payload["details"]["cells"] == ["gemini-none-http-sqlite-v1"]


def test_adjudicate_refuses_tampered_preregistration(tmp_path: Path) -> None:
    """A preregistration whose stored digest does not match its own content is refused."""
    repo = _repo(tmp_path / "repo")
    _, prereg_path = _preregister(repo, tmp_path)
    _, _, row_path = _record(repo, tmp_path, "row.json", preregistration=prereg_path)
    tampered = json.loads(prereg_path.read_text())
    tampered["cells"][0]["metrics"]["recall"]["threshold"] = 0.01
    tampered_path = write(tmp_path, "tampered.json", json.dumps(tampered))
    rc, payload = _adjudicate(repo, "--preregistration", str(tampered_path),
                             "--records", str(row_path))
    assert (rc, payload["code"]) == (3, "preregistration_digest_mismatch"), payload


def test_record_for_another_mode_than_preregistered_is_rejected(tmp_path: Path) -> None:
    """The preregistration names one explicit mode (live or hermetic); a measured row
    in the other mode is exit 3 `identity_mismatch`."""
    repo = _repo(tmp_path / "repo")
    _, live_prereg = _preregister(repo, tmp_path, "live-prereg.json", mode="live")
    rc, payload, _ = _record(repo, tmp_path, "hermetic.json", preregistration=live_prereg,
                             observation=_observation(state="hermetic"), check=False)
    assert (rc, payload["code"]) == (3, "identity_mismatch"), payload
    _, hermetic_prereg = _preregister(repo, tmp_path, "hermetic-prereg.json", mode="hermetic")
    rc, payload, out = _record(repo, tmp_path, "ok.json", preregistration=hermetic_prereg,
                               observation=_observation(state="hermetic"))
    assert rc == 0 and json.loads(out.read_text())["qualified"] is True


def test_unavailable_row_is_reason_zero_attempts_and_no_counts(tmp_path: Path) -> None:
    """An `unavailable` row records with a reason, zero attempts and no counts; one
    carrying attempts is refused, so no count is ever implicit."""
    repo = _repo(tmp_path / "repo")
    obs = _observation(state="unavailable", reason="blocked model gate", attempts=[])
    rc, payload, out = _record(repo, tmp_path, "unavail.json", observation=obs)
    assert rc == 0, payload
    row = json.loads(out.read_text())
    assert (row["state"], row["reason"], row["attempts"]) == (
        "unavailable", "blocked model gate", [])
    # attempts alongside `unavailable` are refused: unmeasured means no counts
    rc, payload, _ = _record(repo, tmp_path, "bad.json",
                             observation=_observation(state="unavailable", reason="r"), check=False)
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload


def test_adjudicate_verdicts_are_true_false_and_null(tmp_path: Path) -> None:
    """`gate_verdict` is `true` for a passing measured cell, `false` for a measured
    below-threshold cell and `null` for unmet evidence (an unavailable-only cell);
    mixed measured and unavailable cells retain each cell's own outcome, and the
    whole result is one machine-readable JSON document."""
    repo = _repo(tmp_path / "repo")
    doc = _cells_doc()
    doc["cells"][0]["metrics"] = {"recall": {"threshold": 0.5}}  # measured 0.625: passes
    missing = _cells_doc(cell=OTHER_CELL)
    missing["cells"][0]["metrics"] = {"recall": {"threshold": 0.9}}  # no record at all
    doc["cells"].append(missing["cells"][0])
    unavail_cell = _cells_doc(cell={"host": "zcode", "backend": "none",
                                    "profile": "queue-worker-v1"})
    unavail_cell["cells"][0]["metrics"] = {"recall": {"threshold": 0.1}}
    doc["cells"].append(unavail_cell["cells"][0])
    prereg_path = tmp_path / "mixed.json"
    rc, payload = lcb(repo, "conformance", "preregister",
                      "--cells", str(write(tmp_path, "cells-mixed.json", json.dumps(doc))),
                      "--output", str(prereg_path))
    assert rc == 0, payload
    _, _, passing = _record(repo, tmp_path, "claude.json", preregistration=prereg_path)
    _, _, unavailable = _record(
        repo, tmp_path, "zcode.json", preregistration=prereg_path,
        observation=_observation(cell={"host": "zcode", "backend": "none",
                                       "profile": "queue-worker-v1"},
                                 state="unavailable", reason="no zcode credentials",
                                 attempts=[]))
    # incomplete evidence (the missing gemini cell) takes precedence: exit 3, one JSON
    rc, payload = _adjudicate(repo, "--preregistration", str(prereg_path),
                             "--records", str(passing), str(unavailable))
    assert (rc, payload["code"]) == (3, "missing_run_inference"), payload
    verdicts = {c["cell"]: c["gate_verdict"] for c in payload["cells"]}
    assert verdicts["claude-bwrap-cli-json-v1"] is True    # measured and passing
    assert verdicts["gemini-none-http-sqlite-v1"] is None  # no recorded run
    assert verdicts["zcode-none-queue-worker-v1"] is None  # unavailable-only evidence
    # drop the never-run cell: the passing measured cell is now the only outcome
    doc["cells"] = [c for c in doc["cells"]
                    if c["cell"] != OTHER_CELL]
    passing_only = tmp_path / "two.json"
    rc, payload = lcb(repo, "conformance", "preregister",
                      "--cells", str(write(tmp_path, "cells-two.json", json.dumps(doc))),
                      "--output", str(passing_only))
    assert rc == 0, payload
    _, _, passing2 = _record(repo, tmp_path, "claude2.json", preregistration=passing_only)
    _, _, unavailable2 = _record(
        repo, tmp_path, "zcode2.json", preregistration=passing_only,
        observation=_observation(cell={"host": "zcode", "backend": "none",
                                       "profile": "queue-worker-v1"},
                                 state="unavailable", reason="no zcode credentials",
                                 attempts=[]))
    rc, payload = _adjudicate(repo, "--preregistration", str(passing_only),
                             "--records", str(passing2), str(unavailable2))
    assert rc == 0 and payload["ok"] is True, payload
    verdicts = {c["cell"]: c["gate_verdict"] for c in payload["cells"]}
    assert verdicts["claude-bwrap-cli-json-v1"] is True
    assert verdicts["zcode-none-queue-worker-v1"] is None  # unavailable never becomes a verdict
    # a measured below-threshold cell is `false` and exit 4
    failing = _cells_doc(cell=OTHER_CELL)
    failing["cells"][0]["metrics"] = {"recall": {"threshold": 0.99}}
    rc, _ = lcb(repo, "conformance", "preregister",
                "--cells", str(write(tmp_path, "cells-fail.json", json.dumps(failing))),
                "--output", str(tmp_path / "fail.json"))
    assert rc == 0
    _, _, failing_row = _record(repo, tmp_path, "gemini-fail.json",
                                preregistration=tmp_path / "fail.json",
                                observation=_observation(cell=OTHER_CELL))
    rc, payload = _adjudicate(repo, "--preregistration", str(tmp_path / "fail.json"),
                             "--records", str(failing_row))
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert payload["cells"][0]["gate_verdict"] is False


def test_adjudicate_writes_report_to_the_named_output(tmp_path: Path) -> None:
    """The report lands at the explicitly named `--output` with the digest and cells."""
    repo = _repo(tmp_path / "repo")
    prereg, prereg_path = _preregister(repo, tmp_path)
    _, _, row_path = _record(repo, tmp_path, "row.json", preregistration=prereg_path)
    out = tmp_path / "report.json"
    rc, payload = lcb(repo, "conformance", "adjudicate", "--preregistration", str(prereg_path),
                      "--records", str(row_path), "--output", str(out))
    assert rc == 0, payload
    report = json.loads(out.read_text())
    assert report["registration_digest"] == prereg["registration_digest"]
    assert report["cells"][0]["cell"] == "claude-bwrap-cli-json-v1"
