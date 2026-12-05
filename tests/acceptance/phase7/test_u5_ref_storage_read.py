"""P7.U5: a config read that fails is not a ref storage. See docs/specs/phase-7.md.

`git_ops.require_files_ref_storage` is called in-process: on the CLI, `run`, `project` and `sandbox-profile` check
the path (`require_own_git_dir`, `repo_root`) before it, and those answers are pinned here unchanged.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402

from lib import git_ops  # noqa: E402
from lib.git_ops import LcbError  # noqa: E402


def _files_repo(tmp_path: Path) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    (repo / "sub").mkdir()
    return repo


def _reftable_repo(tmp_path: Path) -> Path:
    h.needs_reftable()
    repo = h.make_reftable_repo(tmp_path)
    (repo / "sub").mkdir()
    return repo


def _refuses(path: Path) -> LcbError:
    with pytest.raises(LcbError) as exc:
        git_ops.require_files_ref_storage(path)
    return exc.value


BELOW = ["missing", "missing/deeper", "README.md", "sub"]


# The function: a path below the top reads the top's config.


@pytest.mark.parametrize("below", BELOW)
def test_a_path_below_a_files_repository_passes(tmp_path: Path, below: str) -> None:
    repo = _files_repo(tmp_path)
    assert git_ops.require_files_ref_storage(repo / below) is None


@pytest.mark.parametrize("below", BELOW)
def test_a_path_below_a_reftable_repository_reports_reftable(tmp_path: Path, below: str) -> None:
    repo = _reftable_repo(tmp_path)
    error = _refuses(repo / below)
    assert (error.code, error.exit_code, error.details) == ("unsupported_ref_storage", 3, {"ref_storage": "reftable"})
    assert str(error) == "LCB needs files-backed refs. This repository reports 'reftable'."


# The function: a config git cannot read.


def _assert_unreadable(error: LcbError, repo: Path, stderr_part: str) -> None:
    assert (error.code, error.exit_code) == ("unsafe_git_config", 3), error
    assert "ref_storage" not in error.details, "not a ref storage value"
    assert error.details["keys"] == [] and error.details["origins"] == [], error.details
    reason = error.details["reason"]
    assert reason.startswith(f"git cannot read the git config of {repo} (") and stderr_part in reason, reason
    assert str(error) == (f"{reason}; lcb cannot tell how this repository stores its refs. Next: stop and ask a "
                          "human to fix the config (`git config --list --show-origin` shows the error).")


@pytest.mark.parametrize("below", ["", "missing"])
def test_a_config_git_cannot_parse_is_unsafe_git_config(tmp_path: Path, below: str) -> None:
    repo = _files_repo(tmp_path)
    with (repo / ".git" / "config").open("a", encoding="utf-8") as config:
        config.write("[[[not a section\n")
    _assert_unreadable(_refuses(repo / below if below else repo), repo, "bad config line")


def test_a_config_git_cannot_open_is_unsafe_git_config(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads a mode-000 file; needs a non-root user")
    repo = _files_repo(tmp_path)
    config = repo / ".git" / "config"
    config.chmod(0)
    try:
        _assert_unreadable(_refuses(repo / "missing"), repo, "Permission denied")
    finally:
        config.chmod(0o644)


# The function: unchanged answers.


def test_unchanged_answers_at_the_top(tmp_path: Path) -> None:
    repo = _files_repo(tmp_path)
    assert git_ops.require_files_ref_storage(repo) is None, "no extension means files"
    h.git(repo, "config", "core.repositoryformatversion", "1")
    h.git(repo, "config", "extensions.refStorage", "files")
    assert git_ops.require_files_ref_storage(repo) is None
    outside = tmp_path / "plain"
    outside.mkdir()
    assert git_ops.require_files_ref_storage(outside) is None, "not a repository yet passes"
    assert git_ops.require_files_ref_storage(outside / "missing") is None


def test_a_reftable_top_is_still_unsupported(tmp_path: Path) -> None:
    repo = _reftable_repo(tmp_path)
    error = _refuses(repo)
    assert (error.code, error.details) == ("unsupported_ref_storage", {"ref_storage": "reftable"})


# The CLI: the path is checked first, and nothing changes.


def _cli(repo_arg: Path, *args: str, home: Path) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo_arg), *args], cwd=home.parent,
                          env=h.clean_env(home), capture_output=True, text=True, timeout=120, check=False)
    assert "Traceback" not in proc.stderr, proc.stderr
    lines = proc.stdout.splitlines()
    assert len(lines) == 1, proc.stdout
    return proc.returncode, json.loads(lines[0])


def _snapshot(repo: Path) -> tuple[list[str], str]:
    files = sorted(str(p.relative_to(repo)) for p in repo.rglob("*") if "objects" not in p.parts)
    refs = h.git(repo, "for-each-ref", "--format=%(refname) %(objectname)").stdout
    return files, refs


COMMANDS = [("run", "status"), ("run", "start", "--plan", "{plan}"), ("project", "check"),
            ("sandbox-profile", "--harness", "claude")]


@pytest.mark.parametrize("kind", ["files", "reftable"])
@pytest.mark.parametrize("command", COMMANDS, ids=lambda c: " ".join(c[:2]))
def test_cli_names_a_missing_repo_path_and_changes_nothing(tmp_path: Path, kind: str, command: tuple[str, ...]) -> None:
    repo = _files_repo(tmp_path) if kind == "files" else _reftable_repo(tmp_path)
    plan = h.run_plan_file(tmp_path / "plan.json")
    before = _snapshot(repo)
    missing = repo / "missing"
    rc, out = _cli(missing, *(arg.format(plan=plan) for arg in command), home=tmp_path / "home")
    assert (rc, out) == (2, {"ok": False, "error": f"Repository path does not exist: {missing}",
                             "code": "invalid_repo_path", "exit_code": 2, "details": {"path": str(missing)}}), out
    assert _snapshot(repo) == before and not missing.exists()


@pytest.mark.parametrize("command", COMMANDS, ids=lambda c: " ".join(c[:2]))
def test_cli_refuses_an_existing_subdirectory_of_a_reftable_repository(tmp_path: Path,
                                                                      command: tuple[str, ...]) -> None:
    repo = _reftable_repo(tmp_path)
    plan = h.run_plan_file(tmp_path / "plan.json")
    before = _snapshot(repo)
    rc, out = _cli(repo / "sub", *(arg.format(plan=plan) for arg in command), home=tmp_path / "home")
    assert (rc, out["code"], out["details"]) == (3, "unsupported_ref_storage", {"ref_storage": "reftable"}), out
    assert _snapshot(repo) == before


def test_the_readme_says_so() -> None:
    sentence = ("The check reads `extensions.refStorage` at the work tree's top, so a `--repo` below it that is missing "
                "or not a directory reads the same config; a config git cannot read is `unsafe_git_config`, never "
                "`unsupported_ref_storage`.")
    assert sentence in (h.LCB_ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8")
