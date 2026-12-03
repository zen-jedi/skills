"""Unit tests for P2.U5: `verify` and `guard --mode ci --run-verify` give ruff and mypy fresh caches.

The acceptance file covers `verify`; these cover the CI oracle and the shared helper.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib.ci_guard import _fresh_pycache
from lib.git_ops import LcbError
from lib.policy import POLICY_PATH

Runner = Callable[..., subprocess.CompletedProcess[str]]
KEYS = ("PYTHONPYCACHEPREFIX", "RUFF_CACHE_DIR", "MYPY_CACHE_DIR")
RECORD = (
    "import json, os, sys\n"
    "seen = {k: [os.environ.get(k), bool(os.environ.get(k)) and os.path.isdir(os.environ[k])"
    " and not os.listdir(os.environ[k])] for k in sys.argv[2:]}\n"
    "open(sys.argv[1], 'w').write(json.dumps(seen))\n"
)


def test_helper_sets_three_distinct_fresh_dirs_and_removes_them(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {key: str(repo / ".cache") for key in KEYS}
    with _fresh_pycache(repo, env) as pycache:
        dirs = [Path(env[key]) for key in KEYS]
        assert str(dirs[0]) == pycache
        assert len(set(dirs)) == 3
        for path in dirs:
            assert path.is_dir() and not list(path.iterdir())
            assert not path.is_relative_to(repo)
    assert not any(path.exists() for path in dirs)


def test_helper_refuses_a_tmpdir_inside_the_repo_and_leaves_nothing(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    repo = (tmp_path / "repo").resolve()
    inside = repo / "tmp"
    inside.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(inside))
    env: dict[str, str] = {}
    with pytest.raises(LcbError) as exc, _fresh_pycache(repo, env):
        pass
    assert exc.value.code == "invalid_tmpdir"
    assert list(inside.iterdir()) == []
    assert not any(key in env for key in KEYS)


def test_ci_commands_get_fresh_caches_over_inherited_ones(tmp_path: Path, run_lcb: Runner) -> None:
    record = tmp_path / "seen.json"
    policy = {
        "schema_version": "1.0",
        "verify_commands": [],
        "ci_commands": [[sys.executable, "-c", RECORD, str(record), *KEYS]],
        "protected_paths": [],
        "locked_tests": [],
        "approvers": [],
    }
    repo = init_git_repo(tmp_path / "repo", files={POLICY_PATH: json.dumps(policy) + "\n"}).resolve()
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    planted = {"RUFF_CACHE_DIR": repo / ".ruff_cache", "MYPY_CACHE_DIR": repo / ".mypy_cache"}
    for path in planted.values():
        path.mkdir()
        (path / "planted").write_text("x\n", encoding="utf-8")

    res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify",
                  env={key: str(path) for key, path in planted.items()})
    assert res.returncode == 0, res.stdout + res.stderr
    seen = json.loads(record.read_text(encoding="utf-8"))
    dirs = [Path(seen[key][0]) for key in KEYS]
    assert len(set(dirs)) == 3, seen
    for key, path in zip(KEYS, dirs, strict=True):
        # Python may already have written stdlib bytecode under the prefix before the script runs.
        assert key == "PYTHONPYCACHEPREFIX" or seen[key][1], f"{key} is not a fresh empty directory: {seen}"
        assert not path.resolve().is_relative_to(repo), seen
        assert not path.exists(), f"{key} was left behind"
    for path in planted.values():
        assert (path / "planted").is_file()
