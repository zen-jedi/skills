"""P2.U4: sandbox-profile creates an empty .lcb/, so a sandboxed prove-test can write its receipt before triage."""

from __future__ import annotations

import json
import os
from pathlib import Path

import p2_helpers as h
import pytest


def _status(repo: Path) -> str:
    return h.git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all").stdout


def test_profile_creates_an_empty_lcb_dir(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    exclude = repo / ".git" / "info" / "exclude"
    exclude_before = exclude.read_bytes() if exclude.exists() else None
    gitignore_before = (repo / ".gitignore").read_bytes()
    status_before = _status(repo)
    assert not os.path.lexists(repo / ".lcb")

    rc, out = h.profile(repo)
    assert rc == 0, out
    lcb_dir = repo / ".lcb"
    assert lcb_dir.is_dir() and not lcb_dir.is_symlink(), "sandbox-profile must create .lcb/"
    assert list(lcb_dir.iterdir()) == []
    assert _status(repo) == status_before
    assert (repo / ".gitignore").read_bytes() == gitignore_before
    assert (exclude.read_bytes() if exclude.exists() else None) == exclude_before

    deny = h.deny_rules(out)
    assert "Edit(./.lcb/scope.json)" in deny
    assert "Edit(./.lcb/**)" not in deny and "Edit(./.lcb)" not in deny, deny


def test_no_policy_creates_nothing(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    rc, out = h.profile(repo)
    assert rc == 3 and out.get("code") == "missing_policy", out
    assert not os.path.lexists(repo / ".lcb")


def test_an_existing_lcb_dir_is_left_alone(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    scope = (repo / ".lcb" / "scope.json").read_bytes()
    entries = sorted(p.name for p in (repo / ".lcb").iterdir())
    rc, out = h.profile(repo)
    assert rc == 0, out
    assert (repo / ".lcb" / "scope.json").read_bytes() == scope
    assert sorted(p.name for p in (repo / ".lcb").iterdir()) == entries


@pytest.mark.parametrize("kind", ["symlink", "file"])
def test_an_lcb_path_that_is_not_a_directory_is_refused(tmp_path: Path, kind: str) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    if kind == "symlink":
        (repo / ".lcb").symlink_to(elsewhere)
    else:
        (repo / ".lcb").write_text("x\n", encoding="utf-8")
    rc, out = h.profile(repo)
    assert rc == 3 and out.get("code") == "invalid_path", out
    assert "settings" not in out, out
    assert list(elsewhere.iterdir()) == []
    if kind == "symlink":
        assert (repo / ".lcb").is_symlink()
    else:
        assert (repo / ".lcb").read_text(encoding="utf-8") == "x\n"


def test_triage_still_works_after_the_profile(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    decision, reason = h.hook(repo, "Write", {"file_path": "src/app.py", "content": "x"})
    assert decision != "deny", reason
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    assert h.read_scope(repo)["base_ref"] == h.git(repo, "rev-parse", "HEAD").stdout.strip()


def test_sandboxed_prove_test_writes_its_receipt_before_triage(tmp_path: Path) -> None:
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    assert (repo / ".lcb").is_dir(), "sandbox-profile must create .lcb/"
    h.write(repo, "src/app.py", "def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    h.write(repo, "tests/test_g.py", "from src.app import g\n\n\ndef test_g():\n    assert g() == 2\n")
    scope = repo / ".lcb" / "scope.json"
    scope.touch()  # the sandbox binds /dev/null over the denied, missing scope file
    try:
        proc = h.in_namespace({scope: os.devnull}, h.PY, str(h.LCB), "--repo", str(repo), "prove-test", "--test",
                              "tests/test_g.py", "--", *h.PYTEST, "-q", "tests/test_g.py",
                              cwd=repo, env=h.clean_env(tmp_path / "home"))
    finally:
        scope.unlink()
    out = json.loads(proc.stdout) if proc.stdout.strip() else {"_stderr": proc.stderr}
    assert proc.returncode == 0, out
    receipt = json.loads((repo / ".lcb" / "prove_receipt.json").read_text(encoding="utf-8"))
    assert receipt["tests"] == ["tests/test_g.py"] and receipt["verdict"] == out["verdict"], receipt
