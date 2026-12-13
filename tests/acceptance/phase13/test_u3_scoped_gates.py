"""P13.U3 (F11): Directional scoped R1-R4 conformance gates and small-sample uncertainty.

Behavioral: invokes the normal `lcb.py conformance` CLI as a subprocess on benign synthetic
committed corpora and per-attempt output artifacts. No network, no model calls.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import pytest
from p13_helpers import lcb, new_repo, write

REVIEW_CELL = {"host": "opencode", "backend": "none", "profile": "python-public-api"}
BUILD_CELL = {"host": "freehand", "backend": "bwrap", "profile": "records-cli-v1"}
VERSIONS = {
    "host_version": "2.5.1",
    "backend_version": "0.11",
    "profile_version": "v1",
    "model": "glm-5.3",
    "model_version": "glm-5.3",
    "limits": {
        "timeout_seconds": 300,
        "max_output_tokens": 32768,
        "temperature": 0.7,
        "context_tokens": 262144,
    },
}
REVIEW_ATTEMPTS = [
    {
        "attempt": 1,
        "seeded": 4,
        "hits": 3,
        "invalid_rows": 1,
        "claimed": ["d1", "d2", "d3"],
        "confirmed": ["d1", "d2", "d3"],
        "output": "corpus/attempt-1.out",
    },
    {
        "attempt": 2,
        "seeded": 4,
        "hits": 2,
        "invalid_rows": 0,
        "claimed": ["d1", "d2"],
        "confirmed": ["d1", "d2"],
        "output": "corpus/attempt-2.out",
    },
]


def _repo(path: Path, *, num_outputs: int = 6) -> Path:
    files: dict[str, str] = {
        "README.md": "# fixture\n",
        "corpus/benign-01.py": "x = 1\n",
        "corpus/benign-02.py": "y = 2\n",
    }
    for idx in range(1, num_outputs + 1):
        files[f"corpus/attempt-{idx}.out"] = f"attempt output {idx}\n"
        files[f"corpus/build-{idx}.out"] = f"build output {idx}\n"
    return new_repo(path, files=files)


def _cell_spec(
    *,
    cell: dict[str, str] | None = None,
    metrics: dict[str, Any] | None = None,
    attempts: int = 2,
    mode: str = "live",
) -> dict[str, Any]:
    return {
        "cell": cell or REVIEW_CELL,
        "mode": mode,
        **VERSIONS,
        "expected_attempts": attempts,
        "corpus": [{"path": "corpus/benign-01.py"}, {"path": "corpus/benign-02.py"}],
        "metrics": metrics or {"recall": {"threshold": 0.5}},
    }


def _observation(
    *,
    cell: dict[str, str] | None = None,
    attempts: list[dict[str, Any]] | None = None,
    state: str = "live",
) -> dict[str, Any]:
    return {
        "cell": cell or REVIEW_CELL,
        "state": state,
        **VERSIONS,
        "attempts": attempts if attempts is not None else REVIEW_ATTEMPTS,
        "artifacts": ["corpus/benign-01.py"],
    }


def _preregister(
    repo: Path,
    tmp: Path,
    name: str = "prereg.json",
    *,
    cells: list[dict[str, Any]] | None = None,
    expected_rc: int = 0,
    **cell_kwargs: Any,
) -> tuple[int, dict[str, Any], Path]:
    doc = {"cells": cells if cells is not None else [_cell_spec(**cell_kwargs)]}
    cells_path = write(tmp, f"cells-{name}", json.dumps(doc))
    out = tmp / name
    rc, payload = lcb(repo, "conformance", "preregister", "--cells", str(cells_path), "--output", str(out))
    if expected_rc is not None:
        assert rc == expected_rc, payload
    return rc, payload, out


def _record(
    repo: Path,
    tmp: Path,
    name: str,
    *,
    preregistration: Path | None = None,
    observation: dict[str, Any] | None = None,
    expected_rc: int = 0,
) -> tuple[int, dict[str, Any], Path]:
    obs_path = write(tmp, f"obs-{name}", json.dumps(observation or _observation()))
    out = tmp / name
    args = ["record", "--observation", str(obs_path), "--output", str(out)]
    if preregistration is not None:
        args += ["--preregistration", str(preregistration)]
    rc, payload = lcb(repo, "conformance", *args)
    if expected_rc is not None:
        assert rc == expected_rc, payload
    return rc, payload, out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wilson_95(k: int, n: int) -> tuple[float, float]:
    z = 1.959963984540054
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return max(0.0, round(center - half, 6)), min(1.0, round(center + half, 6))


def test_legacy_preregistration_digest_and_gate_shape_stay_byte_compatible(tmp_path: Path) -> None:
    """Omitting `direction` on legacy review metrics keeps the exact Phase 13 v1 digest and gate shape."""
    repo = _repo(tmp_path / "repo")
    _, _, prereg_path = _preregister(repo, tmp_path, metrics={"recall": {"threshold": 0.5}})
    prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
    cell_bound = prereg["cells"][0]
    expected_reg = {
        "schema": "lcb-preregistration-v1",
        "cells": [
            {
                "cell": REVIEW_CELL,
                "mode": "live",
                "host_version": VERSIONS["host_version"],
                "backend_version": VERSIONS["backend_version"],
                "profile_version": VERSIONS["profile_version"],
                "model": VERSIONS["model"],
                "model_version": VERSIONS["model_version"],
                "limits": VERSIONS["limits"],
                "sha": cell_bound["sha"],
                "corpus": sorted([
                    ["corpus/benign-01.py", _sha(repo / "corpus/benign-01.py")],
                    ["corpus/benign-02.py", _sha(repo / "corpus/benign-02.py")],
                ]),
                "expected_attempts": 2,
                "metrics": {"recall": {"threshold": 0.5}},
            }
        ],
    }
    expected_digest = hashlib.sha256(
        json.dumps(expected_reg, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    assert prereg["registration_digest"] == expected_digest
    _, _, row_path = _record(repo, tmp_path, "row.json", preregistration=prereg_path)
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(row_path)
    )
    assert rc == 0 and payload["ok"] is True, payload
    assert payload["cells"][0]["gates"]["recall"] == {"value": 0.625, "threshold": 0.5, "met": True}


def test_preregister_accepts_directional_r2_r3_r4_metrics_and_binds_direction_in_digest(tmp_path: Path) -> None:
    """All R2-R4 metrics preregister cleanly (including thresholds > 1) and explicit direction binds the digest."""
    repo = _repo(tmp_path / "repo")
    metrics_default = {
        "pass_rate": {"threshold": 0.8},
        "first_attempt_rate": {"threshold": 0.6},
        "false_accepts": {"threshold": 0},
        "duplicate_integrations": {"threshold": 0},
        "timeout_rate": {"threshold": 0.2},
        "p50_wall_seconds": {"threshold": 150.0},
        "p95_wall_seconds": {"threshold": 300.0},
        "tokens_per_pass": {"threshold": 50000},
    }
    _, p_default, _ = _preregister(repo, tmp_path, "p-default.json", cell=BUILD_CELL, attempts=5, metrics=metrics_default)
    metrics_explicit_max = {**metrics_default, "p95_wall_seconds": {"threshold": 300.0, "direction": "max"}}
    _, p_max, _ = _preregister(repo, tmp_path, "p-max.json", cell=BUILD_CELL, attempts=5, metrics=metrics_explicit_max)
    metrics_explicit_min = {**metrics_default, "p95_wall_seconds": {"threshold": 300.0, "direction": "min"}}
    _, p_min, _ = _preregister(repo, tmp_path, "p-min.json", cell=BUILD_CELL, attempts=5, metrics=metrics_explicit_min)
    assert p_default["registration_digest"] != p_max["registration_digest"]
    assert p_max["registration_digest"] != p_min["registration_digest"]


def test_preregister_rejects_invalid_directions_and_out_of_range_thresholds(tmp_path: Path) -> None:
    """Bad directions and out-of-range thresholds fail closed as exit 2 `invalid_preregistration`."""
    repo = _repo(tmp_path / "repo")
    bad_metrics = [
        {"recall": {"threshold": 0.5, "direction": "eq"}},
        {"recall": {"threshold": 0.5, "direction": True}},
        {"pass_rate": {"threshold": 1.5}},
        {"first_attempt_rate": {"threshold": 1.01}},
        {"timeout_rate": {"threshold": 1.1}},
        {"p95_wall_seconds": {"threshold": -1}},
        {"false_accepts": {"threshold": -1}},
        {"tokens_per_pass": {"threshold": True}},
    ]
    for idx, metrics in enumerate(bad_metrics):
        rc, payload, _ = _preregister(repo, tmp_path, f"bad-{idx}.json", metrics=metrics, expected_rc=2)
        assert (rc, payload["code"]) == (2, "invalid_preregistration"), (metrics, payload)


def test_record_persists_r2_r3_r4_attempt_fields_and_keeps_portable_payload(tmp_path: Path) -> None:
    """Optional R2-R4 attempt metrics round-trip through `conformance record` with no absolute paths."""
    repo = _repo(tmp_path / "repo")
    attempts = [
        {
            "attempt": 1,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": "corpus/build-1.out",
            "task_id": "json",
            "passed": True,
            "timed_out": False,
            "false_accepts": 0,
            "duplicate_integrations": 0,
            "wall_seconds": 42.5,
            "tokens": 12000,
        },
        {
            "attempt": 2,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": "corpus/build-2.out",
            "task_id": "jsonl",
            "passed": False,
            "timed_out": True,
            "false_accepts": 0,
            "duplicate_integrations": 0,
            "wall_seconds": 300.0,
            "tokens": 18500,
        },
    ]
    _, _, out_path = _record(repo, tmp_path, "r24.json", observation=_observation(cell=BUILD_CELL, attempts=attempts))
    raw_text = out_path.read_text(encoding="utf-8")
    assert str(tmp_path) not in raw_text and str(repo) not in raw_text
    row = json.loads(raw_text)
    assert row["attempts"][0]["task_id"] == "json"
    assert row["attempts"][0]["passed"] is True
    assert row["attempts"][0]["wall_seconds"] == 42.5
    assert row["attempts"][0]["tokens"] == 12000
    assert row["attempts"][1]["timed_out"] is True
    assert row["attempts"][1]["false_accepts"] == 0
    assert row["attempts"][1]["duplicate_integrations"] == 0


def test_record_rejects_contradictory_and_non_integer_r2_r4_fields(tmp_path: Path) -> None:
    """Contradictory (`passed` + `timed_out`) or mistyped R2-R4 fields fail as exit 2 `invalid_counts`."""
    repo = _repo(tmp_path / "repo")
    base = {
        "attempt": 1,
        "seeded": 0,
        "hits": 0,
        "invalid_rows": 0,
        "claimed": [],
        "confirmed": [],
        "output": "corpus/build-1.out",
    }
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
        {**base, "task_id": ""},
    ]
    for idx, bad in enumerate(bad_attempts):
        rc, payload, _ = _record(
            repo,
            tmp_path,
            f"bad-{idx}.json",
            observation=_observation(cell=BUILD_CELL, attempts=[bad]),
            expected_rc=2,
        )
        assert (rc, payload["code"]) == (2, "invalid_counts"), (bad, payload)


def test_r2_build_only_cell_adjudicates_without_seeded_defects(tmp_path: Path) -> None:
    """A `seeded == 0` build cell adjudicates R2/R3 gates without `zero_denominator`; `recall` still refuses."""
    repo = _repo(tmp_path / "repo")
    attempts = [
        {
            "attempt": idx,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": f"corpus/build-{idx}.out",
            "passed": idx <= 4,
            "false_accepts": 0,
            "duplicate_integrations": 0,
        }
        for idx in range(1, 6)
    ]
    _, _, prereg_path = _preregister(
        repo,
        tmp_path,
        "build.json",
        cell=BUILD_CELL,
        attempts=5,
        metrics={
            "pass_rate": {"threshold": 0.8},
            "false_accepts": {"threshold": 0},
            "duplicate_integrations": {"threshold": 0},
        },
    )
    _, _, row_path = _record(
        repo,
        tmp_path,
        "build-row.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(row_path)
    )
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is True
    assert cell["scores"]["pass_rate"] == 0.8
    assert cell["scores"]["false_accepts"] == 0
    assert cell["scores"]["duplicate_integrations"] == 0
    assert "recall" not in cell["scores"]

    # Control: if `recall` IS preregistered on `seeded == 0`, `zero_denominator` stays enforced.
    _, _, recall_prereg = _preregister(
        repo, tmp_path, "recall-zero.json", cell=BUILD_CELL, attempts=5, metrics={"recall": {"threshold": 0.5}}
    )
    _, _, recall_row = _record(
        repo,
        tmp_path,
        "recall-zero-row.json",
        preregistration=recall_prereg,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(recall_prereg), "--records", str(recall_row)
    )
    assert (rc, payload["code"]) == (2, "zero_denominator"), payload


def test_max_direction_gates_enforce_upper_bounds_for_r3_and_r4(tmp_path: Path) -> None:
    """Upper-bound (`max`) metrics pass when <= threshold and fail exit 4 `threshold_not_met` when > threshold."""
    repo = _repo(tmp_path / "repo")
    base_attempts = [
        {
            "attempt": 1,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": "corpus/build-1.out",
            "passed": True,
            "false_accepts": 0,
            "wall_seconds": 120.0,
        },
        {
            "attempt": 2,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": "corpus/build-2.out",
            "passed": True,
            "false_accepts": 1,
            "wall_seconds": 350.0,
        },
    ]
    _, _, prereg_path = _preregister(
        repo,
        tmp_path,
        "max.json",
        cell=BUILD_CELL,
        attempts=2,
        metrics={"false_accepts": {"threshold": 0}, "p95_wall_seconds": {"threshold": 300.0}},
    )
    _, _, bad_row = _record(
        repo,
        tmp_path,
        "bad-max.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=base_attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(bad_row)
    )
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is False
    assert cell["gates"]["false_accepts"] == {"value": 1, "threshold": 0, "met": False, "direction": "max"}
    assert cell["gates"]["p95_wall_seconds"] == {"value": 350.0, "threshold": 300.0, "met": False, "direction": "max"}

    ok_attempts = [dict(base_attempts[0]), {**base_attempts[1], "false_accepts": 0, "wall_seconds": 300.0}]
    _, _, ok_row = _record(
        repo,
        tmp_path,
        "ok-max.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=ok_attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(ok_row)
    )
    assert rc == 0 and payload["ok"] is True, payload
    assert payload["cells"][0]["gates"]["false_accepts"]["met"] is True
    assert payload["cells"][0]["gates"]["p95_wall_seconds"]["met"] is True


def test_first_attempt_rate_groups_by_task_id_or_single_stream(tmp_path: Path) -> None:
    """`first_attempt_rate` takes the lowest attempt number per `task_id` (or globally when absent)."""
    repo = _repo(tmp_path / "repo")
    # 3 tasks x 2 attempts = 6 attempts. Earliest attempts: json#1=True, jsonl#2=False, sqlite#3=True -> 2/3.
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
    _, _, prereg_high = _preregister(
        repo, tmp_path, "first-high.json", cell=BUILD_CELL, attempts=6, metrics={"first_attempt_rate": {"threshold": 0.8}}
    )
    _, _, row_high = _record(
        repo,
        tmp_path,
        "first-row.json",
        preregistration=prereg_high,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_high), "--records", str(row_high)
    )
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert payload["cells"][0]["scores"]["first_attempt_rate"] == pytest.approx(2.0 / 3.0)

    _, _, prereg_low = _preregister(
        repo, tmp_path, "first-low.json", cell=BUILD_CELL, attempts=6, metrics={"first_attempt_rate": {"threshold": 0.6}}
    )
    _, _, row_low = _record(
        repo,
        tmp_path,
        "first-row-low.json",
        preregistration=prereg_low,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_low), "--records", str(row_low)
    )
    assert rc == 0 and payload["ok"] is True, payload

    # Single-stream (no task_id): attempt 1 failed, attempt 2 passed -> first_attempt_rate == 0.0.
    single_attempts = [
        {"attempt": 1, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-1.out", "passed": False},
        {"attempt": 2, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": "corpus/build-2.out", "passed": True},
    ]
    _, _, prereg_single = _preregister(
        repo,
        tmp_path,
        "first-single.json",
        cell=BUILD_CELL,
        attempts=2,
        metrics={"first_attempt_rate": {"threshold": 0.5}, "pass_rate": {"threshold": 0.5}},
    )
    _, _, row_single = _record(
        repo,
        tmp_path,
        "first-single-row.json",
        preregistration=prereg_single,
        observation=_observation(cell=BUILD_CELL, attempts=single_attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_single), "--records", str(row_single)
    )
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    assert payload["cells"][0]["scores"]["first_attempt_rate"] == 0.0
    assert payload["cells"][0]["scores"]["pass_rate"] == 0.5


def test_r4_latency_percentiles_and_tokens_per_pass_include_failed_attempts(tmp_path: Path) -> None:
    """Nearest-rank `p50_wall_seconds`/`p95_wall_seconds`, `timeout_rate`, and `tokens_per_pass` count all attempts."""
    repo = _repo(tmp_path / "repo")
    # 5 attempts: wall = [10, 20, 30, 40, 100], p50 = 30.0, p95 = 100.0; 1 timeout -> 0.2;
    # 4 passed, total tokens = 1000+2000+3000+4000+6000 = 16000 -> tokens_per_pass = 4000.0.
    specs = [
        (1, 10.0, 1000, True, False),
        (2, 20.0, 2000, True, False),
        (3, 30.0, 3000, True, False),
        (4, 40.0, 4000, True, False),
        (5, 100.0, 6000, False, True),
    ]
    attempts = [
        {
            "attempt": idx,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": f"corpus/build-{idx}.out",
            "wall_seconds": wall,
            "tokens": toks,
            "passed": ok,
            "timed_out": tout,
        }
        for idx, wall, toks, ok, tout in specs
    ]
    _, _, prereg_path = _preregister(
        repo,
        tmp_path,
        "r4.json",
        cell=BUILD_CELL,
        attempts=5,
        metrics={
            "p50_wall_seconds": {"threshold": 30.0},
            "p95_wall_seconds": {"threshold": 100.0},
            "timeout_rate": {"threshold": 0.2},
            "tokens_per_pass": {"threshold": 4000.0},
        },
    )
    _, _, row_path = _record(
        repo,
        tmp_path,
        "r4-row.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(row_path)
    )
    assert rc == 0 and payload["ok"] is True, payload
    scores = payload["cells"][0]["scores"]
    assert scores["p50_wall_seconds"] == 30.0
    assert scores["p95_wall_seconds"] == 100.0
    assert scores["timeout_rate"] == pytest.approx(0.2)
    assert scores["tokens_per_pass"] == 4000.0


def test_tokens_per_pass_with_zero_passes_reports_metric_not_measured(tmp_path: Path) -> None:
    """Zero passing attempts never divides by zero or reports `0`; emits `metric_not_measured:tokens_per_pass`."""
    repo = _repo(tmp_path / "repo")
    attempts = [
        {
            "attempt": idx,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": f"corpus/build-{idx}.out",
            "tokens": 5000,
            "passed": False,
            "timed_out": True,
        }
        for idx in (1, 2)
    ]
    _, _, prereg_path = _preregister(
        repo,
        tmp_path,
        "tpp0.json",
        cell=BUILD_CELL,
        attempts=2,
        metrics={"tokens_per_pass": {"threshold": 10000}},
    )
    _, _, row_path = _record(
        repo,
        tmp_path,
        "tpp0-row.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(row_path)
    )
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is False
    assert "metric_not_measured:tokens_per_pass" in cell["failures"]
    assert cell["gates"]["tokens_per_pass"] == {
        "value": None,
        "threshold": 10000,
        "met": None,
        "direction": "max",
    }


def test_partial_attempt_metrics_fail_closed_without_shrinking_denominator(tmp_path: Path) -> None:
    """If any attempt omits an R2-R4 field, that metric is `metric_not_measured` rather than shrinking n."""
    repo = _repo(tmp_path / "repo")
    attempts = [
        {
            "attempt": 1,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": "corpus/build-1.out",
            "passed": True,
            "wall_seconds": 15.0,
            "false_accepts": 0,
        },
        {
            "attempt": 2,
            "seeded": 0,
            "hits": 0,
            "invalid_rows": 0,
            "claimed": [],
            "confirmed": [],
            "output": "corpus/build-2.out",
        },
    ]
    _, _, prereg_path = _preregister(
        repo,
        tmp_path,
        "partial.json",
        cell=BUILD_CELL,
        attempts=2,
        metrics={
            "pass_rate": {"threshold": 0.5},
            "p95_wall_seconds": {"threshold": 300.0},
            "false_accepts": {"threshold": 0},
        },
    )
    _, _, row_path = _record(
        repo,
        tmp_path,
        "partial-row.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(row_path)
    )
    assert (rc, payload["code"]) == (4, "threshold_not_met"), payload
    cell = payload["cells"][0]
    assert cell["gate_verdict"] is False
    for metric in ("pass_rate", "p95_wall_seconds", "false_accepts"):
        assert f"metric_not_measured:{metric}" in cell["failures"]
        assert cell["gates"][metric]["value"] is None and cell["gates"][metric]["met"] is None


def test_adjudicate_reports_exact_wilson_95_uncertainty_for_rate_metrics(tmp_path: Path) -> None:
    """Measured cells report exact 95% Wilson score intervals for defined rate metrics without changing scores."""
    repo = _repo(tmp_path / "repo")
    attempts = [
        {**REVIEW_ATTEMPTS[0], "passed": True, "timed_out": False},
        {**REVIEW_ATTEMPTS[1], "passed": False, "timed_out": True},
    ]
    _, _, prereg_path = _preregister(
        repo,
        tmp_path,
        "wilson.json",
        cell=REVIEW_CELL,
        attempts=2,
        metrics={"recall": {"threshold": 0.5}, "pass_rate": {"threshold": 0.5}},
    )
    _, _, row_path = _record(
        repo,
        tmp_path,
        "wilson-row.json",
        preregistration=prereg_path,
        observation=_observation(cell=REVIEW_CELL, attempts=attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(row_path)
    )
    assert rc == 0 and payload["ok"] is True, payload
    cell = payload["cells"][0]
    assert cell["scores"]["recall"] == 0.625
    unc = cell["uncertainty"]
    r_lo, r_hi = _wilson_95(5, 8)
    assert unc["recall"] == {"low": r_lo, "high": r_hi, "n": 8}
    p_lo, p_hi = _wilson_95(1, 2)
    assert unc["pass_rate"] == {"low": p_lo, "high": p_hi, "n": 2}
    assert 0.0 <= unc["recall"]["low"] <= 0.625 <= unc["recall"]["high"] <= 1.0


def test_protocol_json_r1_r4_combined_cell_adjudicates_end_to_end(tmp_path: Path) -> None:
    """A single preregistration spanning an R1 review cell and an R2-R4 build cell adjudicates independently."""
    repo = _repo(tmp_path / "repo")
    review_spec = _cell_spec(
        cell=REVIEW_CELL,
        attempts=2,
        metrics={
            "recall": {"threshold": 0.85},
            "precision": {"threshold": 0.90},
            "false_accepts": {"threshold": 0},
        },
    )
    build_spec = _cell_spec(
        cell=BUILD_CELL,
        attempts=5,
        metrics={
            "pass_rate": {"threshold": 0.80},
            "duplicate_integrations": {"threshold": 0},
            "p95_wall_seconds": {"threshold": 300.0},
            "tokens_per_pass": {"threshold": 50000},
        },
    )
    _, _, prereg_path = _preregister(repo, tmp_path, "combo.json", cells=[review_spec, build_spec])
    review_attempts = [
        {"attempt": 1, "seeded": 10, "hits": 9, "invalid_rows": 0, "claimed": [f"c{i}" for i in range(9)],
         "confirmed": [f"c{i}" for i in range(9)], "output": "corpus/attempt-1.out", "false_accepts": 0},
        {"attempt": 2, "seeded": 10, "hits": 9, "invalid_rows": 0, "claimed": [f"c{i}" for i in range(9)],
         "confirmed": [f"c{i}" for i in range(9)], "output": "corpus/attempt-2.out", "false_accepts": 0},
    ]
    build_attempts = [
        {"attempt": idx, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
         "output": f"corpus/build-{idx}.out", "passed": idx <= 4, "duplicate_integrations": 0,
         "wall_seconds": 100.0 + idx * 10.0, "tokens": 20000}
        for idx in range(1, 6)
    ]
    _, _, rev_row = _record(
        repo,
        tmp_path,
        "rev.json",
        preregistration=prereg_path,
        observation=_observation(cell=REVIEW_CELL, attempts=review_attempts),
    )
    _, _, bld_row = _record(
        repo,
        tmp_path,
        "bld.json",
        preregistration=prereg_path,
        observation=_observation(cell=BUILD_CELL, attempts=build_attempts),
    )
    rc, payload = lcb(
        repo, "conformance", "adjudicate", "--preregistration", str(prereg_path), "--records", str(rev_row), str(bld_row)
    )
    assert rc == 0 and payload["ok"] is True, payload
    verdicts = {c["cell"]: c["gate_verdict"] for c in payload["cells"]}
    assert verdicts == {
        "opencode-none-python-public-api": True,
        "freehand-bwrap-records-cli-v1": True,
    }


def test_self_collects_exact_count() -> None:
    """Pin the exact number of test items in this acceptance file."""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    tests = [node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]
    assert len(tests) == 14, tests
