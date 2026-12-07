"""Publish an approved base only after observing every positive RED."""

import json
import subprocess
import sys

import pytest
from p9_helpers import BASE, fixture_spec, git, owner_context, packed_installation, step

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("domain", ["math", "catalog"])
def test_publish_retry_and_locked_wave_files(p9_owner, tmp_path, domain):
    repo = tmp_path / "app"
    spec = fixture_spec(domain)
    digest = p9_owner.sign(spec)
    first = p9_owner.cli(repo, "init", rc=3)
    ref = git(repo, "rev-parse", BASE).stdout.strip()
    assert first["initialized"] and first["status"] == "red" and first["commit"] == ref
    assert first["approval"]["id"] == digest
    assert len(first["checks"]) == len(spec["claims"])
    assert all(any(not obs["passed"] for obs in row["positive"]) for row in first["checks"])
    assert json.loads((repo / "project/contract.json").read_text()) == {"spec": spec, "approval": first["approval"]}
    policy = json.loads((repo / ".lcb-policy.json").read_text())
    assert set(policy["locked_tests"]) == {"tests/test_wave_first.py", "tests/test_wave_second.py"}
    assert git(repo, "status", "--porcelain").stdout == ""
    assert p9_owner.cli(repo, "init", rc=3) == first
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == ref


@pytest.mark.parametrize("place", ["before", "after"])
def test_interrupt_at_private_base_publication_recovers(p9_owner, tmp_path, place):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "app"
    script = """
import os, sys
sys.path.insert(0, sys.argv.pop(1))
place = sys.argv.pop(1)
import lcb
from lib import project
original = project.run_git
def publish(root, args, **options):
    at_ref = args[:2] == ['update-ref', project.BASE_REF]
    if at_ref and place == 'before':
        os._exit(71)
    result = original(root, args, **options)
    if at_ref and place == 'after':
        os._exit(71)
    return result
project.run_git = publish
sys.exit(lcb.main(sys.argv[1:]))
"""
    proc = subprocess.run([sys.executable, "-c", script, str(p9_owner.bin.parent), place, "--repo", str(repo),
                           "project", "init", "--spec", str(p9_owner.path)], capture_output=True)
    assert proc.returncode == 71
    assert git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode != 0
    prior = git(repo, "show-ref", "--verify", BASE, check=False)
    assert (prior.returncode == 0) == (place == "after")
    recovered = p9_owner.cli(repo, "init", rc=3)
    assert recovered["initialized"] and all(not c["passed"] for c in recovered["checks"])
    assert git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    if place == "after":
        assert prior.stdout.split()[0] == recovered["commit"]


@pytest.mark.parametrize("reason", ["unsigned", "edited", "already_green", "broken_checker", "conflict"])
def test_refusal_preserves_target_or_leaves_base_unpublished(p9_owner, tmp_path, reason):
    spec = fixture_spec()
    repo = tmp_path / "target"
    if reason == "already_green":
        spec["claims"][0]["positive"] = [step(["anything"])]
    if reason == "unsigned":
        p9_owner.write(spec)
    else:
        p9_owner.sign(spec)
    if reason == "edited":
        p9_owner.path.write_bytes(p9_owner.path.read_bytes() + b" ")
    if reason == "conflict":
        repo.mkdir()
        (repo / "keep").write_text("owner bytes")
    if reason == "broken_checker":
        (p9_owner.install / "profiles/cli-json-v1/observer.py").unlink(missing_ok=True)
    out = p9_owner.cli(repo, "init", rc=5 if reason == "broken_checker" else 3)
    expected = {"unsigned": "approval_invalid", "edited": "approval_invalid", "already_green": "invalid_red_baseline",
                "broken_checker": "observer_unavailable", "conflict": "project_not_empty"}
    assert out["code"] == expected[reason]
    if reason in ("unsigned", "edited"):
        assert not repo.exists()
    elif reason == "conflict":
        assert list(repo.iterdir()) == [repo / "keep"] and (repo / "keep").read_text() == "owner bytes"
    else:
        assert git(repo, "show-ref", check=False).stdout == ""
        assert git(repo, "ls-files").stdout == ""
        if reason == "already_green":
            assert out["details"]["claims"] == ["sum"]
