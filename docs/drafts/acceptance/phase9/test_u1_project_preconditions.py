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


@pytest.mark.parametrize(
    "operation,where,expected",
    [
        ("init", "empty", "nested_project"),
        ("init", "occupied", "nested_project"),
        ("init", "standalone", "project_not_empty"),
        ("build", "empty", "nested_project"),
        ("build", "occupied", "nested_project"),
    ],
)
def test_existing_directory_refusal_preserves_contents(tmp_path, operation, where, expected):
    parent = new_repo(tmp_path / "parent") if where != "standalone" else tmp_path
    target = parent / "target"
    target.mkdir()
    if where != "empty":
        (target / "keep").write_bytes(b"owner")
    before = {f.name: f.read_bytes() for f in target.iterdir()}
    extra = ["--server", "http://127.0.0.1:1"] if operation == "build" else []
    out = invoke(ROOT / "scripts/lcb.py", target, "project", operation, "--brief", BRIEF, *extra, rc=3)
    assert out["code"] == expected
    assert {f.name: f.read_bytes() for f in target.iterdir()} == before


def test_nested_own_repository_root_uses_normal_eligibility(tmp_path):
    parent = new_repo(tmp_path / "parent")
    child = new_repo(parent / "child")
    out = invoke(ROOT / "scripts/lcb.py", child, "project", "init", "--brief", BRIEF, rc=3)
    assert out.get("initialized") is True and "code" not in out
    assert git(child, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert git(parent, "show-ref", check=False).stdout == ""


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


@pytest.mark.parametrize("operation", ["init", "build"])
def test_ancestor_becoming_repository_at_flock_is_refused(tmp_path, monkeypatch, capsys, operation):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import json

    import lcb
    from lib import coordinator

    parent = (tmp_path / "parent").resolve()
    parent.mkdir()
    target = parent / "one" / "two"
    clean = tmp_path / "clean" / "one" / "two"
    actual = fcntl.flock
    contacts = []
    fired = False

    def rendezvous(fd, flags):
        nonlocal fired
        actual(fd, flags)
        if Path(f"/proc/self/fd/{fd}").resolve() == target and not (parent / ".git").exists():
            git(parent, "init", "-q", "-b", "main")
            fired = True

    monkeypatch.setattr(fcntl, "flock", rendezvous)
    monkeypatch.setattr(coordinator, "drive", lambda args: contacts.append(args) or 0)
    extra = ["--server", "http://127.0.0.1:1"] if operation == "build" else []
    control_rc = lcb.main(["--repo", str(clean), "project", operation, "--brief", str(BRIEF), *extra])
    control_out = capsys.readouterr().out
    if operation == "init":
        control = json.loads(control_out)
        assert control_rc == 3 and control.get("initialized") is True and "code" not in control
    else:
        assert control_rc == 0 and len(contacts) == 1
        contacts.clear()
    rc = lcb.main(["--repo", str(target), "project", operation, "--brief", str(BRIEF), *extra])
    assert fired
    assert (rc, json.loads(capsys.readouterr().out)["code"], contacts) == (3, "nested_project", [])
    assert list(target.iterdir()) == []
    assert {p.name for p in parent.iterdir()} == {".git", "one"}
    assert git(parent, "show-ref", check=False).stdout == "" and not (parent / ".git/index").exists()
