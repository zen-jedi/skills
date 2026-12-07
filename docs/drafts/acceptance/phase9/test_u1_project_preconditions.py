"""Project writers check their actual repository under the lock."""

import fcntl
from pathlib import Path

import pytest
from p9_helpers import ROOT, git, invoke, new_repo

BRIEF = ROOT / "profiles/records-cli-v1/brief.md"


@pytest.mark.parametrize("operation", ["init", "build"])
def test_absent_nested_target_has_no_side_effect(tmp_path, operation):
    parent = new_repo(tmp_path / "parent")
    target = parent / "one" / "two"
    extra = ["--server", "http://127.0.0.1:1"] if operation == "build" else []
    out = invoke(ROOT / "scripts/lcb.py", target, "project", operation, "--brief", BRIEF, *extra, rc=3)
    assert (out["code"], (parent / "one").exists()) == ("nested_project", False)


@pytest.mark.parametrize("where,expected", [("empty", "nested_project"), ("occupied", "nested_project"),
                                             ("standalone", "project_not_empty")])
def test_existing_directory_refusal_preserves_contents(tmp_path, where, expected):
    parent = new_repo(tmp_path / "parent") if where != "standalone" else tmp_path
    target = parent / "target"
    target.mkdir()
    if where != "empty":
        (target / "keep").write_bytes(b"owner")
    before = {f.name: f.read_bytes() for f in target.iterdir()}
    assert invoke(ROOT / "scripts/lcb.py", target, "project", "init", "--brief", BRIEF, rc=3)["code"] == expected
    assert {f.name: f.read_bytes() for f in target.iterdir()} == before


@pytest.mark.parametrize("operation", ["init", "build"])
@pytest.mark.parametrize("refusal", ["unsafe_git_config", "unexpected_commondir", "unsupported_ref_storage"])
def test_repository_arriving_at_flock_is_rechecked(tmp_path, monkeypatch, capsys, operation, refusal):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import json

    import lcb
    from lib import coordinator

    target = tmp_path / "fresh"
    actual = fcntl.flock
    contacts = []
    def rendezvous(fd, flags):
        actual(fd, flags)
        if Path(f"/proc/self/fd/{fd}").resolve() == target and not (target / ".git").exists():
            opts = ["--ref-format=reftable"] if refusal == "unsupported_ref_storage" else []
            git(target, "init", "-q", "-b", "main", *opts)
            if refusal == "unsafe_git_config":
                (target / ".git/config").write_text("[invalid\n")
            elif refusal == "unexpected_commondir":
                (target / ".git/commondir").write_text(".\n")

    monkeypatch.setattr(fcntl, "flock", rendezvous)
    monkeypatch.setattr(coordinator, "drive", lambda args: contacts.append(args) or 0)
    extra = ["--server", "http://127.0.0.1:1"] if operation == "build" else []
    rc = lcb.main(["--repo", str(target), "project", operation, "--brief", str(BRIEF), *extra])
    assert (rc, json.loads(capsys.readouterr().out)["code"], contacts) == (3, refusal, [])
    assert list(target.iterdir()) == [target / ".git"] and not (target / ".git/index").exists()
