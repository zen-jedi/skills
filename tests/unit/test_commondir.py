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
from lib import guard

Runner = Callable[..., subprocess.CompletedProcess[str]]
# Only the refusal says this; "commondir" alone also matches the tmp path pytest names after the test.
REFUSED = "git follows it to read refs"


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


def test_linked_worktree_commondir_must_name_the_main_git_dir(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    wt = repo.parent / ".lcb-worktrees" / f"{repo.name}-wt"
    git_run(repo, "worktree", "add", "-q", str(wt))
    own = repo / ".git" / "worktrees" / wt.name
    assert (own / "commondir").read_text(encoding="utf-8").strip() == "../.."
    assert _triage(run_lcb, wt)[0] == 0
    other = init_git_repo(tmp_path / "other", files={"x.txt": "x\n"})
    (own / "commondir").write_text(f"{other / '.git'}\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and "unexpected_commondir" in _codes(out) and "../.." in out["error"], out
    (own / "commondir").write_text(f"{(repo / '.git').resolve()}\n", encoding="utf-8")  # absolute, same dir
    assert _lcb(run_lcb, wt, "scope", "show")[0] == 0
    (own / "commondir").unlink()
    assert _lcb(run_lcb, wt, "scope", "show")[1].get("code") == "unexpected_commondir"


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


def test_a_removed_worktree_git_dir_passes_the_recheck(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    created = _lcb(run_lcb, repo, "worktree", "create", "gone")[1]
    rc, out = _lcb(run_lcb, repo, "worktree", "remove", "--path", created["path"])
    assert rc == 0, out
