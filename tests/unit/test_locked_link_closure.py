"""P13.U7 unit tests: the locked link closure and the `locked_test_link_unresolved` violation.

The closure itself (`scope_rules.locked_link_closure`) is tested directly on synthetic commits, and
the unresolved reasons are tested end to end through the public CLI: CI (`guard --mode ci`), local
`guard` (cli mode) and a stop-hook mode report `locked_test_link_unresolved`; the pretool path never
does (P13.U7 owner decision 2: pretool hooks deny direct writes only).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from lib.scope_rules import locked_link_closure

REPO_ROOT = Path(__file__).resolve().parents[2]
LCB = REPO_ROOT / "scripts" / "lcb.py"
LINK = "tests/test_locked.py"
TWO_TESTS = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"

REASONS = {
    "dangling": ("../suite/missing.py", {"suite/present.py": TWO_TESTS}),
    "outside_repo": ("../../outside.py", {"suite/present.py": TWO_TESTS}),
    "loop": ("other.py", {"tests/other.py": "", "tests/other2.py": ""}),
    "too_many_links": ("next.py", {}),
    "submodule": ("../vendor/sub", {}),
}


def _env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE", "PYTEST_ADDOPTS"):
        env.pop(key, None)
    env.update(HOME=str(repo.parent / "home"), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    (repo.parent / "home").mkdir(exist_ok=True)
    return env


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args], env=_env(repo), capture_output=True, text=True, check=True
    )
    return res.stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


def _commit(repo: Path, msg: str = "change") -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _link_repo(tmp_path: Path, link_text: str, files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    for rel, text in files.items():
        _write(repo, rel, text)
    _write(repo, "src/app.py", "def f():\n    return 1\n")
    policy = {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-m", "pytest"]],
        "ci_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
        "protected_paths": [],
        "locked_tests": [LINK],
        "approvers": [],
    }
    _write(repo, ".lcb-policy.json", json.dumps(policy, indent=2) + "\n")
    (repo / "tests").mkdir(exist_ok=True)
    os.symlink(link_text, repo / LINK)
    return repo.resolve(), _commit(repo, "base")


def _loop_repo(tmp_path: Path) -> tuple[Path, str]:
    repo, _ = _link_repo(tmp_path, "other.py", {"tests/other.py": ""})
    # tests/other.py -> test_locked.py: the chain loops back to the locked link.
    os.remove(repo / "tests" / "other.py")
    os.symlink("test_locked.py", repo / "tests" / "other.py")
    return repo, _commit(repo, "loop")


def _chain_repo(tmp_path: Path, n: int) -> tuple[Path, str]:
    """`tests/test_locked.py -> h1.py -> ... -> h<n>.py -> ../suite/target.py` (n links after the locked one)."""
    repo, _ = _link_repo(tmp_path, "h1.py", {"suite/target.py": TWO_TESTS})
    for i in range(1, n):
        os.symlink(f"h{i + 1}.py", repo / "tests" / f"h{i}.py")
    os.symlink("../suite/target.py", repo / "tests" / f"h{n}.py")
    return repo, _commit(repo, "chain")


def _submodule_repo(tmp_path: Path) -> tuple[Path, str]:
    """`tests/test_locked.py -> ../vendor/sub`, where `vendor/sub` is a gitlink (mode 160000)."""
    repo, _ = _link_repo(tmp_path, "../vendor/sub", {})
    os.remove(repo / LINK)
    os.symlink("../vendor/sub", repo / LINK)
    _write(repo, ".gitmodules", '[submodule "vendor/sub"]\n\tpath = vendor/sub\n\turl = https://example.com/sub.git\n')
    _git(repo, "add", "-A")
    # `git add` refuses a gitlink whose directory is empty, so the entry is planted in the index directly.
    _git(repo, "update-index", "--add", "--cacheinfo",
         "160000,1234567890123456789012345678901234567890,vendor/sub")
    _git(repo, "commit", "-q", "-m", "submodule")
    return repo, _git(repo, "rev-parse", "HEAD")


def _scope(repo: Path, base: str) -> None:
    scope = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "suite/**", "tests/**"],
        "locked_test_paths": [LINK],
        "locked_tests_base_ref": base,
        "max_nontest_files": 10,
        "lane": "wave",
        "base_ref": base,
        "verification_cmd": None,
        "created_at": "2026-12-14T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": 1,
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope, indent=2) + "\n", encoding="utf-8")


def _run(repo: Path, *args: str, stdin: str | None = None) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(repo), *args],
        env=_env(repo), capture_output=True, text=True, check=False, input=stdin,
    )
    return proc.returncode, json.loads(proc.stdout)


def _unresolved(out: dict) -> list[dict]:
    return [v for v in out["violations"] if v["code"] == "locked_test_link_unresolved"]


def _reason_repo(tmp_path: Path, reason: str) -> tuple[Path, str]:
    if reason == "loop":
        return _loop_repo(tmp_path)
    if reason == "too_many_links":
        return _chain_repo(tmp_path, 45)
    if reason == "submodule":
        return _submodule_repo(tmp_path)
    text, files = REASONS[reason]
    return _link_repo(tmp_path, text, files)


# --- the closure itself ---------------------------------------------------------------------------------


def test_closure_maps_target_and_intermediate_links(tmp_path: Path) -> None:
    repo, _ = _link_repo(tmp_path, "hop.py", {"suite/target.py": TWO_TESTS})
    os.remove(repo / LINK)
    os.symlink("hop.py", repo / LINK)
    os.symlink("../suite/target.py", repo / "tests" / "hop.py")
    sha = _commit(repo, "chain")
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {}, unresolved
    assert closure == {"tests/hop.py": LINK, "suite/target.py": LINK}, closure


def test_closure_covers_every_path_below_a_directory_target(tmp_path: Path) -> None:
    repo, _ = _link_repo(tmp_path, "../shared", {"shared/deep/nested.py": TWO_TESTS})
    closure, unresolved = locked_link_closure(repo, "HEAD", ["tests/test_locked.py"])
    assert unresolved == {}, unresolved
    assert closure == {"shared": LINK}, closure


def test_closure_is_empty_for_unborn_base_and_unlocked_links(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    assert locked_link_closure(repo, None, [LINK]) == ({}, {})
    _write(repo, "suite/target.py", TWO_TESTS)
    (repo / "tests").mkdir()
    os.symlink("../suite/target.py", repo / LINK)
    _commit(repo, "base")
    assert locked_link_closure(repo, "HEAD", ["tests/unlocked.py"]) == ({}, {})


@pytest.mark.parametrize("reason", ["dangling", "outside_repo", "loop", "too_many_links", "submodule"])
def test_closure_reasons(tmp_path: Path, reason: str) -> None:
    repo, sha = _reason_repo(tmp_path, reason)
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {LINK: reason}, unresolved


# --- the violation, through the CLI ----------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["dangling", "outside_repo", "loop", "too_many_links", "submodule"])
def test_ci_reports_locked_test_link_unresolved(tmp_path: Path, reason: str) -> None:
    repo, base = _reason_repo(tmp_path, reason)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    _commit(repo, "change")
    rc, out = _run(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3, out
    hits = _unresolved(out)
    assert [(h["path"], h["details"]["reason"]) for h in hits] == [(LINK, reason)], out


def test_local_guard_cli_reports_locked_test_link_unresolved(tmp_path: Path) -> None:
    repo, base = _reason_repo(tmp_path, "dangling")
    _scope(repo, base)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    rc, out = _run(repo, "guard")
    assert rc == 3, out
    hits = _unresolved(out)
    assert [(h["path"], h["details"]["reason"]) for h in hits] == [(LINK, "dangling")], out


def test_stop_hook_reports_locked_test_link_unresolved(tmp_path: Path) -> None:
    repo, base = _reason_repo(tmp_path, "dangling")
    _scope(repo, base)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    rc, out = _run(
        repo, "guard", "--mode", "hook-stop", stdin=json.dumps({"cwd": str(repo), "continuationActive": False})
    )
    assert rc == 0, out
    assert out["decision"] == "continue", out
    assert LINK in out["reason"], out


def test_pretool_never_reports_locked_test_link_unresolved(tmp_path: Path) -> None:
    repo, base = _reason_repo(tmp_path, "dangling")
    _scope(repo, base)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    for tool, args in (("edit_file", {"Path": "src/app.py"}), ("write_file", {"Path": "suite/missing.py"})):
        rc, out = _run(
            repo,
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(repo), "toolCall": {"name": tool, "args": args}}),
        )
        assert rc == 0, out
        assert "locked_test_link_unresolved" not in json.dumps(out), out
        assert out["decision"] in ("allow", "continue", "deny"), out
