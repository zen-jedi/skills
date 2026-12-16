"""P13.U20 (roadmap R3/R4): assisted attempts, false stops, human requests and reviewer cost in conformance.

The roadmap's R3 row requires counting false stops (ложные остановки) and unplanned human requests
(незапланированные обращения к человеку); R4 requires the all-repeats success rate (доля задач с успехом во всех
повторах) and the reviewer's separate time/cost (отдельно время/расход на проверяющего); R2 counts operator-hinted
runs separately (прогон с подсказкой оператора учитывается отдельно). None of the four is expressible in the frozen
vocabulary: `ATTEMPT_METRIC_FIELDS` holds seven fields, `SUPPORTED_METRICS` eight R2-R4 metrics, and the record
schema's `additionalProperties: false` refuses every new name. P13.U20 adds the five optional attempt fields
(`assisted`, `false_stops`, `human_requests`, `reviewer_tokens`, `reviewer_wall_seconds`) and the five metrics
(`assisted_rate`, `all_repeats_rate`, `false_stops`, `human_requests`, `reviewer_tokens_per_pass`) additively: an
assisted attempt never flips `passed`, attempts with `assisted: true` leave `pass_rate` (numerator and denominator)
and are reported separately as `assisted_rate`, and an old-shape record against an old-metric preregistration
adjudicates byte-identically (old rows carry no `assisted`, so every attempt counts as unassisted exactly as
before).

Behavioral: the normal `lcb.py conformance` CLI as a subprocess on benign synthetic committed corpora and
per-attempt output files. No network, no model calls — every document is synthetic.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from p13_helpers import git, lcb, new_repo, write

CELL = {"host": "claude", "backend": "bwrap", "profile": "cli-json-v1"}
VERSIONS = {
    "host_version": "2.1.335",
    "backend_version": "0.11",
    "profile_version": "v1",
    "model": "glm-5.3",
    "model_version": "glm-5.3",
    "limits": {"timeout_seconds": 300, "max_output_tokens": 32768,
               "temperature": 0.7, "context_tokens": 262144},
}


def _repo(path: Path) -> Path:
    return new_repo(path, files={
        "README.md": "# fixture\n",
        "corpus/benign-01.py": "x = 1\n",
        "corpus/benign-02.py": "y = 2\n",
        **{f"corpus/attempt-{i}.out": f"attempt {i}\n" for i in range(1, 7)},
    })


def _attempt(idx: int, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"attempt": idx, "seeded": 0, "hits": 0, "invalid_rows": 0,
                            "claimed": [], "confirmed": [], "output": f"corpus/attempt-{idx}.out"}
    base.update(extra)
    return base


def _cells_doc(metrics: dict[str, Any], *, attempts: int = 2) -> dict[str, Any]:
    return {"cells": [{
        "cell": CELL, "mode": "live", **VERSIONS,
        "expected_attempts": attempts,
        "corpus": [{"path": "corpus/benign-01.py"}, {"path": "corpus/benign-02.py"}],
        "metrics": metrics,
    }]}


def _preregister(repo: Path, tmp: Path, name: str, metrics: dict[str, Any], *, attempts: int = 2,
                 check: bool = True) -> tuple[int, dict, Path]:
    cells = write(tmp, f"cells-{name}", json.dumps(_cells_doc(metrics, attempts=attempts)))
    out = tmp / name
    rc, payload = lcb(repo, "conformance", "preregister", "--cells", str(cells), "--output", str(out))
    if check:
        assert rc == 0 and payload["ok"] is True, payload
    return rc, payload, out


def _record(repo: Path, tmp: Path, name: str, prereg: Path, attempts: list[dict[str, Any]],
            *, check: bool = True) -> tuple[int, dict, Path]:
    obs = write(tmp, f"obs-{name}", json.dumps({"cell": CELL, "state": "live", **VERSIONS,
                                                "attempts": attempts, "artifacts": ["corpus/benign-01.py"]}))
    out = tmp / name
    rc, payload = lcb(repo, "conformance", "record", "--observation", str(obs),
                      "--preregistration", str(prereg), "--output", str(out))
    if check:
        assert rc == 0 and payload["ok"] is True, payload
    return rc, payload, out


def _adjudicate(repo: Path, prereg: Path, *records: Path) -> tuple[int, dict]:
    rc, payload = lcb(repo, "conformance", "adjudicate", "--preregistration", str(prereg),
                      "--records", *map(str, records))
    return rc, payload


def _scores(payload: dict) -> dict[str, Any]:
    return payload["cells"][0]["scores"]


def _gates(payload: dict) -> dict[str, Any]:
    return payload["cells"][0]["gates"]


# --- RED: the five fields record ---------------------------------------------------------------------


def test_record_persists_the_five_new_attempt_fields(tmp_path: Path) -> None:
    """A record carrying all five fields: the recorded row carries them verbatim. Today `record` never
    schema-checks the raw observation against the record schema — it runs the typed `_validate_attempt` checks
    (which know nothing of these names) and then copies only `ATTEMPT_METRIC_FIELDS` into the row, so the five
    fields are silently dropped and the row passes its own schema check (exit 0, fields absent)."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"pass_rate": {"threshold": 0.5}})
    attempts = [
        _attempt(1, passed=True, assisted=False, false_stops=1, human_requests=0,
                 reviewer_tokens=100, reviewer_wall_seconds=12.5),
        _attempt(2, passed=True, assisted=True, false_stops=0, human_requests=1,
                 reviewer_tokens=50, reviewer_wall_seconds=7.25),
    ]
    rc, payload, out = _record(repo, tmp_path, "row.json", prereg, attempts, check=False)
    assert rc == 0, payload
    row = json.loads(out.read_text())
    for key, expected in (("assisted", [False, True]), ("false_stops", [1, 0]), ("human_requests", [0, 1]),
                          ("reviewer_tokens", [100, 50]), ("reviewer_wall_seconds", [12.5, 7.25])):
        assert [a.get(key) for a in row["attempts"]] == expected, key


def test_record_rejects_mistyped_new_fields(tmp_path: Path) -> None:
    """Each new field is strictly typed exactly as its frozen sibling: a string `assisted`, a negative
    `false_stops` and a non-finite `reviewer_wall_seconds` are each exit 2 `invalid_counts`. Today the same
    payloads record cleanly (exit 0, `ok: true`): the typed checks do not know the names, so a mistyped value is
    silently dropped with the field."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"pass_rate": {"threshold": 0.5}})
    for bad in ({"assisted": "yes"}, {"false_stops": -1}, {"reviewer_wall_seconds": "x"}):
        attempts = [_attempt(1, passed=True, **bad)]
        rc, payload, _ = _record(repo, tmp_path, "bad.json", prereg, attempts, check=False)
        assert (rc, payload.get("code")) == (2, "invalid_counts"), (bad, payload)


def test_pass_rate_excludes_assisted_attempts(tmp_path: Path) -> None:
    """The brief's assisted rule, exclusion half: attempts with `assisted: true` leave `pass_rate`'s numerator
    and denominator. One assisted pass and one unassisted fail give `pass_rate` 0.0 (1/1 over the unassisted
    attempts), not 0.5 — today the assisted pass is indistinguishable and `pass_rate` is 0.5."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"pass_rate": {"threshold": 0.0}})
    attempts = [_attempt(1, passed=True, assisted=True),
                _attempt(2, passed=False, assisted=False)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["pass_rate"] == 0.0, payload


def test_assisted_rate_reports_the_assisted_share(tmp_path: Path) -> None:
    """The brief's assisted rule, reporting half: the assisted share is its own metric, `assisted_rate` —
    the share of attempts with `assisted: true` over all attempts (2/3 here), direction `max` (a hint is a
    dependence, not an achievement). Today the metric cannot even be named (`unsupported_metric`)."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"assisted_rate": {"threshold": 1.0}})
    attempts = [_attempt(1, passed=True, assisted=True),
                _attempt(2, passed=True, assisted=True),
                _attempt(3, passed=True, assisted=False)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["assisted_rate"] == 2 / 3, payload
    assert _gates(payload)["assisted_rate"]["direction"] == "max", payload


# --- RED: all_repeats_rate ----------------------------------------------------------------------------


def test_all_repeats_rate_scores_unassisted_groups(tmp_path: Path) -> None:
    """R4's «доля задач с успехом во всех повторах»: two task groups, one with every attempt passed and
    unassisted, one with a failed attempt — the rate is 0.5."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"all_repeats_rate": {"threshold": 0.5}},
                                attempts=3)
    attempts = [
        _attempt(1, passed=True, task_id="good"),
        _attempt(2, passed=True, task_id="good"),
        _attempt(3, passed=False, task_id="bad"),
    ]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["all_repeats_rate"] == 0.5, payload


def test_all_repeats_rate_excludes_assisted_groups(tmp_path: Path) -> None:
    """The assisted share is separated: a group whose every attempt passed but one is assisted does not
    count, so `all_repeats_rate` is 0.0 while `pass_rate` is 1.0."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json",
                                {"pass_rate": {"threshold": 0.5}, "all_repeats_rate": {"threshold": 0.0}})
    attempts = [_attempt(1, passed=True, assisted=True, task_id="t1"),
                _attempt(2, passed=True, assisted=False, task_id="t1")]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["pass_rate"] == 1.0, payload
    assert _scores(payload)["all_repeats_rate"] == 0.0, payload


def test_all_repeats_rate_fails_closed_on_partial_assisted_data(tmp_path: Path) -> None:
    """The `_defined` rule: one attempt carrying `assisted` and one omitting it makes the metric
    `metric_not_measured` — partial data never shrinks a denominator."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"all_repeats_rate": {"threshold": 0.5}})
    attempts = [_attempt(1, passed=True, assisted=True, task_id="t1"),
                _attempt(2, passed=True, task_id="t1")]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    # the frozen P13.U3 rule: an unmeasured preregistered metric is a below-threshold failure, exit 4
    # threshold_not_met with the report still emitted (test_u3_scoped_gates.py pins the same outcome)
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert "metric_not_measured:all_repeats_rate" in payload["cells"][0]["failures"], payload
    assert _gates(payload)["all_repeats_rate"]["value"] is None, payload


# --- RED: the count metrics and reviewer cost ----------------------------------------------------------


def test_false_stops_and_human_requests_sum_over_the_cell(tmp_path: Path) -> None:
    """R3's counts: `false_stops` and `human_requests` sum their attempt fields over the cell (the
    `false_accepts` pattern: `false_stops` 1/0 sums to 1, `human_requests` 0/1 sums to 1) and gate `max`."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json",
                                {"false_stops": {"threshold": 2}, "human_requests": {"threshold": 1}})
    attempts = [_attempt(1, passed=True, false_stops=1, human_requests=0),
                _attempt(2, passed=True, false_stops=0, human_requests=1)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["false_stops"] == 1, payload
    assert _scores(payload)["human_requests"] == 1, payload
    assert _gates(payload)["false_stops"]["direction"] == "max", payload


def test_reviewer_tokens_per_pass_uses_the_passing_denominator(tmp_path: Path) -> None:
    """R4's reviewer cost: `reviewer_tokens` summed over the cell divided by the passing count (the
    `tokens_per_pass` denominator); zero passes fails closed with `metric_not_measured`."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"reviewer_tokens_per_pass": {"threshold": 200}})
    attempts = [_attempt(1, passed=True, reviewer_tokens=100),
                _attempt(2, passed=False, reviewer_tokens=50)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["reviewer_tokens_per_pass"] == 150.0, payload
    attempts = [_attempt(1, passed=False, reviewer_tokens=100)]
    _, _, prereg2 = _preregister(repo, tmp_path, "p2.json", {"reviewer_tokens_per_pass": {"threshold": 200}},
                                 attempts=1)
    _, _, row2 = _record(repo, tmp_path, "row2.json", prereg2, attempts)
    rc2, payload2 = _adjudicate(repo, prereg2, row2)
    # the frozen fail-closed rule: zero passes is an unmeasured metric, exit 4 threshold_not_met
    assert (rc2, payload2["code"]) == (4, "threshold_not_met"), payload2
    assert "metric_not_measured:reviewer_tokens_per_pass" in payload2["cells"][0]["failures"], payload2


# --- Controls (pass today, must keep passing) -----------------------------------------------------------


def test_an_old_shape_record_adjudicates_byte_identically(tmp_path: Path) -> None:
    """Additivity, pinned on the whole report: a P13.U3-shaped record (no new field) against a P13.U3-shaped
    preregistration (no new metric) produces today's exact adjudication report — every key of the cell dict
    (scores, gates, uncertainty, failures, gate_verdict, numerator/denominator, attempt_gaps, variation,
    controls, expected_attempts, measured) and today's exit code. `registration_digest` is the one key
    compared modulo the preregistration's own digest (it is copied verbatim from the preregistration file, so
    it equals that digest by construction — the pin re-derives it from the frozen formula rather than trusting
    the copy) and the recorded row's attempt keys are compared as a set (the row is the row `record` wrote, so
    its shape is the additivity pin for `record`)."""
    repo = _repo(tmp_path / "repo")
    metrics = {"pass_rate": {"threshold": 0.5}, "false_accepts": {"threshold": 0}}
    _, _, prereg = _preregister(repo, tmp_path, "p.json", metrics)
    attempts = [_attempt(1, passed=True, false_accepts=0), _attempt(2, passed=False, false_accepts=1)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    # today's exact outcome: pass_rate 0.5 meets 0.5, false_accepts 1 misses the 0 threshold — a measured
    # below-threshold failure, exit 4 threshold_not_met, report still emitted
    assert rc == 4 and payload["code"] == "threshold_not_met", payload
    cell = payload["cells"][0]
    # the preregistration's digest, re-derived from the frozen formula (sha256 of the sorted-JSON binding)
    prereg_doc = json.loads(prereg.read_text())
    sha = git(repo, "rev-parse", "HEAD")
    binding = {
        "cell": CELL, "mode": "live", **VERSIONS, "sha": sha,
        "corpus": sorted([("corpus/benign-01.py", prereg_doc["cells"][0]["corpus"][0]["sha256"]),
                          ("corpus/benign-02.py", prereg_doc["cells"][0]["corpus"][1]["sha256"])]),
        "expected_attempts": 2, "metrics": metrics,
    }
    expected_digest = hashlib.sha256(
        json.dumps({"schema": "lcb-preregistration-v1", "cells": [binding]}, sort_keys=True,
                   ensure_ascii=False).encode("utf-8")).hexdigest()
    # the whole cell dict, key for key, with the digest checked against the re-derived value
    assert cell["registration_digest"] == expected_digest == prereg_doc["registration_digest"], payload
    expected_cell = {
        "attempt_gaps": [],
        "attempts": 2,
        "cell": "claude-bwrap-cli-json-v1",
        "controls_ok": None,
        "controls_total": None,
        "denominator": 0,
        "expected_attempts": 2,
        "failures": ["threshold_not_met:false_accepts"],
        "gate_verdict": False,
        "gates": {
            "false_accepts": {"direction": "max", "met": False, "threshold": 0, "value": 1},
            "pass_rate": {"met": True, "threshold": 0.5, "value": 0.5},
        },
        "measured": True,
        "numerator": 0,
        "registration_digest": expected_digest,
        "scores": {"false_accepts": 1, "pass_rate": 0.5},
        "uncertainty": {"pass_rate": {"high": 0.905469, "low": 0.094531, "n": 2}},
        "variation": {"per_attempt_recall": [None, None], "recall_spread": None},
    }
    assert cell == expected_cell, payload
    # the recorded row's attempt keys: exactly the frozen set, no new name appearing
    row_doc = json.loads(row.read_text())
    assert sorted(row_doc["attempts"][0]) == [
        "attempt", "claimed", "confirmed", "false_accepts", "hits", "invalid_rows",
        "output", "output_digest", "passed", "seeded",
    ], row_doc


def test_an_old_metric_preregistration_keeps_its_digest(tmp_path: Path) -> None:
    """The digest is a pure function of the bound content: a preregistration naming only frozen metrics
    keeps the exact digest the frozen algorithm computes (re-derived here independently, so any change
    to the binding shape or the digest formula for old metrics fails this test)."""
    repo = _repo(tmp_path / "repo")
    metrics = {"pass_rate": {"threshold": 0.5}, "false_accepts": {"threshold": 0}}
    _, payload, out = _preregister(repo, tmp_path, "p.json", metrics)
    prereg = json.loads(out.read_text())
    sha = git(repo, "rev-parse", "HEAD")
    binding = {
        "cell": CELL, "mode": "live", **VERSIONS, "sha": sha,
        "corpus": sorted([("corpus/benign-01.py", prereg["cells"][0]["corpus"][0]["sha256"]),
                          ("corpus/benign-02.py", prereg["cells"][0]["corpus"][1]["sha256"])]),
        "expected_attempts": 2, "metrics": metrics,
    }
    expected = hashlib.sha256(
        json.dumps({"schema": "lcb-preregistration-v1", "cells": [binding]}, sort_keys=True,
                   ensure_ascii=False).encode("utf-8")).hexdigest()
    assert payload["registration_digest"] == expected, (payload["registration_digest"], expected)


def test_self_collects_exact_count() -> None:
    """Pin the exact number of test items in this acceptance file."""
    import ast

    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    tests = [node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]
    assert len(tests) == 12, tests
