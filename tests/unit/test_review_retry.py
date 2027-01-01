"""A retried `review check` returns its published report."""

from __future__ import annotations

import argparse
import hashlib
import json

import pytest

from conftest import git_run, init_git_repo
from lib import findings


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
    return repo, args


def test_ordinary_retry_keeps_the_report_shape(review):
    repo, args = review
    report = findings._published(repo, args, args.output, json.loads(args.contract.read_bytes()))
    assert report == json.loads((args.output / "report.json").read_bytes())
