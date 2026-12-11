"""Unit tests for `scope`, `verify`, `guard`, and Tier 0/2 adapters."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from lcb_worktree import lcb_worktree

from conftest import REPO_ROOT, SCHEMAS_DIR, git_run, init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, EXIT_MISSING_BINARY, EXIT_OK, EXIT_POLICY_FAIL, head_sha


def _validate_schema(schema_name: str, payload: dict[str, Any]) -> None:
    schema = json.loads((SCHEMAS_DIR / schema_name).read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(payload)


def _write_scope(
    repo: Path,
    *,
    allowed_paths: list[str],
    locked_test_paths: list[str] | None = None,
    locked_tests_base_ref: str | None = None,
    max_nontest_files: int = 10,
    lane: str = "wave",
    base_ref: str | None = None,
    verification_cmd: str | None = None,
) -> Path:
    scope_file = repo / ".lcb" / "scope.json"
    scope_file.parent.mkdir(parents=True, exist_ok=True)
    resolved_base = base_ref or head_sha(repo) or "HEAD"
    payload = {
        "schema_version": "1.0",
        "allowed_paths": allowed_paths,
        "locked_test_paths": locked_test_paths or [],
        "locked_tests_base_ref": locked_tests_base_ref,
        "max_nontest_files": max_nontest_files,
        "lane": lane,
        "base_ref": resolved_base,
        "verification_cmd": verification_cmd,
        "created_at": "2026-11-28T00:00:00Z",
        "stop_criteria_triggered": ["non_hotspot"] if lane == "stop_for_human" else [],
        "wave_id": 1 if lane == "wave" else None,
    }
    scope_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return scope_file


def test_verify_receipt_pass_fail_missing_binary_and_mutation(temp_repo: Path, run_lcb) -> None:
    # 1. Passing verification command writes schema-valid receipt.
    ok_res = run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "print('ok')")
    assert ok_res.returncode == EXIT_OK
    ok_json = json.loads(ok_res.stdout)
    receipt = json.loads((temp_repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    _validate_schema("verify_receipt.schema.json", receipt)
    assert ok_json["passed"] is True
    assert receipt["passed"] is True
    assert receipt["tree_hash"] == receipt["pre_tree_hash"] == receipt["post_tree_hash"]

    # 2. Failing verification command -> exit 3, passed False.
    fail_res = run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "import sys; sys.exit(2)")
    assert fail_res.returncode == EXIT_POLICY_FAIL
    fail_receipt = json.loads((temp_repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    _validate_schema("verify_receipt.schema.json", fail_receipt)
    assert fail_receipt["passed"] is False
    assert fail_receipt["exit_code"] == 2

    # 3. Missing executable -> exit 5.
    missing_res = run_lcb("--repo", str(temp_repo), "verify", "--", "lcb_nonexistent_cmd_xyz_12345")
    assert missing_res.returncode == EXIT_MISSING_BINARY
    assert json.loads(missing_res.stdout)["code"] == "missing_binary"

    # 4. Tree mutation during verification -> exit 3 unless --allow-tree-mutation.
    mut_cmd = "from pathlib import Path; Path('src/mutated.py').write_text('x=1\\n')"
    mut_fail = run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", mut_cmd)
    assert mut_fail.returncode == EXIT_POLICY_FAIL
    mut_receipt = json.loads((temp_repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert mut_receipt["tree_mutated"] is True
    assert mut_receipt["passed"] is False

    mut_allow_cmd = "from pathlib import Path; Path('src/mutated2.py').write_text('x=2\\n')"
    mut_ok = run_lcb("--repo", str(temp_repo), "verify", "--allow-tree-mutation", "--", sys.executable, "-c", mut_allow_cmd)
    assert mut_ok.returncode == EXIT_OK
    assert json.loads(mut_ok.stdout)["passed"] is True


def test_verify_and_guard_in_linked_worktree_and_1_byte_invalidation(temp_worktree: Path, run_lcb) -> None:
    assert (temp_worktree / ".git").is_file()
    _write_scope(
        temp_worktree,
        allowed_paths=["src/**"],
        verification_cmd=f"{sys.executable} -c pass",
    )
    (temp_worktree / "src" / "app.py").write_text("def run():\n    return 10\n", encoding="utf-8")

    # Verify passes in worktree.
    v_res = run_lcb("--repo", str(temp_worktree), "verify", "--", sys.executable, "-c", "pass")
    assert v_res.returncode == EXIT_OK

    # Guard passes immediately after verify.
    g_ok = run_lcb("--repo", str(temp_worktree), "guard", "--mode", "cli")
    assert g_ok.returncode == EXIT_OK
    g_ok_json = json.loads(g_ok.stdout)
    _validate_schema("guard_result.schema.json", g_ok_json)
    assert g_ok_json["verify_fresh"] is True

    # 1-byte post-verify edit invalidates tree_hash and fails guard.
    (temp_worktree / "src" / "app.py").write_text("def run():\n    return 11\n", encoding="utf-8")
    g_stale = run_lcb("--repo", str(temp_worktree), "guard", "--mode", "cli")
    assert g_stale.returncode == EXIT_POLICY_FAIL
    g_stale_json = json.loads(g_stale.stdout)
    _validate_schema("guard_result.schema.json", g_stale_json)
    assert g_stale_json["verify_fresh"] is False
    assert any(v["code"] == "stale_or_missing_verify_receipt" for v in g_stale_json["violations"])


def test_scope_lock_tests_wave_flow_bug2(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "wave-flow",
        files={
            "src/core.py": "def calc(x):\n    return x + 1\n",
            "tests/test_existing.py": "def test_ok():\n    assert True\n",
        },
    )
    # 1. Triage writes scope at C0 (base_ref = C0).
    triage_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/core.py",
        "--allowed-paths",
        "src/**",
        "--verification-cmd",
        f"{sys.executable} -c pass",
    )
    assert triage_res.returncode == EXIT_OK

    # 2. Write & commit characterization test at C1.
    char_test = repo / "tests" / "char_core.py"
    char_test.write_text("def test_char():\n    assert 1 == 1\n", encoding="utf-8")
    git_run(repo, "add", "tests/char_core.py")
    git_run(repo, "commit", "-m", "test: characterization pin")
    c1_sha = head_sha(repo)

    # 3. Pin locked_tests_base_ref via `scope lock-tests --tests ...`.
    lock_res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--tests", "tests/char_*.py")
    assert lock_res.returncode == EXIT_OK
    lock_json = json.loads(lock_res.stdout)
    assert lock_json["locked_tests_base_ref"] == c1_sha
    assert "tests/char_*.py" in lock_json["locked_test_paths"]

    # `scope show` displays updated scope.
    show_res = run_lcb("--repo", str(repo), "scope", "show")
    assert show_res.returncode == EXIT_OK
    assert json.loads(show_res.stdout)["scope"]["locked_tests_base_ref"] == c1_sha

    # 4. Refactor src/core.py, verify, and run guard -> MUST pass without flagging C1 commit!
    (repo / "src" / "core.py").write_text("def calc(x):\n    return x + 2\n", encoding="utf-8")
    assert run_lcb("--repo", str(repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    guard_ok = run_lcb("--repo", str(repo), "guard", "--mode", "cli")
    assert guard_ok.returncode == EXIT_OK, guard_ok.stdout

    # 5. Now edit the locked characterization test -> guard MUST fail with locked_test_modified!
    char_test.write_text("def test_char():\n    assert 2 == 2\n", encoding="utf-8")
    assert run_lcb("--repo", str(repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    guard_fail = run_lcb("--repo", str(repo), "guard", "--mode", "cli")
    assert guard_fail.returncode == EXIT_POLICY_FAIL
    codes = {v["code"] for v in json.loads(guard_fail.stdout)["violations"]}
    assert "locked_test_modified" in codes


def test_guard_enforces_stop_out_of_scope_symlink_and_11_nontest_cap(temp_repo: Path, run_lcb) -> None:
    # 1. stop_for_human blocks edits.
    _write_scope(temp_repo, allowed_paths=[], lane="stop_for_human")
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    stop_guard = run_lcb("--repo", str(temp_repo), "guard", "--no-require-verify")
    assert stop_guard.returncode == EXIT_POLICY_FAIL
    assert {v["code"] for v in json.loads(stop_guard.stdout)["violations"]} >= {"stop_for_human", "out_of_scope"}

    # 2. 10 non-test files + 2 test files -> allowed; 11th non-test file -> blocked!
    _write_scope(temp_repo, allowed_paths=["src/**", "tests/**"], lane="wave", max_nontest_files=10)
    for idx in range(9):  # src/app.py is already 1 -> total 10 non-test files.
        (temp_repo / "src" / f"mod_{idx}.py").write_text(f"VAL = {idx}\n", encoding="utf-8")
    (temp_repo / "tests").mkdir(exist_ok=True)
    (temp_repo / "tests" / "test_a.py").write_text("assert True\n", encoding="utf-8")
    (temp_repo / "tests" / "test_b.py").write_text("assert True\n", encoding="utf-8")

    ok_10 = run_lcb("--repo", str(temp_repo), "guard", "--no-require-verify")
    assert ok_10.returncode == EXIT_OK
    ok_10_json = json.loads(ok_10.stdout)
    assert ok_10_json["nontest_count"] == 10
    assert ok_10_json["test_count"] == 2

    # Add 11th non-test file -> fails cap.
    (temp_repo / "src" / "mod_10.py").write_text("VAL = 10\n", encoding="utf-8")
    fail_11 = run_lcb("--repo", str(temp_repo), "guard", "--no-require-verify")
    assert fail_11.returncode == EXIT_POLICY_FAIL
    assert any(v["code"] == "nontest_file_cap_exceeded" for v in json.loads(fail_11.stdout)["violations"])

    # 3. Symlink inside allowed_paths pointing outside allowed_paths fails.
    (temp_repo / "src" / "mod_10.py").unlink()
    (temp_repo / "secret.txt").write_text("secret\n", encoding="utf-8")
    git_run(temp_repo, "add", "secret.txt")
    git_run(temp_repo, "commit", "-m", "add secret")
    _write_scope(temp_repo, allowed_paths=["src/**"], lane="wave")
    (temp_repo / "src" / "link_to_secret.txt").symlink_to(temp_repo / "secret.txt")
    sym_fail = run_lcb("--repo", str(temp_repo), "guard", "--no-require-verify")
    assert sym_fail.returncode == EXIT_POLICY_FAIL
    assert any(v["code"] == "out_of_scope" for v in json.loads(sym_fail.stdout)["violations"])


def test_real_git_hook_pre_commit_pre_push_and_ci(temp_repo: Path, clean_home: Path, run_lcb) -> None:
    hook_src = REPO_ROOT / "adapters" / "git-hooks" / "pre-commit"
    hook_dst = temp_repo / ".git" / "hooks" / "pre-commit"
    shutil.copy2(hook_src, hook_dst)
    hook_dst.chmod(hook_dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    env = os.environ.copy()
    env["HOME"] = str(clean_home)
    env["LCB_ROOT"] = str(REPO_ROOT)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)

    # 1. Without .lcb/scope.json: real `git commit` passes (no-op exit 0).
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(temp_repo), "add", "src/app.py"], env=env, check=True)
    commit_noop = subprocess.run(
        ["git", "-C", str(temp_repo), "commit", "-m", "no scope noop"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert commit_noop.returncode == 0, commit_noop.stderr

    # 2. Without .lcb/scope.json + LCB_REQUIRE_SCOPE=1 -> guard exits 2 (missing_scope).
    req_env = {**env, "LCB_REQUIRE_SCOPE": "1"}
    req_res = run_lcb("--repo", str(temp_repo), "guard", "--mode", "pre-commit", env=req_env)
    assert req_res.returncode == EXIT_CLI_ERROR

    # 3. With .lcb/scope.json: out-of-scope or unverified commit is aborted by real .git/hooks/pre-commit!
    # P11.U1 (D1): without verification_cmd an active scope refuses a receipt that ran no test.
    _write_scope(temp_repo, allowed_paths=["src/**"], lane="direct", verification_cmd=f"{sys.executable} -c pass")
    (temp_repo / "README.md").write_text("# out of scope\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(temp_repo), "add", "README.md"], env=env, check=True)
    aborted = subprocess.run(
        ["git", "-C", str(temp_repo), "commit", "-m", "should abort"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert aborted.returncode != 0
    assert "out_of_scope" in (aborted.stdout + aborted.stderr)

    # Revert out-of-scope edit, make in-scope edit, verify, then real `git commit` passes!
    subprocess.run(["git", "-C", str(temp_repo), "reset", "HEAD", "README.md"], env=env, check=True)
    subprocess.run(["git", "-C", str(temp_repo), "checkout", "--", "README.md"], env=env, check=True)
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 3\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(temp_repo), "add", "src/app.py"], env=env, check=True)

    # Without verify receipt, commit still aborts.
    unverified_commit = subprocess.run(
        ["git", "-C", str(temp_repo), "commit", "-m", "unverified"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert unverified_commit.returncode != 0
    assert "stale_or_missing_verify_receipt" in (unverified_commit.stdout + unverified_commit.stderr)

    assert run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    verified_commit = subprocess.run(
        ["git", "-C", str(temp_repo), "commit", "-m", "verified commit"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_commit.returncode == 0, verified_commit.stdout + verified_commit.stderr

    # 4. pre-push fails when working tree is dirty, passes when clean & verified.
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 4\n", encoding="utf-8")
    push_dirty = run_lcb("--repo", str(temp_repo), "guard", "--mode", "pre-push", "--no-require-verify")
    assert push_dirty.returncode == EXIT_POLICY_FAIL
    assert any(v["code"] == "dirty_working_tree" for v in json.loads(push_dirty.stdout)["violations"])

    git_run(temp_repo, "checkout", "--", "src/app.py")
    assert run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    push_clean = run_lcb("--repo", str(temp_repo), "guard", "--mode", "pre-push")
    assert push_clean.returncode == EXIT_OK

    # 5. CI mode without scope passes <=10 files.
    (temp_repo / ".lcb" / "scope.json").unlink()
    ci_ok = run_lcb("--repo", str(temp_repo), "guard", "--mode", "ci")
    assert ci_ok.returncode == EXIT_OK


def test_hook_pretool_and_hook_stop(temp_repo: Path, run_lcb) -> None:
    # 1. Without .lcb/scope.json: pretool & stop both allow cleanly (never {}).
    no_scope_pre = run_lcb(
        "guard",
        "--mode",
        "hook-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": "write_file", "args": {"Path": "README.md"}}}),
    )
    assert no_scope_pre.returncode == EXIT_OK
    assert json.loads(no_scope_pre.stdout) == {"decision": "allow"}

    no_scope_stop = run_lcb(
        "guard",
        "--mode",
        "hook-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": False}),
    )
    assert no_scope_stop.returncode == EXIT_OK
    assert json.loads(no_scope_stop.stdout) == {"decision": "allow"}

    # 2. With active scope.json: test all write tools, path keys, cap, and run_command blocks.
    _write_scope(
        temp_repo,
        allowed_paths=["src/**", "tests/**"],
        locked_test_paths=["tests/char_*.py"],
        max_nontest_files=10,
        lane="wave",
        verification_cmd=f"{sys.executable} -c pass",  # P11.U1 (D1): the receipt below runs no test
    )

    # All 7 write tools & path key variants.
    allowed_cases = [
        ("write_file", {"Path": "src/app.py"}),
        ("edit_file", {"path": "src/app.py"}),
        ("write_to_file", {"TargetFile": "src/app.py"}),
        ("replace_file_content", {"target_file": "src/app.py"}),
        ("multi_replace_file_content", {"TargetFile": "src/app.py"}),
        ("sed_file", {"file_path": "src/app.py"}),
        ("notebook_edit", {"Path": "src/app.py"}),
    ]
    for tool_name, args_obj in allowed_cases:
        res = run_lcb(
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": tool_name, "args": args_obj}}),
        )
        assert res.returncode == EXIT_OK
        assert json.loads(res.stdout) == {"decision": "allow"}, tool_name

    denied_write_cases = [
        ("write_file", {"Path": "README.md"}),  # out of scope
        ("write_to_file", {"TargetFile": "tests/char_pinned.py"}),  # locked test
        ("edit_file", {"Path": ".lcb/verify_receipt.json"}),  # .lcb tampering
        ("sed_file", {"file_path": "../escape.py"}),  # traversal
    ]
    for tool_name, args_obj in denied_write_cases:
        res = run_lcb(
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": tool_name, "args": args_obj}}),
        )
        assert res.returncode == EXIT_OK
        out = json.loads(res.stdout)
        assert out["decision"] == "deny" and out.get("reason")

    # 11th non-test file write denied by hook-pretool.
    for idx in range(10):
        (temp_repo / "src" / f"f_{idx}.py").write_text("x=1\n", encoding="utf-8")
    cap_deny = run_lcb(
        "guard",
        "--mode",
        "hook-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": "write_file", "args": {"Path": "src/f_10.py"}}}),
    )
    assert json.loads(cap_deny.stdout)["decision"] == "deny"

    # Clean up extra files so cap doesn't mask run_command tests.
    for idx in range(10):
        (temp_repo / "src" / f"f_{idx}.py").unlink()

    allowed_cmds = [
        "pytest -v",
        "git status",
        "sed -n '1,5p' tests/char_pinned.py",
        "pytest > /dev/null 2>&1",
        "python3 scripts/lcb.py verify -- pytest",
    ]
    for cmd in allowed_cmds:
        res = run_lcb(
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}),
        )
        assert json.loads(res.stdout) == {"decision": "allow"}, cmd

    denied_cmds = [
        "git commit --no-verify -m x",
        "git commit -n -m x",
        "git push --force origin main",
        "git push origin +main",
        "echo '{}' > .lcb/verify_receipt.json",
        "rm -rf .lcb",
        "tee tests/char_pinned.py < /dev/null",
        "sed -i 's/a/b/' README.md",
        "mv src/app.py README.md",
        "cp src/app.py tests/char_pinned.py",
        "rm tests/char_pinned.py",
        "git checkout -- tests/char_pinned.py",
        "python3 -c \"open('.lcb/scope.json', 'w').write('{}')\"",
    ]
    for cmd in denied_cmds:
        res = run_lcb(
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}),
        )
        assert res.returncode == EXIT_OK
        assert json.loads(res.stdout)["decision"] == "deny", cmd

    # Subdirectory cwd relative path resolution in hook-pretool.
    sub_allow = run_lcb(
        "guard",
        "--mode",
        "hook-pretool",
        stdin=json.dumps({"cwd": str(temp_repo / "src"), "toolCall": {"name": "edit_file", "args": {"Path": "app.py"}}}),
    )
    assert json.loads(sub_allow.stdout) == {"decision": "allow"}

    sub_deny = run_lcb(
        "guard",
        "--mode",
        "hook-pretool",
        stdin=json.dumps(
            {"cwd": str(temp_repo / "src"), "toolCall": {"name": "edit_file", "args": {"Path": "../tests/char_pinned.py"}}}
        ),
    )
    assert json.loads(sub_deny.stdout)["decision"] == "deny"

    # 3. hook-stop: unverified edit -> {"decision": "continue", "reason": ...}; continuationActive=True -> allow; verified -> allow.
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 99\n", encoding="utf-8")
    stop_continue = run_lcb(
        "guard",
        "--mode",
        "hook-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": False}),
    )
    assert stop_continue.returncode == EXIT_OK
    stop_json = json.loads(stop_continue.stdout)
    assert stop_json["decision"] == "continue" and "reason" in stop_json

    stop_cont_active = run_lcb(
        "guard",
        "--mode",
        "hook-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": True}),
    )
    assert json.loads(stop_cont_active.stdout) == {"decision": "allow"}

    assert run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    stop_allow = run_lcb(
        "guard",
        "--mode",
        "hook-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": False}),
    )
    assert json.loads(stop_allow.stdout) == {"decision": "allow"}


def test_adapters_present_valid_and_executable() -> None:
    for hook_name in ("pre-commit", "pre-push"):
        hook_path = REPO_ROOT / "adapters" / "git-hooks" / hook_name
        assert hook_path.is_file()
        assert os.access(hook_path, os.X_OK), f"{hook_path} must be executable"
        syntax_chk = subprocess.run(["sh", "-n", str(hook_path)], capture_output=True, text=True, check=False)
        assert syntax_chk.returncode == 0, syntax_chk.stderr

    hooks_json_path = REPO_ROOT / "adapters" / "antigravity" / "hooks.json"
    hooks_data = json.loads(hooks_json_path.read_text(encoding="utf-8"))
    assert "lcb-guard" in hooks_data
    pre = hooks_data["lcb-guard"]["PreToolUse"][0]
    for tool in (
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "sed_file",
        "notebook_edit",
        "run_command",
    ):
        assert tool in pre["matcher"]
    assert "$PLUGIN_ROOT" not in pre["hooks"][0]["command"]
    assert "./scripts/lcb.py guard --mode hook-pretool" in pre["hooks"][0]["command"]
    assert "$PLUGIN_ROOT" not in hooks_data["lcb-guard"]["Stop"][0]["command"]
    assert "./scripts/lcb.py guard --mode hook-stop" in hooks_data["lcb-guard"]["Stop"][0]["command"]

    # Validate staged hooks.json with agy plugin validate --strict if agy is installed.
    agy_bin = shutil.which("agy")
    if agy_bin:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            pkg_dir = Path(tmpdir)
            shutil.copy2(REPO_ROOT / "plugin.json", pkg_dir / "plugin.json")
            shutil.copytree(REPO_ROOT / "scripts", pkg_dir / "scripts")
            shutil.copy2(hooks_json_path, pkg_dir / "hooks.json")
            env = os.environ.copy()
            env["HOME"] = str(pkg_dir / "home")
            (pkg_dir / "home").mkdir()
            val_res = subprocess.run(
                [agy_bin, "plugin", "validate", str(pkg_dir), "--strict", "--json"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert val_res.returncode == 0, val_res.stdout + val_res.stderr

    gh_yml = REPO_ROOT / "adapters" / "github-actions" / "lcb-guard.yml"
    assert gh_yml.is_file()
    yml_text = gh_yml.read_text(encoding="utf-8")
    assert "guard --mode ci" in yml_text


_ZCODE_O5R_ALLOWED_KEYS = frozenset(
    {
        "continue",
        "stopReason",
        "suppressOutput",
        "systemMessage",
        "decision",
        "reason",
        "hookSpecificOutput",
    }
)
_ZCODE_JBS_ALLOWED_KEYS = frozenset(
    {
        "hookEventName",
        "permissionDecision",
        "permissionDecisionReason",
        "updatedInput",
    }
)


def _assert_zcode_pretool_allow(res: subprocess.CompletedProcess[str], label: str = "") -> dict[str, Any]:
    assert res.returncode == EXIT_OK, f"{label}: {res.stdout} {res.stderr}"
    out = json.loads(res.stdout)
    assert set(out.keys()) <= _ZCODE_O5R_ALLOWED_KEYS, f"{label}: {out}"
    assert "decision" not in out, f"{label}: unexpected decision key in PreToolUse allow: {out}"
    assert out == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
        }
    }, f"{label}: {out}"
    assert set(out["hookSpecificOutput"].keys()) <= _ZCODE_JBS_ALLOWED_KEYS
    return out


def _assert_zcode_pretool_deny(res: subprocess.CompletedProcess[str], label: str = "") -> dict[str, Any]:
    assert res.returncode == EXIT_OK, f"{label}: {res.stdout} {res.stderr}"
    out = json.loads(res.stdout)
    assert set(out.keys()) == {"continue", "reason", "hookSpecificOutput"}, f"{label}: {out}"
    assert set(out.keys()) <= _ZCODE_O5R_ALLOWED_KEYS, f"{label}: {out}"
    assert "decision" not in out, f"{label}: unexpected decision key in PreToolUse deny: {out}"
    assert out["continue"] is False, f"{label}: {out}"
    assert isinstance(out["reason"], str) and out["reason"], f"{label}: {out}"
    hso = out["hookSpecificOutput"]
    assert isinstance(hso, dict)
    assert set(hso.keys()) == {"hookEventName", "permissionDecision", "permissionDecisionReason"}, f"{label}: {hso}"
    assert set(hso.keys()) <= _ZCODE_JBS_ALLOWED_KEYS
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "deny"
    assert hso["permissionDecisionReason"] == out["reason"]
    return out


def _assert_zcode_stop_allow(res: subprocess.CompletedProcess[str], label: str = "") -> dict[str, Any]:
    assert res.returncode == EXIT_OK, f"{label}: {res.stdout} {res.stderr}"
    out = json.loads(res.stdout)
    assert out == {}, f"{label}: expected empty object, got {out}"
    return out


def _assert_zcode_stop_block(res: subprocess.CompletedProcess[str], label: str = "") -> dict[str, Any]:
    assert res.returncode == EXIT_OK, f"{label}: {res.stdout} {res.stderr}"
    out = json.loads(res.stdout)
    assert set(out.keys()) == {"decision", "reason"}, f"{label}: {out}"
    assert set(out.keys()) <= _ZCODE_O5R_ALLOWED_KEYS, f"{label}: {out}"
    assert out["decision"] == "block", f"{label}: {out}"
    assert isinstance(out["reason"], str) and out["reason"], f"{label}: {out}"
    return out


def test_hook_zcode_pretool_write_edit_notebook_and_errors(temp_repo: Path, run_lcb) -> None:
    # 1. No scope -> allow cleanly with strict ZCode PreToolUse allow payload.
    no_scope = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps(
            {
                "cwd": str(temp_repo),
                "hook_event_name": "PreToolUse",
                "session_id": "sess-1",
                "tool_name": "Write",
                "tool_input": {"file_path": "README.md"},
            }
        ),
    )
    _assert_zcode_pretool_allow(no_scope, "no_scope")

    # 2. Malformed stdin JSON -> exit 0 + strict ZCode deny payload.
    bad_json = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin="{not-valid-json",
    )
    _assert_zcode_pretool_deny(bad_json, "malformed_json")

    # 3. Invalid scope.json -> exit 0 + strict ZCode deny payload.
    scope_path = temp_repo / ".lcb" / "scope.json"
    scope_path.parent.mkdir(parents=True, exist_ok=True)
    scope_path.write_text("{broken json", encoding="utf-8")
    invalid_scope = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "src/app.py"}}),
    )
    _assert_zcode_pretool_deny(invalid_scope, "invalid_scope")

    # 4. Active scope: Write / Edit / NotebookEdit allowed variants & read-only tools.
    _write_scope(
        temp_repo,
        allowed_paths=["src/**", "tests/**", "notebooks/**"],
        locked_test_paths=["tests/char_*.py"],
        max_nontest_files=10,
        lane="wave",
    )

    allowed_payloads = [
        ("Write_file_path", {"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "src/app.py"}}),
        ("Edit_path", {"cwd": str(temp_repo), "toolName": "Edit", "toolInput": {"path": "src/app.py"}}),
        ("Edit_TargetFile", {"cwd": str(temp_repo), "tool_name": "Edit", "tool_input": {"TargetFile": "src/app.py"}}),
        ("Write_target_file", {"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"target_file": "src/app.py"}}),
        ("Write_Path", {"cwd": str(temp_repo), "toolCall": {"name": "Write", "args": {"Path": "src/app.py"}}}),
        (
            "NotebookEdit_notebook_path",
            {
                "cwd": str(temp_repo),
                "tool_name": "NotebookEdit",
                "tool_input": {"notebook_path": "notebooks/demo.ipynb"},
            },
        ),
        ("Read_allowed", {"cwd": str(temp_repo), "tool_name": "Read", "tool_input": {"file_path": "README.md"}}),
    ]
    for label, payload in allowed_payloads:
        res = run_lcb("guard", "--mode", "hook-zcode-pretool", stdin=json.dumps(payload))
        _assert_zcode_pretool_allow(res, label)

    # Denied writes: out-of-scope, locked test, .lcb/, traversal, missing path.
    denied_payloads = [
        ("out_of_scope_Write", {"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "README.md"}}),
        ("out_of_scope_NotebookEdit", {"cwd": str(temp_repo), "tool_name": "NotebookEdit", "tool_input": {"notebook_path": "other/nb.ipynb"}}),
        ("locked_test_Edit", {"cwd": str(temp_repo), "tool_name": "Edit", "tool_input": {"file_path": "tests/char_pinned.py"}}),
        ("lcb_state_Write", {"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": ".lcb/verify_receipt.json"}}),
        ("traversal_Edit", {"cwd": str(temp_repo), "tool_name": "Edit", "tool_input": {"file_path": "../escape.py"}}),
        ("missing_path_Write", {"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {}}),
    ]
    for label, payload in denied_payloads:
        res = run_lcb("guard", "--mode", "hook-zcode-pretool", stdin=json.dumps(payload))
        _assert_zcode_pretool_deny(res, label)

    # Subdirectory cwd relative path resolution.
    sub_allow = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo / "src"), "tool_name": "Edit", "tool_input": {"file_path": "app.py"}}),
    )
    _assert_zcode_pretool_allow(sub_allow, "subdir_allow")

    sub_deny = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps(
            {
                "cwd": str(temp_repo / "src"),
                "tool_name": "Edit",
                "tool_input": {"file_path": "../tests/char_pinned.py"},
            }
        ),
    )
    _assert_zcode_pretool_deny(sub_deny, "subdir_deny_locked_test")

    # Non-test file cap enforcement (11th non-test file denied, test file still allowed).
    for idx in range(10):
        (temp_repo / "src" / f"z_{idx}.py").write_text("x = 1\n", encoding="utf-8")
    cap_deny = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "src/z_10.py"}}),
    )
    _assert_zcode_pretool_deny(cap_deny, "nontest_cap_deny")

    test_file_ok = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "tests/test_extra.py"}}),
    )
    _assert_zcode_pretool_allow(test_file_ok, "test_file_under_nontest_cap")

    for idx in range(10):
        (temp_repo / "src" / f"z_{idx}.py").unlink()

    # stop_for_human blocks all writes.
    _write_scope(temp_repo, allowed_paths=["src/**"], lane="stop_for_human")
    stop_human = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "src/app.py"}}),
    )
    _assert_zcode_pretool_deny(stop_human, "stop_for_human")




def _write_legacy_scope(temp_repo: Path, content: str) -> Path:
    scope_path = temp_repo / ".lcb" / "scope.json"
    scope_path.parent.mkdir(parents=True, exist_ok=True)
    scope_path.write_text(content, encoding="utf-8")
    return scope_path


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        ("{not json", "malformed JSON at"),
        ("\n", "malformed JSON at"),
        ("[1, 2]", "expected a JSON object at"),
        ('"a string"', "expected a JSON object at"),
    ],
)
def test_malformed_legacy_scope_json_is_reported_accurately(
    temp_repo: Path, run_lcb, content: str, fragment: str
) -> None:
    """CU-20/L157: a legacy `.lcb/scope.json` that does not parse (or parses to a non-object) used to be
    reported as 'missing required keys'; the refusal and its exit code stay, the message names the JSON
    problem and the path (the 'Invalid scope.json' prefix is the hooks' pinned reason shape)."""
    scope_path = _write_legacy_scope(temp_repo, content)
    res = run_lcb("--repo", str(temp_repo), "guard", "--mode", "cli")
    assert res.returncode == EXIT_CLI_ERROR, (res.returncode, res.stdout, res.stderr)
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_scope" and out["ok"] is False, out
    assert "Invalid scope.json" in out["error"] and fragment in out["error"], out["error"]
    assert str(scope_path) in out["error"], out["error"]
    assert "missing required keys" not in out["error"], out["error"]

    hook = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Write", "tool_input": {"file_path": "src/app.py"}}),
    )
    payload = _assert_zcode_pretool_deny(hook, "malformed scope")
    assert "Invalid scope.json" in payload["reason"] and fragment in payload["reason"], payload["reason"]

    shown = run_lcb("--repo", str(temp_repo), "scope", "show")
    assert shown.returncode == EXIT_CLI_ERROR, (shown.returncode, shown.stdout)
    assert fragment in json.loads(shown.stdout)["error"], shown.stdout


def test_legacy_scope_json_missing_keys_keeps_the_schema_message(temp_repo: Path, run_lcb) -> None:
    """A scope that parses as an object but lacks keys keeps its accurate schema refusal."""
    _write_legacy_scope(temp_repo, "{}")
    res = run_lcb("--repo", str(temp_repo), "guard", "--mode", "cli")
    assert res.returncode == EXIT_CLI_ERROR, (res.returncode, res.stdout)
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_scope" and "missing required keys" in out["error"], out


def test_hook_zcode_pretool_apply_patch_and_bash(temp_repo: Path, run_lcb) -> None:
    _write_scope(
        temp_repo,
        allowed_paths=["src/**", "tests/**"],
        locked_test_paths=["tests/char_*.py"],
        max_nontest_files=2,
        lane="wave",
    )

    # 1. ApplyPatch with *** Update/Add/Delete File: and *** Move to: (in-scope, within cap).
    patch_ok = (
        "*** Begin Patch\n"
        "*** Update File: src/app.py\n"
        "*** Move to: src/app_v2.py\n"
        "@@\n-return 1\n+return 2\n"
        "*** Add File: tests/test_new.py\n"
        "+def test_new(): pass\n"
        "*** End Patch\n"
    )
    res_patch_ok = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"patch": patch_ok}}),
    )
    _assert_zcode_pretool_allow(res_patch_ok, "apply_patch_ok")

    # ApplyPatch Move to out-of-scope denied.
    patch_move_oos = (
        "*** Begin Patch\n"
        "*** Update File: src/app.py\n"
        "*** Move to: README.md\n"
        "*** End Patch\n"
    )
    res_move_oos = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"input": patch_move_oos}}),
    )
    _assert_zcode_pretool_deny(res_move_oos, "apply_patch_move_oos")

    # ApplyPatch Delete File on locked test denied.
    patch_del_locked = (
        "*** Begin Patch\n"
        "*** Update File: src/app.py\n"
        "*** Delete File: tests/char_pinned.py\n"
        "*** End Patch\n"
    )
    res_del_locked = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"patch_text": patch_del_locked}}),
    )
    _assert_zcode_pretool_deny(res_del_locked, "apply_patch_locked_test")

    # ApplyPatch unified diff (--- /dev/null, +++ b/..., --- a/..., plain ---/+++).
    udiff_ok = (
        "--- /dev/null\n"
        "+++ b/src/new_mod.py\n"
        "@@ -0,0 +1 @@\n+x = 1\n"
        "--- a/src/app.py\t2026-11-28\n"
        "+++ b/src/app.py\t2026-11-28\n"
        "@@ -1 +1 @@\n-a\n+b\n"
    )
    res_udiff_ok = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "apply_patch", "tool_input": {"diff": udiff_ok}}),
    )
    _assert_zcode_pretool_allow(res_udiff_ok, "apply_patch_udiff_ok")

    udiff_oos = "--- README.md\n+++ README.md\n@@ -1 +1 @@\n-old\n+new\n"
    res_udiff_oos = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"raw_patch": udiff_oos}}),
    )
    _assert_zcode_pretool_deny(res_udiff_oos, "apply_patch_udiff_oos")

    # ApplyPatch operation.path and operations[*].path.
    res_op_ok = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps(
            {
                "cwd": str(temp_repo),
                "tool_name": "ApplyPatch",
                "tool_input": {"operation": {"type": "update_file", "path": "src/app.py"}},
            }
        ),
    )
    _assert_zcode_pretool_allow(res_op_ok, "apply_patch_operation_path_ok")

    res_op_deny = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps(
            {
                "cwd": str(temp_repo),
                "tool_name": "ApplyPatch",
                "tool_input": {"operation": {"type": "update_file", "path": "README.md"}},
            }
        ),
    )
    _assert_zcode_pretool_deny(res_op_deny, "apply_patch_operation_path_deny")

    # Cumulative multi-file cap exceeded in a SINGLE ApplyPatch (max_nontest_files=2, 3 non-test files -> deny).
    patch_cap_exceed = (
        "*** Begin Patch\n"
        "*** Add File: src/m1.py\n+a = 1\n"
        "*** Add File: src/m2.py\n+b = 2\n"
        "*** Add File: src/m3.py\n+c = 3\n"
        "*** End Patch\n"
    )
    res_cap_exceed = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"patch": patch_cap_exceed}}),
    )
    out_cap = _assert_zcode_pretool_deny(res_cap_exceed, "apply_patch_multifile_cap_exceed")
    assert "cap 2" in out_cap["reason"]

    # operations[*] cumulative multi-file cap exceeded.
    res_ops_cap = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-pretool",
        stdin=json.dumps(
            {
                "cwd": str(temp_repo),
                "tool_name": "ApplyPatch",
                "tool_input": {
                    "operations": [
                        {"path": "src/m1.py"},
                        {"path": "src/m2.py"},
                        {"path": "src/m3.py"},
                    ]
                },
            }
        ),
    )
    _assert_zcode_pretool_deny(res_ops_cap, "apply_patch_operations_cap_exceed")

    # Empty / unparseable ApplyPatch fails closed (deny).
    for label, tool_in in [
        ("empty_dict", {}),
        ("empty_patch_text", {"patch": "*** Begin Patch\n*** End Patch\n"}),
        ("only_dev_null", {"diff": "--- /dev/null\n+++ /dev/null\n"}),
    ]:
        res_empty = run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": tool_in}),
        )
        _assert_zcode_pretool_deny(res_empty, f"apply_patch_fail_closed_{label}")

    # 2. Bash tool checks (safe allow vs denied commands).
    for cmd in (
        "pytest -v",
        "git status",
        "sed -n '1,5p' tests/char_pinned.py",
        "pytest > /dev/null 2>&1",
    ):
        res = run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Bash", "tool_input": {"command": cmd}}),
        )
        _assert_zcode_pretool_allow(res, f"bash_allow:{cmd}")

    for key, cmd in (
        ("command", "git commit --no-verify -m x"),
        ("command", "rm -rf .lcb"),
        ("CommandLine", "sed -i 's/a/b/' README.md"),
        ("cmd", "git checkout -- tests/char_pinned.py"),
    ):
        res = run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Bash", "tool_input": {key: cmd}}),
        )
        _assert_zcode_pretool_deny(res, f"bash_deny:{cmd}")


def test_hook_zcode_stop(temp_repo: Path, run_lcb) -> None:
    # 1. No scope -> {}.
    no_scope = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "hook_event_name": "Stop", "stop_hook_active": False}),
    )
    _assert_zcode_stop_allow(no_scope, "zcode_stop_no_scope")

    # 2. Active scope + unverified edit -> {"decision": "block", "reason": ...}.
    _write_scope(
        temp_repo,
        allowed_paths=["src/**"],
        lane="wave",
        verification_cmd=f"{sys.executable} -c pass",
    )
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 42\n", encoding="utf-8")

    blocked = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "stop_hook_active": False}),
    )
    blocked_out = _assert_zcode_stop_block(blocked, "zcode_stop_unverified")
    assert "stale_or_missing_verify_receipt" in blocked_out["reason"]

    # 3. Loop guard: stop_hook_active=True and stopHookActive=True -> {}.
    loop_snake = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "stop_hook_active": True}),
    )
    _assert_zcode_stop_allow(loop_snake, "zcode_stop_hook_active_snake")

    loop_camel = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "stopHookActive": True}),
    )
    _assert_zcode_stop_allow(loop_camel, "zcode_stop_hook_active_camel")

    # 4. After fresh verify -> {}.
    assert run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    verified_stop = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "stop_hook_active": False}),
    )
    _assert_zcode_stop_allow(verified_stop, "zcode_stop_verified")

    # 5. LcbError (invalid scope.json) -> {"decision": "block", "reason": ...}.
    (temp_repo / ".lcb" / "scope.json").write_text("{corrupt", encoding="utf-8")
    corrupt_stop = run_lcb(
        "guard",
        "--mode",
        "hook-zcode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "stop_hook_active": False}),
    )
    _assert_zcode_stop_block(corrupt_stop, "zcode_stop_corrupt_scope")


def test_redteam_hook_pretool_and_stop_hardening(temp_repo: Path, run_lcb, tmp_path: Path) -> None:
    (temp_repo / "packages" / "other" / "src").mkdir(parents=True, exist_ok=True)
    (temp_repo / "packages" / "other" / "src" / "app.py").write_text("y = 1\n", encoding="utf-8")
    (temp_repo / "tests").mkdir(parents=True, exist_ok=True)
    (temp_repo / "tests" / "char_pinned.py").write_text("assert True\n", encoding="utf-8")
    (temp_repo / "tests" / "test_unlocked_1.py").write_text("assert True\n", encoding="utf-8")
    for idx in range(3):
        (temp_repo / "src" / f"bulk_{idx}.py").write_text("z = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(temp_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(temp_repo), "commit", "-m", "seed redteam fixtures"], check=True)

    # Without active scope: empty stdin fails open (allow).
    no_scope_empty_ag = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-pretool", stdin="")
    assert json.loads(no_scope_empty_ag.stdout) == {"decision": "allow"}
    no_scope_empty_zc = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-zcode-pretool", stdin="")
    _assert_zcode_pretool_allow(no_scope_empty_zc, "no_scope_empty_stdin")

    _write_scope(
        temp_repo,
        allowed_paths=["src/**", "tests/**"],
        locked_test_paths=["tests/char_pinned.py"],
        max_nontest_files=2,
        lane="wave",
    )

    def assert_both_pretool_denied(cmd: str) -> None:
        ag = run_lcb(
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}),
        )
        assert json.loads(ag.stdout)["decision"] == "deny", f"hook-pretool failed to deny: {cmd}"
        zc = run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Bash", "tool_input": {"command": cmd}}),
        )
        _assert_zcode_pretool_deny(zc, f"zcode_deny:{cmd}")

    def assert_both_pretool_allowed(cmd: str) -> None:
        ag = run_lcb(
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}),
        )
        assert json.loads(ag.stdout) == {"decision": "allow"}, f"hook-pretool unexpectedly denied: {cmd}"
        zc = run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Bash", "tool_input": {"command": cmd}}),
        )
        _assert_zcode_pretool_allow(zc, f"zcode_allow:{cmd}")

    # 1. Git global flags (-C / -c / --no-pager / core.hooksPath).
    for cmd in (
        "git -C . commit --no-verify -m bypass",
        "git --no-pager commit -n -m bypass",
        "git -c core.hooksPath=/dev/null commit -m bypass",
        "git -ccore.hooksPath=/dev/null commit -m bypass",
        "git config core.hooksPath /dev/null",
        "git config --local core.hooksPath /tmp/empty",
        "git -C tests checkout -- char_pinned.py",
    ):
        assert_both_pretool_denied(cmd)

    for cmd in (
        "git -C . status",
        "git -C . commit -m ok",
    ):
        assert_both_pretool_allowed(cmd)

    # 2. Compound cd / pushd / popd cwd tracking.
    assert_both_pretool_denied("cd packages/other && echo x > src/app.py")
    assert_both_pretool_denied("cd - && echo x > src/app.py")
    assert_both_pretool_denied('cd "$DIR" && rm src/app.py')
    assert_both_pretool_denied("pushd packages/other && echo x > src/app.py")
    assert_both_pretool_allowed("cd src && echo x > app.py")
    assert_both_pretool_allowed("cd /tmp && echo x > lcb-safe-out.txt")

    # 3. Shell glob expansion for locked tests & cumulative cap.
    assert_both_pretool_denied("rm tests/char_*.py")
    assert_both_pretool_denied("rm src/bulk_*.py")
    assert_both_pretool_allowed("rm tests/test_unlocked_*.py")

    # 4. Cumulative prospective_nontest cap in a single Bash invocation.
    assert_both_pretool_denied("touch src/a.py src/b.py src/c.py")
    assert_both_pretool_allowed("touch src/a.py src/b.py")

    # 5. git apply / git am / shell patch fail-closed (allow dry-run / check).
    assert_both_pretool_denied("git apply /tmp/evil.patch")
    assert_both_pretool_denied("git am /tmp/evil.mbox")
    assert_both_pretool_denied("patch -p1 < /tmp/evil.diff")
    assert_both_pretool_allowed("git apply --check /tmp/evil.patch")
    assert_both_pretool_allowed("patch --dry-run -p1 < /tmp/evil.diff")

    # 6. Active scope: empty stdin and missing tool payload fail closed (deny).
    for payload in ("", json.dumps({"cwd": str(temp_repo)}), json.dumps({"cwd": str(temp_repo), "toolCall": {}})):
        res_ag = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-pretool", stdin=payload)
        assert json.loads(res_ag.stdout)["decision"] == "deny"
        res_zc = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
        _assert_zcode_pretool_deny(res_zc, f"active_scope_missing_tool:{payload!r}")

    # 7. Malformed stdin JSON on hook-stop and hook-zcode-stop fails closed.
    bad_ag_stop = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-stop", stdin="{bad")
    assert json.loads(bad_ag_stop.stdout)["decision"] == "continue"
    bad_zc_stop = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-zcode-stop", stdin="{bad")
    _assert_zcode_stop_block(bad_zc_stop, "malformed_zcode_stop")

    # Keep tmp_path fixture referenced cleanly.
    assert tmp_path.exists()


def test_hook_opencode_pretool_and_stop(temp_repo: Path, run_lcb) -> None:
    (temp_repo / "packages" / "other" / "src").mkdir(parents=True, exist_ok=True)
    (temp_repo / "packages" / "other" / "src" / "app.py").write_text("y = 1\n", encoding="utf-8")
    (temp_repo / "notebooks").mkdir(parents=True, exist_ok=True)
    (temp_repo / "tests").mkdir(parents=True, exist_ok=True)
    (temp_repo / "tests" / "char_pinned.py").write_text("assert True\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(temp_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(temp_repo), "commit", "-m", "seed opencode fixtures"], check=True)

    # 1. Without active scope -> allow & allow on stop.
    no_scope_pre = run_lcb(
        "guard",
        "--mode",
        "hook-opencode-pretool",
        stdin=json.dumps({"cwd": str(temp_repo), "tool": "write", "args": {"filePath": "README.md"}}),
    )
    assert no_scope_pre.returncode == EXIT_OK
    assert json.loads(no_scope_pre.stdout) == {"decision": "allow"}

    no_scope_stop = run_lcb(
        "guard",
        "--mode",
        "hook-opencode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": False}),
    )
    assert no_scope_stop.returncode == EXIT_OK
    assert json.loads(no_scope_stop.stdout) == {"decision": "allow"}

    # 2. Malformed stdin JSON -> deny (pretool) and block (stop).
    bad_pre = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-opencode-pretool", stdin="{bad")
    assert bad_pre.returncode == EXIT_OK
    assert json.loads(bad_pre.stdout)["decision"] == "deny"

    bad_stop = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-opencode-stop", stdin="{bad")
    assert bad_stop.returncode == EXIT_OK
    assert json.loads(bad_stop.stdout)["decision"] == "block"

    # 3. With active scope: missing tool fails closed; write/edit/apply_patch/multiedit/bash checked.
    _write_scope(
        temp_repo,
        allowed_paths=["src/**", "tests/**", "notebooks/**"],
        locked_test_paths=["tests/char_*.py"],
        max_nontest_files=2,
        lane="wave",
        verification_cmd=f"{sys.executable} -c pass",
    )

    for empty_payload in ("", json.dumps({"cwd": str(temp_repo)}), json.dumps({"cwd": str(temp_repo), "tool": ""})):
        res_empty = run_lcb("--repo", str(temp_repo), "guard", "--mode", "hook-opencode-pretool", stdin=empty_payload)
        assert res_empty.returncode == EXIT_OK
        assert json.loads(res_empty.stdout)["decision"] == "deny", empty_payload

    allowed_cases = [
        ("write", {"filePath": "src/app.py"}),
        ("edit", {"filePath": "src/app.py", "oldString": "1", "newString": "2"}),
        ("notebook_edit", {"notebook_path": "notebooks/demo.ipynb"}),
        ("read", {"filePath": "README.md"}),
        (
            "apply_patch",
            {
                "patchText": (
                    "*** Begin Patch\n"
                    "*** Update File: src/app.py\n"
                    "@@\n-x = 1\n+x = 2\n"
                    "*** Add File: tests/test_new.py\n"
                    "+def test_ok(): pass\n"
                    "*** End Patch\n"
                )
            },
        ),
        ("multiedit", {"edits": [{"filePath": "src/app.py"}, {"filePath": "src/second.py"}]}),
        ("bash", {"command": "echo hi > app.py", "workdir": "src"}),
        ("bash", {"command": "pytest -v"}),
    ]
    for tool_name, tool_args in allowed_cases:
        res = run_lcb(
            "guard",
            "--mode",
            "hook-opencode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool": tool_name, "args": tool_args}),
        )
        assert res.returncode == EXIT_OK
        assert json.loads(res.stdout) == {"decision": "allow"}, (tool_name, tool_args)

    denied_cases = [
        ("write_oos", "write", {"filePath": "README.md"}),
        ("edit_locked", "edit", {"filePath": "tests/char_pinned.py"}),
        ("write_lcb", "write", {"filePath": ".lcb/scope.json"}),
        ("write_missing_path", "write", {}),
        ("apply_patch_locked", "apply_patch", {"patchText": "*** Begin Patch\n*** Delete File: tests/char_pinned.py\n*** End Patch\n"}),
        (
            "apply_patch_cap_exceed",
            "apply_patch",
            {
                "patchText": (
                    "*** Begin Patch\n"
                    "*** Add File: src/m1.py\n"
                    "*** Add File: src/m2.py\n"
                    "*** Add File: src/m3.py\n"
                    "*** End Patch\n"
                )
            },
        ),
        ("apply_patch_empty", "apply_patch", {"patchText": ""}),
        (
            "multiedit_cap_exceed",
            "multiedit",
            {"edits": [{"filePath": "src/m1.py"}, {"filePath": "src/m2.py"}, {"filePath": "src/m3.py"}]},
        ),
        ("multiedit_locked", "multiedit", {"edits": [{"filePath": "src/m1.py"}, {"filePath": "tests/char_pinned.py"}]}),
        ("multiedit_empty", "multiedit", {"edits": []}),
        ("bash_oos_workdir", "bash", {"command": "echo x > src/app.py", "workdir": "packages/other"}),
        ("bash_git_no_verify", "bash", {"command": "git -C . commit --no-verify -m x"}),
    ]
    for label, tool_name, tool_args in denied_cases:
        res = run_lcb(
            "guard",
            "--mode",
            "hook-opencode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool": tool_name, "args": tool_args}),
        )
        assert res.returncode == EXIT_OK
        out = json.loads(res.stdout)
        assert out["decision"] == "deny" and out.get("reason"), (label, out)

    # 4. hook-opencode-stop: unverified edit -> block; continuationActive=True -> allow; verified -> allow.
    (temp_repo / "src" / "app.py").write_text("x = 99\n", encoding="utf-8")
    blocked_stop = run_lcb(
        "guard",
        "--mode",
        "hook-opencode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": False}),
    )
    blocked_out = json.loads(blocked_stop.stdout)
    assert blocked_out["decision"] == "block"
    assert "stale_or_missing_verify_receipt" in blocked_out["reason"]

    cont_stop = run_lcb(
        "guard",
        "--mode",
        "hook-opencode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": True}),
    )
    assert json.loads(cont_stop.stdout) == {"decision": "allow"}

    assert run_lcb("--repo", str(temp_repo), "verify", "--", sys.executable, "-c", "pass").returncode == EXIT_OK
    verified_stop = run_lcb(
        "guard",
        "--mode",
        "hook-opencode-stop",
        stdin=json.dumps({"cwd": str(temp_repo), "continuationActive": False}),
    )
    assert json.loads(verified_stop.stdout) == {"decision": "allow"}


def test_hook_pretool_external_harness_memory_allowlist_and_security(
    temp_repo: Path,
    clean_home: Path,
    run_lcb,
    tmp_path: Path,
) -> None:
    (temp_repo / "tests").mkdir(parents=True, exist_ok=True)
    (temp_repo / "tests" / "char_pinned.py").write_text("assert True\n", encoding="utf-8")
    git_run(temp_repo, "add", "tests/char_pinned.py")
    git_run(temp_repo, "commit", "-m", "seed pinned test")

    _write_scope(
        temp_repo,
        allowed_paths=["src/**"],
        locked_test_paths=["tests/char_pinned.py"],
        max_nontest_files=1,
        lane="wave",
    )
    base_env = {**os.environ, "HOME": str(clean_home)}

    def _run_hook(mode: str, payload: dict[str, Any], *, extra_env: dict[str, str] | None = None) -> dict[str, Any]:
        run_env = {**base_env, **(extra_env or {})}
        res = run_lcb("guard", "--mode", mode, stdin=json.dumps(payload), env=run_env)
        assert res.returncode == EXIT_OK, f"{mode}: {res.stdout} {res.stderr}"
        return json.loads(res.stdout)

    def _assert_all_file_hooks_allow(target: str, *, extra_env: dict[str, str] | None = None) -> None:
        ag = _run_hook(
            "hook-pretool",
            {"cwd": str(temp_repo), "toolCall": {"name": "write_file", "args": {"Path": target}}},
            extra_env=extra_env,
        )
        assert ag == {"decision": "allow"}, f"hook-pretool denied {target}: {ag}"

        for tool_name, tool_in in (
            ("Write", {"file_path": target}),
            ("Edit", {"file_path": target}),
            ("ApplyPatch", {"patch": f"*** Begin Patch\n*** Update File: {target}\n*** End Patch\n"}),
        ):
            zc = run_lcb(
                "guard",
                "--mode",
                "hook-zcode-pretool",
                stdin=json.dumps({"cwd": str(temp_repo), "tool_name": tool_name, "tool_input": tool_in}),
                env={**base_env, **(extra_env or {})},
            )
            _assert_zcode_pretool_allow(zc, f"zcode_{tool_name}:{target}")

        for tool_name, tool_args in (
            ("write", {"filePath": target}),
            ("edit", {"filePath": target}),
            ("multiedit", {"edits": [{"filePath": target}]}),
            ("apply_patch", {"patchText": f"*** Begin Patch\n*** Add File: {target}\n+ok\n*** End Patch\n"}),
        ):
            oc = _run_hook(
                "hook-opencode-pretool",
                {"cwd": str(temp_repo), "tool": tool_name, "args": tool_args},
                extra_env=extra_env,
            )
            assert oc == {"decision": "allow"}, f"opencode_{tool_name} denied {target}: {oc}"

    def _assert_all_file_hooks_deny(target: str, *, extra_env: dict[str, str] | None = None) -> None:
        ag = _run_hook(
            "hook-pretool",
            {"cwd": str(temp_repo), "toolCall": {"name": "write_file", "args": {"Path": target}}},
            extra_env=extra_env,
        )
        assert ag["decision"] == "deny" and ag.get("reason"), f"hook-pretool allowed {target}: {ag}"

        for tool_name, tool_in in (
            ("Write", {"file_path": target}),
            ("Edit", {"file_path": target}),
            ("ApplyPatch", {"patch": f"*** Begin Patch\n*** Update File: {target}\n*** End Patch\n"}),
        ):
            zc = run_lcb(
                "guard",
                "--mode",
                "hook-zcode-pretool",
                stdin=json.dumps({"cwd": str(temp_repo), "tool_name": tool_name, "tool_input": tool_in}),
                env={**base_env, **(extra_env or {})},
            )
            _assert_zcode_pretool_deny(zc, f"zcode_{tool_name}_deny:{target}")

        for tool_name, tool_args in (
            ("write", {"filePath": target}),
            ("edit", {"filePath": target}),
            ("multiedit", {"edits": [{"filePath": target}]}),
            ("apply_patch", {"patchText": f"*** Begin Patch\n*** Add File: {target}\n+no\n*** End Patch\n"}),
        ):
            oc = _run_hook(
                "hook-opencode-pretool",
                {"cwd": str(temp_repo), "tool": tool_name, "args": tool_args},
                extra_env=extra_env,
            )
            assert oc["decision"] == "deny" and oc.get("reason"), f"opencode_{tool_name} allowed {target}: {oc}"

    # 1. Allowed standard harness memory locations.
    allowed_memory_targets = [
        str(clean_home / ".zcode" / "cli" / "memories" / "projects" / "skills-abc123" / "memory" / "MEMORY.md"),
        str(clean_home / ".zcode" / "memories" / "projects" / "skills" / "memory" / "note.md"),
        str(clean_home / ".zcode" / "projects" / "skills" / "memory" / "MEMORY.md"),
        str(clean_home / ".zcode" / "agent-memory" / "reviewer" / "notes.md"),
        str(clean_home / ".zcode" / "cli" / "agent-memory" / "reviewer" / "notes.md"),
        str(clean_home / ".claude" / "projects" / "skills" / "memory" / "MEMORY.md"),
        str(clean_home / ".claude" / "agent-memory" / "reviewer" / "notes.md"),
        "~/.claude/projects/skills/memory/tilde_note.md",
        str(clean_home / ".gemini" / "antigravity" / "brain" / "conv-1" / "task.md"),
    ]
    for target in allowed_memory_targets:
        _assert_all_file_hooks_allow(target)

    # 2. Still allowed when max_nontest_files=1 is already full.
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    _assert_all_file_hooks_allow(allowed_memory_targets[0])

    # Mixed ApplyPatch / multiedit: memory + out-of-scope README.md -> DENIED; memory + in-scope src/app.py -> ALLOWED.
    mixed_deny_patch = (
        f"*** Begin Patch\n*** Update File: {allowed_memory_targets[0]}\n*** Update File: README.md\n*** End Patch\n"
    )
    _assert_zcode_pretool_deny(
        run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"patch": mixed_deny_patch}}),
            env=base_env,
        ),
        "mixed_apply_patch_oos",
    )
    assert (
        _run_hook(
            "hook-opencode-pretool",
            {
                "cwd": str(temp_repo),
                "tool": "multiedit",
                "args": {"edits": [{"filePath": allowed_memory_targets[0]}, {"filePath": "README.md"}]},
            },
        )["decision"]
        == "deny"
    )

    mixed_ok_patch = (
        f"*** Begin Patch\n*** Update File: {allowed_memory_targets[0]}\n*** Update File: src/app.py\n*** End Patch\n"
    )
    _assert_zcode_pretool_allow(
        run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "ApplyPatch", "tool_input": {"patch": mixed_ok_patch}}),
            env=base_env,
        ),
        "mixed_apply_patch_ok",
    )
    assert (
        _run_hook(
            "hook-opencode-pretool",
            {
                "cwd": str(temp_repo),
                "tool": "multiedit",
                "args": {"edits": [{"filePath": allowed_memory_targets[0]}, {"filePath": "src/app.py"}]},
            },
        )
        == {"decision": "allow"}
    )

    # 3. Denied non-memory home paths, directory-self targets, and '..' traversal.
    denied_targets = [
        str(clean_home / ".zcode" / "cli" / "config.json"),
        str(clean_home / ".zcode" / "projects" / "skills" / "settings.json"),
        str(clean_home / ".zcode" / "projects" / "skills" / "memory"),
        str(clean_home / ".zcode" / "agent-memory" / "reviewer"),
        str(clean_home / ".gemini" / "antigravity" / "brain"),
        str(clean_home / ".claude" / "settings.json"),
        str(clean_home / ".gemini" / "settings.json"),
        str(clean_home / ".ssh" / "authorized_keys"),
        f"{clean_home}/.claude/projects/skills/memory/../../settings.json",
        f"{clean_home}/.zcode/cli/memories/projects/skills/memory/../../../../../../tmp/escape.txt",
        "~/.zcode/cli/config.json",
        "~/evil.txt",
        "~",
    ]
    for target in denied_targets:
        _assert_all_file_hooks_deny(target)

    # 4. Symlink escapes into repo and non-memory home config are DENIED.
    mem_dir = clean_home / ".zcode" / "cli" / "memories" / "projects" / "skills-sym" / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = clean_home / ".zcode" / "cli" / "config.json"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text("{}\n", encoding="utf-8")

    (mem_dir / "link_readme.md").symlink_to(temp_repo / "README.md")
    (mem_dir / "link_scope.json").symlink_to(temp_repo / ".lcb" / "scope.json")
    (mem_dir / "link_src_dir").symlink_to(temp_repo / "src")
    (mem_dir / "link_cfg.json").symlink_to(cfg_file)
    for sym_target in (
        str(mem_dir / "link_readme.md"),
        str(mem_dir / "link_scope.json"),
        str(mem_dir / "link_src_dir" / "new_file.py"),
        str(mem_dir / "link_cfg.json"),
    ):
        _assert_all_file_hooks_deny(sym_target)

    # 5. Repo located inside brain/ still denies out-of-scope writes to its own README.md.
    nested_repo = init_git_repo(
        clean_home / ".gemini" / "antigravity" / "brain" / "nested-repo",
        files={"README.md": "# nested\n", "src/ok.py": "x = 1\n"},
    )
    _write_scope(nested_repo, allowed_paths=["src/**"], max_nontest_files=1, lane="wave")
    assert (
        _run_hook(
            "hook-pretool",
            {"cwd": str(nested_repo), "toolCall": {"name": "write_file", "args": {"Path": str(nested_repo / "README.md")}}},
        )["decision"]
        == "deny"
    )
    _assert_zcode_pretool_deny(
        run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(nested_repo), "tool_name": "Write", "tool_input": {"file_path": str(nested_repo / "README.md")}}),
            env=base_env,
        ),
        "nested_repo_readme_deny",
    )
    assert (
        _run_hook(
            "hook-opencode-pretool",
            {"cwd": str(nested_repo), "tool": "write", "args": {"filePath": str(nested_repo / "README.md")}},
        )["decision"]
        == "deny"
    )

    # 6. Bash / run_command writing to harness memory remains DENIED across all 3 hook modes.
    # Use a non-/tmp HOME so _check_run_command's existing /tmp redirect allowance does not mask the test.
    virtual_home = "/home/lcb-virtual-home"
    virtual_mem_target = f"{virtual_home}/.zcode/cli/memories/projects/skills-abc123/memory/MEMORY.md"
    virtual_home_env = {"HOME": virtual_home}
    _assert_all_file_hooks_allow(virtual_mem_target, extra_env=virtual_home_env)
    bash_cmd = f"echo hi > {virtual_mem_target}"
    assert (
        _run_hook(
            "hook-pretool",
            {"cwd": str(temp_repo), "toolCall": {"name": "run_command", "args": {"CommandLine": bash_cmd}}},
            extra_env=virtual_home_env,
        )["decision"]
        == "deny"
    )
    _assert_zcode_pretool_deny(
        run_lcb(
            "guard",
            "--mode",
            "hook-zcode-pretool",
            stdin=json.dumps({"cwd": str(temp_repo), "tool_name": "Bash", "tool_input": {"command": bash_cmd}}),
            env={**base_env, **virtual_home_env},
        ),
        "bash_memory_deny_zcode",
    )
    assert (
        _run_hook(
            "hook-opencode-pretool",
            {"cwd": str(temp_repo), "tool": "bash", "args": {"command": bash_cmd}},
            extra_env=virtual_home_env,
        )["decision"]
        == "deny"
    )

    # 7. LCB_ALLOW_EXTERNAL_WRITE_PATHS: custom dirs allowed, prefix-confusion & unsafe prefixes rejected.
    custom_mem = tmp_path / "custom_mem"
    custom_mem_evil = tmp_path / "custom_mem_evil"
    env_override = {
        "LCB_ALLOW_EXTERNAL_WRITE_PATHS": os.pathsep.join(
            [str(custom_mem), "~/custom_mem2", "/", str(clean_home), "~", "../rel"]
        )
    }
    _assert_all_file_hooks_allow(str(custom_mem / "sub" / "note.md"), extra_env=env_override)
    _assert_all_file_hooks_allow("~/custom_mem2/note.md", extra_env=env_override)
    _assert_all_file_hooks_deny(str(custom_mem_evil / "x.md"), extra_env=env_override)
    _assert_all_file_hooks_deny(str(clean_home / "evil.txt"), extra_env=env_override)
    _assert_all_file_hooks_deny(str(tmp_path / "outside.txt"), extra_env=env_override)
    _assert_all_file_hooks_deny(
        str(temp_repo / "README.md"),
        extra_env={"LCB_ALLOW_EXTERNAL_WRITE_PATHS": str(temp_repo.parent)},
    )

    # 8. stop_for_human blocks repo writes while still allowing external memory writes.
    _write_scope(temp_repo, allowed_paths=["src/**"], max_nontest_files=1, lane="stop_for_human")
    _assert_all_file_hooks_allow(allowed_memory_targets[0])
    _assert_all_file_hooks_deny("src/app.py")


@pytest.fixture
def temp_worktree(temp_repo: Path, clean_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Overrides the shared fixture with a worktree lcb accepts (P1.U3, see `lcb_worktree`)."""
    return lcb_worktree(monkeypatch, clean_home, temp_repo, "feature")
