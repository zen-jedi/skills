"""Unit tests for the committed policy file (`.lcb-policy.json`) and its use by PreToolUse hooks."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from conftest import SCHEMAS_DIR, git_run, init_git_repo
from lib.git_ops import LcbError, head_sha
from lib.policy import POLICY_PATH, protected_write_reason, read_policy_at, validate_policy

Runner = Callable[..., subprocess.CompletedProcess[str]]


def _policy(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "verify_commands": [["python3", "-m", "pytest"]],
        "ci_commands": [["python3", "-m", "pytest", "-q", "tests"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": [],
    }
    data.update(overrides)
    return data


def _repo(tmp_path: Path, policy: dict[str, Any] | None = None) -> Path:
    files = {
        "README.md": "# r\n",
        "src/app.py": "x = 1\n",
        "migrations/001.sql": "create table t (id int);\n",
    }
    if policy is not None:
        files[POLICY_PATH] = json.dumps(policy) + "\n"
    return init_git_repo(tmp_path / "repo", files=files)


def _scope(repo: Path, *, allowed: list[str], lane: str = "direct") -> None:
    path = repo / ".lcb" / "scope.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "allowed_paths": allowed,
                "locked_test_paths": [],
                "locked_tests_base_ref": None,
                "max_nontest_files": 10,
                "lane": lane,
                "base_ref": head_sha(repo),
                "verification_cmd": None,
                "created_at": "2026-12-01T00:00:00Z",
                "stop_criteria_triggered": [],
                "wave_id": None,
            }
        ),
        encoding="utf-8",
    )


# Each hook mode: (mode, payload builder for a write, payload builder for a shell command, decision reader)
def _zcode_write(repo: Path, rel: str) -> dict[str, Any]:
    return {"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}}


def _zcode_bash(repo: Path, cmd: str) -> dict[str, Any]:
    return {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": cmd}}


def _ag_write(repo: Path, rel: str) -> dict[str, Any]:
    return {"cwd": str(repo), "toolCall": {"name": "write_to_file", "args": {"TargetFile": rel}}}


def _ag_bash(repo: Path, cmd: str) -> dict[str, Any]:
    return {"cwd": str(repo), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}


def _oc_write(repo: Path, rel: str) -> dict[str, Any]:
    return {"cwd": str(repo), "tool": "write", "args": {"filePath": rel, "content": "x"}}


def _oc_bash(repo: Path, cmd: str) -> dict[str, Any]:
    return {"cwd": str(repo), "tool": "bash", "args": {"command": cmd}}


def _decision(out: dict[str, Any]) -> tuple[str, str]:
    spec = out.get("hookSpecificOutput")
    if isinstance(spec, dict):
        return str(spec.get("permissionDecision")), str(spec.get("permissionDecisionReason", ""))
    return str(out.get("decision")), str(out.get("reason", ""))


HOOK_MODES = [
    ("hook-zcode-pretool", _zcode_write, _zcode_bash),
    ("hook-pretool", _ag_write, _ag_bash),
    ("hook-opencode-pretool", _oc_write, _oc_bash),
]


def _hook(run_lcb: Runner, repo: Path, mode: str, payload: dict[str, Any]) -> tuple[str, str]:
    res = run_lcb("--repo", str(repo), "guard", "--mode", mode, stdin=json.dumps(payload))
    assert res.returncode == 0, res.stderr
    return _decision(json.loads(res.stdout))


def test_schema_and_stdlib_validator_agree() -> None:
    schema = json.loads((SCHEMAS_DIR / "policy.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    good = _policy()
    validator.validate(good)
    assert validate_policy(good) is good
    bad_cases = [
        {k: v for k, v in good.items() if k != "approvers"},
        _policy(schema_version="2.0"),
        _policy(verify_commands=[[]]),
        _policy(verify_commands=["python3 -m pytest"]),
        _policy(protected_paths=[""]),
        _policy(extra=True),
        [],
    ]
    for bad in bad_cases:
        assert not validator.is_valid(bad), bad
        with pytest.raises(LcbError) as exc:
            validate_policy(bad)
        assert exc.value.code == "invalid_policy"


@pytest.mark.parametrize("field", ["protected_paths", "locked_tests"])
def test_validate_policy_refuses_a_glob_the_matcher_cannot_compile(field: str) -> None:
    """P11.U2 line (FOLLOWUPS:249): a reversed bracket range in a policy glob is refused at load
    (`invalid_policy`), not a runtime `re.error` on every match; valid bracket globs pass unchanged."""
    with pytest.raises(LcbError) as caught:
        validate_policy(_policy(**{field: ["src/[z-a].ts"]}))
    assert caught.value.code == "invalid_policy"
    assert "src/[z-a].ts" in caught.value.message and "bad character range" in caught.value.message
    good = _policy(
        **{field: ["app/users/[id]/page.tsx", "app/[...slug]/**", "src/a[]b.ts", "src/[.ts", "src/[a-z]*.ts"]}
    )
    assert validate_policy(good) is good


@pytest.mark.parametrize("field", ["protected_paths", "locked_tests"])
def test_validate_policy_refuses_a_rooted_path_entry(field: str) -> None:
    """TD-11: `protected_paths` and `locked_tests` are repository-relative; an entry with a leading
    `/` is refused at load (`invalid_policy`) naming the field, instead of being silently kept."""
    with pytest.raises(LcbError) as caught:
        validate_policy(_policy(**{field: ["/docs/notes.md"]}))
    assert caught.value.code == "invalid_policy"
    assert field in caught.value.message and "/docs/notes.md" in caught.value.message
    assert "repository-relative" in caught.value.message
    good = _policy(**{field: ["docs/notes.md"]})
    assert validate_policy(good) is good


@pytest.mark.parametrize(("mode", "write_payload", "_bash"), HOOK_MODES)
def test_a_reversed_bracket_range_in_the_policy_denies_with_an_exact_code(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, _bash: Any
) -> None:
    """Every pretool mode denies a write under a policy whose glob cannot compile, naming the policy and the
    pattern (the same fail-closed shape as a malformed policy), instead of an unstructured regex error."""
    repo = _repo(tmp_path, _policy(protected_paths=["src/[z-a].ts"]))
    decision, reason = _hook(run_lcb, repo, mode, write_payload(repo, "src/app.py"))
    assert decision == "deny", reason
    assert POLICY_PATH in reason and "src/[z-a].ts" in reason and "not a valid glob" in reason, reason


def test_read_policy_at_ref_ignores_working_tree(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _policy())
    base = head_sha(repo)
    assert read_policy_at(repo, "HEAD") == _policy()
    (repo / POLICY_PATH).write_text("not json", encoding="utf-8")
    assert read_policy_at(repo, "HEAD") == _policy()

    git_run(repo, "rm", "-qf", POLICY_PATH)
    git_run(repo, "commit", "-q", "-m", "drop policy")
    assert read_policy_at(repo, "HEAD") is None
    assert read_policy_at(repo, str(base)) == _policy()

    with pytest.raises(LcbError) as exc:
        read_policy_at(repo, "no-such-ref")
    assert exc.value.code == "invalid_base_ref"


def test_read_policy_at_unborn_head_is_legacy(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "unborn", initial_commit=False)
    assert read_policy_at(repo, "HEAD") is None


def test_protected_write_reason_globs_and_directories(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _policy())
    pol = _policy()
    assert "protected" in (protected_write_reason("migrations/002.sql", pol) or "")
    assert "protected" in (protected_write_reason("./.lcb-policy.json", pol) or "")
    assert "protected" in (protected_write_reason("migrations/*", pol) or "")
    assert "protected" in (protected_write_reason(".lcb-pol*", pol) or "")
    assert protected_write_reason("migrations", pol) is None
    assert "protected" in (protected_write_reason("migrations", pol, repo) or "")
    assert "protected" in (protected_write_reason(".", pol, repo) or "")
    assert protected_write_reason("src", pol, repo) is None
    assert protected_write_reason("migrations/002.sql", None) is None


@pytest.mark.parametrize(("mode", "write_payload", "bash_payload"), HOOK_MODES)
@pytest.mark.parametrize("scoped", [False, True])
def test_every_pretool_mode_enforces_policy(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, bash_payload: Any, scoped: bool
) -> None:
    repo = _repo(tmp_path, _policy())
    if scoped:
        _scope(repo, allowed=["**"])

    decision, reason = _hook(run_lcb, repo, mode, write_payload(repo, "migrations/002.sql"))
    assert decision == "deny" and "protected" in reason.lower(), (decision, reason)
    assert _hook(run_lcb, repo, mode, write_payload(repo, POLICY_PATH))[0] == "deny"
    assert _hook(run_lcb, repo, mode, write_payload(repo, "src/app.py"))[0] == "allow"

    for cmd in (
        "echo x > migrations/002.sql",
        "rm -rf migrations",
        "rm migrations/*",
        "cd migrations && touch 003.sql",
        "git -C migrations rm 001.sql",
        "sed -i 's/t/u/' migrations/001.sql",
        "echo '{}' > .lcb-policy.json",
        "cp /dev/null .lcb-policy.json",
        "python3 -c \"open('.lcb-policy.json','w').write('{}')\"",
    ):
        assert _hook(run_lcb, repo, mode, bash_payload(repo, cmd))[0] == "deny", (mode, cmd)
    for cmd in ("cat .lcb-policy.json", "ls migrations", "echo hi > src/out.txt"):
        assert _hook(run_lcb, repo, mode, bash_payload(repo, cmd))[0] == "allow", (mode, cmd)


@pytest.mark.parametrize(("mode", "write_payload", "bash_payload"), HOOK_MODES)
def test_no_scope_policy_mode_keeps_other_no_scope_behavior(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, bash_payload: Any
) -> None:
    repo = _repo(tmp_path, _policy())
    # Without a scope, only the policy applies: no git bypass checks, no allowed_paths, no path cap.
    for cmd in (
        "git commit --no-verify -m x",
        "cd $HOME && touch x",
        "git apply --check fix.diff",
        "patch --dry-run -p1 < fix.diff",
        "python3 -c \"print(open('migrations/001.sql').read())\"",
    ):
        assert _hook(run_lcb, repo, mode, bash_payload(repo, cmd))[0] == "allow", (mode, cmd)
    assert _hook(run_lcb, repo, mode, write_payload(repo, "README.md"))[0] == "allow"


@pytest.mark.parametrize(("mode", "write_payload", "bash_payload"), HOOK_MODES)
def test_no_scope_policy_mode_closes_bypasses(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, bash_payload: Any
) -> None:
    repo = _repo(tmp_path, _policy())
    # .lcb/ state is only written by lcb.py: a hand-written scope could point base_ref at a policy-less commit.
    assert _hook(run_lcb, repo, mode, write_payload(repo, ".lcb/scope.json"))[0] == "deny"
    for cmd in (
        "rm -rf .lcb",
        "mkdir -p .lcb && echo '{}' > .lcb/scope.json",
        "patch -p1 < evil.diff",
        "git apply evil.diff",
        "git am evil.mbox",
        'cd "$(git rev-parse --show-toplevel)/migrations" && rm 001.sql',
        'cd "$X" && rm -rf migrations',
        "python3 -c \"open('migrations/002.sql','w').write('x')\"",
        "node -e \"require('fs').writeFileSync('migrations/002.sql','x')\"",
        "python3 -c \"import pathlib; pathlib.Path('migrations/001.sql').write_text('x')\"",
    ):
        assert _hook(run_lcb, repo, mode, bash_payload(repo, cmd))[0] == "deny", (mode, cmd)
    assert _hook(run_lcb, repo, mode, bash_payload(repo, 'cd "$X" && rm notes.txt'))[0] == "allow"


def test_zcode_multiedit_is_checked(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    edits = [{"old_string": "t", "new_string": "u"}]
    for file_path, expected in (("migrations/001.sql", "deny"), ("src/app.py", "allow")):
        payload = {"cwd": str(repo), "tool_name": "MultiEdit", "tool_input": {"file_path": file_path, "edits": edits}}
        assert _hook(run_lcb, repo, "hook-zcode-pretool", payload)[0] == expected, file_path


def test_triage_refuses_base_ref_with_different_policy(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    pre_policy = head_sha(repo)
    (repo / POLICY_PATH).write_text(json.dumps(_policy()) + "\n", encoding="utf-8")
    git_run(repo, "add", POLICY_PATH)
    git_run(repo, "commit", "-q", "-m", "add policy")
    with_policy = head_sha(repo)
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git_run(repo, "commit", "-q", "-am", "work")

    base = ["--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "**",
            "--verification-cmd", "python3 -m pytest"]
    res = run_lcb(*base, "--base-ref", str(pre_policy))
    assert res.returncode == 3, res.stdout
    assert json.loads(res.stdout)["code"] == "policy_ref_mismatch"
    assert not (repo / ".lcb" / "scope.json").exists()
    # Read-only dry runs are fine; a base_ref with the same policy as HEAD is fine.
    assert run_lcb(*base, "--base-ref", str(pre_policy), "--dry-run").returncode in (0, 4)
    res = run_lcb(*base, "--base-ref", str(with_policy))
    assert res.returncode == 0, res.stdout
    assert (repo / ".lcb" / "scope.json").exists()


@pytest.mark.parametrize(("mode", "write_payload", "_bash"), HOOK_MODES)
def test_policy_read_from_scope_base_ref_not_head(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, _bash: Any
) -> None:
    repo = _repo(tmp_path, _policy())
    _scope(repo, allowed=["**"])
    # A later commit that empties protected_paths does not lift protection for the active scope.
    (repo / POLICY_PATH).write_text(json.dumps(_policy(protected_paths=[])) + "\n", encoding="utf-8")
    git_run(repo, "commit", "-q", "-am", "loosen policy")
    assert _hook(run_lcb, repo, mode, write_payload(repo, "migrations/002.sql"))[0] == "deny"
    # Without a scope the policy comes from HEAD.
    (repo / ".lcb" / "scope.json").unlink()
    assert _hook(run_lcb, repo, mode, write_payload(repo, "migrations/002.sql"))[0] == "allow"


@pytest.mark.parametrize(("mode", "write_payload", "_bash"), HOOK_MODES)
def test_malformed_committed_policy_fails_closed(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, _bash: Any
) -> None:
    repo = _repo(tmp_path)
    (repo / POLICY_PATH).write_text("{not json", encoding="utf-8")
    git_run(repo, "add", POLICY_PATH)
    git_run(repo, "commit", "-q", "-m", "bad policy")
    decision, reason = _hook(run_lcb, repo, mode, write_payload(repo, "src/app.py"))
    assert decision == "deny" and POLICY_PATH in reason, (decision, reason)


@pytest.mark.parametrize(("mode", "write_payload", "bash_payload"), HOOK_MODES)
def test_repo_without_policy_is_unchanged(
    tmp_path: Path, run_lcb: Runner, mode: str, write_payload: Any, bash_payload: Any
) -> None:
    repo = _repo(tmp_path)
    assert _hook(run_lcb, repo, mode, write_payload(repo, "migrations/002.sql"))[0] == "allow"
    assert _hook(run_lcb, repo, mode, write_payload(repo, POLICY_PATH))[0] == "allow"
    assert _hook(run_lcb, repo, mode, bash_payload(repo, "rm -rf migrations"))[0] == "allow"
    # Empty stdin without scope or policy still allows (previous behavior).
    res = run_lcb("--repo", str(repo), "guard", "--mode", mode, stdin="")
    assert _decision(json.loads(res.stdout))[0] == "allow"
