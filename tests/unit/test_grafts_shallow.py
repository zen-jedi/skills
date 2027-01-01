"""P2.U2: every git process lcb starts reads an empty graft file; a `shallow` file is refused outside CI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import lcb
from conftest import git_run, init_git_repo
from lib import git_ops
from lib.git_ops import LcbError

Runner = Callable[..., subprocess.CompletedProcess[str]]


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n"})


def _lcb(run_lcb: Runner, repo: Path, *args: str, **kw: Any) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args, **kw)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _triage(run_lcb: Runner, repo: Path) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                "--allowed-paths", "src/**")


def _codes(out: dict[str, Any]) -> set[str]:
    return {str(v.get("code")) for v in out.get("violations", [])}


def _spy(monkeypatch: pytest.MonkeyPatch, module: Any, fake: bool = False) -> list[tuple[list[str], dict[str, str]]]:
    seen: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.run

    def spy(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append((list(cmd), dict(kw.get("env") or {})))
        return subprocess.CompletedProcess(cmd, 1, "", "no") if fake else real(cmd, **kw)

    monkeypatch.setattr(module.subprocess, "run", spy)
    return seen


def test_run_git_forces_an_empty_graft_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    seen = _spy(monkeypatch, git_ops)
    monkeypatch.setenv("GIT_GRAFT_FILE", str(tmp_path / "grafts"))
    git_ops.run_git(repo, ["rev-parse", "HEAD"], env={"GIT_GRAFT_FILE": str(tmp_path / "other")})
    cmd, env = seen[-1]
    assert env["GIT_GRAFT_FILE"] == os.devnull  # over the caller's environment and the `env` argument
    assert cmd[5:7] == ["-c", "advice.graftFileDeprecated=false"], cmd


def test_approval_verify_tag_forces_an_empty_graft_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import approval

    seen = _spy(monkeypatch, approval, fake=True)
    monkeypatch.setenv("GIT_GRAFT_FILE", str(tmp_path / "grafts"))
    with pytest.raises(LcbError):
        approval._verify_signature(tmp_path, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    assert seen[-1][1]["GIT_GRAFT_FILE"] == os.devnull


def test_a_planted_graft_changes_no_parent_run_git_sees(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "two"], check=True, capture_output=True)
    parent = git_ops.run_git(repo, ["rev-parse", "HEAD~1"], check=True).stdout.strip()
    head = git_ops.run_git(repo, ["rev-parse", "HEAD"], check=True).stdout.strip()
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(f"{head}\n", encoding="utf-8")  # HEAD without parents
    res = git_ops.run_git(repo, ["rev-parse", "HEAD~1"], check=True)
    assert res.stdout.strip() == parent and "graft" not in res.stderr, res


def test_a_callers_shallow_file_changes_nothing_run_git_sees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "two"], check=True, capture_output=True)
    parent = git_ops.run_git(repo, ["rev-parse", "HEAD~1"], check=True).stdout.strip()
    head = git_ops.run_git(repo, ["rev-parse", "HEAD"], check=True).stdout.strip()
    shallow = tmp_path / "shallow"
    shallow.write_text(f"{head}\n", encoding="utf-8")  # HEAD as a shallow boundary: no parents
    plain = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"], capture_output=True, text=True,
                           env={**os.environ, "GIT_SHALLOW_FILE": str(shallow)}, check=True)
    assert plain.stdout.strip() == "1"  # git itself honours the variable
    monkeypatch.setenv("GIT_SHALLOW_FILE", str(shallow))
    seen = _spy(monkeypatch, git_ops)
    assert git_ops.run_git(repo, ["rev-list", "--count", "HEAD"], check=True).stdout.strip() == "2"
    assert git_ops.run_git(repo, ["rev-parse", "HEAD~1"], check=True).stdout.strip() == parent
    git_ops.run_git(repo, ["rev-parse", "HEAD"], env={"GIT_SHALLOW_FILE": str(shallow)})
    assert all("GIT_SHALLOW_FILE" not in env for _, env in seen)  # neither from the caller nor from `env`


def test_approval_verify_tag_drops_a_shallow_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import approval

    seen = _spy(monkeypatch, approval, fake=True)
    monkeypatch.setenv("GIT_SHALLOW_FILE", str(tmp_path / "shallow"))
    with pytest.raises(LcbError):
        approval._verify_signature(tmp_path, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    assert "GIT_SHALLOW_FILE" not in seen[-1][1]


def test_ci_commands_do_not_get_a_graft_file(tmp_path: Path, run_lcb: Runner) -> None:
    out_file = tmp_path / "env.txt"
    code = f"import os; open({str(out_file)!r}, 'w').write(os.environ.get('GIT_GRAFT_FILE', '<unset>'))"
    policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [[sys.executable, "-c", code]],
              "protected_paths": [], "locked_tests": [], "approvers": []}
    repo = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy) + "\n"})
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    env = {**os.environ, "GIT_GRAFT_FILE": str(tmp_path / "grafts")}
    rc, out = _lcb(run_lcb, repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify", env=env, clean_env=False)
    assert rc == 0, out
    assert out_file.read_text(encoding="utf-8") == "<unset>"


def test_a_shallow_entry_of_any_type_is_refused(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    shallow = repo / ".git" / "shallow"
    for plant in (lambda: shallow.mkdir(), lambda: shallow.symlink_to(tmp_path / "missing")):
        plant()
        rc, out = _lcb(run_lcb, repo, "scope", "show")
        assert rc == 3 and out.get("code") == "unexpected_shallow", out
        assert "unexpected_shallow" in _codes(out) and "git fetch --unshallow" in out["error"], out
        if shallow.is_symlink():
            shallow.unlink()
        else:
            shallow.rmdir()
    assert _triage(run_lcb, repo)[0] == 0


def test_only_ci_mode_accepts_a_shallow_file(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    (repo / ".git" / "shallow").write_text("", encoding="utf-8")
    for args in (("guard",), ("guard", "--mode", "pre-commit"), ("sandbox-profile", "--harness", "claude")):
        rc, out = _lcb(run_lcb, repo, *args)
        assert rc == 3 and "unexpected_shallow" in _codes(out), (args, out)
    rc, out = _lcb(run_lcb, repo, "guard", "--mode", "ci")
    assert "unexpected_shallow" not in json.dumps(out), out


def test_a_shallow_file_in_the_common_dir_is_refused_in_a_linked_worktree(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    git_run(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    common, own = repo / ".git", repo / ".git" / "worktrees" / "wt"
    git_ops.check_shallow(own, common)
    for planted in (common / "shallow", own / "shallow"):
        planted.write_text("", encoding="utf-8")
        with pytest.raises(LcbError) as exc:
            git_ops.check_shallow(own, common)
        assert exc.value.code == "unexpected_shallow" and str(planted) in exc.value.message, planted
        planted.unlink()


def test_shallow_planted_after_the_last_git_read_refuses_the_result(
    tmp_path: Path, run_lcb: Runner, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from lib import guard

    repo = _repo(tmp_path)
    assert _triage(run_lcb, repo)[0] == 0
    real = guard.json_emit

    def emit(payload: Any, *args: Any, **kwargs: Any) -> None:
        (repo / ".git" / "shallow").write_text("", encoding="utf-8")
        real(payload, *args, **kwargs)

    monkeypatch.setattr(guard, "json_emit", emit)
    rc = lcb.main(["--repo", str(repo), "scope", "show"])
    lines = capsys.readouterr().out.splitlines()
    assert rc == 3 and len(lines) == 1 and "unexpected_shallow" in _codes(json.loads(lines[0])), lines


def test_no_state_is_written_after_a_shallow_file_is_planted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from lib import triage

    repo = _repo(tmp_path)
    real = triage.write_scope

    def plant_then_write(*args: Any, **kwargs: Any) -> Path:
        (repo / ".git" / "shallow").write_text("", encoding="utf-8")
        return real(*args, **kwargs)

    monkeypatch.setattr(triage, "write_scope", plant_then_write)
    rc = lcb.main(["--repo", str(repo), "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**"])
    out = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert rc == 3 and "unexpected_shallow" in _codes(out), out
    assert not (repo / ".lcb" / "scope.json").exists()


def test_ci_mode_does_not_leak_into_the_next_invocation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _repo(tmp_path)
    (repo / ".git" / "shallow").write_text("", encoding="utf-8")
    lcb.main(["--repo", str(repo), "guard", "--mode", "ci"])
    capsys.readouterr()
    assert lcb.main(["--repo", str(repo), "scope", "show"]) == 3
