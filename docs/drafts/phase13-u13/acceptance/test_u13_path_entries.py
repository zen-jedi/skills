"""P13.U13 (FOLLOWUPS line 324): the interpreter check refuses an empty or relative `PATH` entry.

`excludedCommands` names `python3 <lcb> --repo <root> <sub> *`, which Claude Code resolves against the
session's `PATH` in the sandboxed command's working directory (usually the repository). A relative or empty
`PATH` entry therefore makes the session search the agent's cwd: a planted `./python3` runs unsandboxed even
though `sandbox-profile`'s own `shutil.which` (run with lcb's cwd, and only up to the entry that resolves
`python3`) found a safe interpreter. P13.U13 closes that gap with the same rule P13.U5 applies to relative
`PYTHONPATH` entries: any empty or relative `PATH` entry, wherever it sits, refuses with `interpreter_inside_repo`
and the new source `path_relative`.

Behavioral: drives `lcb.py sandbox-profile --harness claude` as a subprocess on a benign synthetic repository
with a committed policy, varying only the lcb process's `PATH` (the profile's stand-in for the session's
environment). The `python3` stand-ins are tiny shell scripts that record each start, so a test can tell whether
lcb started one. Planted (red before P13.U13): `PATH=.:/usr/bin` with no `./python3` yet, `PATH=/usr/bin:`,
`PATH=::/usr/bin` and a relative entry after the one that resolves `python3`. Controls (green before and
after): an all-absolute `PATH` prints today's profile byte for byte, an all-absolute `PATH` whose first
entry is the repository itself keeps P13.U5's `path` source, `PATH` unset is not refused, and a relative
`PYTHONPATH` entry keeps its own source.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from p13_helpers import LCB, PY, clean_env, new_repo

CODE = "interpreter_inside_repo"
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[PY, "-m", "pytest"]],
    "ci_commands": [[PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
FILES = {
    "README.md": "# fixture\n",
    ".gitignore": "__pycache__/\n.venv/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
}
_PY_VARS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONNOUSERSITE", "PYTHONSTARTUP", "PYTHONSAFEPATH")


def _repo(tmp_path: Path) -> Path:
    return new_repo(tmp_path / "repo", FILES)


def _profile(repo: Path, path: str) -> tuple[int, dict[str, Any]]:
    """Run `sandbox-profile --harness claude` with exactly `path` as `PATH` (plus the system directories
    lcb needs for git, which never hold a `python3` the tests could confuse with a stand-in)."""
    env = clean_env(repo.parent / ".d13-home")
    for key in _PY_VARS:
        env.pop(key, None)
    env["PATH"] = path
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
                          cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    except ValueError as exc:
        raise AssertionError(f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}") from exc


def _stub(path: Path, marker: Path) -> Path:
    """A `python3` stand-in that records each start, then runs the real interpreter."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho started >> "{marker}"\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    path.chmod(0o755)
    return path


def _assert_refused(repo: Path, rc: int, out: dict[str, Any], source: str, path: str) -> None:
    assert rc == 3, out
    assert out.get("code") == CODE, out
    details = out.get("details", {})
    assert details.get("source") == source, details
    assert details.get("path") == path, details
    assert details.get("repo_root") == str(repo), details
    assert "Next:" in str(out.get("error", "")), out
    # Refused before `.lcb/` or lcb's ref directories are made, like the other profile refusals.
    assert not (repo / ".lcb").exists()


def _safe_bin(tmp_path: Path, marker: Path) -> Path:
    """A directory outside the repository whose `python3` stand-in is safe to start."""
    return _stub(tmp_path / "safe-bin" / "python3", marker).parent


# --- RED on today's code: a relative or empty PATH entry refuses ------------------------------------------


def test_refuses_a_leading_relative_entry_with_no_python3_there_yet(tmp_path: Path) -> None:
    """The attack of FOLLOWUPS line 324: `PATH=.:/usr/bin` with no `./python3` in the repository yet. lcb's
    own `shutil.which` (cwd = the repository, so `.` is the repository) finds the safe interpreter further
    on, and today's check passes; the session later resolves `python3` against its own cwd, where the agent
    can plant one."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    rc, out = _profile(repo, f".{os.pathsep}{safe}{os.pathsep}/usr/bin{os.pathsep}/bin")
    _assert_refused(repo, rc, out, "path_relative", ".")
    assert out["details"].get("python3") is None, out
    assert not marker.exists(), "lcb started the interpreter although PATH holds a relative entry"


def test_refuses_a_trailing_empty_entry(tmp_path: Path) -> None:
    """`PATH=/usr/bin:`: an empty entry means the cwd for the session too."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    rc, out = _profile(repo, f"{safe}{os.pathsep}/usr/bin{os.pathsep}/bin{os.pathsep}")
    _assert_refused(repo, rc, out, "path_relative", "")


def test_refuses_an_inner_empty_entry(tmp_path: Path) -> None:
    """`PATH=::/usr/bin`: two empty entries, the first is reported."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    rc, out = _profile(repo, f"{os.pathsep}{os.pathsep}{safe}{os.pathsep}/usr/bin")
    _assert_refused(repo, rc, out, "path_relative", "")


def test_refuses_a_relative_entry_after_the_one_that_resolves_python3(tmp_path: Path) -> None:
    """`PATH=/safe/bin:tools/bin`: the entry that resolves `python3` is absolute and safe, but a later
    relative entry still makes the session search its cwd for `python2`, `python` or any other command."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    rc, out = _profile(repo, f"{safe}{os.pathsep}tools/bin{os.pathsep}/usr/bin")
    _assert_refused(repo, rc, out, "path_relative", "tools/bin")
    assert not marker.exists(), "lcb started the interpreter although PATH holds a relative entry"


def test_refuses_a_relative_entry_that_names_a_directory_outside_the_repo(tmp_path: Path) -> None:
    """A relative entry is resolved against the session's cwd, which lcb cannot know (it is usually the
    repository, but it may be any directory the agent's shell sits in), so it is refused wherever it points."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    outside = tmp_path / "outside-bin"
    outside.mkdir()
    rel = os.path.relpath(outside, repo)
    rc, out = _profile(repo, f"{rel}{os.pathsep}{safe}{os.pathsep}/usr/bin")
    _assert_refused(repo, rc, out, "path_relative", rel)


# --- Controls (pass today, must keep passing) -------------------------------------------------------------


def test_an_all_absolute_path_prints_todays_profile(tmp_path: Path) -> None:
    """Byte-identical for an all-absolute `PATH`: the plain run and the run with an absolute stand-in
    directory first print the same `settings`, and the exclusions name `python3 <lcb> --repo <root>`."""
    repo = _repo(tmp_path)
    rc, plain = _profile(repo, f"/usr/bin{os.pathsep}/bin")
    assert rc == 0, plain
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    rc, out = _profile(repo, f"{safe}{os.pathsep}/usr/bin{os.pathsep}/bin")
    assert rc == 0, out
    assert out["settings"] == plain["settings"], out
    lcb_path, root = str(LCB.resolve()), str(repo)
    assert sorted(out["settings"]["sandbox"]["excludedCommands"]) == sorted(
        f"python3 {lcb_path} --repo {root} {sub} *" for sub in ("triage", "scope", "run start", "run resume")
    )
    assert marker.exists(), "the safe stand-in was probed (the probe starts the found interpreter)"


def test_an_absolute_in_repo_directory_first_still_refuses_as_path(tmp_path: Path) -> None:
    """P13.U5's own refusal keeps its source and its order relative to the new step: an all-absolute
    `PATH` whose first entry is the repository itself (a real `<repo>/python3` there) refuses as
    `path`, not `path_relative` — the interpreter itself is the more specific finding."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    _stub(repo / "python3", marker)
    safe = _safe_bin(tmp_path, tmp_path / "started-safe")
    rc, out = _profile(repo, f"{repo}{os.pathsep}{safe}{os.pathsep}/usr/bin")
    _assert_refused(repo, rc, out, "path", str(repo / "python3"))
    assert not marker.exists(), "lcb started an interpreter that lies inside the repository"


def test_an_unset_or_empty_path_is_not_refused(tmp_path: Path) -> None:
    """Owner decision 3: `PATH` unset or empty is no refusal from the new step — `shutil.which` then
    searches `os.defpath` (`/usr/bin:/bin`), which is absolute, and the profile is printed as today."""
    repo = _repo(tmp_path)
    env = clean_env(repo.parent / ".d13-home")
    for key in _PY_VARS:
        env.pop(key, None)
    env.pop("PATH", None)
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
                          cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out.get("ok") is True, out


def test_a_relative_pythonpath_entry_still_refuses_as_pythonpath(tmp_path: Path) -> None:
    """P13.U5's `PYTHONPATH` rule is unchanged: a relative entry there keeps its own source, and an
    all-absolute `PATH` does not shadow it."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    safe = _safe_bin(tmp_path, marker)
    path = f"{safe}{os.pathsep}/usr/bin{os.pathsep}/bin"
    rc, out = _profile(repo, path)
    assert rc == 0, out
    shutil.rmtree(repo / ".lcb")  # made by the accepted run; the refusal below must not make it again
    env = clean_env(repo.parent / ".d13-home")
    for key in _PY_VARS:
        env.pop(key, None)
    env["PATH"] = path
    env["PYTHONPATH"] = "src"
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
                          cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert proc.returncode == 3, out
    assert out.get("code") == CODE, out
    assert out.get("details", {}).get("source") == "pythonpath", out
    assert out.get("details", {}).get("path") == "src", out
