"""P13.U6: every git process lcb starts begins from an allowlisted `GIT_*` environment.

Pins `git_ops.GIT_ENV_ALLOW` / `_base_git_env` / `run_git`, `approval._verify_signature`'s stricter
environment, and the `guard --mode pre-commit` `GIT_INDEX_FILE` exception, at the unit level (the
behavioural file is `tests/acceptance/phase13/test_u6_git_env_allowlist.py`).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib import approval, git_ops
from lib.approval import _GIT_ENV_DROP
from lib.git_ops import GIT_ENV_ALLOW, LcbError, allow_git_index_file, run_git

_HOSTILE = {
    "GIT_INDEX_FILE": "/nonexistent/lcb-hostile-index",
    "GIT_OBJECT_DIRECTORY": "/nonexistent/lcb-hostile-objects",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/nonexistent/lcb-hostile-alt",
    "GIT_NAMESPACE": "refs/namespaces/hostile",
    "GIT_REPLACE_REF_BASE": "refs/replace/hostile",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "core.excludesFile",
    "GIT_CONFIG_VALUE_0": "/nonexistent/lcb-hostile-excludes",
    "GIT_CONFIG_PARAMETERS": "'core.excludesFile=/nonexistent/x'",
    "GIT_SHALLOW_FILE": "/nonexistent/lcb-hostile-shallow",
    "GIT_EXEC_PATH": "/nonexistent/lcb-hostile-exec",
    "GIT_NO_LAZY_FETCH": "0",
    "GIT_NO_REPLACE_OBJECTS": "0",
}
_ALLOWED = {
    "GIT_CONFIG_GLOBAL": "/nonexistent/lcb-allowed-global",
    "GIT_CONFIG_SYSTEM": "/nonexistent/lcb-allowed-system",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CEILING_DIRECTORIES": "/nonexistent/lcb-allowed-ceiling",
    "GIT_TRACE": "/nonexistent/lcb-allowed-trace",
    "GIT_AUTHOR_NAME": "allowed-author",
    "GIT_AUTHOR_EMAIL": "allowed-author@example.invalid",
    "GIT_AUTHOR_DATE": "2005-04-07T22:13:13 +0000",
    "GIT_COMMITTER_NAME": "allowed-committer",
    "GIT_COMMITTER_EMAIL": "allowed-committer@example.invalid",
    "GIT_COMMITTER_DATE": "2005-04-07T22:13:13 +0000",
}


def _spy(monkeypatch: pytest.MonkeyPatch, seen: list[dict[str, str]]) -> None:
    real = subprocess.run

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append(dict(kw.get("env") or {}))
        return real(cmd, **kw)

    monkeypatch.setattr(git_ops.subprocess, "run", run)


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo")


def test_git_env_allow_is_the_contract_list() -> None:
    assert GIT_ENV_ALLOW == {
        "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
        "GIT_CEILING_DIRECTORIES", "GIT_TRACE",
        "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE",
        "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE",
    }


def test_run_git_drops_every_non_allowlisted_git_variable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(os, "environ", {**os.environ, **_HOSTILE, **_ALLOWED, "PATH": os.environ["PATH"]})
    seen: list[dict[str, str]] = []
    _spy(monkeypatch, seen)
    run_git(repo, ["rev-parse", "HEAD"])
    env = seen[-1]
    for key in _HOSTILE:
        if key in ("GIT_NO_LAZY_FETCH", "GIT_NO_REPLACE_OBJECTS"):  # forced by lcb, not passed through
            continue
        assert key not in env, key
    for key, value in _ALLOWED.items():
        assert env.get(key) == value, key
    assert "PATH" in env  # non-`GIT_*` variables pass unchanged


def test_run_git_forces_its_own_values_over_the_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(os, "environ", {**os.environ, "GIT_NO_LAZY_FETCH": "0", "GIT_NO_REPLACE_OBJECTS": "0"})
    seen: list[dict[str, str]] = []
    _spy(monkeypatch, seen)
    run_git(repo, ["rev-parse", "HEAD"])
    env = seen[-1]
    assert env["GIT_NO_LAZY_FETCH"] == "1"
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert env["GIT_GRAFT_FILE"] == os.devnull
    assert "GIT_SHALLOW_FILE" not in env


def test_run_git_env_argument_still_outranks_the_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(os, "environ", {**os.environ, "GIT_OBJECT_DIRECTORY": "/nonexistent/hostile"})
    seen: list[dict[str, str]] = []
    _spy(monkeypatch, seen)
    run_git(repo, ["rev-parse", "HEAD"], env={"GIT_INDEX_FILE": "/tmp/lcb-private-index"})
    env = seen[-1]
    assert env["GIT_INDEX_FILE"] == "/tmp/lcb-private-index"
    assert "GIT_OBJECT_DIRECTORY" not in env


def test_git_index_file_passes_only_when_pre_commit_allows_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(os, "environ", {**os.environ, "GIT_INDEX_FILE": "/tmp/lcb-hook-index"})
    seen: list[dict[str, str]] = []
    _spy(monkeypatch, seen)
    try:
        run_git(repo, ["rev-parse", "HEAD"])
        assert "GIT_INDEX_FILE" not in seen[-1]  # every mode but `pre-commit` drops it
        allow_git_index_file(True)
        run_git(repo, ["rev-parse", "HEAD"])
        assert seen[-1]["GIT_INDEX_FILE"] == "/tmp/lcb-hook-index"
    finally:
        allow_git_index_file(False)
    run_git(repo, ["rev-parse", "HEAD"])
    assert "GIT_INDEX_FILE" not in seen[-1]


def test_approval_env_is_stricter_than_run_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(os, "environ", {**os.environ, **_HOSTILE, **_ALLOWED, "PATH": os.environ["PATH"]})
    seen: list[dict[str, str]] = []

    def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append(dict(kw.get("env") or {}))
        return subprocess.CompletedProcess(cmd, 1, "", "no")

    monkeypatch.setattr(approval.subprocess, "run", run)
    with pytest.raises(LcbError):
        approval._verify_signature(repo, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    env = seen[-1]
    for key in _HOSTILE:
        if key in ("GIT_NO_LAZY_FETCH", "GIT_NO_REPLACE_OBJECTS"):  # forced by lcb, not passed through
            continue
        assert key not in env, key
    for key in _ALLOWED:
        if key in ("GIT_TRACE", "GIT_CEILING_DIRECTORIES"):
            assert env.get(key) == _ALLOWED[key], key  # the two verify-tag keeps
        else:
            assert key not in env, key  # no `GIT_CONFIG_*`, no `GIT_INDEX_FILE`, no identity
    assert env["GIT_NO_LAZY_FETCH"] == "1" and env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert env["GIT_GRAFT_FILE"] == os.devnull


def test_approval_git_env_drop_covers_the_git_namespace() -> None:
    # The denylist documents the redirection variables the review found; the environment itself is built
    # from `_base_git_env` plus `_GIT_ENV_KEEP`.
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_REPLACE_REF_BASE"):
        assert key in _GIT_ENV_DROP, key
    assert not any(key.startswith("GIT_CONFIG_") and key != "GIT_CONFIG" for key in _GIT_ENV_DROP)
