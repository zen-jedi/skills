"""P1.U3: a `commondir` that could send git's ref reads to another repository is refused, before the first git
call and again after the last one."""

from __future__ import annotations

import io
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import lcb
from conftest import git_run, init_git_repo
from lib import git_ops, guard
from lib.git_ops import LcbError

Runner = Callable[..., subprocess.CompletedProcess[str]]
# The refusal names its code; "commondir" alone also matches the tmp path pytest names after the test.
REFUSED = "unexpected_commondir: "
POLICY = {"schema_version": "1.0", "verify_commands": [["pytest"]], "ci_commands": [["pytest"]],
          "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": []}


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n"})


def _lcb(run_lcb: Runner, repo: Path, *args: str, stdin: str | None = None) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args, stdin=stdin)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _triage(run_lcb: Runner, repo: Path) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                "--allowed-paths", "src/**")


def _codes(out: dict[str, Any]) -> set[str]:
    return {str(v.get("code")) for v in out.get("violations", [])}


def test_main_git_dir_commondir_is_refused_everywhere(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    assert _triage(run_lcb, repo)[0] == 0
    (repo / ".git" / "commondir").write_text(f"{tmp_path / 'elsewhere.git'}\n", encoding="utf-8")
    for args in (("scope", "show"), ("guard",), ("sandbox-profile", "--harness", "claude")):
        rc, out = _lcb(run_lcb, repo, *args)
        assert rc == 3 and out.get("code") == "unexpected_commondir", (args, out)
        assert "unexpected_commondir" in _codes(out) and "Next:" in out["error"] and "human" in out["error"], out
    write = {"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": "src/app.py", "content": "x"}}
    out = _lcb(run_lcb, repo, "guard", "--mode", "hook-zcode-pretool", stdin=json.dumps(write))[1]
    assert out.get("continue") is False and REFUSED in out["reason"] and "Next:" in out["reason"], out  # deny
    for mode in ("hook-zcode-stop", "hook-claude-stop"):
        out = _lcb(run_lcb, repo, "guard", "--mode", mode, stdin=json.dumps({"cwd": str(repo)}))[1]
        assert out.get("decision") == "block" and REFUSED in out["reason"], (mode, out)


def test_linked_worktree_commondir_must_name_the_main_git_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git_ops, "_CHECKED_GIT_DIRS", {})
    repo = _repo(tmp_path)
    git_run(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    common, own = repo / ".git", repo / ".git" / "worktrees" / "wt"
    assert (own / "commondir").read_text(encoding="utf-8").strip() == "../.."
    git_ops.check_commondir(own, common)
    other = init_git_repo(tmp_path / "other", files={"x.txt": "x\n"})
    (own / "commondir").write_text(f"{other / '.git'}\n", encoding="utf-8")
    with pytest.raises(LcbError, match=r"\.\./\.\.") as exc:
        git_ops.check_commondir(own, common)
    assert exc.value.code == "unexpected_commondir"
    (own / "commondir").write_text(f"{common.resolve()}\n", encoding="utf-8")  # absolute, same dir
    git_ops.check_commondir(own, common)
    (own / "commondir").unlink()
    with pytest.raises(LcbError) as exc:
        git_ops.check_commondir(own, common)
    assert exc.value.code == "unexpected_commondir"


def _plant_during(monkeypatch: pytest.MonkeyPatch, module: Any, planted: Path) -> None:
    """Plant `planted` when the handler emits its result, i.e. after its git reads."""
    real = module.json_emit

    def emit(payload: Any, *args: Any, **kwargs: Any) -> None:
        planted.write_text("/elsewhere.git\n", encoding="utf-8")
        real(payload, *args, **kwargs)

    monkeypatch.setattr(module, "json_emit", emit)


def test_commondir_planted_after_the_last_git_read_refuses_the_cli_result(
    tmp_path: Path, run_lcb: Runner, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    assert _triage(run_lcb, repo)[0] == 0
    _plant_during(monkeypatch, guard, repo / ".git" / "commondir")  # `scope show` lives in guard.py
    rc = lcb.main(["--repo", str(repo), "scope", "show"])
    lines = capsys.readouterr().out.splitlines()
    assert rc == 3 and len(lines) == 1, lines  # the held result is dropped, only the refusal is printed
    assert "unexpected_commondir" in _codes(json.loads(lines[0])), lines


def test_commondir_planted_after_the_last_git_read_refuses_a_hook_result(
    tmp_path: Path, run_lcb: Runner, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    assert _triage(run_lcb, repo)[0] == 0
    _plant_during(monkeypatch, guard, repo / ".git" / "commondir")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(repo)})))
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", "hook-zcode-stop"])
    lines = capsys.readouterr().out.splitlines()
    assert rc == 0 and len(lines) == 1, lines
    out = json.loads(lines[0])
    assert out.get("decision") == "block" and REFUSED in out["reason"], out


def test_a_removed_worktree_git_dir_passes_the_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git_ops, "_CHECKED_GIT_DIRS", {})
    repo = _repo(tmp_path)
    git_run(repo, "worktree", "add", "-q", str(tmp_path / "gone"))
    git_ops.check_commondir(repo / ".git" / "worktrees" / "gone", repo / ".git")
    git_run(repo, "worktree", "remove", str(tmp_path / "gone"))
    git_ops.recheck_git_dirs()


def test_no_state_is_written_after_a_commondir_is_planted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from lib import triage

    repo = _repo(tmp_path)
    real = triage.write_scope

    def plant_then_write(*args: Any, **kwargs: Any) -> Path:  # after triage's git reads, before its write
        (repo / ".git" / "commondir").write_text("/elsewhere.git\n", encoding="utf-8")
        return real(*args, **kwargs)

    monkeypatch.setattr(triage, "write_scope", plant_then_write)
    rc = lcb.main(["--repo", str(repo), "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**"])
    out = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 3 and "unexpected_commondir" in _codes(out), out
    assert not (repo / ".lcb" / "scope.json").exists() and not (repo / ".git" / "lcb").exists()


def test_an_empty_dot_git_directory_does_not_hide_the_repository(tmp_path: Path, run_lcb: Runner) -> None:
    from lib.git_ops import git_dirs

    repo = init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n", "migrations/001.sql": "x\n",
                                                   ".lcb-policy.json": json.dumps(POLICY) + "\n"})
    (repo / "src" / ".git").mkdir()  # git's discovery skips it, and so must lcb
    assert git_dirs(repo / "src") == (repo, repo / ".git", repo / ".git")
    write = {"cwd": str(repo / "src"), "tool_name": "Write",
             "tool_input": {"file_path": str(repo / "migrations" / "001.sql"), "content": "x"}}
    out = _lcb(run_lcb, repo, "guard", "--mode", "hook-zcode-pretool", stdin=json.dumps(write))[1]
    assert out.get("continue") is False and "protected" in out["reason"], out
