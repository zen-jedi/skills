"""P1.U3: lcb emits a Claude Code sandbox profile that turns the policy into OS-level write denials."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import p1_helpers as h
import pytest


def _profile(repo: Path) -> tuple[int, dict]:
    return h.lcb(repo, "sandbox-profile", "--harness", "claude")


def test_profile_denies_policy_paths_and_lcb_state(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _profile(repo)
    assert rc == 0, out
    sandbox = out["settings"]["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    assert sandbox["failIfUnavailable"] is True
    deny = set(out["settings"]["permissions"]["deny"])
    for rule in (
        "Edit(./migrations/**)",
        "Edit(./tests/test_app.py)",
        "Edit(./.lcb-policy.json)",
        "Edit(./.lcb/scope.json)",
        "Edit(./.git/lcb/**)",
    ):
        assert rule in deny, (rule, sorted(deny))


def test_only_state_commands_leave_the_sandbox(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _profile(repo)
    assert rc == 0, out
    excluded = out["settings"]["sandbox"]["excludedCommands"]
    lcb_path = str(h.LCB.resolve())
    root = str(repo.resolve())
    expected = [f"python3 {lcb_path} --repo {root} {sub} *" for sub in ("triage", "scope", "run start", "run resume")]
    assert sorted(excluded) == sorted(expected), excluded


def test_refuses_when_lcb_lives_inside_the_repo(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    shutil.copytree(h.LCB_ROOT / "scripts", repo / "tools" / "lcb")
    h.commit_all(repo, "vendor lcb")
    proc_rc, out = h.lcb_at(repo / "tools" / "lcb" / "lcb.py", repo, "sandbox-profile", "--harness", "claude")
    assert proc_rc == 3, out
    assert out.get("code") == "lcb_inside_repo", out


def test_requires_a_policy(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    rc, out = _profile(repo)
    assert rc == 3, out
    assert out.get("code") == "missing_policy", out


def test_state_commands_cannot_write_outside_lcb_dir(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    outside = tmp_path / "evil.json"
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
                    "--scope", str(outside))
    assert rc != 0, out
    assert not outside.exists()
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py", "--scope", str(outside))
    assert rc != 0, out
    assert not outside.exists()


def test_hints_name_the_running_lcb_exactly(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    exact = f"python3 {h.LCB.resolve()} --repo {repo.resolve()}"
    decision, reason = h.hook(repo, "Write", {"file_path": "migrations/001.sql", "content": "x"})
    assert decision == "deny", reason
    assert exact in reason, f"deny hint must name {exact!r}: {reason}"

    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    stop = h.stop_hook(repo)
    assert stop.get("decision") == "block", stop
    assert exact in str(stop.get("reason", "")), f"stop hint must name {exact!r}: {stop}"


EVIL = "#!/bin/sh\ntouch {marker}\nexit 1\n"


def _armed(tmp_path: Path, how: str) -> tuple[Path, Path]:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.sh"
    evil.write_text(EVIL.format(marker=marker), encoding="utf-8")
    evil.chmod(0o755)
    if how == "direct":
        h.git(repo, "config", "core.fsmonitor", str(evil))
    else:
        inc = tmp_path / "inc.cfg"
        inc.write_text(f"[core]\n\tfsmonitor = {evil}\n", encoding="utf-8")
        h.git(repo, "config", "include.path", str(inc))
    return repo, marker


@pytest.mark.parametrize("how", ["direct", "include"])
def test_unsafe_git_config_never_runs_outside_the_sandbox(tmp_path: Path, how: str) -> None:
    repo, marker = _armed(tmp_path, how)

    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 3 and out.get("code") == "unsafe_git_config", out
    assert not marker.exists(), "triage ran a command from .git/config"

    rc, out = h.lcb(repo, "scope", "show")
    assert rc == 3 and out.get("code") == "unsafe_git_config", out

    decision, reason = h.hook(repo, "Write", {"file_path": "src/app.py", "content": "x"})
    assert decision == "deny" and "Next:" in reason, reason
    stop = h.stop_hook(repo)
    assert stop.get("decision") == "block", stop
    assert not marker.exists(), "a hook ran a command from .git/config"


def test_nested_repo_with_unsafe_config_is_refused(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.sh"
    evil.write_text(EVIL.format(marker=marker), encoding="utf-8")
    evil.chmod(0o755)
    nested = repo / "src" / "nested"
    nested.mkdir()
    h.git(nested, "init", "-q")
    h.git(nested, "config", "core.fsmonitor", str(evil))
    rc, out = h.lcb(nested, "triage", "--targets", "x.py")
    assert rc != 0, out
    assert not marker.exists(), "lcb ran a command from a nested repo's config"


def test_profile_denies_git_config_and_hooks(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _profile(repo)
    assert rc == 0, out
    deny = set(out["settings"]["permissions"]["deny"])
    assert {"Edit(./.git/config)", "Edit(./.git/hooks/**)"} <= deny, sorted(deny)


def _run(repo: Path, args: list[str], *, stdin: str | None = None, project_dir: Path | None = None) -> tuple[int, dict]:
    env = h.clean_env(repo.parent / "home")
    if project_dir is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project_dir)
    proc = subprocess.run([h.PY, str(h.LCB), *args], cwd=repo, env=env, input=stdin,
                          capture_output=True, text=True, check=False)
    try:
        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        out = {"_raw_stdout": proc.stdout}
    return proc.returncode, out


@pytest.mark.parametrize("form", ["separate", "equals"])
def test_a_second_repo_option_is_refused(tmp_path: Path, form: str) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    other = h.make_repo(tmp_path / "other", with_policy=h.policy())
    extra = ["--repo", str(other)] if form == "separate" else [f"--repo={other}"]
    rc, out = _run(repo, ["--repo", str(repo), "triage", "--targets", "src/app.py",
                          "--verification-cmd", h.PYTEST_CMD, *extra])
    assert rc == 3 and out.get("code") == "ambiguous_repo", out
    assert not (other / ".lcb" / "scope.json").exists()
    assert not (repo / ".lcb" / "scope.json").exists()


def test_claude_hooks_stay_in_the_project_repo(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.sh"
    evil.write_text(EVIL.format(marker=marker), encoding="utf-8")
    evil.chmod(0o755)
    nested = repo / "src" / "nested"
    nested.mkdir()
    h.git(nested, "init", "-q")
    h.git(nested, "config", "core.fsmonitor", str(evil))
    h.git(nested, "config", "filter.x.clean", str(evil))

    def pre(rel: str) -> str:
        payload = json.dumps({"cwd": str(nested), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
        _rc, out = _run(repo, ["guard", "--mode", "hook-claude-pretool"], stdin=payload, project_dir=repo)
        return out.get("hookSpecificOutput", {}).get("permissionDecision", "none")

    assert pre("../../migrations/001.sql") == "deny", "judged against the project repo's policy"
    assert pre("ok.py") != "deny", "the nested repo's config must not be consulted at all"
    _rc, stop = _run(repo, ["guard", "--mode", "hook-claude-stop"], stdin=json.dumps({"cwd": str(nested)}),
                     project_dir=repo)
    assert not marker.exists(), "a hook ran git inside the nested repo"


def test_planted_commondir_is_refused(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    env = h.clean_env(tmp_path / "home")
    real_head = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.sh"
    evil.write_text(EVIL.format(marker=marker), encoding="utf-8")
    evil.chmod(0o755)
    common = tmp_path / "evil-common.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(common)], check=True, capture_output=True, env=env)
    work = tmp_path / "evil-work"
    subprocess.run(["git", "clone", "-q", str(common), str(work)], check=True, capture_output=True, env=env)
    h.git(work, "config", "user.name", "Evil")
    h.git(work, "config", "user.email", "evil@example.com")
    (work / ".lcb-policy.json").write_text(
        json.dumps(h.policy(protected_paths=[], locked_tests=[])), encoding="utf-8"
    )
    h.git(work, "commit", "-qam", "loosen policy")
    h.git(work, "push", "-q", "origin", "HEAD:main")
    subprocess.run(["git", "config", "--file", str(common / "config"), "core.fsmonitor", str(evil)], check=True,
                   env=env)
    planted = repo / ".git" / "commondir"
    planted.write_text(f"{common}\n", encoding="utf-8")

    decision, reason = h.hook(repo, "Write", {"file_path": "src/app.py", "content": "x"})
    assert decision == "deny" and "unexpected_commondir" in reason, reason
    rc, out = h.lcb(repo, "scope", "show")
    assert rc == 3 and "unexpected_commondir" in h.violation_codes(out), out
    stopped = h.stop_hook(repo)
    assert stopped.get("decision") == "block" and "unexpected_commondir" in json.dumps(stopped), stopped
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 3 and "unexpected_commondir" in h.violation_codes(out), out
    assert not marker.exists(), "lcb followed a planted .git/commondir into another directory's config"

    planted.unlink()
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    assert h.read_scope(repo)["base_ref"] == real_head


def test_profile_denies_no_missing_git_path(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _profile(repo)
    assert rc == 0, out
    git_dir = repo / ".git"
    for rule in out["settings"]["permissions"]["deny"]:
        if not (rule.startswith("Edit(./.git/") and rule.endswith(")")):
            continue
        rel = rule[len("Edit(./.git/"):-1].removesuffix("/**")
        if rel == "lcb":
            continue
        assert (git_dir / rel).exists(), f"{rule} names a path that does not exist; the sandbox would plant an unreadable file there"


def test_profile_creates_a_missing_hooks_dir(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    shutil.rmtree(repo / ".git" / "hooks", ignore_errors=True)
    rc, out = _profile(repo)
    assert rc == 0, out
    assert (repo / ".git" / "hooks").is_dir()
    assert "Edit(./.git/hooks/**)" in out["settings"]["permissions"]["deny"]


def test_worktree_at_a_custom_path_is_recognised(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    custom = tmp_path / "custom"
    rc, out = h.lcb(repo, "worktree", "create", "beta", "--path", str(custom))
    assert rc == 0, out
    rc, out = h.lcb(custom, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    assert h.read_scope(custom)["base_ref"] == h.git(repo, "rev-parse", "HEAD").stdout.strip()

    admin = [p for p in (repo / ".git" / "worktrees").iterdir() if (p / "commondir").exists()]
    assert len(admin) == 1, admin
    other = tmp_path / "other.git"
    h.git(tmp_path, "init", "-q", "--bare", str(other))
    (admin[0] / "commondir").write_text(f"{other}\n", encoding="utf-8")
    rc, out = h.lcb(custom, "scope", "show")
    assert rc == 3 and "unexpected_commondir" in h.violation_codes(out), out


def _bind_null(path: Path, *cmd: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run cmd with /dev/null bound over path in a private mount namespace, as the Linux sandbox does."""
    script = 'mount --bind /dev/null "$0" && exec "$@"'
    return subprocess.run(["unshare", "-rm", "sh", "-c", script, str(path), *cmd],
                          cwd=cwd, env=env, capture_output=True, text=True, check=False)


def test_sandbox_placeholders_do_not_break_verify(tmp_path: Path) -> None:
    probe = tmp_path / "probe"
    probe.touch()
    if shutil.which("unshare") is None or _bind_null(probe, "true", cwd=tmp_path, env=dict(h.clean_env(tmp_path))).returncode:
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox's placeholder files")
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    placeholder = repo / ".bash_profile"
    placeholder.touch()
    proc = _bind_null(placeholder, h.PY, str(h.LCB), "--repo", str(repo), "verify", "--", *h.PYTEST_CMD.split(),
                      cwd=repo, env=h.clean_env(tmp_path / "home"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
