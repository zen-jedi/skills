"""The verification tree hash and the scope checks see untracked setuptools `.egg-info` metadata.

An install step (`pip install -e .`) leaves `<pkg>.egg-info/` untracked and unignored. The generated
directory is a copy of real offline setuptools output; no test needs setuptools installed. The CLI run
uses a private HOME under pytest's `tmp_path`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import init_git_repo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from lib.git_ops import compute_tree_hash  # noqa: E402

LCB = Path(__file__).resolve().parents[2] / "scripts" / "lcb.py"  # the CLI entrypoint under test


def _generated_egg_info(package_root: Path) -> dict[str, str]:
    """Write one real offline setuptools `egg_info` output into `package_root`.

    The manifest and file contents are a byte-faithful copy of an actual `python setup.py egg_info` run
    (setuptools 78.1.1, `setup(name="demopkg", version="1.0", py_modules=["app"])`, offline): the four
    writers that run touches and exactly what they wrote, so the test asserts the real shape of the
    generated directory. Writing files (not running setuptools) keeps it deterministic and free of any
    dependency on an installed setuptools.
    """
    contents = {
        "PKG-INFO": "Metadata-Version: 2.4\nName: demopkg\nVersion: 1.0\n",
        # `SOURCES.txt` names the input files and the directory's own writers, no trailing newline.
        "SOURCES.txt": (
            "app.py\nsetup.py\ndemopkg.egg-info/PKG-INFO\ndemopkg.egg-info/SOURCES.txt\n"
            "demopkg.egg-info/dependency_links.txt\ndemopkg.egg-info/top_level.txt"
        ),
        "top_level.txt": "app\n",
        "dependency_links.txt": "",
    }
    egg_dir = package_root / "demopkg.egg-info"
    egg_dir.mkdir(parents=True, exist_ok=True)
    for name, text in contents.items():
        (egg_dir / name).write_text(text, encoding="utf-8")
    return {f"{egg_dir.name}/{name}": text for name, text in contents.items()}


def _guard(repo: Path, *args: str) -> tuple[int, dict]:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env |= {"HOME": str(repo.parent / "guard-home"), "PYTHONDONTWRITEBYTECODE": "1"}
    (repo.parent / "guard-home").mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(repo), "guard", "--mode", "ci", *args],
        env=env, capture_output=True, text=True, check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


def test_tree_hash_and_scope_modes_still_see_untracked_egg_info(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    before = compute_tree_hash(repo)
    _generated_egg_info(repo)
    after = compute_tree_hash(repo)
    assert after != before  # verification tree hash moves on untracked metadata
    # An active scope still counts it in its scope checks.
    scope = {
        "schema_version": "1.0",
        "allowed_paths": [],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "lane": "wave",
        "base_ref": "HEAD",
        "verification_cmd": f"{sys.executable} -c pass",
        "created_at": "2026-11-28T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": 1,
    }
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    rc, out = _guard(repo, "--no-require-verify")
    assert rc == 3, out
    assert any(v["code"] == "out_of_scope" and ".egg-info/" in v["path"] for v in out["violations"])
