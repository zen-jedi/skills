"""P0.U8: no false blocks on artifacts the skills require; every deny says what to do next."""

from __future__ import annotations

import subprocess
from pathlib import Path

from p0_helpers import (
    PYTEST,
    PYTEST_CMD,
    bash_hook,
    clean_env,
    git,
    lcb,
    make_repo,
    policy,
    write,
    write_hook,
)


def _scoped(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(
        repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD,
        "--allowed-paths", "src/**", "tests/**",
    )
    assert rc == 0, out
    return repo


def test_quirks_log_is_writable_in_scope(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    assert write_hook(repo, "QUIRKS.md")[0] == "allow"


def test_tool_caches_do_not_change_the_tree_hash(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    write(repo, ".gitignore", "")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "no ignores")
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD)
    assert rc == 0, out
    before = lcb(repo, "guard")[1]
    env = clean_env(repo.parent / "home", bytecode=True) | {"PYTHONDONTWRITEBYTECODE": ""}
    subprocess.run([*PYTEST, "-q", "tests"], cwd=repo, env=env, check=True, capture_output=True)
    assert list(repo.rglob("__pycache__/*.pyc")) and (repo / ".pytest_cache").is_dir(), "the run wrote no caches"
    rc, after = lcb(repo, "guard")
    assert rc == 0, after
    assert after["tree_hash"] and after["tree_hash"] == before["tree_hash"], (before, after)


def test_every_deny_says_what_to_do_next(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    denies = [
        write_hook(repo, "README.md"),
        write_hook(repo, ".lcb/scope.json"),
        write_hook(repo, "migrations/001.sql"),
        bash_hook(repo, "git commit --no-verify -m x"),
    ]
    stop_repo = make_repo(tmp_path / "stop", with_policy=policy())
    rc, _ = lcb(stop_repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", PYTEST_CMD)
    assert rc == 4
    denies.append(write_hook(stop_repo, "src/app.py"))
    for decision, reason in denies:
        assert decision == "deny", reason
        assert "Next:" in reason, f"deny without guidance: {reason!r}"
