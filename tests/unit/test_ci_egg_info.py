"""TD-06: no-scope CI does not cap-count untracked generated setuptools `.egg-info` metadata.

`guard --mode ci --run-verify` without a scope reaches `_evaluate_ci_without_scope`, whose cap must not
count install leftovers (`pip install -e .` leaves `<pkg>.egg-info/` untracked and unignored).
`_untracked_egg_info` is the filter; `_collect_working_changes`, `compute_tree_hash`, the scope modes and
`_ci_changed_paths` stay raw. The generated directories are real offline setuptools output (a local
`setup.py`, no downloads, no network).

The four files a modern `setuptools` `egg_info` run writes into an empty tree, for both root and `src`
layout, observed with setuptools 78.1.1 (`python setup.py egg_info`, offline, private HOME), are
`PKG-INFO`, `SOURCES.txt`, `dependency_links.txt` and `top_level.txt`; a fixed manifest drives the
assertions so they cannot drift with whatever else happens to be installed next to the package under
test. Every CLI run uses a private HOME under pytest's `tmp_path`; no test needs setuptools installed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import git_run, init_git_repo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from lib.git_ops import compute_tree_hash  # noqa: E402
from lib.guard import _untracked_egg_info as _filter  # noqa: E402

LCB = Path(__file__).resolve().parents[2] / "scripts" / "lcb.py"  # the CLI entrypoint under test
# The fixed manifest of one real offline `egg_info` run (root and `src/` layout alike); extra files in the
# directory are asserted against the filter, never against this list.
EGG_INFO_MANIFEST = ("PKG-INFO", "SOURCES.txt", "dependency_links.txt", "top_level.txt")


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


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _untracked_egg_info(repo: Path) -> set[str]:
    """The filter under test, fed the same untracked list `guard` itself reads."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from lib.guard import _git_nul_paths  # noqa: PLC0415

    untracked = _git_nul_paths(
        repo, ["ls-files", "--others", "--exclude-standard", "-z"], skip_tool_caches=True
    )
    return _filter(repo, untracked)


def test_root_layout_egg_info_is_exempt_only_while_untracked(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    assert _untracked_egg_info(repo) == set()
    _generated_egg_info(repo)
    egg_dir = repo / "demopkg.egg-info"
    assert sorted(p.name for p in egg_dir.iterdir()) == sorted(EGG_INFO_MANIFEST)
    expected = {f"demopkg.egg-info/{n}" for n in EGG_INFO_MANIFEST}
    assert _untracked_egg_info(repo) == expected
    # Staged metadata is never exempt, not even one file: git's untracked list is the only source.
    git_run(repo, "add", "demopkg.egg-info/PKG-INFO")
    assert _untracked_egg_info(repo) == set()


def test_src_layout_egg_info_is_exempt_by_its_full_path(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n", "src/app.py": "x = 1\n"}).resolve()
    _generated_egg_info(repo / "src")
    assert _untracked_egg_info(repo) == {f"src/demopkg.egg-info/{n}" for n in EGG_INFO_MANIFEST}
    # A second, distinct `.egg-info` directory elsewhere is collected separately, not merged into the first.
    _write(repo, "sub/demopkg.egg-info/PKG-INFO", "x\n")
    _write(repo, "sub/demopkg.egg-info/top_level.txt", "x\n")
    assert _untracked_egg_info(repo) == (
        {f"src/demopkg.egg-info/{n}" for n in EGG_INFO_MANIFEST} | {"sub/demopkg.egg-info/PKG-INFO",
                                                                    "sub/demopkg.egg-info/top_level.txt"}
    )


def test_bare_dirname_match_does_not_cross_contaminate(tmp_path: Path) -> None:
    """Two distinct directories sharing a `.egg-info` basename stay separate; only real ones are exempt."""
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    _generated_egg_info(repo)  # demopkg.egg-info at the root
    # `src/demopkg.egg-info` is only a lookalike (no PKG-INFO): nothing of it may be exempted ...
    for name in ("requires.txt", "entry_points.txt"):
        _write(repo, f"src/demopkg.egg-info/{name}", "x\n")
    # ... and the root directory must keep its full exemption, not lose it to the lookalike's names.
    assert _untracked_egg_info(repo) == {f"demopkg.egg-info/{n}" for n in EGG_INFO_MANIFEST}
    # With PKG-INFO but an alien sibling, the lookalike still counts in full.
    _write(repo, "src/demopkg.egg-info/PKG-INFO", "x\n")
    _write(repo, "src/demopkg.egg-info/evil.py", "x = 1\n")
    assert _untracked_egg_info(repo) == {f"demopkg.egg-info/{n}" for n in EGG_INFO_MANIFEST}


def test_lookalikes_are_not_egg_info(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    egg = repo / "pkg.egg-info"
    egg.mkdir()
    for name in ("PKG-INFO", "requires.txt"):
        (egg / name).write_text("x\n", encoding="utf-8")
    # An untracked source file inside the directory: not a conventional writer name.
    (egg / "evil.py").write_text("x = 1\n", encoding="utf-8")
    assert _untracked_egg_info(repo) == set()
    (egg / "evil.py").unlink()
    # No PKG-INFO: a plausible directory is not generated metadata.
    (egg / "PKG-INFO").unlink()
    (egg / "requires.txt").unlink(missing_ok=True)
    (egg / "top_level.txt").write_text("x\n", encoding="utf-8")
    assert _untracked_egg_info(repo) == set()
    # A nested path (deeper than one level inside the directory) never qualifies; its siblings still do.
    (egg / "requires.txt").unlink(missing_ok=True)
    (egg / "PKG-INFO").write_text("x\n", encoding="utf-8")
    nested = egg / "sub"
    nested.mkdir()
    (nested / "top_level.txt").write_text("x\n", encoding="utf-8")
    assert _untracked_egg_info(repo) == {"pkg.egg-info/PKG-INFO", "pkg.egg-info/top_level.txt"}
    # A symlink with a conventional name never qualifies; its regular siblings still do.
    link = egg / "requires.txt"
    link.unlink(missing_ok=True)
    link.symlink_to("/etc/hostname")
    assert _untracked_egg_info(repo) == {"pkg.egg-info/PKG-INFO", "pkg.egg-info/top_level.txt"}


def test_run_verify_without_scope_ignores_egg_info_toward_the_cap(tmp_path: Path) -> None:
    """The FOLLOWUPS P0.U7 re-review D case: `--run-verify`, no scope, an install step's leftovers."""
    repo = init_git_repo(
        tmp_path / "repo", files={"README.md": "# r\n", "src/app.py": "x = 1\n"}
    ).resolve()
    _generated_egg_info(repo / "src")
    for i in range(10):  # 10 ordinary changes + the whole .egg-info directory: at cap, must pass.
        _write(repo, f"src/m{i:02d}.py", "x = 1\n")
    rc, out = _guard(repo, "--run-verify")
    assert rc == 0, out
    assert out["violations"] == []
    egg_files = sorted(p for p in out["changed_files"] if ".egg-info/" in p)
    assert egg_files == sorted(f"src/demopkg.egg-info/{n}" for n in EGG_INFO_MANIFEST)
    assert all(p in out["nontest_files"] for p in egg_files)  # raw inventory keeps them
    assert out["nontest_count"] == len(egg_files) + 10
    assert all(p not in group["nontest_files"] for group in out["waves"] for p in egg_files)
    # One more ordinary file: over the real cap, the same paths now fail.
    _write(repo, "src/over.py", "x = 1\n")
    rc, out = _guard(repo, "--run-verify")
    assert rc == 3, out
    assert [v["code"] for v in out["violations"]] == ["nontest_file_cap_exceeded"]
    assert out["violations"][0]["message"] == "Modified 11 non-test files, exceeding cap 10"


def test_committed_egg_info_still_counts_even_when_the_path_is_now_untracked(tmp_path: Path) -> None:
    """A committed `.egg-info` file is a real change even if the identically named path is untracked now."""
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    _write(repo, "pkg.egg-info/PKG-INFO", "old\n")
    _write(repo, "pkg.egg-info/requires.txt", "old\n")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "chore: land metadata")
    # Replace the committed PKG-INFO with an untracked copy at the same path: committed changes keep counting.
    git_run(repo, "rm", "-q", "--cached", "pkg.egg-info/PKG-INFO")
    _write(repo, "pkg.egg-info/PKG-INFO", "new\n")
    assert _untracked_egg_info(repo) == {"pkg.egg-info/PKG-INFO"}  # untracked, but see the cap below
    rc, out = _guard(repo)
    assert rc == 0, out  # only one untracked metadata file, exempt, and no other change
    # But the committed change is not subtracted from the committed side of the cap.
    _write(repo, "other01.py", "x = 1\n")
    rc, out = _guard(repo)
    assert rc == 0, out
    for i in range(2, 12):  # 10 committed non-test files on top: over the cap of the shared group.
        _write(repo, f"other{i:02d}.py", "x = 1\n")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "chore: many changes")
    rc, out = _guard(repo)
    assert rc == 3, out
    assert "nontest_file_cap_exceeded" in {v["code"] for v in out["violations"]}
    assert "pkg.egg-info/PKG-INFO" in out["nontest_files"]


def test_staged_deletion_of_a_tracked_marker_is_not_lost_to_the_exemption(tmp_path: Path) -> None:
    """Staging `git rm --cached` on a committed marker also leaves the path untracked; it still counts.

    A mature repo whose last commit does not touch the path (so the committed diff alone is empty):
    the staged deletion of the old `PKG-INFO` plus 10 other staged files must exceed the cap with the
    default base (`HEAD~1` via `--base-ref HEAD`) — the exemption may not swallow the staged change.
    """
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    _write(repo, "pkg.egg-info/PKG-INFO", "old\n")
    _write(repo, "pkg.egg-info/requires.txt", "old\n")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "chore: land metadata")
    git_run(repo, "commit", "--allow-empty", "-m", "chore: later commit")  # the committed diff is now empty
    _generated_egg_info(repo)  # a fresh untracked metadata directory beside the tracked one
    git_run(repo, "rm", "-q", "--cached", "pkg.egg-info/PKG-INFO")  # staged deletion, path also untracked
    assert _untracked_egg_info(repo) >= {"pkg.egg-info/PKG-INFO"}  # untracked, but never exempt here
    for i in range(10):  # 10 ordinary staged files: at the cap only if the deletion also counts.
        _write(repo, f"other{i:02d}.py", "x = 1\n")
    git_run(repo, "add", "-A")
    rc, out = _guard(repo, "--base-ref", "HEAD")
    assert rc == 3, out
    assert [v["code"] for v in out["violations"]] == ["nontest_file_cap_exceeded"]
    assert "demopkg.egg-info/PKG-INFO" in out["nontest_files"]  # the raw inventory keeps the deletion
    assert "demopkg.egg-info/PKG-INFO" in out["waves"][-1]["nontest_files"]  # so does the cap


def test_tree_hash_and_scope_modes_still_see_untracked_egg_info(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n"}).resolve()
    before = compute_tree_hash(repo)
    _generated_egg_info(repo)
    after = compute_tree_hash(repo)
    assert after != before  # verification tree hash moves on untracked metadata
    # An active scope still counts it toward its own cap and scope checks.
    scope = {
        "schema_version": "1.0",
        "allowed_paths": [],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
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
