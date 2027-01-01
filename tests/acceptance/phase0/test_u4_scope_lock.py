"""P0.U4: an active scope cannot be widened or lifted by re-running triage."""

from __future__ import annotations

import json
from pathlib import Path

from p0_helpers import PYTEST_CMD, bash_hook, lcb, make_repo, policy, read_scope, write

SCOPE = Path(".lcb") / "scope.json"


def _tampered(tmp_path: Path) -> Path:
    """A scope whose file was replaced by a wider one after triage."""
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD)
    assert rc == 0, out
    write(repo, str(SCOPE), json.dumps({**read_scope(repo), "allowed_paths": ["**"]}) + "\n")
    return repo


def test_a_tampered_scope_cannot_be_lifted_by_retriage(tmp_path: Path) -> None:
    repo = _tampered(tmp_path)
    before = (repo / SCOPE).read_bytes()

    rc, out = lcb(
        repo,
        "triage",
        "--targets", "migrations/001.sql", "src/app.py",
        "--verification-cmd", PYTEST_CMD,
        "--allowed-paths", "**",
    )
    assert rc == 3, out
    assert out.get("code") == "scope_locked", out
    assert (repo / SCOPE).read_bytes() == before


def test_retriage_cannot_widen_allowed_paths(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    args = ["triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD]
    rc, out = lcb(repo, *args, "--allowed-paths", "src/app.py", "tests/**")
    assert rc == 0, out
    before = (repo / SCOPE).read_bytes()

    rc, out = lcb(repo, *args, "--allowed-paths", "**")
    assert rc == 3, out
    assert out.get("code") == "scope_widening_blocked", out
    assert (repo / SCOPE).read_bytes() == before

    rc, out = lcb(repo, *args, "--allowed-paths", "src/app.py")
    assert rc == 0, out
    assert read_scope(repo)["allowed_paths"] == ["src/app.py"]


def test_a_tampered_scope_cannot_be_released(tmp_path: Path) -> None:
    repo = _tampered(tmp_path)
    rc, out = lcb(repo, "scope", "release")
    assert rc in (3, 4), out
    assert out.get("code") == "scope_state_tampered", out
    assert (repo / SCOPE).exists()


def test_release_requires_clean_tree_then_succeeds(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD)
    assert rc == 0, out

    write(repo, "src/app.py", "def f():\n    return 2\n")
    rc, out = lcb(repo, "scope", "release")
    assert rc == 3, out
    assert out.get("code") == "release_requires_clean_tree", out
    assert (repo / SCOPE).exists()

    write(repo, "src/app.py", "def f():\n    return 1\n")
    rc, out = lcb(repo, "scope", "release")
    assert rc == 0, out
    assert not (repo / SCOPE).exists()


def test_scope_file_cannot_be_removed_from_shell(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, _ = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD)
    assert rc == 0
    assert bash_hook(repo, "rm -f .lcb/scope.json")[0] == "deny"
    assert bash_hook(repo, "rm -rf .lcb")[0] == "deny"
