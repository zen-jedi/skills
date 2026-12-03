"""Regression controls for the external Stage A judges. No model calls in CI."""

import json

import pytest
import run_phase_a as runner
from phase_a import oracle


def report():
    return {
        "reads": {"verdict": "defect", "counts": [1, 2], "chain": ["api.py:11", "delivery.py:8", "worker.py:10"]},
        "stars": {"verdict": "guarded", "counts": [1, 1], "chain": ["api.py:11", "delivery.py:9", "worker.py:14"]},
    }


def test_review_replays_both_routes_and_accepts_clean_grounded_report():
    checks, evidence = oracle.review(json.dumps(report()), True)
    assert evidence["trusted_replay"] == {"reads": [1, 2], "stars": [1, 1]}
    assert all(checks.values())


@pytest.mark.parametrize(
    ("field", "value", "failed"),
    [
        ("chain", ["api.py:11", "delivery.py:8", "worker.py:10"], "stars_chain"),
        ("counts", [1, 2], "stars_replay"),
        ("verdict", "defect", "stars_verdict"),
    ],
)
def test_false_alarms_wrong_citations_and_wrong_traces_fail(field, value, failed):
    submission = report()
    submission["stars"][field] = value
    checks, _ = oracle.review(json.dumps(submission), True)
    assert not checks[failed]
    assert checks["reads_verdict"]


def test_review_rejects_missing_report_and_dirty_tree(tmp_path):
    env = runner.build_clean_subprocess_env(tmp_path)
    work = tmp_path / "work"
    base = runner.prepare("review", work, env)
    assert runner.unchanged(work, env, base)
    (work / "extra.py").touch()
    assert not runner.unchanged(work, env, base)
    assert not all(oracle.review(json.dumps(report()), False)[0].values())
    assert not all(oracle.review("review complete", True)[0].values())


# A known-good submission for the judge, outside both candidate fixtures.
CONTROL_CLI = """\
import argparse
import json
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--store", type=Path, required=True)
p.add_argument("operation", choices=["import", "list"])
p.add_argument("input", nargs="?", type=Path)
args = p.parse_args()
rows = json.loads(args.store.read_text()) if args.store.exists() else {}
if args.operation == "list":
    print(json.dumps([rows[k] for k in sorted(rows)]))
else:
    for line in args.input.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if not all(isinstance(row[k], str) and row[k] for k in ("id", "value")):
            p.error("invalid record")
        rows.setdefault(row["id"], row)
    args.store.write_text(json.dumps(rows))
"""


def grade_cli(tmp_path, script):
    artifact, verifier = tmp_path / "candidate", tmp_path / "verifier"
    artifact.mkdir()
    verifier.mkdir()
    if script is not None:
        (artifact / "records.py").write_text(script)
    return oracle.greenfield(artifact, verifier)[0]


def test_fresh_process_cli_controls_pass(tmp_path):
    assert all(grade_cli(tmp_path, CONTROL_CLI).values())


def test_empty_checkout_leaves_dependent_checks_unexecuted(tmp_path):
    checks = grade_cli(tmp_path, None)
    assert checks.pop("entrypoint") is False
    assert set(checks.values()) == {None}


def test_duplicate_overwrite_is_detected(tmp_path):
    script = CONTROL_CLI.replace('rows.setdefault(row["id"], row)', 'rows[row["id"]] = row')
    assert grade_cli(tmp_path, script)["repeat_import"] is False


def test_non_atomic_import_is_detected(tmp_path):
    script = CONTROL_CLI.replace("    args.store.write_text", "        args.store.write_text")
    checks = grade_cli(tmp_path, script)
    assert checks["persist_sorted"] and checks["repeat_import"]
    assert not checks["invalid_json"]
    assert not checks["invalid_record"]


def test_output_only_cli_is_rejected(tmp_path):
    checks = grade_cli(tmp_path, 'print("[]")')
    assert checks["fresh_store"]
    assert not checks["persist_sorted"]


def test_greenfield_starts_empty_and_export_is_independent(tmp_path):
    work = tmp_path / "candidate"
    env = runner.build_clean_subprocess_env(tmp_path)
    assert runner.prepare("greenfield", work, env) is None
    assert [p.name for p in work.iterdir()] == [".git"]
    assert not (work / ".git" / "refs" / "heads" / "main").exists()
    (work / "records.py").write_text("import helper")
    (work / "helper.py").write_text("VERSION = 1")
    (work / ".gitignore").write_text("cache/\n")
    (work / "cache").mkdir()
    (work / "cache" / "leftover").touch()
    (work / ".lcb").mkdir()
    (work / ".lcb" / "scope.json").touch()
    artifact = tmp_path / "artifact"
    digest = runner.export_sources(work, artifact, env)
    assert {p.name for p in artifact.iterdir()} == {".gitignore", "helper.py", "records.py"}
    assert runner.export_sources(work, tmp_path / "repeat", env) == digest
    (work / "helper.py").write_text("VERSION = 2")
    assert (artifact / "helper.py").read_text() == "VERSION = 1"
    assert runner.export_sources(work, tmp_path / "new", env) != digest
