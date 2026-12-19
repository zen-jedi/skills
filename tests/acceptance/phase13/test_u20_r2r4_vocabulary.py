"""Assisted attempts, task groups and reviewer costs through the public CLI."""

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


def test_record_persists_the_five_new_attempt_fields(tmp_path: Path) -> None:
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
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"pass_rate": {"threshold": 0.5}})
    for bad in ({"assisted": "yes"}, {"false_stops": -1}, {"human_requests": True},
                {"reviewer_tokens": -1}, {"reviewer_wall_seconds": "x"}):
        attempts = [_attempt(1, passed=True, **bad)]
        rc, payload, _ = _record(repo, tmp_path, "bad.json", prereg, attempts, check=False)
        assert (rc, payload.get("code")) == (2, "invalid_counts"), (bad, payload)


def test_pass_rate_excludes_assisted_attempts(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"pass_rate": {"threshold": 0.0}})
    attempts = [_attempt(1, passed=True, assisted=True),
                _attempt(2, passed=False, assisted=False)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["pass_rate"] == 0.0, payload


def test_assisted_rate_reports_the_assisted_share(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"assisted_rate": {"threshold": 1.0}}, attempts=3)
    attempts = [_attempt(1, passed=True, assisted=True),
                _attempt(2, passed=True, assisted=True),
                _attempt(3, passed=True, assisted=False)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 0, payload
    assert _scores(payload)["assisted_rate"] == 2 / 3, payload
    assert _gates(payload)["assisted_rate"]["direction"] == "max", payload


def test_all_repeats_rate_scores_unassisted_groups(tmp_path: Path) -> None:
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
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"all_repeats_rate": {"threshold": 0.5}})
    attempts = [_attempt(1, passed=True, assisted=True, task_id="t1"),
                _attempt(2, passed=True, task_id="t1")]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert "metric_not_measured:all_repeats_rate" in payload["cells"][0]["failures"], payload
    assert _gates(payload)["all_repeats_rate"]["value"] is None, payload


def test_false_stops_and_human_requests_sum_over_the_cell(tmp_path: Path) -> None:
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
    assert (rc2, payload2["code"]) == (4, "threshold_not_met"), payload2
    assert "metric_not_measured:reviewer_tokens_per_pass" in payload2["cells"][0]["failures"], payload2


def test_an_old_shape_record_adjudicates_byte_identically(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    metrics = {"pass_rate": {"threshold": 0.5}, "false_accepts": {"threshold": 0}}
    _, _, prereg = _preregister(repo, tmp_path, "p.json", metrics)
    attempts = [_attempt(1, passed=True, false_accepts=0), _attempt(2, passed=False, false_accepts=1)]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, payload = _adjudicate(repo, prereg, row)
    assert rc == 4 and payload["code"] == "threshold_not_met", payload
    cell = payload["cells"][0]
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
    row_doc = json.loads(row.read_text())
    assert sorted(row_doc["attempts"][0]) == [
        "attempt", "claimed", "confirmed", "false_accepts", "hits", "invalid_rows",
        "output", "output_digest", "passed", "seeded",
    ], row_doc


def test_an_old_metric_preregistration_keeps_its_digest(tmp_path: Path) -> None:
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


def test_rates_have_independent_wilson_denominators(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    metrics = {key: {"threshold": 0.0} for key in ("pass_rate", "all_repeats_rate")}
    metrics["assisted_rate"] = {"threshold": 1.0}
    _, _, prereg = _preregister(repo, tmp_path, "p.json", metrics, attempts=4)
    attempts = [
        _attempt(1, task_id="a", passed=True, assisted=True),
        _attempt(2, task_id="a", passed=True, assisted=False),
        _attempt(3, task_id="b", passed=True, assisted=False),
        _attempt(4, task_id="c", passed=False, assisted=False),
    ]
    _, _, row = _record(repo, tmp_path, "row.json", prereg, attempts)
    rc, report = _adjudicate(repo, prereg, row)
    assert rc == 0, report
    assert _scores(report) == {"pass_rate": 2 / 3, "assisted_rate": 0.25, "all_repeats_rate": 1 / 3}
    intervals = report["cells"][0]["uncertainty"]
    assert intervals["pass_rate"] == {"n": 3, "low": 0.20766, "high": 0.938508}
    assert intervals["assisted_rate"]["n"] == 4
    assert intervals["all_repeats_rate"]["n"] == 3


def test_assisted_only_or_partial_data_cannot_satisfy_a_pass_gate(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    _, _, prereg = _preregister(repo, tmp_path, "p.json", {"pass_rate": {"threshold": 0}})
    for i, extra in enumerate(({}, {"assisted": True})):
        attempts = [_attempt(1, passed=True, assisted=True), _attempt(2, passed=True, **extra)]
        _, _, row = _record(repo, tmp_path, f"r{i}.json", prereg, attempts)
        rc, report = _adjudicate(repo, prereg, row)
        assert (rc, report["code"]) == (4, "threshold_not_met")
        assert _gates(report)["pass_rate"]["value"] is None
        assert "metric_not_measured:pass_rate" in report["cells"][0]["failures"]
        assert "pass_rate" not in report["cells"][0].get("uncertainty", {})
