"""Draft P13.U5 (FOLLOWUPS line 68): `sandbox-profile` refuses when the `python3` that its
`excludedCommands` entries would start can load code the agent can edit.

`excludedCommands` names `python3 <lcb> --repo <root> <sub> *`, which Claude Code runs outside the
sandbox with the session's `PATH`. Behavioral: drives `lcb.py sandbox-profile --harness claude` as a
subprocess on benign synthetic repositories with a committed policy, varying only `PATH` and the
`PYTHON*` variables of the lcb process (the profile's stand-in for the session's environment). The
stand-in interpreters are tiny shell scripts that record each start; an interpreter inside the
repository must never be started, not even to probe it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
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


def _profile(repo: Path, *, path_prefix: list[Path] = (), isolated: bool = False,
             **extra: str) -> tuple[int, dict[str, Any]]:
    """`isolated` starts lcb itself with `-E -B`, for a variable that would stop lcb's own interpreter from
    starting (lcb reads `os.environ`, which `-E` leaves intact)."""
    env = clean_env(repo.parent / ".d2-home")
    for key in _PY_VARS:
        env.pop(key, None)
    env["PATH"] = os.pathsep.join([*(str(p) for p in path_prefix), env.get("PATH", os.defpath)])
    env.update(extra)
    flags = ["-E", "-B"] if isolated else []
    proc = subprocess.run([PY, *flags, str(LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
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


def _assert_refused(repo: Path, rc: int, out: dict[str, Any], source: str) -> None:
    assert rc == 3, out
    assert out.get("code") == CODE, out
    details = out.get("details", {})
    assert details.get("source") == source, details
    assert details.get("repo_root") == str(repo), details
    assert "Next:" in str(out.get("error", "")), out
    # Refused before `.lcb/` or lcb's ref directories are made, like the other profile refusals.
    assert not (repo / ".lcb").exists()


def _venv_outside(tmp_path: Path) -> tuple[Path, Path]:
    """A pip-less virtual environment outside the repository: (its bin dir, its site-packages)."""
    venv = tmp_path / "outside-venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, timeout=180,
                   capture_output=True)
    site = next((venv / "lib").glob("python3*/site-packages"))
    return venv / "bin", site


# --- RED on today's code ---------------------------------------------------------------------------------


def test_refuses_a_python3_on_path_inside_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    _stub(repo / ".venv" / "bin" / "python3", marker)
    rc, out = _profile(repo, path_prefix=[repo / ".venv" / "bin"])
    _assert_refused(repo, rc, out, "path")
    assert out["details"].get("python3") == str(repo / ".venv" / "bin" / "python3"), out
    assert not marker.exists(), "lcb started an interpreter that lies inside the repository"


def test_refuses_a_python3_that_resolves_into_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    real = _stub(repo / "tools" / "python3", marker)
    outside = tmp_path / "bin"
    outside.mkdir()
    (outside / "python3").symlink_to(real)
    rc, out = _profile(repo, path_prefix=[outside])
    _assert_refused(repo, rc, out, "realpath")
    assert not marker.exists(), "lcb started an interpreter that lies inside the repository"


@pytest.mark.parametrize("form", ["absolute_inside", "relative", "empty_entry"])
def test_refuses_a_pythonpath_entry_the_agent_can_fill(tmp_path: Path, form: str) -> None:
    """`PYTHONPATH` comes before the standard library: an in-repo `json.py` would replace lcb's `json`.
    A relative or empty entry is resolved against the command's working directory, which lcb cannot know
    (the agent's shell usually sits in the repository), so it is refused as well."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside-lib"
    outside.mkdir()
    value = {
        "absolute_inside": f"{outside}{os.pathsep}{repo / 'src'}",
        "relative": "src",
        "empty_entry": f"{os.pathsep}{outside}",
    }[form]
    rc, out = _profile(repo, PYTHONPATH=value)
    _assert_refused(repo, rc, out, "pythonpath")


def test_refuses_a_pythonhome_inside_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rc, out = _profile(repo, isolated=True, PYTHONHOME=str(repo / "pyhome"))
    _assert_refused(repo, rc, out, "pythonhome")


def test_refuses_a_user_site_inside_the_repo(tmp_path: Path) -> None:
    """The user site (here through `PYTHONUSERBASE`) is processed at every start, `.pth` files included;
    it need not exist yet, since the agent can create it."""
    repo = _repo(tmp_path)
    rc, out = _profile(repo, PYTHONUSERBASE=str(repo / ".local"))
    _assert_refused(repo, rc, out, "user_site")


def test_refuses_a_pth_line_that_puts_a_repo_directory_on_sys_path(tmp_path: Path) -> None:
    """An editable install of the project into an interpreter outside the repository still puts an
    in-repo directory on `sys.path`, where a planted `sitecustomize.py`/`usercustomize.py` runs at every
    start of the excluded command."""
    repo = _repo(tmp_path)
    bindir, site = _venv_outside(tmp_path)
    rc, out = _profile(repo, path_prefix=[bindir])
    assert rc == 0, out  # control: the same interpreter without the .pth is accepted
    shutil.rmtree(repo / ".lcb")  # made by the accepted run; the refusal below must not make it again
    (site / "__editable__.demo.pth").write_text(f"{repo / 'src'}\n", encoding="utf-8")
    rc, out = _profile(repo, path_prefix=[bindir])
    _assert_refused(repo, rc, out, "pth")


# --- Controls (pass today, must keep passing) ------------------------------------------------------------


def test_an_interpreter_outside_the_repo_leaves_the_profile_unchanged(tmp_path: Path) -> None:
    """With `python3` (a stand-in outside the repository, which may be probed) and every `PYTHON*`
    variable outside it, the profile is exactly the one lcb prints today: same exclusions, same denials."""
    repo = _repo(tmp_path)
    rc, plain = _profile(repo)
    assert rc == 0, plain
    marker = tmp_path / "started"
    stub_dir = tmp_path / "outside-bin"
    _stub(stub_dir / "python3", marker)
    outside = tmp_path / "outside-lib"
    outside.mkdir()
    rc, out = _profile(repo, path_prefix=[stub_dir], PYTHONPATH=str(outside))
    assert rc == 0, out
    assert out["settings"] == plain["settings"], out
    lcb_path, root = str(LCB.resolve()), str(repo)
    assert sorted(out["settings"]["sandbox"]["excludedCommands"]) == sorted(
        f"python3 {lcb_path} --repo {root} {sub} *" for sub in ("triage", "scope", "run start", "run resume")
    )


def test_no_python3_on_path_is_not_a_refusal(tmp_path: Path) -> None:
    """Nothing can start then; the profile is printed as today (the session's PATH may differ anyway)."""
    repo = _repo(tmp_path)
    empty = tmp_path / "empty-bin"  # lcb finds git in fixed system directories, never on PATH
    empty.mkdir()
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"], cwd=repo,
                          env={**clean_env(repo.parent / ".d2-home"), "PATH": str(empty)}, capture_output=True,
                          text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["ok"] is True
