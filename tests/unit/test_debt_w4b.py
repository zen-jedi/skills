"""debt-w4 wave: the three FOLLOWUPS items fixed in this branch (lines 36, 249 and 250)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from conftest import git_run, init_git_repo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.guard import _check_proposed_write  # noqa: E402
from lib.scope_rules import locked_files, oracle_problem  # noqa: E402

PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def git_head(repo: Path) -> str:
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()
FILES = {
    "README.md": "# fixture\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
}


def _scope(**fields: Any) -> dict[str, Any]:
    scope = {
        "lane": "direct",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "max_nontest_files": 10,
        "base_ref": "HEAD",
        "verification_cmd": None,
    }
    scope.update(fields)
    return scope


def _receipt(**fields: Any) -> dict[str, Any]:
    receipt = {"cmd": PYTEST, "tests_executed": 1, "executed_test_files": ["tests/test_app.py"]}
    receipt.update(fields)
    return receipt


def _triage(run_lcb, repo: Path, *extra: str) -> None:
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", "tests/**", *extra,
    )
    assert res.returncode == 0, res.stdout + res.stderr


# --- FOLLOWUPS line 36: a Write to a file that already has another hard link is refused ----------------------


def _write_decision(root: Path, rel: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None) -> str | None:
    return _check_proposed_write(
        root, root, scope, rel, existing_nontest=set(), allow_external_memory=True, policy=policy
    )


def test_write_to_a_hardlinked_file_is_refused_under_a_scope(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    denial = _write_decision(repo, "src/x.sql", _scope(allowed_paths=["src/**", "migrations/**"]), None)
    assert denial is not None and "src/x.sql" in denial, denial
    assert "hard link" in denial and "Next:" in denial, denial


def test_write_to_a_hardlinked_file_is_refused_under_a_policy_without_a_scope(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    policy = {"protected_paths": ["migrations/**"]}
    denial = _write_decision(repo, "src/x.sql", None, policy)
    assert denial is not None and "hard link" in denial and "Next:" in denial, denial


def test_write_to_a_single_link_file_still_passes_and_a_missing_target_is_not_checked(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(allowed_paths=["src/**", "migrations/**"])
    assert _write_decision(repo, "src/app.py", scope, None) is None
    assert _write_decision(repo, "src/new_file.py", scope, None) is None
    os.mkdir(repo / "src" / "d")
    assert _write_decision(repo, "src/d", scope, None) is None


def test_write_to_a_hardlinked_file_without_a_scope_or_policy_still_passes(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    assert _write_decision(repo, "src/x.sql", None, None) is None


def test_a_hardlinked_authorized_protected_target_still_refuses_the_other_link(tmp_path: Path) -> None:
    """The nlink refusal is not a way around a protected path: the protected link is denied first."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    policy = {"protected_paths": ["migrations/**"]}
    denial = _write_decision(repo, "migrations/001.sql", None, policy)
    assert denial is not None and "protected" in denial.lower(), denial


# --- FOLLOWUPS line 249: a locked module whose base copy sets `__test__ = False` is not required --------------


DISABLED = "__test__ = False\n\n\ndef test_disabled():\n    assert True\n"
HELPER_ONLY = "def helper():\n    return 1\n"


def test_locked_files_skips_a_module_whose_base_copy_disables_collection(tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "repo",
        files={**FILES, "tests/test_disabled.py": DISABLED, "tests/test_helpers.py": HELPER_ONLY},
    )
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    got = locked_files(repo, scope)
    assert "tests/test_disabled.py" not in got, got
    assert "tests/test_helpers.py" in got, got
    problem = oracle_problem(
        repo, _receipt(executed_test_files=["tests/test_app.py", "tests/test_helpers.py"]), scope
    )
    assert problem is None, problem


def test_the_working_tree_copy_cannot_lift_the_requirement(tmp_path: Path) -> None:
    """Only the base blob is read: an uncommitted `__test__ = False` (or the reverse) changes nothing."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "tests/test_disabled.py": HELPER_ONLY})
    (repo / "tests" / "test_disabled.py").write_text(DISABLED, encoding="utf-8")
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    assert "tests/test_disabled.py" in locked_files(repo, scope)


def test_a_locked_module_disabled_only_at_the_pinned_base_is_not_required(tmp_path: Path) -> None:
    """The pinned base decides: a module disabled there stays unrequired even after base_ref moves on."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "tests/test_disabled.py": DISABLED})
    pinned = git_head(repo)
    (repo / "tests" / "test_disabled.py").write_text(HELPER_ONLY, encoding="utf-8")
    git_run(repo, "add", "tests/test_disabled.py")
    git_run(repo, "commit", "-q", "-m", "re-enable collection")
    scope = _scope(base_ref=git_head(repo), locked_tests_base_ref=pinned, locked_test_paths=["tests/**"])
    got = locked_files(repo, scope)
    assert "tests/test_disabled.py" not in got, got


def test_a_base_blob_that_cannot_be_read_stays_required(tmp_path: Path) -> None:
    """The file was committed after base_ref, so its base blob does not exist: fail closed, stay required."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "tests" / "test_disabled.py").write_text(DISABLED, encoding="utf-8")
    git_run(repo, "add", "tests/test_disabled.py")
    git_run(repo, "commit", "-q", "-m", "add a disabled module")
    scope = _scope(base_ref=base, locked_test_paths=["tests/**"])
    assert "tests/test_disabled.py" in locked_files(repo, scope)


# --- FOLLOWUPS line 250: lock-tests cannot move past a root pytest config change -----------------------------


def _config_repo(tmp_path: Path, run_lcb) -> Path:
    files = {
        **FILES,
        "pytest.ini": "[pytest]\npython_files = check_*.py\n",
        "tests/check_a.py": "def test_a():\n    assert True\n",
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    _triage(run_lcb, repo)
    return repo


def test_lock_tests_cannot_move_the_base_past_a_python_files_drop(tmp_path: Path, run_lcb) -> None:
    repo = _config_repo(tmp_path, run_lcb)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    (repo / "pytest.ini").write_text("[pytest]\npython_files = test_*.py\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini")
    git_run(repo, "commit", "-q", "-m", "collect test_*.py only")
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
    out = json.loads(res.stdout)
    assert (res.returncode, out.get("code")) == (3, "scope_widening_blocked"), out
    assert "pytest" in out["error"] and "python_files" in out["error"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_lock_tests_still_moves_the_base_past_an_unchanged_or_widening_config(tmp_path: Path, run_lcb) -> None:
    repo = _config_repo(tmp_path, run_lcb)
    for text, label in (
        ("[pytest]\npython_files = check_*.py\n", "identical"),
        ("[pytest]\npython_files =\n    check_*.py\n    test_*.py\n", "wider"),
    ):
        if text == "[pytest]\npython_files = check_*.py\n":  # unchanged: commit something else
            (repo / "README.md").write_text("# fixture\n\nedited\n", encoding="utf-8")
            git_run(repo, "add", "README.md")
        else:
            (repo / "pytest.ini").write_text(text, encoding="utf-8")
            git_run(repo, "add", "pytest.ini")
        git_run(repo, "commit", "-q", "-m", f"config {label}")
        head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
        res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
        assert res.returncode == 0, (label, res.stdout + res.stderr)
        assert json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))[
            "locked_tests_base_ref"
        ] == head, label


def test_lock_tests_still_moves_the_base_with_no_root_pytest_config(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    _triage(run_lcb, repo)
    (repo / "README.md").write_text("# fixture\n\nedited\n", encoding="utf-8")
    git_run(repo, "add", "README.md")
    git_run(repo, "commit", "-q", "-m", "edit readme")
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
    assert res.returncode == 0, res.stdout + res.stderr
