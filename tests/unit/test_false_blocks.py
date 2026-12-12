"""Unit tests for P0.U8: QUIRKS.md allowance, tool caches, `goldfish pack`, and "Next:" on every deny."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import LCB_ENTRYPOINT, SCHEMAS_DIR, git_run, init_git_repo
from lib.git_ops import head_sha, is_tool_cache_file

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
FILES = {
    "README.md": "# r\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
}
# One hook payload per harness format: (mode, payload builder, decision extractor).
HOOK_MODES = ("hook-pretool", "hook-claude-pretool", "hook-zcode-pretool", "hook-opencode-pretool")


def _repo(tmp_path: Path, *, gitignore: str | None = "__pycache__/\n.pytest_cache/\n") -> Path:
    files = {**FILES, ".lcb-policy.json": json.dumps(POLICY) + "\n"}
    if gitignore is not None:
        files[".gitignore"] = gitignore
    return init_git_repo(tmp_path / "repo", files=files)


def _scope(repo: Path, **fields: Any) -> None:
    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": ["tests/test_app.py"],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": head_sha(repo),
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-01T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
        **fields,
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    env.update(extra or {})
    return env


def _lcb(repo: Path, *args: str, stdin: str | None = None, env: dict[str, str] | None = None) -> tuple[int, Any]:
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), *args],
        cwd=repo,
        input=stdin,
        capture_output=True,
        text=True,
        env=_env(env),
        check=False,
    )
    return proc.returncode, (json.loads(proc.stdout) if proc.stdout.strip() else {})


def _payload(mode: str, repo: Path, tool: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    if mode == "hook-pretool":
        return {"cwd": str(repo), "toolCall": {"name": tool, "args": tool_input}}
    if mode in ("hook-claude-pretool", "hook-zcode-pretool"):
        return {"cwd": str(repo), "tool_name": tool, "tool_input": tool_input}
    return {"cwd": str(repo), "tool": tool, "args": tool_input}


def _decision(out: dict[str, Any]) -> tuple[str, str]:
    spec = out.get("hookSpecificOutput")
    if isinstance(spec, dict):
        return str(spec.get("permissionDecision")), str(spec.get("permissionDecisionReason", ""))
    return str(out.get("decision")), str(out.get("reason", ""))


def _hook(repo: Path, mode: str, tool: str, tool_input: dict[str, Any]) -> tuple[str, str]:
    raw = json.dumps(_payload(mode, repo, tool, tool_input))
    out = _lcb(repo, "guard", "--mode", mode, stdin=raw)[1]
    if mode == "hook-claude-pretool":
        # Claude Code: no objection is `{}` (never a granted "allow"); a deny carries nothing that ends the turn.
        assert out.get("hookSpecificOutput", {}).get("permissionDecision") != "allow", out
        assert not {"continue", "stopReason", "decision", "reason"} & set(out), out
        if out == {}:
            return "allow", ""
    return _decision(out)


def _raw_hook(repo: Path, mode: str, stdin: str) -> tuple[str, str]:
    return _decision(_lcb(repo, "guard", "--mode", mode, stdin=stdin)[1])


# Write tool and shell tool names per mode.
_WRITE = {
    "hook-pretool": "write_to_file",
    "hook-claude-pretool": "Write",
    "hook-zcode-pretool": "Write",
    "hook-opencode-pretool": "write",
}
_SHELL = {
    "hook-pretool": "run_command",
    "hook-claude-pretool": "Bash",
    "hook-zcode-pretool": "Bash",
    "hook-opencode-pretool": "bash",
}


def _write(repo: Path, mode: str, path: str) -> tuple[str, str]:
    return _hook(repo, mode, _WRITE[mode], {"file_path": path, "TargetFile": path, "content": "x\n"})


def _bash(repo: Path, mode: str, command: str) -> tuple[str, str]:
    return _hook(repo, mode, _SHELL[mode], {"command": command, "CommandLine": command})


# --- QUIRKS.md -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", HOOK_MODES)
@pytest.mark.parametrize("path", ["QUIRKS.md", "./QUIRKS.md", "src/../QUIRKS.md"])
def test_quirks_log_is_writable_in_scope(tmp_path: Path, mode: str, path: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    assert _write(repo, mode, path)[0] == "allow"
    assert _bash(repo, mode, f"echo note >> {path}")[0] == "allow"


@pytest.mark.parametrize("path", ["sub/QUIRKS.md", "QUIRKS.md/../README.md", "quirks.md", "QUIRKS.md.bak"])
def test_only_the_root_quirks_log_is_allowed(tmp_path: Path, path: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    decision, reason = _write(repo, "hook-zcode-pretool", path)
    assert decision == "deny" and "outside allowed_paths" in reason and "Next:" in reason


@pytest.mark.parametrize(
    ("target", "expect"),
    [
        ("migrations/001.sql", "protected path"),
        (".lcb-policy.json", "policy file is protected"),
        ("README.md", "outside allowed_paths"),
        ("tests/test_app.py", "locked test"),
        (".lcb/scope.json", "internal LCB state"),
    ],
)
@pytest.mark.parametrize("mode", HOOK_MODES)
def test_quirks_symlink_is_checked_as_its_target(tmp_path: Path, mode: str, target: str, expect: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "QUIRKS.md").symlink_to(target)
    for decision, reason in (_write(repo, mode, "QUIRKS.md"), _bash(repo, mode, "echo x >> QUIRKS.md")):
        assert decision == "deny", reason
        assert expect in reason and "Next:" in reason


def test_quirks_hard_link_is_denied(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    os.link(repo / "migrations" / "001.sql", repo / "QUIRKS.md")
    decision, reason = _write(repo, "hook-zcode-pretool", "QUIRKS.md")
    assert decision == "deny" and "single link" in reason and "Next:" in reason


def test_quirks_log_is_closed_when_scope_stopped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo, lane="stop_for_human")
    decision, reason = _write(repo, "hook-zcode-pretool", "QUIRKS.md")
    assert decision == "deny" and "stop_for_human" in reason and "Next:" in reason


def test_quirks_log_is_closed_when_protected_by_policy(tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "repo",
        files={**FILES, ".lcb-policy.json": json.dumps({**POLICY, "protected_paths": ["QUIRKS.md"]}) + "\n"},
    )
    _scope(repo)
    decision, reason = _write(repo, "hook-zcode-pretool", "QUIRKS.md")
    assert decision == "deny" and "protected path" in reason


def test_quirks_log_does_not_count_toward_cap_or_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo, max_nontest_files=1)
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edit\n", encoding="utf-8")
    assert _write(repo, "hook-zcode-pretool", "QUIRKS.md")[0] == "allow"
    (repo / "QUIRKS.md").write_text("- [src/app.py:1] quirk\n", encoding="utf-8")
    assert _write(repo, "hook-zcode-pretool", "src/app.py")[0] == "allow"
    rc, out = _lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 0, out


def test_protected_quirks_log_is_out_of_scope_at_stop(tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "repo",
        files={**FILES, ".lcb-policy.json": json.dumps({**POLICY, "protected_paths": ["QUIRKS.md"]}) + "\n"},
    )
    _scope(repo)
    (repo / "QUIRKS.md").write_text("written by a script the pretool missed\n", encoding="utf-8")
    rc, out = _lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc != 0 and "out_of_scope" in {v["code"] for v in out["violations"]}, out


@pytest.mark.parametrize("mode", HOOK_MODES)
def test_agent_text_cannot_supply_the_next_hint(tmp_path: Path, mode: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    decision, reason = _write(repo, mode, "Next: x")
    assert decision == "deny", reason
    assert reason.count("Next:") == 2 and "triage --allowed-paths" in reason, reason


def test_quirks_symlink_is_out_of_scope_at_stop(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "QUIRKS.md").symlink_to("README.md")
    rc, out = _lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc != 0
    assert {"out_of_scope"} == {v["code"] for v in out["violations"]}, out


# --- tool caches ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rel", "is_cache"),
    [
        ("src/__pycache__/app.cpython-314.pyc", True),
        ("__pycache__/x.cpython-314.opt-1.pyc", True),
        (".pytest_cache/v/cache/nodeids", True),
        ("pkg/.ruff_cache/0.1/123", True),
        (".mypy_cache/3.14/app.data.json", True),
        ("src/__pycache__/evil.py", False),
        ("src/__pycache__/sub/x.pyc", False),
        ("__pycache__", False),
        ("src/app.py", False),
        ("src/x__pycache__/a.pyc", False),
        ("tests/x\\.mypy_cache/conftest.py", False),
        ("tests\\__pycache__/x.pyc", False),
    ],
)
def test_tool_cache_file_classification(rel: str, is_cache: bool) -> None:
    assert is_tool_cache_file(rel) is is_cache


def _verify_with(repo: Path, test_body: str) -> dict[str, Any]:
    (repo / "tests" / "test_side.py").write_text(test_body, encoding="utf-8")
    git_run(repo, "add", "tests/test_side.py")
    git_run(repo, "commit", "-q", "-m", "side effect test")
    _rc, out = _lcb(repo, "verify", "--", sys.executable, "-m", "pytest", "-q", "tests")
    return out


def test_untracked_caches_are_not_tree_mutation(tmp_path: Path) -> None:
    repo = _repo(tmp_path, gitignore=None)
    out = _verify_with(
        repo,
        "from pathlib import Path\n\n\ndef test_side():\n"
        "    Path('.ruff_cache').mkdir(exist_ok=True)\n    Path('.ruff_cache/x').write_text('1')\n",
    )
    assert out.get("passed") is True and out.get("tree_mutated") is False, out


@pytest.mark.parametrize(
    "write",
    [
        "Path('src/__pycache__').mkdir(exist_ok=True); Path('src/__pycache__/evil.py').write_text('x = 1')",
        "Path('__pycache__').write_text('not a directory')",
        "Path('src/__pycache__/sub').mkdir(parents=True, exist_ok=True); Path('src/__pycache__/sub/x.pyc').write_text('1')",
        "Path('src/__pycache__/tracked.pyc').write_text('changed')",
    ],
)
def test_real_changes_in_cache_dirs_still_count(tmp_path: Path, write: str) -> None:
    repo = _repo(tmp_path, gitignore=None)
    (repo / "src" / "__pycache__").mkdir()
    (repo / "src" / "__pycache__" / "tracked.pyc").write_text("orig", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "tracked cache file")
    out = _verify_with(repo, f"from pathlib import Path\n\n\ndef test_side():\n    {write}\n")
    assert out.get("tree_mutated") is True and out.get("passed") is False, out


@pytest.mark.skipif(os.sep != "/", reason="backslash is a separator on Windows")
def test_backslash_named_dir_is_not_a_cache(tmp_path: Path) -> None:
    repo = _repo(tmp_path, gitignore=None)
    _scope(repo, allowed_paths=["src/**"])
    hidden = repo / "tests" / "x\\.mypy_cache"
    hidden.mkdir()
    (hidden / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    rc, out = _lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    # The guard reports it with backslashes normalized (as for any path); what matters is that it counts.
    assert rc != 0 and "out_of_scope" in {v["code"] for v in out["violations"]}, out
    assert len(out["changed_files"]) == 1, out


def test_guard_ignores_untracked_caches_but_sees_hidden_source(tmp_path: Path) -> None:
    repo = _repo(tmp_path, gitignore=None)
    _scope(repo, allowed_paths=["src/app.py"])
    (repo / "src" / "__pycache__").mkdir()
    (repo / "src" / "__pycache__" / "app.cpython-314.pyc").write_bytes(b"\0")
    (repo / ".pytest_cache").mkdir()
    (repo / ".pytest_cache" / "README.md").write_text("cache\n", encoding="utf-8")
    rc, out = _lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 0, out
    (repo / "src" / "__pycache__" / "helper.py").write_text("x = 1\n", encoding="utf-8")
    rc, out = _lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc != 0 and "src/__pycache__/helper.py" in out["changed_files"], out


# --- goldfish pack ------------------------------------------------------------------------------------


def test_goldfish_pack_holds_no_secrets_or_output(tmp_path: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    repo = _repo(tmp_path)
    secret = "LCB_GOLDFISH_CANARY_SECRET_7F3A"
    _scope(repo, notes=f"conversation: {secret}", rationale=secret)
    (repo / ".lcb" / "verify_receipt.json").write_text(
        json.dumps({"passed": True, "exit_code": 0, "cmd": ["pytest", "-k", secret], "output_tail": secret, "cwd": "/x"}),
        encoding="utf-8",
    )
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edit\n", encoding="utf-8")
    (repo / "src" / "new.py").write_text("y = 2\n", encoding="utf-8")
    (repo / "QUIRKS.md").write_text(f"- {secret}\n", encoding="utf-8")
    rc, out = _lcb(repo, "goldfish", "pack", env={"SECRET_TOKEN": secret, "LCB_CANARY": secret})
    assert rc == 0, out
    text = (repo / ".lcb" / "goldfish_bundle.json").read_text(encoding="utf-8")
    assert secret not in text and "output_tail" not in text and "notes" not in text
    bundle = json.loads(text)
    jsonschema.validate(bundle, json.loads((SCHEMAS_DIR / "goldfish_bundle.schema.json").read_text(encoding="utf-8")))
    assert bundle["diff_paths"] == ["QUIRKS.md", "src/app.py", "src/new.py"]
    assert bundle["quirks_log"] == "QUIRKS.md"
    assert bundle["verify_receipt"]["fresh"] is False
    assert bundle["verify_receipt"]["cmd_matches_scope"] is False


def test_goldfish_pack_drops_mistyped_scope_fields(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo, targets="free text instead of a list", wave_id="narrative")
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc == 0, out
    assert "targets" not in out["scope"] and "wave_id" not in out["scope"], out


def test_goldfish_pack_names_both_sides_of_a_rename(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    git_run(repo, "mv", "src/app.py", "src/app2.py")
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc == 0 and out["diff_paths"] == ["src/app.py", "src/app2.py"], out
    git_run(repo, "commit", "-qm", "mv")
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc == 0 and out["diff_paths"] == ["src/app.py", "src/app2.py"], out


def test_goldfish_pack_includes_committed_changes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # committed\n", encoding="utf-8")
    git_run(repo, "commit", "-qam", "edit")
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc == 0 and out["diff_paths"] == ["src/app.py"], out


def test_goldfish_pack_never_writes_through_a_symlink(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / ".lcb" / "goldfish_bundle.json").symlink_to("../migrations/001.sql")
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc == 3 and out["code"] == "invalid_path" and "Next:" in out["error"], out
    assert (repo / "migrations" / "001.sql").read_text(encoding="utf-8") == FILES["migrations/001.sql"]
    assert (repo / ".lcb" / "goldfish_bundle.json").is_symlink()


def test_goldfish_pack_refuses_symlinked_lcb_dir(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / ".lcb").rename(repo / "state")
    (repo / ".lcb").symlink_to("state")
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc != 0 and out["code"] == "invalid_path" and "Next:" in out["error"], out
    assert not (repo / "state" / "goldfish_bundle.json").exists()


def test_goldfish_pack_needs_a_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rc, out = _lcb(repo, "goldfish", "pack")
    assert rc == 2 and out["code"] == "missing_scope" and "Next:" in out["error"], out


# --- every deny says what to do next ------------------------------------------------------------------


def _deny_cases(repo: Path, mode: str) -> list[tuple[str, str]]:
    patch = {
        "hook-pretool": "apply_patch",
        "hook-claude-pretool": "ApplyPatch",
        "hook-zcode-pretool": "ApplyPatch",
        "hook-opencode-pretool": "patch",
    }
    cases = [
        _write(repo, mode, "README.md"),
        _write(repo, mode, ".lcb/scope.json"),
        _write(repo, mode, "migrations/001.sql"),
        _write(repo, mode, ".lcb-policy.json"),
        _write(repo, mode, "tests/test_app.py"),
        _write(repo, mode, "/etc/lcb-outside"),
        _hook(repo, mode, _WRITE[mode], {"content": "x"}),
        _bash(repo, mode, "git commit --no-verify -m x"),
        _bash(repo, mode, "git commit -nm x"),
        _bash(repo, mode, "git -c core.hooksPath=/dev/null commit -m x"),
        _bash(repo, mode, "git config core.hooksPath /tmp"),
        _bash(repo, mode, "git push --force"),
        _bash(repo, mode, "git apply x.patch"),
        _bash(repo, mode, "git am x.mbox"),
        _bash(repo, mode, "patch -p1 < x.patch"),
        _bash(repo, mode, 'cd "$X" && rm 001.sql'),
        _bash(repo, mode, "python3 -c \"open('migrations/001.sql','w')\""),
        _bash(repo, mode, "python3 -c \"import os; os.remove('.lcb/scope.json')\""),
        _bash(repo, mode, "echo x > README.md"),
        _raw_hook(repo, mode, "{not json"),
        _raw_hook(repo, mode, "[1]"),
        _raw_hook(repo, mode, json.dumps({"cwd": str(repo)})),
    ]
    if mode != "hook-pretool":
        cases.append(_hook(repo, mode, patch[mode], {}))
        cases.append(_hook(repo, mode, "multiedit", {"edits": []}))
    else:
        cases.append(_raw_hook(repo, mode, json.dumps({"cwd": str(repo), "toolCall": {"args": {}}})))
    return cases


@pytest.mark.parametrize("mode", HOOK_MODES)
def test_every_pretool_deny_says_what_to_do_next(tmp_path: Path, mode: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo, max_nontest_files=1)
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edit\n", encoding="utf-8")
    cases = _deny_cases(repo, mode)
    cases.append(_write(repo, mode, "src/other.py"))  # cap
    for decision, reason in cases:
        assert decision == "deny", reason
        assert "Next:" in reason, f"{mode}: deny without guidance: {reason!r}"


@pytest.mark.parametrize("mode", HOOK_MODES)
def test_policy_only_denies_say_what_to_do_next(tmp_path: Path, mode: str) -> None:
    repo = _repo(tmp_path)
    cases = [
        _write(repo, mode, "migrations/001.sql"),
        _write(repo, mode, ".lcb-policy.json"),
        _write(repo, mode, ".lcb/scope.json"),
        _bash(repo, mode, "git apply x.patch"),
        _bash(repo, mode, 'cd "$X" && rm 001.sql'),
        _raw_hook(repo, mode, "{not json"),
    ]
    for decision, reason in cases:
        assert decision == "deny", reason
        assert "Next:" in reason, f"{mode}: deny without guidance: {reason!r}"


@pytest.mark.parametrize("mode", HOOK_MODES)
@pytest.mark.parametrize(
    "scope_text",
    ["{broken", json.dumps({"lane": "direct"}), None],
)
def test_broken_state_denies_say_what_to_do_next(tmp_path: Path, mode: str, scope_text: str | None) -> None:
    repo = _repo(tmp_path)
    if scope_text is None:
        _scope(repo, base_ref="0" * 40)
    else:
        (repo / ".lcb").mkdir()
        (repo / ".lcb" / "scope.json").write_text(scope_text, encoding="utf-8")
    decision, reason = _write(repo, mode, "src/app.py")
    assert decision == "deny" and "Next:" in reason, reason


@pytest.mark.parametrize("mode", HOOK_MODES)
def test_hook_crash_fails_closed_with_next(tmp_path: Path, mode: str) -> None:
    # A NUL byte in a shell target made `lstat` raise ValueError: exit 1 and no decision, which
    # harnesses treat as a non-blocking error (the tool ran).
    repo = _repo(tmp_path)
    _scope(repo)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard", "--mode", mode],
        cwd=repo,
        input=json.dumps(_payload(mode, repo, _SHELL[mode], {"command": "echo x > 'src/\0x'", "CommandLine": "echo x > 'src/\0x'"})),
        capture_output=True,
        text=True,
        env=_env(),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    decision, reason = _decision(json.loads(proc.stdout))
    assert decision == "deny" and "LCB guard failed" in reason and "Next:" in reason, reason


@pytest.mark.parametrize(
    ("mode", "blocked"), [("hook-stop", "continue"), ("hook-claude-stop", "block"), ("hook-zcode-stop", "block")]
)
def test_stop_hook_crash_blocks_with_next(tmp_path: Path, mode: str, blocked: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo, base_ref="HEAD\0x")  # git argv with a NUL byte raises ValueError
    out = _lcb(repo, "guard", "--mode", mode, stdin=json.dumps({"cwd": str(repo)}))[1]
    assert out.get("decision") == blocked and "LCB guard failed" in out["reason"], out
    assert "Next:" in out["reason"], out


def test_claude_stop_keeps_blocking_when_stop_hook_active(tmp_path: Path) -> None:
    # Claude Code caps consecutive Stop blocks itself; the zcode mode keeps its early allow.
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "README.md").write_text("# edited\n", encoding="utf-8")
    active = json.dumps({"cwd": str(repo), "stop_hook_active": True})
    out = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1]
    assert out.get("decision") == "block" and "out_of_scope" in out["reason"] and "Next:" in out["reason"], out
    assert _lcb(repo, "guard", "--mode", "hook-zcode-stop", stdin=active)[1] == {}


def test_claude_stop_legacy_budget_without_a_record_dir(tmp_path: Path) -> None:
    # docs/FOLLOWUPS.md, "2026-12-02 P1.U2 (fix)": a legacy policy-free scope has no `<git-dir>/lcb/`, so
    # the blocked tree is kept in the private git-admin file instead; an unchanged repeat is let through,
    # and no empty (ambiguous) scope record directory is ever created.
    repo = _repo(tmp_path)
    _scope(repo)  # no policy, no record dir
    (repo / "README.md").write_text("# edited\n", encoding="utf-8")
    active = json.dumps({"cwd": str(repo), "stop_hook_active": True})
    first = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1]
    assert first.get("decision") == "block", first
    git_dir = subprocess.run(["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
                             capture_output=True, text=True, check=True).stdout.strip()
    assert not (Path(git_dir) / "lcb").exists()  # no record dir, no ambiguity for `scope_state`
    legacy = Path(git_dir) / "lcb-stop-block.json"
    assert legacy.is_file(), legacy
    repeat = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1]
    assert repeat.get("decision") != "block", repeat  # tree unchanged since lcb's own block
    (repo / "README.md").write_text("# edited again\n", encoding="utf-8")
    again = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1]
    assert again.get("decision") == "block", again
    fresh = _lcb(repo, "guard", "--mode", "hook-claude-stop",
                 stdin=json.dumps({"cwd": str(repo), "stop_hook_active": False}))[1]
    assert fresh.get("decision") == "block", fresh  # a new turn always runs the guard


def test_claude_stop_legacy_budget_cleared_by_release_and_retriage(tmp_path: Path) -> None:
    # An ordinary release/retriage removes the legacy block with the record, so no stale budget survives.
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "README.md").write_text("# edited\n", encoding="utf-8")
    active = json.dumps({"cwd": str(repo), "stop_hook_active": True})
    assert _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1].get("decision") == "block"
    git_dir = Path(subprocess.run(["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
                                  capture_output=True, text=True, check=True).stdout.strip())
    legacy = git_dir / "lcb-stop-block.json"
    assert legacy.is_file()
    # An ordinary release (the scope has no approval, so it is the clean lane) removes the legacy block
    # with the record: no stale budget survives an ordinary retriage from a scope-free tree.
    (repo / "README.md").write_text("# r\n", encoding="utf-8")  # release wants a clean tree
    rc, out = _lcb(repo, "scope", "release")
    assert rc == 0, out
    assert not (repo / ".lcb" / "scope.json").exists() and not legacy.exists()
    rc, out = _lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", f"{sys.executable} -m pytest -q tests",
                   "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    # The fixture has a `.lcb-policy.json`, so this triage is policy-backed: the blocked tree now lives in
    # the published record dir, and the legacy file stays gone (a release already removed it above).
    assert not legacy.exists()
    (repo / "README.md").write_text("# edited again\n", encoding="utf-8")
    repeat = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1]
    assert repeat.get("decision") == "block", repeat  # the fresh scope blocks again on its own merits


def test_claude_stop_lets_a_repeat_through_on_tampered_scope_only(tmp_path: Path) -> None:
    # Only a human can restore removed scope state; an edit the agent can revert keeps blocking.
    repo = _repo(tmp_path)
    rc, out = _lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", f"{sys.executable} -m pytest -q tests",
                   "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    (repo / ".lcb" / "scope.json").unlink()
    first = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=json.dumps({"cwd": str(repo)}))[1]
    assert first.get("decision") == "block" and "scope_state_tampered" in first["reason"], first
    active = json.dumps({"cwd": str(repo), "stop_hook_active": True})
    assert _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1] == {}
    (repo / "README.md").write_text("# edited\n", encoding="utf-8")
    out = _lcb(repo, "guard", "--mode", "hook-claude-stop", stdin=active)[1]
    assert out.get("decision") == "block" and "out_of_scope" in out["reason"], out


def test_claude_pretool_crash_deny_keeps_the_turn_going(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    raw = json.dumps(_payload("hook-claude-pretool", repo, "Bash", {"command": "echo x > 'src/\0x'"}))
    out = _lcb(repo, "guard", "--mode", "hook-claude-pretool", stdin=raw)[1]
    assert set(out) == {"hookSpecificOutput"}, out
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny", out
    assert "LCB guard failed" in out["hookSpecificOutput"]["permissionDecisionReason"], out


def test_stop_lane_denies_say_what_to_do_next(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo, lane="stop_for_human")
    for mode in HOOK_MODES:
        for decision, reason in (_write(repo, mode, "src/app.py"), _bash(repo, mode, "rm src/app.py")):
            assert decision == "deny" and "Next:" in reason, reason


@pytest.mark.parametrize(
    ("mode", "blocked"),
    [("hook-stop", "continue"), ("hook-claude-stop", "block"), ("hook-zcode-stop", "block"), ("hook-opencode-stop", "block")],
)
def test_stop_hook_blocks_say_what_to_do_next(tmp_path: Path, mode: str, blocked: str) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "README.md").write_text("# edited\n", encoding="utf-8")
    for stdin in (json.dumps({"cwd": str(repo)}), "{not json"):
        out = _lcb(repo, "guard", "--mode", mode, stdin=stdin)[1]
        assert out.get("decision") == blocked, out
        assert "Next:" in out["reason"], out
    (repo / ".lcb" / "scope.json").write_text("{broken", encoding="utf-8")
    out = _lcb(repo, "guard", "--mode", mode, stdin=json.dumps({"cwd": str(repo)}))[1]
    assert out.get("decision") == blocked and "Next:" in out["reason"], out


def test_hook_matchers_cover_every_edit_tool() -> None:
    root = Path(__file__).resolve().parents[2]
    zcode = json.loads((root / "adapters" / "zcode" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    matcher = zcode["hooks"]["PreToolUse"][0]["matcher"].split("|")
    assert {"Write", "Edit", "MultiEdit", "NotebookEdit", "ApplyPatch", "Bash"} <= set(matcher)
    anti = json.loads((root / "adapters" / "antigravity" / "hooks.json").read_text(encoding="utf-8"))
    from lib.guard import _WRITE_TOOLS

    assert _WRITE_TOOLS | {"run_command"} <= set(anti["lcb-guard"]["PreToolUse"][0]["matcher"].split("|"))
    gemini = (root / "adapters" / "gemini" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    assert "Next:" in gemini
    opencode = (root / "adapters" / "opencode" / "index.mjs").read_text(encoding="utf-8")
    guard_core = (root / "adapters" / "opencode" / "guard-core.mjs").read_text(encoding="utf-8")
    # The 1.x entry and the shared guard core together keep the tool set and the
    # actionable "Next:" reasons; the 2.x entry (server.mjs) reuses the same core.
    server = (root / "adapters" / "opencode" / "server.mjs").read_text(encoding="utf-8")
    assert '"multiedit"' in opencode
    assert (opencode.count("Next:") + guard_core.count("Next:") + server.count("Next:")) >= 3
    assert 'res.decision !== "allow"' in opencode.split('"session.idle"', 1)[1]
