"""Publish an approved base only after observing every positive RED."""

import json
import os
import signal
import subprocess
import sys

import pytest
from p9_helpers import (
    BASE,
    MATH,
    at_last_observation,
    commit,
    fixture_spec,
    git,
    new_repo,
    owner_context,
    packed_installation,
    read_only,
    step,
)

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("domain", ["math", "catalog"])
def test_publish_retry_and_locked_wave_files(p9_owner, tmp_path, domain):
    repo = tmp_path / "app"
    spec = fixture_spec(domain)
    digest = p9_owner.sign(spec)
    with read_only(p9_owner.authority):
        first = p9_owner.cli(repo, "init", rc=3)
    ref = git(repo, "rev-parse", BASE).stdout.strip()
    assert first["initialized"] and first["status"] == "red" and first["commit"] == ref
    assert first["approval"]["id"] == digest
    assert first["installation_writable"] is True and first["authority_writable"] is False
    assert len(first["checks"]) == len(spec["claims"])
    assert all(any(not obs["passed"] for obs in row["positive"]) for row in first["checks"])
    assert json.loads((repo / "project/contract.json").read_text()) == {
        "spec": spec, "approval": {k: first["approval"][k] for k in ("tag", "id", "signer_fingerprint")}}
    policy = json.loads((repo / ".lcb-policy.json").read_text())
    assert set(policy["locked_tests"]) == {"tests/test_wave_first.py", "tests/test_wave_second.py"}
    commands = [["python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", f"test_wave_{w['id']}.py"]
                for w in spec["waves"]]
    assert policy["verify_commands"] == policy["ci_commands"] == commands
    assert policy["protected_paths"] == ["project/contract.json"]
    for cmd in commands:
        trial = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
        assert trial.returncode == 1 and "FAILED (failures=" in trial.stderr and "errors=" not in trial.stderr
    placeholder = subprocess.run([sys.executable, repo / spec["entrypoint"]], capture_output=True)
    assert (placeholder.returncode, placeholder.stdout) == (0, b"")
    assert git(repo, "status", "--porcelain").stdout == ""
    retried = p9_owner.cli(repo, "init", rc=3)
    assert retried == {**first, "authority_writable": True}
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == ref


@pytest.mark.parametrize("place", ["before", "after"])
def test_interrupt_at_private_base_publication_recovers(p9_owner, tmp_path, place):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "app"
    proc = subprocess.run([sys.executable, p9_owner.bin, "--repo", repo, "project", "init", "--spec", p9_owner.path],
                          env=dict(os.environ, LCB_TEST_HOOKS="1", LCB_CRASH_AT=f"project_{place}_base"),
                          capture_output=True)
    assert proc.returncode == -signal.SIGKILL
    assert git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode != 0
    prior = git(repo, "show-ref", "--verify", BASE, check=False)
    assert (prior.returncode == 0) == (place == "after")
    assert git(repo, "ls-files").stdout == "" and list(repo.iterdir()) == [repo / ".git"]
    if place == "after":
        (repo / "owner-note").write_bytes(b"retain this unrelated file")
    recovered = p9_owner.cli(repo, "init", rc=3)
    assert recovered["initialized"] and all(not c["passed"] for c in recovered["checks"])
    assert git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    if place == "after":
        assert prior.stdout.split()[0] == recovered["commit"]
        assert (repo / "owner-note").read_bytes() == b"retain this unrelated file"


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
                "broken_checker": "infrastructure_error", "conflict": "project_not_empty"}
    assert out["code"] == expected[reason]
    if reason == "broken_checker":
        assert out["details"]["reason"] == "missing_checker:observer.py"
        assert out["details"]["checks"] == []
    if reason in ("unsigned", "edited", "broken_checker"):
        assert not repo.exists()
    elif reason == "conflict":
        assert list(repo.iterdir()) == [repo / "keep"] and (repo / "keep").read_text() == "owner bytes"
    else:
        assert git(repo, "show-ref", check=False).stdout == ""
        assert git(repo, "ls-files").stdout == ""
        if reason == "already_green":
            assert out["details"]["claims"] == ["sum"]

def test_only_counterexample_mismatches_cannot_publish(p9_owner, tmp_path):
    s = fixture_spec()
    s["claims"][0].update(positive=[step(["noop"])], counterexample=[step(["other"], value=7)])
    p9_owner.sign(s)
    repo = tmp_path / "candidate"
    report = p9_owner.cli(repo, "init", rc=3)
    assert report["code"] == "invalid_red_baseline" and report["details"]["claims"] == ["sum"]
    assert git(repo, "show-ref", check=False).stdout == ""


def test_private_ref_compare_and_swap_loses_without_touching_head(p9_owner, tmp_path):
    spec = fixture_spec()
    p9_owner.sign(spec)
    repo = new_repo(tmp_path / "repo")
    tree = subprocess.check_output(["git", "-C", repo, "mktree"], input=b"").decode().strip()
    winner = git(repo, "commit-tree", tree, "-m", "Independent publisher").stdout.strip()

    def publish():
        assert git(repo, "show-ref", "--verify", BASE, check=False).returncode
        git(repo, "update-ref", BASE, winner, "0" * len(winner))

    rc, report = at_last_observation(p9_owner, repo, "init", spec, publish)
    assert git(repo, "rev-parse", BASE).stdout.strip() == winner
    assert (rc, report.get("code")) == (1, "git_error")
    assert git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode
    assert git(repo, "ls-files").stdout == "" and list(repo.iterdir()) == [repo / ".git"]


@pytest.mark.parametrize("case", ["recovery", "existing_repo", "nested", "lock"])
def test_init_preserves_existing_content_and_rechecks_git(p9_owner, tmp_path, case):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "app"
    if case == "nested":
        parent = new_repo(repo)
        target = parent / "absent" / "child"
        assert p9_owner.cli(target, "init", rc=3)["code"] == "nested_project"
        assert not target.parent.exists()
        return
    if case == "lock":
        harness = """
import fcntl, pathlib, subprocess, sys
sys.path.insert(0, sys.argv.pop(1))
import lcb
target = pathlib.Path(sys.argv[2])
original = fcntl.flock
def rendezvous(fd, flags):
    original(fd, flags)
    if pathlib.Path(f'/proc/self/fd/{fd}').resolve() == target:
        subprocess.run(['git','-C',target,'init','-q','--ref-format=reftable'], check=True)
fcntl.flock = rendezvous
sys.exit(lcb.main(sys.argv[1:]))
"""
        proc = subprocess.run([sys.executable, "-c", harness, p9_owner.bin.parent, "--repo", repo,
                               "project", "init", "--spec", p9_owner.path], capture_output=True)
        assert proc.returncode == 3 and json.loads(proc.stdout)["code"] == "unsupported_ref_storage"
        assert list(repo.iterdir()) == [repo / ".git"]
        return
    if case == "recovery":
        proc = subprocess.run([sys.executable, p9_owner.bin, "--repo", repo, "project", "init", "--spec", p9_owner.path],
                              env=dict(os.environ, LCB_TEST_HOOKS="1", LCB_CRASH_AT="project_after_base"), capture_output=True)
        assert proc.returncode == -signal.SIGKILL
        keep = repo / "app.py"
        original = git(repo, "rev-parse", BASE).stdout.strip()
    else:
        new_repo(repo)
        keep = repo / "owner"
    keep.write_bytes(b"preserve me")
    if case == "existing_repo":
        original = commit(repo)
    assert p9_owner.cli(repo, "init", rc=3)["code"] == "project_not_empty"
    assert keep.read_bytes() == b"preserve me"
    assert git(repo, "rev-parse", BASE if case == "recovery" else "HEAD").stdout.strip() == original

@pytest.mark.parametrize("resource,mode,reason", [
    ("profiles/cli-json-v1/observer.py", "tamper", "observer_pin_mismatch"),
    ("scripts/lib/project_seed.py", "tamper", "observer_pin_mismatch"),
    ("scripts/lib/project_seed.py", "delete", "missing_checker:project_seed.py"),
])
def test_unpinned_checker_cannot_publish_a_baseline(p9_owner, tmp_path, resource, mode, reason):
    p9_owner.sign(fixture_spec())
    assert p9_owner.cli(tmp_path / "clean", "init", rc=3)["initialized"] is True
    repo = tmp_path / "candidate"
    path = p9_owner.install / resource
    marker = tmp_path / "seed-ran"
    if mode == "delete":
        path.unlink()
    elif resource.endswith("project_seed.py"):
        with path.open("a") as stream:
            stream.write(f"\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
    else:
        path.write_bytes(path.read_bytes() + b"\n")
    out = p9_owner.cli(repo, "init", rc=5)
    assert out["code"] == "infrastructure_error" and out["details"]["reason"] == reason
    assert out["details"]["checks"] == []
    assert not marker.exists()
    assert not repo.exists()
    assert git(repo, "show-ref", check=False).stdout == ""


def test_public_wave_uses_strict_json_and_its_own_examples(p9_owner, tmp_path):
    spec = fixture_spec()
    row = spec["claims"][0]["positive"][0]
    row["value"] = {"answer": 1}
    p9_owner.sign(spec)
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    cmd = ["python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_wave_first.py"]
    for output, rc in [('{"answer":0,"answer":1}', 1), ('{"answer":1}', 0)]:
        # Only the first wave is implemented. A duplicate member must be an assertion failure.
        (repo / "app.py").write_text("import sys\nif sys.argv[1:] == ['sum','0','0']: print(0)\n"
                                     + "else: print(" + repr(output) + ")\n")
        run = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
        assert run.returncode == rc
        if rc:
            assert "failures=1" in run.stderr and "errors=" not in run.stderr

@pytest.mark.parametrize("broken,expected", [("none", (0, 0)), ("sum", (1, 0)), ("unknown", (0, 1))])
def test_wave_selectors_own_their_counterexamples(p9_owner, tmp_path, broken, expected):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    app = MATH
    if broken == "sum":
        app = app.replace("print(int(a) + int(b))", "print(7 if a == b == '0' else int(a) + int(b))")
    elif broken == "unknown":
        app = app.replace("sys.exit(2)", "sys.exit(0)")
    (repo / "app.py").write_text(app)
    for wave, rc in zip(("first", "second"), expected, strict=True):
        trial = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-p",
                                f"test_wave_{wave}.py"], cwd=repo, capture_output=True, text=True)
        assert trial.returncode == rc, trial.stderr
        if rc:
            assert "AssertionError" in trial.stderr
