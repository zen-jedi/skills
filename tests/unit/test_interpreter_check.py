"""Unit tests for P13.U5: the `sandbox-profile` interpreter check (`scripts/lib/interpreter_check.py`)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import interpreter_check, sandbox

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["python3", "-c", "pass"]],
    "ci_commands": [["python3", "-c", "pass"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}


def _repo(tmp_path: Path) -> Path:
    files = {
        "src/app.py": "x = 1\n",
        "migrations/001.sql": "create table t (id int);\n",
        "tests/test_app.py": "def test_x():\n    assert True\n",
        ".lcb-policy.json": json.dumps(POLICY) + "\n",
    }
    return init_git_repo(tmp_path / "repo", files=files)


def _stub(path: Path, marker: Path) -> Path:
    """A `python3` stand-in that records each start, then runs the real interpreter."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\necho started >> "{marker}"\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    path.chmod(0o755)
    return path


def _profile(
    repo: Path, *, home: Path, interpreter_flags: tuple[str, ...] = (), **env: str
) -> tuple[int, dict[str, Any]]:
    """`interpreter_flags` (`-E -B`) serves a variable that would stop lcb's own interpreter from starting
    (lcb reads `os.environ`, which `-E` leaves intact)."""
    proc_env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "LCB_", "CLAUDE_"))}
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONSTARTUP", "PYTHONDONTWRITEBYTECODE"):
        proc_env.pop(key, None)
    proc_env["HOME"] = str(home)
    proc_env.update(env)
    res = subprocess.run(
        [sys.executable, *interpreter_flags, str(sandbox.lcb_script()),
         "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
        cwd=str(repo), env=proc_env, capture_output=True, text=True, timeout=120, check=False,
    )
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _refusal(repo: Path, home: Path, source: str, **env: str) -> dict[str, Any]:
    rc, out = _profile(repo, home=home, **env)
    assert rc == 3, out
    assert out["code"] == "interpreter_inside_repo", out
    assert out["exit_code"] == 3, out
    assert out["details"]["source"] == source, out
    assert out["details"]["repo_root"] == str(repo), out
    assert "Next:" in out["error"], out
    return out


def _path_with(*dirs: Path) -> str:
    return os.pathsep.join([*(str(d) for d in dirs), "/usr/bin", "/bin"])


def test_pythonhome_inside_the_repo_refuses(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    out = _refusal(repo, tmp_path / "clean-home", "pythonhome", interpreter_flags=("-E", "-B"), PYTHONHOME=str(repo / "pyhome"))
    assert out["details"]["path"] == str(repo / "pyhome"), out


def test_pythonhome_outside_the_repo_passes(tmp_path: Path) -> None:
    """`PYTHONHOME` outside the repository is not a refusal: the probe runs the found `python3` with it
    (a venv interpreter keeps its own prefix, so `PYTHONHOME` names the base prefix it falls back to)."""
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    stub_dir = tmp_path / "outside-bin"
    _stub(stub_dir / "python3", marker)
    rc, out = _profile(
        repo, home=tmp_path / "clean-home", interpreter_flags=("-E", "-B"),
        PATH=_path_with(stub_dir), PYTHONHOME=sys.base_prefix,
    )
    assert rc == 0, out
    assert marker.exists(), "the stand-in was probed"


@pytest.mark.parametrize("value,expected", [
    ("src", "src"),
    (f"{os.pathsep}outside", ""),
    (f"/outside{os.pathsep}{os.pathsep}other", ""),
])
def test_a_relative_or_empty_pythonpath_entry_refuses(
    tmp_path: Path, value: str, expected: str
) -> None:
    repo = _repo(tmp_path)
    out = _refusal(repo, tmp_path / "clean-home", "pythonpath", PYTHONPATH=value)
    assert out["details"]["path"] == expected, out


def test_an_absolute_pythonpath_entry_inside_the_repo_refuses(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "outside-lib"
    outside.mkdir()
    out = _refusal(repo, tmp_path / "clean-home", "pythonpath", PYTHONPATH=f"{outside}{os.pathsep}{repo / 'src'}")
    assert out["details"]["path"] == str(repo / "src"), out


def test_a_python3_inside_the_repo_is_refused_and_never_started(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    _stub(repo / ".venv" / "bin" / "python3", marker)
    out = _refusal(repo, tmp_path / "clean-home", "path", PATH=_path_with(repo / ".venv" / "bin"))
    assert out["details"]["python3"] == str(repo / ".venv" / "bin" / "python3"), out
    assert not marker.exists(), "lcb started an interpreter that lies inside the repository"


def test_a_python3_that_resolves_into_the_repo_is_refused_and_never_started(
    tmp_path: Path
) -> None:
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    real = _stub(repo / "tools" / "python3", marker)
    outside = tmp_path / "bin"
    outside.mkdir()
    (outside / "python3").symlink_to(real)
    out = _refusal(repo, tmp_path / "clean-home", "realpath", PATH=_path_with(outside))
    assert out["details"]["python3"] == str(outside / "python3"), out
    assert not marker.exists(), "lcb started an interpreter that lies inside the repository"


def test_a_user_site_inside_the_repo_refuses(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = repo / ".local"
    out = _refusal(repo, tmp_path / "clean-home", "user_site", PYTHONUSERBASE=str(base))
    assert out["details"]["path"].startswith(str(base)), out
    assert not base.exists(), "the refusal left the repository untouched"


def test_a_pth_line_into_the_repo_refuses(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    venv = tmp_path / "outside-venv"
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, timeout=180, capture_output=True
    )
    site = next((venv / "lib").glob("python3*/site-packages"))
    rc, out = _profile(repo, home=tmp_path / "clean-home", PATH=_path_with(venv / "bin"))
    assert rc == 0, out  # control: the same interpreter without the .pth is accepted
    shutil.rmtree(repo / ".lcb")
    (site / "__editable__.demo.pth").write_text(f"{repo / 'src'}\n", encoding="utf-8")
    out = _refusal(repo, tmp_path / "clean-home", "pth", PATH=_path_with(venv / "bin"))
    assert out["details"]["path"] == str(repo / "src"), out


def test_a_pth_comment_import_and_blank_line_are_not_paths(tmp_path: Path) -> None:
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "demo.pth").write_text(
        "# a comment\nimport module\n\nrelative\n" f"{tmp_path / 'elsewhere'}\n", encoding="utf-8"
    )
    targets = interpreter_check._pth_targets(site)
    assert targets == [site / "relative", tmp_path / "elsewhere"], targets


def _clean_interpreter_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str) -> Path:
    """An environment with no ambient `PYTHON*` variables and only `path` to search for `python3`."""
    repo = _repo(tmp_path)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONSTARTUP"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PATH", path)
    return repo


def test_a_failing_probe_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo = _clean_interpreter_env(monkeypatch, tmp_path, _path_with(tmp_path))

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired(cmd="python3", timeout=10)

    monkeypatch.setattr(interpreter_check.subprocess, "run", _boom)
    finding = interpreter_check.check(repo)
    assert finding is not None and finding.source == "probe_failed", finding


def test_no_python3_on_path_is_not_a_refusal(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    rc, out = _profile(repo, home=tmp_path / "clean-home", PATH=str(empty))
    assert rc == 0, out
    assert out["ok"] is True


def test_an_interpreter_outside_the_repo_leaves_the_profile_unchanged(
    tmp_path: Path
) -> None:
    repo = _repo(tmp_path)
    rc, plain = _profile(repo, home=tmp_path / "clean-home")
    assert rc == 0, plain
    marker = tmp_path / "started"
    stub_dir = tmp_path / "outside-bin"
    _stub(stub_dir / "python3", marker)
    outside = tmp_path / "outside-lib"
    outside.mkdir()
    rc, out = _profile(repo, home=tmp_path / "clean-home", PATH=_path_with(stub_dir), PYTHONPATH=str(outside))
    assert rc == 0, out
    assert out["settings"] == plain["settings"], out


def test_the_refusal_comes_after_the_existing_ones(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    git_run(repo, "rm", "-q", ".lcb-policy.json")
    git_run(repo, "commit", "-q", "-m", "drop policy")
    rc, out = _profile(repo, home=tmp_path / "clean-home", interpreter_flags=("-E", "-B"), PYTHONHOME=str(repo / "pyhome"))
    assert rc == 3, out
    assert out["code"] == "missing_policy", out  # the existing refusals still win


def test_the_refusal_leaves_no_lcb_state_behind(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    git_dir = repo / ".git"
    _refusal(
        repo, tmp_path / "clean-home", "pythonhome", interpreter_flags=("-E", "-B"),
        PYTHONHOME=str(repo / "pyhome"),
    )
    assert not (repo / ".lcb").exists()
    assert not (git_dir / "refs" / "worktree" / "lcb-runs").exists()
    assert not (git_dir / "refs" / "worktree" / "lcb-project").exists()


def test_check_returns_none_for_a_benign_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    outside = tmp_path / "outside-lib"
    outside.mkdir()
    repo = _clean_interpreter_env(monkeypatch, tmp_path, _path_with(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(outside))
    assert interpreter_check.check(repo) is None


def test_the_refusal_message_names_what_was_found(tmp_path: Path) -> None:
    finding = interpreter_check.InterpreterInsideRepo("pythonhome", "/x/pyhome", None, "/x/repo")
    payload = interpreter_check.refusal(finding)
    assert payload["details"] == {
        "source": "pythonhome", "path": "/x/pyhome", "python3": None, "repo_root": "/x/repo"
    }
    assert payload["message"].startswith(
        "The interpreter the excluded commands would start can load code from inside the repository"
    ), payload["message"]
    assert payload["message"].endswith(
        "then run `sandbox-profile --harness claude` again."
    ), payload["message"]


def _fake_interpreter(bin_dir: Path, literal: str) -> Path:
    """A `python3` stand-in outside the repository that prints the given probe literal."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "python3"
    stub.write_text(
        "#!/bin/sh\ncat <<'EOF'\n" + literal + "\nEOF\n", encoding="utf-8"
    )
    stub.chmod(0o755)
    return stub


def test_only_the_exec_prefix_inside_the_repo_refuses_as_prefix(tmp_path: Path) -> None:
    """The spec: "`sys.prefix` or `sys.exec_prefix` inside: `prefix`" - one source for both."""
    repo = _repo(tmp_path)
    stub = _fake_interpreter(tmp_path / "outside-bin", f"['/usr', {str(repo / 'exec')!r}, [], '/root/.local']")
    out = _refusal(
        repo, tmp_path / "clean-home", "prefix", PATH=_path_with(tmp_path / "outside-bin")
    )
    assert out["details"]["path"] == str(repo / "exec"), out
    assert out["details"]["python3"] == str(stub), out


@pytest.mark.parametrize("literal", ["[1, None, 3, 4]", "['/p', '/p', '/x/site-packages', '/u']"])
def test_a_probe_literal_with_wrong_types_fails_closed(tmp_path: Path, literal: str) -> None:
    """Anything but (str, str, list of str, str) is `probe_failed`, never an uncaught exception; a `str`
    (or a dict) in the site-packages slot is not a list of site dirs, so it is refused too."""
    repo = _repo(tmp_path)
    _fake_interpreter(tmp_path / "outside-bin", literal)
    out = _refusal(
        repo, tmp_path / "clean-home", "probe_failed", PATH=_path_with(tmp_path / "outside-bin")
    )
    assert out["details"]["python3"] == str(tmp_path / "outside-bin" / "python3"), out


def test_a_bom_pth_line_into_the_repo_refuses(tmp_path: Path) -> None:
    """`site.addpackage` decodes `.pth` files as `utf-8-sig`, so a BOM does not hide the path."""
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "demo.pth").write_bytes(b"\xef\xbb\xbf" + str(tmp_path / "repo" / "src").encode() + b"\n")
    targets = interpreter_check._pth_targets(site)
    assert targets == [tmp_path / "repo" / "src"], targets


def test_a_leading_space_pth_line_joins_the_site_dir(tmp_path: Path) -> None:
    """A leading space makes the line relative to the site dir (as `os.path.join` does), not absolute."""
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "demo.pth").write_text(f" {tmp_path / 'repo' / 'src'}\n", encoding="utf-8")
    targets = interpreter_check._pth_targets(site)
    assert targets == [site / f" {tmp_path / 'repo' / 'src'}"], targets


def test_a_relative_path_entry_refuses_before_the_probe(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    marker = tmp_path / "started"
    stub_dir = tmp_path / "outside-bin"
    _stub(stub_dir / "python3", marker)
    # `outside-bin` named relative to the repository (lcb's cwd in these tests)
    rel = os.path.relpath(stub_dir, repo)
    out = _refusal(repo, tmp_path / "clean-home", "path_relative", PATH=_path_with(Path(rel)))
    assert out["details"]["path"] == rel and out["details"]["python3"] is None
    assert not marker.exists(), "the relative interpreter must never start"


@pytest.mark.parametrize("path, first", [("/bin::bin", ""), ("/bin:local:.", "local"), ("/bin:", "")])
def test_first_relative_path_entry_stops_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, first: str
) -> None:
    monkeypatch.delenv("PYTHONHOME", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("PATH", path)
    monkeypatch.setattr(shutil, "which", lambda name: pytest.fail(f"unexpected lookup of {name}"))
    finding = interpreter_check.check(tmp_path)
    assert finding and (finding.source, finding.path, finding.python3) == ("path_relative", first, None)
    monkeypatch.setenv("PYTHONPATH", "src")
    finding = interpreter_check.check(tmp_path)
    assert finding and finding.source == "pythonpath"


@pytest.mark.parametrize("path", [None, ""])
def test_absent_or_empty_path_still_uses_which(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str | None
) -> None:
    for key in ("PYTHONHOME", "PYTHONPATH", "PATH"):
        monkeypatch.delenv(key, raising=False)
    if path is not None:
        monkeypatch.setenv("PATH", path)
    looked_up: list[str] = []
    monkeypatch.setattr(shutil, "which", looked_up.append)
    assert interpreter_check.check(tmp_path) is None
    assert looked_up == ["python3"]


def test_inside_compares_after_realpath(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    inside = interpreter_check._inside(real, link / "child")
    assert inside, "a symlinked path below the repository root counts as inside"


def test_a_mode_0755_lcb_dir_is_untouched_by_the_refusal(tmp_path: Path) -> None:
    """The umask test in `test_sandbox.py` still passes: the probe runs from `/`, creating nothing."""
    repo = _repo(tmp_path)
    old_umask = os.umask(0o077)
    try:
        rc, out = _profile(repo, home=tmp_path / "clean-home")
        assert rc == 0, out
        assert stat.S_IMODE((repo / ".lcb").stat().st_mode) == 0o755
    finally:
        os.umask(old_umask)


@pytest.mark.parametrize("key", ["LCB_CRASH_AT", "LCB_TEST_HOOKS"])
def test_probe_removes_each_crash_hook_without_changing_the_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    for variable in ("LCB_CRASH_AT", "LCB_TEST_HOOKS"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv(key, "1")
    monkeypatch.setenv("LCB_OTHER", "keep")
    before = dict(os.environ)

    def probe(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert argv == ["/usr/bin/python3", "-S", "-c", interpreter_check._PROBE_CODE]
        assert kwargs["cwd"] == "/" and kwargs["timeout"] == 10
        assert kwargs["env"] == {k: v for k, v in before.items() if k != key}
        return subprocess.CompletedProcess(argv, 0, "['/usr', '/usr', [], '/usr/share']")

    monkeypatch.setattr(subprocess, "run", probe)
    assert interpreter_check._check_probe(tmp_path, "/usr/bin/python3") is None
    assert dict(os.environ) == before


def test_inaccessible_user_site_has_no_loadable_pth_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An inaccessible parent makes a site unusable even before listing it, also on Python 3.11."""
    site = tmp_path / "other-home" / "site-packages"
    real_stat = os.stat

    def deny_site(path, *args, **kwargs):
        if path == site:
            raise PermissionError("unsearchable parent")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", deny_site)
    assert interpreter_check._pth_targets(site) == []
