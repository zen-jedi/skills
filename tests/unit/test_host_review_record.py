"""P10.U6. Host replay checks the reviewer record even if the final report stays identical."""

from __future__ import annotations

import argparse
import hashlib
import json
from contextlib import contextmanager

import pytest

from conftest import git_run, init_git_repo
from lib import findings, host_verify


@pytest.fixture
def review(tmp_path, monkeypatch):
    repo = init_git_repo(tmp_path / "repo", files={"value": "one\n"})
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    case = {
        "id": "a", "contract": "one value", "cause": "input", "component": "value",
        "claim": "one", "impact": "count", "argv": ["true"], "expected": 1, "counterexample": 2,
    }
    contract = {"sha": sha, "cases": [case]}
    args = argparse.Namespace(
        ref="HEAD", output=tmp_path / "published", contract=tmp_path / "contract.json",
        reviewer=tmp_path / "reviewer.py", timeout=5,
    )
    args.output.mkdir()
    args.contract.write_text(json.dumps(contract))
    adapter = b"# deterministic reviewer\n"
    args.reviewer.write_bytes(adapter)
    record = {
        "adapter_sha256": hashlib.sha256(adapter).hexdigest(), "exit_code": 0, "stderr": "",
        "output": {"sha": sha, "proposals": [{"case": "a", "citations": ["value:1"]}]},
    }
    snapshot = {"sha": sha, "areas": [{"path": "value"}]}
    report = {"sha": sha, "status": "complete", "findings": [{"case": "a"}]}
    for name, data in (("contract", contract), ("reviewer", record), ("report", report), ("snapshot", snapshot)):
        findings._write(args.output / f"{name}.json", data)

    def replay(options, root, dest, parsed, *, reviewer_bytes):
        assert dest != args.output and parsed == contract and reviewer_bytes == adapter
        findings._write(dest / "snapshot.json", snapshot)
        findings._write(dest / "reviewer.json", record)
        return report

    monkeypatch.setattr(findings, "_report", replay)
    return repo, args


@pytest.mark.parametrize("change", [
    {"exit_code": False}, {"stderr": "private diagnostic"}, {"extra": 1},
    {"output": {"proposals": []}}, {"exit_code": float("nan")}, {"output": None},
])
def test_disagreeing_reviewer_record_is_rejected_without_disclosing_it(review, change):
    repo, args = review
    path = args.output / "reviewer.json"
    record = json.loads(path.read_bytes())
    record.update(change)
    path.write_text(json.dumps(record))
    before = {p.name: p.read_bytes() for p in args.output.iterdir()}
    result = host_verify.replay_review_check(repo, args)
    assert result.returncode == 3
    error = json.loads(result.stdout)
    assert error["code"] == "review_replay_mismatch"
    assert error["details"]["reason"] == "reviewer_differs"
    assert "private diagnostic" not in result.stdout + result.stderr
    assert {p.name: p.read_bytes() for p in args.output.iterdir()} == before


def test_canonical_record_succeeds_with_one_pinned_read_per_file(review, monkeypatch):
    repo, args = review
    path = args.output / "reviewer.json"
    path.write_text(json.dumps(json.loads(path.read_bytes()), sort_keys=True))
    reads = []
    pinned = host_verify._pinned_result

    @contextmanager
    def observe(output):
        with pinned(output) as (names, read):
            def counted(name):
                reads.append(name)
                return read(name)

            yield names, counted

    monkeypatch.setattr(host_verify, "_pinned_result", observe)
    result = host_verify.replay_review_check(repo, args)
    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == json.loads((args.output / "report.json").read_bytes())
    assert sorted(reads) == sorted(p.name for p in args.output.iterdir())


@pytest.mark.parametrize("state", ["missing", "malformed"])
def test_incomplete_private_record_fails_closed(review, monkeypatch, state):
    repo, args = review
    replay = findings._report

    def incomplete(options, root, dest, *rest, **kwargs):
        report = replay(options, root, dest, *rest, **kwargs)
        path = dest / "reviewer.json"
        if state == "missing":
            path.unlink()
        else:
            path.write_text("{")
        return report

    monkeypatch.setattr(findings, "_report", incomplete)
    result = host_verify.replay_review_check(repo, args)
    assert result.returncode == 3
    assert json.loads(result.stdout)["details"]["reason"] == "reviewer_differs"


@pytest.mark.parametrize("state", ["missing", "malformed", "wrong_adapter"])
def test_unavailable_published_record_prevents_replay(review, monkeypatch, state):
    repo, args = review
    path = args.output / "reviewer.json"
    if state == "missing":
        path.unlink()
    elif state == "malformed":
        path.write_text("{")
    else:
        path.write_text(json.dumps({"adapter_sha256": "other"}))
    monkeypatch.setattr(findings, "_report", lambda *_a, **_kw: pytest.fail("unexpected replay"))
    result = host_verify.replay_review_check(repo, args)
    assert result.returncode == 3
    assert json.loads(result.stdout)["code"] == "review_not_published"


def test_ordinary_retry_keeps_the_report_shape(review):
    repo, args = review
    report = findings._published(repo, args, args.output, json.loads(args.contract.read_bytes()))
    assert report == json.loads((args.output / "report.json").read_bytes())
