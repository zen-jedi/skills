"""F11 distribution/qualification evidence: per-cell conformance rows, preregistration and adjudication.

One command family (`lcb conformance record|show|preregister|adjudicate`) with explicit input and
output paths. A factual row binds the exact Git SHA and the actual Git tree object, host/model/backend/
profile pins, run mode, limits and digests computed from the actually supplied files; the single state
enum is ``live | hermetic | unavailable`` (a reason is mandatory for ``unavailable``, which counts as
unmeasured). Preregistration binds immutable cell definitions, held-out corpus hashes, expected attempt
counts, prespecified metrics and thresholds into a registration digest that is independent of cell order
and recording date; adjudication checks that digest plus record identity, refuses incomplete or reused
evidence, and reports per-cell numerator/denominator, failure reasons and score variability. Owner
labels (confirmed findings) stay separate from raw observation fields. A row recorded with
``--preregistration`` binds that preregistration's digest, corpus digests and declared mode; only such
a row can qualify. No chronology is claimed from local timestamps: the binding is the published
registration digest plus the row's own digests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from . import schema_check
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    head_sha,
    json_emit,
    repo_root,
    run_git,
)

VERSION = "1.0"
STATES = ("live", "hermetic", "unavailable")
MEASURED_STATES = ("live", "hermetic")
# Shipped inventories (SUPPORT.md host matrix, profiles/): no speculative combinations.
# `freehand` is a genuine runner identity for conformance evidence only: recording a cell for it
# never claims interactive policy support for that host (that is pack.py's verification surface).
HOSTS = frozenset({"agy", "claude", "codex", "cursor", "aider", "freehand", "gemini", "muse",
                   "omp", "opencode", "pi", "zcode"})
# Metrics the adjudicator can actually compute. Anything else is refused at preregistration, not
# silently scored as unmeasured after a run.
# R1-R4 gate metrics: three review metrics plus the directional R2-R4 build metrics
# (pass rate, first-attempt rate, integrity counts, timeout rate, latency percentiles, token cost).
SUPPORTED_METRICS = frozenset({
    "recall", "precision", "control_quality",
    "pass_rate", "first_attempt_rate", "false_accepts", "duplicate_integrations", "timeout_rate",
    "p50_wall_seconds", "p95_wall_seconds", "tokens_per_pass",
})
# Gate direction defaults (R1-R4): "min" passes on value >= threshold, "max" on value <= threshold.
DEFAULT_DIRECTIONS = {
    "recall": "min", "precision": "min", "control_quality": "min",
    "pass_rate": "min", "first_attempt_rate": "min",
    "false_accepts": "max", "duplicate_integrations": "max", "timeout_rate": "max",
    "p50_wall_seconds": "max", "p95_wall_seconds": "max", "tokens_per_pass": "max",
}
# Rate metrics are proportions: their thresholds stay within [0, 1] (count/latency/token metrics
# allow any finite threshold >= 0).
RATE_METRICS = frozenset({"recall", "precision", "control_quality", "pass_rate", "first_attempt_rate",
                          "timeout_rate"})
# Optional R2-R4 attempt fields validated and copied verbatim into recorded rows.
ATTEMPT_METRIC_FIELDS = ("passed", "timed_out", "false_accepts", "duplicate_integrations", "wall_seconds",
                         "tokens", "task_id")
# Small-sample 95% Wilson score interval (normal quantile for a two-sided 95% confidence level).
WILSON_Z = 1.959963984540054
# Metrics computed from the optional per-attempt R2-R4 fields.
R2R4_METRICS = ("pass_rate", "first_attempt_rate", "false_accepts", "duplicate_integrations",
                "timeout_rate", "p50_wall_seconds", "p95_wall_seconds", "tokens_per_pass")
BACKENDS = frozenset({"bwrap", "none"})
# The shipped `profiles/` inventory at this revision: the legacy service profiles plus the
# versioned F12 `python-library-v1` / `browser-static-v1` profiles (spec version 2.1). A
# profile here is an evidence name for a cell only; version-bound observer pins stay
# `project_cli`'s separate explicit contract.
PROFILES = frozenset({"browser-static-v1", "cli-json-v1", "http-sqlite-v1", "python-library-v1",
                      "python-public-api", "queue-worker-v1", "records-cli-v1"})
_SOURCE_SUBDIRS = ("scripts", "skills", "adapters", "schemas", "profiles")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_REL_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]*$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _schema(name: str) -> dict[str, Any]:
    path = Path(__file__).resolve().parents[2] / "schemas" / name
    try:
        return schema_check.read_schema(path)
    except schema_check.SchemaError as exc:
        raise LcbError(
            f"lcb cannot use {path} to check conformance evidence: {exc}. Next: reinstall lcb.",
            EXIT_CLI_ERROR,
            code="conformance_schema_unsupported",
        ) from exc


def _load(path: Path, code: str) -> Any:
    try:
        return schema_check.load_json(path.read_bytes())
    except (OSError, ValueError, RecursionError) as exc:
        raise LcbError(f"{path} is not one strict JSON document ({exc})", EXIT_CLI_ERROR, code=code) from exc


def _check(instance: Any, schema: dict[str, Any], path: str, code: str) -> None:
    failure = schema_check.first_failure(instance, schema)
    if failure:
        raise LcbError(f"{path} {failure[0]} {failure[2]}", EXIT_CLI_ERROR, code=code,
                       details={"pointer": failure[0], "keyword": failure[1]})


def _repo_file(root: Path, rel: Any, code: str, what: str) -> Path:
    """Resolve one repo-relative evidence path from untrusted input; refuse anything else."""
    if not isinstance(rel, str) or not _REL_RE.fullmatch(rel) or rel.startswith("/") or ".." in Path(rel).parts:
        raise LcbError(f"{what} path {rel!r} is not a safe repo-relative path", EXIT_CLI_ERROR, code=code)
    source = root / rel
    # A symlink or special file is never accepted as supplied evidence bytes.
    if not source.is_file() or source.is_symlink():
        raise LcbError(f"{what} {rel} is not a regular file in the repository", EXIT_CLI_ERROR, code=code)
    return source


def _tree_oid(root: Path, sha: str) -> str:
    """The actual Git tree object of commit `sha` (not a working-state hash)."""
    res = run_git(root, ["rev-parse", f"{sha}^{{tree}}"])
    if res.returncode != 0:
        raise LcbError(f"cannot resolve the Git tree object of commit {sha}", EXIT_POLICY_FAIL,
                       code="identity_mismatch")
    tree = res.stdout.strip()
    if not _SHA_RE.fullmatch(tree):
        raise LcbError(f"git returned a noncommit tree id for {sha}", EXIT_POLICY_FAIL, code="identity_mismatch")
    return tree


def _bound_sha(root: Path) -> str:
    sha = head_sha(root)
    if sha is None or not _SHA_RE.fullmatch(sha or ""):
        raise LcbError("the repository has no commit to bind evidence to", EXIT_POLICY_FAIL, code="identity_mismatch")
    return sha


def _cell(cell: Any, path: str) -> dict[str, Any]:
    if not isinstance(cell, dict):
        raise LcbError(f"{path}: cell must be an object", EXIT_CLI_ERROR, code="invalid_conformance_args")
    for key in ("host", "backend", "profile"):
        value = cell.get(key)
        if not isinstance(value, str):
            raise LcbError(f"{path}: cell.{key} must be a string", EXIT_CLI_ERROR, code="invalid_conformance_args")
    unknown = []
    if cell["host"] not in HOSTS:
        unknown.append(f"host {cell['host']!r}")
    if cell["backend"] not in BACKENDS:
        unknown.append(f"backend {cell['backend']!r}")
    if cell["profile"] not in PROFILES:
        unknown.append(f"profile {cell['profile']!r}")
    if unknown:
        raise LcbError(
            f"{path}: {' and '.join(unknown)} not in the shipped inventories",
            EXIT_CLI_ERROR,
            code="invalid_conformance_args",
            details={"hosts": sorted(HOSTS), "backends": sorted(BACKENDS), "profiles": sorted(PROFILES)},
        )
    return {"host": cell["host"], "backend": cell["backend"], "profile": cell["profile"]}


def _cell_id(cell: dict[str, Any]) -> str:
    return f"{cell['host']}-{cell['backend']}-{cell['profile']}"


def _count(attempt: dict[str, Any], key: str, where: str, minimum: int = 0) -> int:
    """One integer count: booleans, floats and nonfinite values are refused."""
    value = attempt.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise LcbError(f"{where}: {key} must be an integer count, not {type(value).__name__}",
                       EXIT_CLI_ERROR, code="invalid_counts")
    if value < minimum:
        raise LcbError(f"{where}: {key} must be >= {minimum}", EXIT_CLI_ERROR, code="invalid_counts")
    return value


def _count_list(attempt: dict[str, Any], key: str, where: str) -> list[str]:
    value = attempt.get(key)
    if not isinstance(value, list) or not all(isinstance(i, str) and i for i in value):
        raise LcbError(f"{where}: {key} must be an array of finding ids", EXIT_CLI_ERROR, code="invalid_counts")
    if len(set(value)) != len(value):
        raise LcbError(f"{where}: {key} repeats an id", EXIT_CLI_ERROR, code="invalid_counts")
    return value


def _validate_attempt(attempt: Any, where: str) -> None:
    """One raw observation attempt: honest integer counts, ids within claims, and actual output bytes.

    Shared by both readers (`record` and `adjudicate`), so a row is validated identically wherever
    it enters.
    """
    if not isinstance(attempt, dict):
        raise LcbError(f"{where}: each attempt must be an object", EXIT_CLI_ERROR, code="invalid_conformance_args")
    _count(attempt, "attempt", where, minimum=1)
    # seeded may be 0: a correctly recorded control-only attempt has no recall denominator
    seeded = _count(attempt, "seeded", where, minimum=0)
    hits = _count(attempt, "hits", where)
    invalid_rows = _count(attempt, "invalid_rows", where)
    if hits + invalid_rows > seeded:
        raise LcbError(f"{where}: hits {hits} + invalid_rows {invalid_rows} exceed seeded {seeded}",
                       EXIT_CLI_ERROR, code="overclaimed_hits")
    # Observed controls stay separate from the defect score: they never enter seeded/hits.
    for key in ("controls_total", "controls_ok"):
        if key in attempt and attempt[key] is not None:
            _count(attempt, key, where)
    controls_total = attempt.get("controls_total") or 0
    controls_ok = attempt.get("controls_ok") or 0
    if controls_ok > controls_total:
        raise LcbError(f"{where}: controls_ok {controls_ok} exceeds controls_total {controls_total}",
                       EXIT_CLI_ERROR, code="invalid_counts")
    claimed = _count_list(attempt, "claimed", where)
    confirmed = _count_list(attempt, "confirmed", where)
    if len(confirmed) > len(claimed):
        raise LcbError(f"{where}: {len(confirmed)} confirmed ids exceed {len(claimed)} claimed ids",
                       EXIT_CLI_ERROR, code="overclaimed_hits")
    over = sorted(set(confirmed) - set(claimed))
    if over:
        raise LcbError(f"{where}: confirmed ids not among the claimed ids: {over}",
                       EXIT_CLI_ERROR, code="overclaimed_hits")
    # Optional additive R2-R4 attempt fields: strictly typed, never silently coerced. A partial
    # field is allowed here (adjudication fails that metric closed instead of shrinking the
    # denominator), but a mistyped or contradictory field never enters a recorded row.
    if "passed" in attempt and not isinstance(attempt["passed"], bool):
        raise LcbError(f"{where}: passed must be a boolean, not {type(attempt['passed']).__name__}",
                       EXIT_CLI_ERROR, code="invalid_counts")
    if "timed_out" in attempt and not isinstance(attempt["timed_out"], bool):
        raise LcbError(f"{where}: timed_out must be a boolean, not {type(attempt['timed_out']).__name__}",
                       EXIT_CLI_ERROR, code="invalid_counts")
    if attempt.get("passed") is True and attempt.get("timed_out") is True:
        # one attempt cannot both pass and time out: a contradictory row is refused, never averaged
        raise LcbError(f"{where}: an attempt cannot be both passed and timed_out",
                       EXIT_CLI_ERROR, code="invalid_counts")
    if "false_accepts" in attempt:
        _count(attempt, "false_accepts", where)
    if "duplicate_integrations" in attempt:
        _count(attempt, "duplicate_integrations", where)
    if "tokens" in attempt:
        _count(attempt, "tokens", where)
    if "wall_seconds" in attempt:
        wall = attempt["wall_seconds"]
        if isinstance(wall, bool) or not isinstance(wall, (int, float)) or not math.isfinite(wall) or wall < 0:
            raise LcbError(f"{where}: wall_seconds must be a finite number >= 0", EXIT_CLI_ERROR,
                           code="invalid_counts")
    if "task_id" in attempt and not (isinstance(attempt["task_id"], str) and attempt["task_id"].strip()):
        raise LcbError(f"{where}: task_id must be a non-empty string", EXIT_CLI_ERROR, code="invalid_counts")


def _validate_row(row: Any, path: str) -> None:
    """Typed checks beyond the schema: exact state enum, mandatory reasons, per-attempt honesty.

    Shared by both readers (`record` writes only rows that pass, `show`/`adjudicate` read only rows
    that pass).
    """
    if not isinstance(row, dict):
        raise LcbError(f"{path} must hold one object", EXIT_CLI_ERROR, code="invalid_conformance_row")
    state = row.get("state")
    if state not in STATES:
        raise LcbError(f"{path}: state must be one of {list(STATES)}, not {state!r}",
                       EXIT_CLI_ERROR, code="invalid_conformance_args")
    if state == "unavailable" and not str(row.get("reason") or "").strip():
        raise LcbError(f"{path}: state 'unavailable' requires a non-empty reason",
                       EXIT_CLI_ERROR, code="invalid_conformance_args")
    attempts = row.get("attempts")
    if not isinstance(attempts, list):
        raise LcbError(f"{path}: attempts must be an array", EXIT_CLI_ERROR, code="invalid_conformance_args")
    if state == "unavailable":
        # Unavailable is unmeasured: zero actual attempts, no invented seeded counts.
        if attempts:
            raise LcbError(f"{path}: state 'unavailable' must carry zero attempts, not {len(attempts)}",
                           EXIT_CLI_ERROR, code="invalid_conformance_args")
        return
    if not attempts:
        raise LcbError(f"{path}: a measured state needs at least one attempt",
                       EXIT_CLI_ERROR, code="invalid_conformance_args")
    numbers = []
    digests = []
    for attempt in attempts:
        where = f"{path}: attempt {attempt.get('attempt') if isinstance(attempt, dict) else attempt!r}"
        _validate_attempt(attempt, where)
        numbers.append(attempt["attempt"])
        digest = attempt.get("output_digest")
        if digest is not None and (not isinstance(digest, str) or not _HEX64_RE.fullmatch(digest)):
            raise LcbError(f"{where}: output_digest is malformed", EXIT_CLI_ERROR, code="invalid_counts")
        if isinstance(digest, str):
            digests.append(digest)
    if len(set(numbers)) != len(numbers):
        raise LcbError(f"{path}: attempt numbers repeat", EXIT_CLI_ERROR, code="invalid_counts")
    if len(set(digests)) != len(digests):
        raise LcbError(f"{path}: attempt output digests repeat (the same bytes counted twice)",
                       EXIT_CLI_ERROR, code="invalid_counts")


def _atomic_write(path: Path, data: dict[str, Any]) -> None:
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=str(path.parent), delete=False, encoding="utf-8") as temp:
        temp.write(payload)
        temp.flush()
        os.fsync(temp.fileno())
        temp_path = Path(temp.name)
    try:
        try:
            os.link(temp_path, path)  # never overwrite: an existing path keeps its bytes
        except FileExistsError:
            existing = path.read_text(encoding="utf-8")
            if existing != payload:
                raise LcbError(
                    f"{path} already holds different evidence; lcb never overwrites immutable evidence",
                    EXIT_POLICY_FAIL,
                    code="immutable_evidence",
                ) from None
    finally:
        temp_path.unlink(missing_ok=True)


def _check_output_path(root: Path, output: Path) -> None:
    try:
        rel = output.resolve().relative_to(root.resolve())
    except ValueError:
        return  # outside the repository: allowed, an explicit evidence directory
    if rel.parts and rel.parts[0] in _SOURCE_SUBDIRS:
        raise LcbError(
            f"--output {output} is inside the installed source tree ({rel.parts[0]}/)",
            EXIT_CLI_ERROR,
            code="invalid_output_path",
        )


def _finite_score(value: float, where: str) -> float:
    if not math.isfinite(value):
        raise LcbError(f"{where}: score is not finite", EXIT_CLI_ERROR, code="invalid_counts")
    return value


def _validate_metrics(metrics: Any, where: str) -> None:
    """Validate one cell's prespecified metric map on both write and read.

    Both the writer (`preregister`) and the readers (`record --preregistration`, `adjudicate`)
    enforce the identical rules: a nonempty metric object, only supported metric names, finite
    numeric thresholds >= 0 (rate metrics stay within [0, 1]) and optional ``min``/``max``
    directions. The preregistration digest only proves the bytes unchanged, so the readers re-run
    the same checks a hand-edited file would otherwise skip.
    """
    if not isinstance(metrics, dict) or not metrics:
        raise LcbError(f"{where} needs prespecified metrics with thresholds",
                       EXIT_CLI_ERROR, code="invalid_preregistration")
    for name, spec in metrics.items():
        if name not in SUPPORTED_METRICS:
            raise LcbError(f"{where}: metric {name!r} is not supported; choose from "
                           f"{sorted(SUPPORTED_METRICS)}",
                           EXIT_CLI_ERROR, code="unsupported_metric")
        if not isinstance(spec, dict):
            raise LcbError(f"{where}: metric {name} needs a finite numeric threshold",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        threshold = spec.get("threshold")
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
            raise LcbError(f"{where}: metric {name} needs a finite numeric threshold",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        if threshold < 0:
            raise LcbError(f"{where}: metric {name} threshold must be >= 0",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        if name in RATE_METRICS and threshold > 1:
            # rate metrics are proportions; count/latency/token metrics allow any finite >= 0
            raise LcbError(f"{where}: rate metric {name} threshold must stay within [0, 1]",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        if "direction" in spec:
            direction = spec["direction"]
            if not isinstance(direction, str) or direction not in ("min", "max"):
                raise LcbError(f"{where}: metric {name} direction must be 'min' or 'max', "
                               f"not {direction!r}",
                               EXIT_CLI_ERROR, code="invalid_preregistration")


# --- preregistration loading (shared by record --preregistration and adjudicate) -------------------------------------


def _load_preregistration(path: Path, root: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Load and fully verify a published preregistration: schema, digest, and the actual tree object."""
    prereg = _load(path, "invalid_preregistration")
    _check(prereg, _schema("adjudication.schema.json"), str(path), "invalid_preregistration")
    if not isinstance(prereg, dict) or not isinstance(prereg.get("cells"), list) or not prereg["cells"]:
        raise LcbError(f"{path} must hold a nonempty cells array", EXIT_CLI_ERROR, code="invalid_preregistration")
    bindings = sorted(
        (_binding(c, [(i["path"], i["sha256"]) for i in c["corpus"]]) for c in prereg["cells"]),
        key=lambda b: _cell_id(b["cell"]),
    )
    registration = {"schema": "lcb-preregistration-v1", "cells": bindings}
    if prereg.get("registration_digest") != _digest(registration):
        raise LcbError(f"{path}: registration_digest does not match the preregistered content",
                       EXIT_POLICY_FAIL, code="preregistration_digest_mismatch")
    by_cell: dict[str, dict[str, Any]] = {}
    for binding in bindings:
        cell_id = _cell_id(binding["cell"])
        if cell_id in by_cell:
            raise LcbError(f"{path}: cell {cell_id} is preregistered twice",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        # the preregistered commit must resolve to the tree object it names
        binding["tree"] = _tree_oid(root, binding["sha"])
        # the same metric/threshold/direction rules the writer enforces hold again here: the
        # digest only proves the bytes unchanged, not that they were ever valid
        _validate_metrics(binding["metrics"], f"{path}: cell {cell_id}")
        by_cell[cell_id] = binding
    return prereg, by_cell


def _binding(cell_entry: Any, corpus: list[tuple[str, str]]) -> dict[str, Any]:
    """The canonical bound content of one preregistered cell (the digest is taken over this shape)."""
    if not isinstance(cell_entry, dict):
        raise LcbError("each preregistered cell must be an object", EXIT_CLI_ERROR, code="invalid_preregistration")
    mode = cell_entry.get("mode")
    if mode not in MEASURED_STATES:
        raise LcbError(f"preregistered cell must pin mode 'live' or 'hermetic', not {mode!r}",
                       EXIT_CLI_ERROR, code="invalid_preregistration")
    return {
        "cell": _cell(cell_entry.get("cell", {}), "preregistration"),
        "mode": mode,
        "host_version": cell_entry.get("host_version"),
        "backend_version": cell_entry.get("backend_version"),
        "profile_version": cell_entry.get("profile_version"),
        "model": cell_entry.get("model"),
        "model_version": cell_entry.get("model_version"),
        "limits": cell_entry.get("limits"),
        "sha": cell_entry.get("sha"),
        "corpus": sorted(corpus),
        "expected_attempts": cell_entry.get("expected_attempts"),
        "metrics": cell_entry.get("metrics"),
    }


# --- record ---------------------------------------------------------------------------------------------------------


def _handle_record(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    observation_path = Path(args.observation)
    raw = _load(observation_path, "invalid_observation")
    if not isinstance(raw, dict):
        raise LcbError(f"{observation_path} must hold one object", EXIT_CLI_ERROR, code="invalid_observation")
    cell = _cell(raw.get("cell", {}), str(observation_path))
    sha = _bound_sha(root)
    tree = _tree_oid(root, sha)
    prereg = None
    binding = None
    if args.preregistration:
        prereg, by_cell = _load_preregistration(Path(args.preregistration), root)
        binding = by_cell.get(_cell_id(cell))
        if binding is None:
            raise LcbError(
                f"the preregistration does not cover cell {_cell_id(cell)}",
                EXIT_POLICY_FAIL,
                code="identity_mismatch",
                details={"preregistered": sorted(by_cell)},
            )
        # the row must be recorded at the preregistered commit: exact SHA and the actual tree object
        if sha != binding["sha"] or tree != binding["tree"]:
            raise LcbError(
                f"cell {_cell_id(cell)} is recorded at {sha[:12]} (tree {tree[:12]}) but preregistered at "
                f"{binding['sha'][:12]} (tree {binding['tree'][:12]})",
                EXIT_POLICY_FAIL,
                code="identity_mismatch",
            )
        if raw.get("state") == "unavailable" and raw.get("attempts"):
            # an `unavailable` row bound to a preregistered measured mode cannot carry attempts:
            # that is data for another mode, refused outright (never silently dropped or counted)
            raise LcbError(
                f"cell {_cell_id(cell)} was recorded as 'unavailable' with {len(raw['attempts'])} attempts "
                "but preregistered as a measured mode (an unmeasured bound row carries zero attempts)",
                EXIT_POLICY_FAIL,
                code="identity_mismatch",
            )
        if raw.get("state") in MEASURED_STATES and raw["state"] != binding["mode"]:
            # data for another mode is refused on ingestion, not patched into the preregistered one;
            # an `unavailable` row (reason, zero attempts) records as the unmeasured bound state
            raise LcbError(
                f"cell {_cell_id(cell)} was recorded as {raw['state']!r} but preregistered as "
                f"{binding['mode']!r} (record without --preregistration to keep an unbound observation)",
                EXIT_POLICY_FAIL,
                code="identity_mismatch",
            )
    _validate_row(raw, str(observation_path))
    output = Path(args.output)
    _check_output_path(root, output)
    artifacts: dict[str, str] = {}
    for rel in raw.get("artifacts", []):
        source = _repo_file(root, rel, "invalid_observation", "artifact")
        artifacts[rel] = _sha256_file(source)
    corpus_digests: dict[str, str] = {}
    if binding is not None:
        # re-hash the actual supplied corpus bytes: a changed corpus cannot be called observed
        for path, expected in binding["corpus"]:
            source = _repo_file(root, path, "invalid_observation", "corpus file")
            actual = _sha256_file(source)
            if actual != expected:
                raise LcbError(
                    f"corpus file {path} hashes to {actual[:12]} but the preregistration binds {expected[:12]}",
                    EXIT_POLICY_FAIL,
                    code="identity_mismatch",
                )
            corpus_digests[path] = actual
    attempts = []
    for attempt in raw["attempts"]:
        entry = {k: attempt[k] for k in ("attempt", "seeded", "hits", "invalid_rows", "claimed", "confirmed")}
        for key in ("controls_total", "controls_ok"):
            if attempt.get(key) is not None:
                entry[key] = attempt[key]
        for key in ATTEMPT_METRIC_FIELDS:
            if key in attempt:
                entry[key] = attempt[key]
        if "note" in attempt:
            entry["note"] = attempt["note"]
        if attempt.get("output") is not None:
            # every named output artifact is digested from the actual file; a qualified row requires one
            source = _repo_file(root, attempt["output"], "invalid_observation", "attempt output")
            entry["output"] = attempt["output"]
            entry["output_digest"] = _sha256_file(source)
        elif binding is not None:
            raise LcbError(
                f"attempt {attempt['attempt']} of a qualified row has no output artifact",
                EXIT_CLI_ERROR,
                code="invalid_counts",
            )
        attempts.append(entry)
    row: dict[str, Any] = {
        "schema_version": VERSION,
        "cell": cell,
        "state": raw["state"],
        "identity": {
            "sha": sha,
            "tree": tree,
            "host": cell["host"],
            "host_version": raw["host_version"],
            "backend": cell["backend"],
            "backend_version": raw["backend_version"],
            "profile": cell["profile"],
            "profile_version": raw["profile_version"],
            "model": raw["model"],
            "model_version": raw["model_version"],
            "mode": raw["state"],
            "limits": raw["limits"],
        },
        "attempts": attempts,
        "artifact_digests": artifacts,
        "qualified": binding is not None,
    }
    if binding is not None:
        row["registration_digest"] = prereg["registration_digest"]
        row["corpus_digests"] = corpus_digests
    if raw.get("reason"):
        row["reason"] = raw["reason"]
    _check(row, _schema("conformance_record.schema.json"), "the new row", "invalid_observation")
    _validate_row(row, "the new row")
    _atomic_write(output, row)
    json_emit({"ok": True, "cell": _cell_id(cell), "state": row["state"], "qualified": row["qualified"],
               "output": str(output), "sha": sha, "tree": tree, "artifact_digests": artifacts,
               **({"registration_digest": prereg["registration_digest"]} if binding is not None else {})},
              pretty=bool(args.pretty))
    return 0


# --- show -----------------------------------------------------------------------------------------------------------


def _handle_show(args: argparse.Namespace) -> int:
    cells = []
    for given in args.input:
        path = Path(given)
        if not path.is_file():
            raise LcbError(f"{path} is not a file", EXIT_CLI_ERROR, code="invalid_conformance_args")
        row = _load(path, "invalid_conformance_row")
        _check(row, _schema("conformance_record.schema.json"), str(path), "invalid_conformance_row")
        _validate_row(row, str(path))
        entry = {"cell": _cell_id(row["cell"]), "state": row["state"], "qualified": bool(row.get("qualified"))}
        if row.get("reason"):
            entry["reason"] = row["reason"]
        cells.append(entry)
    json_emit({"ok": True, "cells": cells, "states": list(STATES)}, pretty=bool(args.pretty))
    return 0


# --- preregister ----------------------------------------------------------------------------------------------------


def _handle_preregister(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    cells_path = Path(args.cells)
    doc = _load(cells_path, "invalid_preregistration")
    if not isinstance(doc, dict) or not isinstance(doc.get("cells"), list) or not doc["cells"]:
        raise LcbError(f"{cells_path} must hold an object with a nonempty cells array",
                       EXIT_CLI_ERROR, code="invalid_preregistration")
    sha = _bound_sha(root)
    tree = _tree_oid(root, sha)
    bindings = []
    for cell_entry in doc["cells"]:
        if not isinstance(cell_entry, dict):
            raise LcbError(f"{cells_path}: each cell must be an object",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        for key in ("host_version", "backend_version", "profile_version", "model", "model_version"):
            if not isinstance(cell_entry.get(key), str) or not cell_entry[key].strip():
                raise LcbError(f"{cells_path}: cell is missing the identity field {key}",
                               EXIT_CLI_ERROR, code="invalid_preregistration")
        mode = cell_entry.get("mode")
        if mode not in MEASURED_STATES:
            raise LcbError(f"{cells_path}: cell must pin mode 'live' or 'hermetic', not {mode!r}",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        attempts = cell_entry.get("expected_attempts")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
            raise LcbError(f"{cells_path}: expected_attempts must be an integer >= 1",
                           EXIT_CLI_ERROR, code="invalid_preregistration")
        corpus_in = cell_entry.get("corpus")
        if not isinstance(corpus_in, list) or not corpus_in:
            raise LcbError(f"{cells_path}: cell "
                           f"{_cell_id(_cell(cell_entry.get('cell', {}), 'preregistration'))} "
                           "has no held-out corpus files", EXIT_CLI_ERROR, code="invalid_preregistration")
        corpus = []
        for item in corpus_in:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise LcbError(f"{cells_path}: each corpus entry needs a path",
                               EXIT_CLI_ERROR, code="invalid_preregistration")
            source = _repo_file(root, item["path"], "invalid_preregistration", "corpus file")
            corpus.append({"path": item["path"], "sha256": _sha256_file(source)})
        _validate_metrics(cell_entry.get("metrics"),
                          f"{cells_path}: cell {_cell_id(_cell(cell_entry.get('cell', {}), 'preregistration'))}")
        cell_entry = dict(cell_entry)
        cell_entry["sha"] = sha
        bindings.append(_binding(cell_entry, [(item["path"], item["sha256"]) for item in corpus]))
    ids = [_cell_id(b["cell"]) for b in bindings]
    if len(set(ids)) != len(ids):
        raise LcbError(f"{cells_path}: a cell is preregistered twice",
                       EXIT_CLI_ERROR, code="invalid_preregistration")
    # The registration digest is a pure function of the bound content: cell order and date never change it.
    registration = {"schema": "lcb-preregistration-v1", "cells": sorted(bindings, key=lambda b: _cell_id(b["cell"]))}
    payload = {
        "schema_version": VERSION,
        "registration_digest": _digest(registration),
        "cells": [
            {**b, "corpus": [{"path": p, "sha256": d} for p, d in b["corpus"]]} for b in registration["cells"]
        ],
    }
    _check(payload, _schema("adjudication.schema.json"), "the new preregistration", "invalid_preregistration")
    output = Path(args.output)
    _check_output_path(root, output)
    _atomic_write(output, payload)
    json_emit({"ok": True, "registration_digest": payload["registration_digest"], "cells": ids,
               "sha": sha, "tree": tree, "output": str(output)}, pretty=bool(args.pretty))
    return 0


# --- adjudicate -----------------------------------------------------------------------------------------------------


def _identity_drift(cell_rows: list[dict[str, Any]], binding: dict[str, Any],
                    registration_digest: str) -> list[str]:
    """Fields on which a cell's recorded rows differ from the preregistered identity.

    Only measured rows are held to the full binding (mode, sha, tree, registration and corpus
    digests): an unavailable row records no data, so its gaps become the cell's own
    ``unavailable_run`` failure instead of aborting every other cell's verdict.
    """
    identity_fields = ("host_version", "backend_version", "profile_version", "model", "model_version",
                       "limits")
    drift = []
    for row in cell_rows:
        drift.extend(f for f in identity_fields if row["identity"].get(f) != binding.get(f))
        if row["state"] not in MEASURED_STATES:
            continue
        if row["identity"].get("mode") != binding.get("mode"):
            drift.append("mode")
        if row["identity"].get("sha") != binding["sha"]:
            drift.append("sha")
        if row["identity"].get("tree") != binding["tree"]:
            drift.append("tree")
        if row.get("registration_digest") != registration_digest:
            drift.append("registration_digest")
        if row.get("corpus_digests") != {p: d for p, d in binding["corpus"]}:
            drift.append("corpus")
    return drift


def _effective_direction(name: str, spec: dict[str, Any]) -> str:
    """The gate direction in force: the explicit preregistered one, else the metric's default."""
    direction = spec.get("direction") if isinstance(spec, dict) else None
    return direction if direction in ("min", "max") else DEFAULT_DIRECTIONS.get(name, "min")


def _defined(attempts: list[dict[str, Any]], key: str) -> bool:
    """A per-attempt field is only defined when every attempt of the cell supplies it.

    Partial data never shrinks a denominator: an omitted field anywhere makes the whole metric
    ``metric_not_measured`` instead of silently scoring the attempts that happen to have it.
    """
    return all(key in a for a in attempts)


def _firsts(attempts: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The first attempts whose outcome counts for `first_attempt_rate`, or None when ungroupable.

    With any `task_id` present every attempt must carry one (else the metric is not measured);
    the earliest `attempt` number per `task_id` is that task's first attempt. Without any
    `task_id` the single globally earliest attempt is the first attempt.
    """
    if any("task_id" in a for a in attempts) and not all("task_id" in a for a in attempts):
        return None
    if all("task_id" in a for a in attempts):
        by_task: dict[str, dict[str, Any]] = {}
        for a in attempts:
            current = by_task.get(a["task_id"])
            if current is None or a["attempt"] < current["attempt"]:
                by_task[a["task_id"]] = a
        return sorted(by_task.values(), key=lambda a: a["attempt"])
    return [min(attempts, key=lambda a: a["attempt"])]


def _nearest_rank(sorted_vals: list[float], q: float) -> float:
    """Exact nearest-rank percentile: the ceil(q * n)-th smallest value (1-indexed)."""
    return sorted_vals[math.ceil(q * len(sorted_vals)) - 1]


def _wilson(k: int, n: int) -> dict[str, float | int]:
    """Small-sample 95% Wilson score interval for k successes in n trials, clamped to [0, 1]."""
    z = WILSON_Z
    p = k / n
    z2 = z * z
    denom = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + z2 / (4 * n)) / n)) / denom
    return {"low": max(0.0, round(center - half, 6)), "high": min(1.0, round(center + half, 6)), "n": n}


def _handle_adjudicate(args: argparse.Namespace) -> int:
    """Score recorded rows against a published preregistration.

    Per-cell outcomes use an exact tri-state: ``true`` only for a measured pass, ``false`` for a
    measured below-threshold failure, ``null`` for an unmeasured cell (missing, unavailable or
    unqualified). A partial or failed cell never changes another cell's verdict and never lets the
    whole run report success. Every invocation prints exactly one machine-readable JSON object.
    """
    root = repo_root(args.repo)
    prereg_path = Path(args.preregistration)
    prereg, by_cell = _load_preregistration(prereg_path, root)
    rows = []
    for given in args.records:
        path = Path(given)
        if not path.is_file():
            raise LcbError(f"{path} is not a file", EXIT_CLI_ERROR, code="invalid_conformance_args")
        row = _load(path, "invalid_conformance_row")
        _check(row, _schema("conformance_record.schema.json"), str(path), "invalid_conformance_row")
        _validate_row(row, str(path))
        rows.append(row)
    by_row_cell: dict[str, list[dict[str, Any]]] = {}
    seen_outputs: dict[str, str] = {}
    for row in rows:
        cell_id = _cell_id(row["cell"])
        by_row_cell.setdefault(cell_id, []).append(row)
        if row["state"] == "unavailable":
            continue  # unmeasured: its attempts are empty and its output digests are not qualifications
        for attempt in row["attempts"]:
            digest = attempt.get("output_digest")
            if digest is None:
                continue
            owner = f"{cell_id}#{attempt['attempt']}"
            if digest in seen_outputs and seen_outputs[digest] != owner:
                raise LcbError(f"output digest {digest} is reused by {owner} and {seen_outputs[digest]}",
                               EXIT_POLICY_FAIL, code="cross_cell_reuse")
            seen_outputs[digest] = owner
    extra = sorted(set(by_row_cell) - set(by_cell))
    if extra:
        raise LcbError(f"records name cells the preregistration does not cover: {extra}",
                       EXIT_POLICY_FAIL, code="identity_drift", details={"cells": extra})
    report_cells = []
    incomplete: list[str] = []
    gate_failed: list[str] = []
    missing_ids: list[int] = []
    for cell_id in sorted(by_cell):
        binding = by_cell[cell_id]
        cell_rows = by_row_cell.get(cell_id, [])
        failures: list[str] = []
        if not cell_rows:
            # a covered cell with no record at all is unmeasured, never inferred, never a success
            report_cells.append({
                "cell": cell_id, "registration_digest": prereg["registration_digest"],
                "attempts": 0, "expected_attempts": binding["expected_attempts"],
                "attempt_gaps": list(range(1, binding["expected_attempts"] + 1)),
                "measured": False, "failures": ["missing_run_inference"], "gate_verdict": None,
            })
            incomplete.append(cell_id)
            missing_ids.extend(range(1, binding["expected_attempts"] + 1))
            continue
        if any(row["state"] == "unavailable" for row in cell_rows):
            failures.append("unavailable_run")
        unqualified = [row for row in cell_rows if not row.get("qualified")]
        if unqualified:
            # an unbound observation cannot qualify a preregistered cell
            failures.append("unqualified_observation")
        drift = _identity_drift(cell_rows, binding, prereg["registration_digest"])
        if drift and all(row["state"] in MEASURED_STATES for row in cell_rows):
            raise LcbError(f"cell {cell_id}: recorded identity differs from the preregistered one "
                           f"({', '.join(sorted(set(drift)))})", EXIT_POLICY_FAIL, code="identity_drift",
                           details={"cell": cell_id, "fields": sorted(set(drift))})
        attempts = [a for row in cell_rows if row["state"] in MEASURED_STATES for a in row["attempts"]]
        numbers = sorted(a["attempt"] for a in attempts)
        if len(set(numbers)) != len(numbers):
            raise LcbError(f"cell {cell_id}: attempt numbers repeat across records",
                           EXIT_POLICY_FAIL, code="cross_cell_reuse", details={"cell": cell_id})
        expected = list(range(1, binding["expected_attempts"] + 1))
        attempt_gaps = sorted(set(expected) - set(numbers))
        # A cell whose every row is `unavailable` and at least one is bound to this preregistration
        # is the recorded unmeasured bound state: a complete outcome (gate_verdict null), not
        # incomplete evidence. Only an unbound unavailable observation stays unqualified evidence.
        bound_unavailable = (all(row["state"] == "unavailable" for row in cell_rows)
                             and any(row.get("qualified") for row in cell_rows))
        if not bound_unavailable and numbers != expected:
            failures.append("insufficient_attempts")
        if bound_unavailable and not [f for f in failures if f != "unavailable_run"]:
            reason = next((row.get("reason") for row in cell_rows if row.get("reason")), None)
            report_cells.append({
                "cell": cell_id, "registration_digest": prereg["registration_digest"],
                "attempts": 0, "expected_attempts": binding["expected_attempts"],
                "attempt_gaps": [], "measured": False, "failures": ["unavailable_run"],
                "gate_verdict": None, **({"reason": reason} if reason else {}),
            })
            continue
        if failures:
            # unmeasured or unbound evidence: partial counts only, verdict null, never a success
            report_cells.append({
                "cell": cell_id, "registration_digest": prereg["registration_digest"],
                "attempts": len(attempts), "expected_attempts": binding["expected_attempts"],
                "attempt_gaps": attempt_gaps,
                # A measured zero on available attempts is a real measurement and stays 0; only
                # entirely missing evidence (no attempt rows at all, e.g. unavailable-only or
                # unqualified rows) keeps the null of true absence.
                "numerator": sum(a["hits"] for a in attempts) if attempts else None,
                "denominator": sum(a["seeded"] for a in attempts) if attempts else None,
                "measured": False, "failures": failures, "gate_verdict": None,
            })
            incomplete.append(cell_id)
            missing_ids.extend(attempt_gaps)
            continue
        numerator = sum(a["hits"] for a in attempts)
        denominator = sum(a["seeded"] for a in attempts)
        wants_recall = "recall" in binding["metrics"]
        if denominator == 0 and (wants_recall or not any(m in binding["metrics"] for m in R2R4_METRICS)):
            # every attempt seeded zero rows and recall is the metric to score (or no R2-R4 metric
            # is preregistered at all): typed refusal, never a fabricated denominator and never a
            # fabricated control-only hit count
            raise LcbError(
                f"cell {cell_id}: every attempt seeded zero rows (control-only); there is no recall "
                "denominator to score",
                EXIT_CLI_ERROR,
                code="zero_denominator",
                details={"cell": cell_id, "attempts": len(attempts)},
            )
        precision_num = sum(len(a["confirmed"]) for a in attempts)
        precision_den = sum(len(a["claimed"]) for a in attempts)
        controls_total = sum(a.get("controls_total") or 0 for a in attempts)
        controls_ok = sum(a.get("controls_ok") or 0 for a in attempts)
        # variation uses only defined attempts; an attempt with seeded 0 (control-only) is null,
        # never a fabricated 0/0 measurement
        per_attempt: list[float | None] = [
            (a["hits"] / a["seeded"]) if a["seeded"] else None for a in attempts
        ]
        defined = [v for v in per_attempt if v is not None]
        scores: dict[str, float] = {}
        if denominator:
            scores["recall"] = _finite_score(numerator / denominator, cell_id)
        if precision_den:
            # an unrequested precision that is undefined never silently fails a recall-only cell
            scores["precision"] = _finite_score(precision_num / precision_den, cell_id)
        if controls_total:
            scores["control_quality"] = _finite_score(controls_ok / controls_total, cell_id)
        # --- R2-R4 build metrics: every one fails closed on partially missing attempt fields ---
        if "pass_rate" in binding["metrics"]:
            if _defined(attempts, "passed"):
                scores["pass_rate"] = _finite_score(
                    sum(1 for a in attempts if a["passed"]) / len(attempts), cell_id)
            # unmeasured metrics are recorded once by the unified gate loop below
        if "first_attempt_rate" in binding["metrics"]:
            firsts = _firsts(attempts)
            if firsts is not None and all("passed" in a for a in firsts):
                scores["first_attempt_rate"] = _finite_score(
                    sum(1 for a in firsts if a["passed"]) / len(firsts), cell_id)
            # unmeasured metrics are recorded once by the unified gate loop below
        if "false_accepts" in binding["metrics"]:
            if _defined(attempts, "false_accepts"):
                scores["false_accepts"] = sum(a["false_accepts"] for a in attempts)
            # unmeasured metrics are recorded once by the unified gate loop below
        if "duplicate_integrations" in binding["metrics"]:
            if _defined(attempts, "duplicate_integrations"):
                scores["duplicate_integrations"] = sum(a["duplicate_integrations"] for a in attempts)
            # unmeasured metrics are recorded once by the unified gate loop below
        if "timeout_rate" in binding["metrics"]:
            if _defined(attempts, "timed_out"):
                scores["timeout_rate"] = _finite_score(
                    sum(1 for a in attempts if a["timed_out"]) / len(attempts), cell_id)
            # unmeasured metrics are recorded once by the unified gate loop below
        for name, quantile in (("p50_wall_seconds", 0.50), ("p95_wall_seconds", 0.95)):
            if name not in binding["metrics"]:
                continue
            if _defined(attempts, "wall_seconds"):
                vals = sorted(a["wall_seconds"] for a in attempts)
                scores[name] = _finite_score(_nearest_rank(vals, quantile), cell_id)
            # unmeasured metrics are recorded once by the unified gate loop below
        if "tokens_per_pass" in binding["metrics"]:
            passed_count = sum(1 for a in attempts if a.get("passed") is True)
            if _defined(attempts, "tokens") and _defined(attempts, "passed") and passed_count >= 1:
                # failed and timed-out attempts stay in the token numerator: the cost of a passing
                # run includes its retries
                scores["tokens_per_pass"] = _finite_score(
                    sum(a["tokens"] for a in attempts) / passed_count, cell_id)
            # zero passes never divide and never report a fabricated 0; an unmeasured
            # metric is recorded once by the unified gate loop below
        gates = {}
        for name, spec in sorted(binding["metrics"].items()):
            direction = _effective_direction(name, spec)
            if name not in scores:
                # a preregistered metric with no data is reported explicitly (value null, never
                # a KeyError traceback and never a silently passed or failed gate)
                gates[name] = {"value": None, "threshold": spec["threshold"], "met": None}
                if direction != "min" or "direction" in spec:
                    # same shape rule as the measured branch: omitted-min keeps exactly three
                    # keys, an explicit direction or a non-min default states it
                    gates[name]["direction"] = direction
                failures.append(f"metric_not_measured:{name}")
                continue
            # "min" passes on >= threshold, "max" on <= threshold
            met = (scores[name] >= spec["threshold"]) if direction == "min" \
                else (scores[name] <= spec["threshold"])
            gate = {"value": scores[name], "threshold": spec["threshold"], "met": met}
            if direction != "min" or "direction" in spec:
                # legacy omitted-min gates keep the exact three-key shape; a max or explicitly
                # preregistered direction states it
                gate["direction"] = direction
            gates[name] = gate
            if not met:
                failures.append(f"threshold_not_met:{name}")
        # --- small-sample 95% Wilson score intervals for defined rate metrics ---
        uncertainty: dict[str, dict[str, float | int]] = {}
        if "recall" in scores:
            uncertainty["recall"] = _wilson(numerator, denominator)
        if "precision" in scores:
            uncertainty["precision"] = _wilson(precision_num, precision_den)
        if "pass_rate" in scores:
            uncertainty["pass_rate"] = _wilson(sum(1 for a in attempts if a["passed"]), len(attempts))
        if "timeout_rate" in scores:
            uncertainty["timeout_rate"] = _wilson(sum(1 for a in attempts if a["timed_out"]), len(attempts))
        cell_failed = bool(failures)
        if cell_failed:
            gate_failed.append(cell_id)
        report_cells.append({
            "cell": cell_id, "registration_digest": prereg["registration_digest"],
            "attempts": len(attempts), "expected_attempts": binding["expected_attempts"],
            "attempt_gaps": [], "numerator": numerator, "denominator": denominator,
            "controls_total": controls_total or None, "controls_ok": controls_ok or None,
            "measured": True, "scores": scores, "gates": gates,
            "variation": {"per_attempt_recall": per_attempt,
                          "recall_spread": (max(defined) - min(defined)) if defined else None},
            **({"uncertainty": uncertainty} if uncertainty else {}),
            "failures": failures, "gate_verdict": not cell_failed,  # measured: False, not null
        })
    if incomplete:
        # Incomplete evidence takes precedence over a measured failure: exit 3 whenever any covered
        # cell lacks complete measured evidence, even when another cell also measured below threshold.
        no_run = [c for c in incomplete if not by_row_cell.get(c)]
        code = "missing_run_inference" if no_run else "insufficient_attempts"
        exit_code = EXIT_POLICY_FAIL
        details = {"cells": incomplete, "missing": missing_ids}
    elif gate_failed:
        # a measured below-threshold failure: the report stays machine-readable, exit 4 follows
        code = "threshold_not_met"
        exit_code = EXIT_STOP_FOR_HUMAN
        details = {"cells": gate_failed, "incomplete_cells": []}
    else:
        code = None
        exit_code = 0
        details = None
    payload = {"ok": not (gate_failed or incomplete), "registration_digest": prereg["registration_digest"],
               "cells": report_cells, **({"code": code, "details": details} if code else {})}
    if args.output:
        output = Path(args.output)
        _check_output_path(root, output)
        _atomic_write(output, payload)
    json_emit(payload, pretty=bool(args.pretty))
    return exit_code


def register_subparsers(parser: Any) -> None:
    """Attach the `conformance` child commands (record, show, preregister, adjudicate).

    The top-level `conformance` parser is registered by the CLI registrar (see
    `lib/review.py`) so `scripts/lcb.py` keeps its canonical module loop.
    """
    sub = parser.add_subparsers(dest="operation", metavar="{record,show,preregister,adjudicate}")

    record = sub.add_parser("record", help="Bind one factual per-cell row to the exact revision and supplied files")
    record.add_argument("--observation", required=True, type=Path, help="Raw observation JSON for one cell")
    record.add_argument("--output", required=True, type=Path,
                        help="Row output path (never inside scripts/, skills/, adapters/, schemas/, profiles/)")
    record.add_argument("--preregistration", default=None, type=Path,
                        help="Published preregistration; binds its digest, corpus and mode (a qualified row)")
    record.set_defaults(func=_handle_record)

    show = sub.add_parser("show", help="Show the per-cell state from recorded rows (read-only)")
    show.add_argument("--input", required=True, nargs="+", type=Path, help="Recorded row files")
    show.set_defaults(func=_handle_show)

    prereg = sub.add_parser("preregister", help="Bind cell definitions, corpus hashes and thresholds into a digest")
    prereg.add_argument("--cells", required=True, type=Path, help="Cell definitions JSON")
    prereg.add_argument("--output", required=True, type=Path, help="Preregistration output path")
    prereg.set_defaults(func=_handle_preregister)

    adjudicate = sub.add_parser("adjudicate", help="Score recorded rows against a preregistration")
    adjudicate.add_argument("--preregistration", required=True, type=Path, help="Published preregistration file")
    adjudicate.add_argument("--records", required=True, nargs="+", type=Path, help="Recorded row files")
    adjudicate.add_argument("--output", default=None, type=Path, help="Optional adjudication report output path")
    adjudicate.set_defaults(func=_handle_adjudicate)
