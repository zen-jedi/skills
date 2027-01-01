"""P2.U5: CI runs every command with fresh ruff and mypy cache directories outside the tree."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import p2_helpers as h
import pytest

CI = ("guard", "--mode", "ci", "--base-ref", "HEAD", "--run-verify")
KEYS = ("RUFF_CACHE_DIR", "MYPY_CACHE_DIR")
FAKE = """#!{py}
import json, os
seen = {{}}
for key in {keys!r}:
    value = os.environ.get(key)
    seen[key] = {{"value": value, "empty_dir": bool(value) and os.path.isdir(value) and not os.listdir(value)}}
with open({out!r}, "w") as fh:
    json.dump(seen, fh)
"""


def _setup(tmp_path: Path, tool: str) -> tuple[Path, Path, Path]:
    repo = h.make_repo(tmp_path, with_policy=h.policy(ci_commands=[[tool, "."]], locked_tests=[]))
    record = tmp_path / f"{tool}-env.json"
    fake = h.fake_bin(tmp_path, tool, FAKE.format(py=h.PY, keys=KEYS, out=str(record)))
    return repo, record, fake


def _check(repo: Path, record: Path) -> None:
    assert record.is_file(), "the fake linter did not run"
    seen = json.loads(record.read_text(encoding="utf-8"))
    dirs = []
    for key in KEYS:
        value = seen[key]["value"]
        assert value, f"{key} is not set for the CI command"
        path = Path(value)
        assert path.is_absolute(), (key, value)
        assert not path.resolve().is_relative_to(repo.resolve()), f"{key} points into the repository: {value}"
        assert seen[key]["empty_dir"], f"{key} is not a fresh empty directory: {value}"
        assert not path.exists(), f"{key} was left behind: {value}"
        dirs.append(path.resolve())
    assert dirs[0] != dirs[1], dirs


@pytest.mark.parametrize("tool", ["ruff", "mypy"])
def test_linters_get_fresh_caches(tmp_path: Path, tool: str) -> None:
    repo, record, fake = _setup(tmp_path, tool)
    rc, out = h.lcb(repo, *CI, path_prefix=[fake])
    assert rc == 0, out
    _check(repo, record)


def test_caller_cache_dirs_are_overridden(tmp_path: Path) -> None:
    repo, record, fake = _setup(tmp_path, "ruff")
    planted = {"RUFF_CACHE_DIR": repo / ".ruff_cache", "MYPY_CACHE_DIR": repo / ".mypy_cache"}
    for path in planted.values():
        path.mkdir()
        (path / "planted").write_text("x\n", encoding="utf-8")
    env = h.clean_env(tmp_path / "home")
    env["PATH"] = f"{fake}:{env.get('PATH', '')}"
    env.update({key: str(path) for key, path in planted.items()})
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), *CI],
                          cwd=repo, env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    _check(repo, record)
    for path in planted.values():
        assert (path / "planted").is_file(), "lcb must not delete the tree's own cache"
