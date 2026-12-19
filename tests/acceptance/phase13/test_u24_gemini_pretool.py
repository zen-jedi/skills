"""Exercise the actual second Gemini command and its protocol boundary."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest
from p13_helpers import LCB, ROOT, clean_env, git, lcb, new_repo

HOOKS = ROOT / "adapters/gemini/hooks/hooks.json"
REFERENCE = ROOT / "docs/drafts/phase13-u24/before-tool.json"
MODE = "hook-gemini-pretool"
PROTECTED = "migrations/001.sql"


def repo_at(path, policy=True):
    files = {PROTECTED: "select 1;\n", "src/app.py": "pass\n", ".gitignore": ".lcb/\n"}
    if policy:
        files[".lcb-policy.json"] = json.dumps({
            "schema_version": "1.0", "protected_paths": ["migrations/**"],
            "locked_tests": [], "approvers": [], "verify_commands": [[sys.executable, "-c"]],
            "ci_commands": [[sys.executable, "-c", "pass"]],
        })
    return new_repo(path, files)


def hooks():
    return json.loads(HOOKS.read_text())["hooks"]["BeforeTool"][0]["hooks"]


def invoke(repo, tool, args, *, index=1, env=None):
    payload = json.dumps({"cwd": str(repo), "hook_event_name": "BeforeTool", "tool_name": tool, "tool_input": args})
    command = hooks()[index]["command"].replace("${extensionPath}", str(ROOT))
    return subprocess.run(
        ["/bin/sh", "-c", command], input=payload.encode(), capture_output=True, cwd=repo,
        env=env or clean_env(repo.parent / ".p13-home"), timeout=35,
    )


def allowed(run):
    assert (run.returncode, run.stdout) == (0, b"{}\n"), run.stderr


def denied(run, reason):
    assert run.returncode == 2 and not run.stdout and reason in run.stderr and b"Next:" in run.stderr, run


def test_reference_and_existing_commands():
    doc = json.loads(HOOKS.read_text())
    entries = doc["hooks"]["BeforeTool"][0]["hooks"]
    assert len(entries) == 2 and entries.pop() == json.loads(REFERENCE.read_text())
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
    assert digest == "1be74b7e07fb87ce3dcf2dd9a9fa2f9436eb3ff33361513c884fb675ae7439ec"
    assert MODE in (ROOT / "schemas/guard_result.schema.json").read_text()


@pytest.mark.parametrize("tool", ["write_file", "replace"])
def test_first_write_and_committed_policy_after_deletion(tmp_path, tool):
    repo = repo_at(tmp_path / "repo")
    allowed(invoke(repo, tool, {"file_path": PROTECTED}, index=0))
    denied(invoke(repo, tool, {"file_path": PROTECTED}), PROTECTED.encode())
    allowed(invoke(repo, tool, {"file_path": "src/app.py"}))
    (repo / ".lcb-policy.json").unlink()
    denied(invoke(repo, tool, {"file_path": str(repo / PROTECTED)}), PROTECTED.encode())


@pytest.mark.parametrize("key", ["dir_path", "directory"])
def test_shell_working_directory_is_significant(tmp_path, key):
    repo = repo_at(tmp_path / "repo")
    args = {"command": "echo new > 001.sql"}
    allowed(invoke(repo, "run_shell_command", args))
    allowed(invoke(repo, "run_shell_command", {**args, key: str(repo / "src")}))
    denied(invoke(repo, "run_shell_command", {**args, key: "migrations"}), PROTECTED.encode())
    for value in (7, "..", "", "missing"):
        denied(invoke(repo, "run_shell_command", {**args, key: value}), b"director")


def test_missing_or_conflicting_shell_data_is_refused(tmp_path):
    repo = repo_at(tmp_path / "repo")
    for args in ({}, {"command": 4}, {"command": ""}, {"command": "ls", "directory": "src", "dir_path": "."}):
        denied(invoke(repo, "run_shell_command", args), b"Next:")
    denied(invoke(repo, "write_file", {}), b"Next:")
    denied(invoke(repo, "run_shell_command", {"command": "echo x > migrations/001.sql"}), PROTECTED.encode())
    payload = json.dumps({"cwd": str(repo), "tool_name": "run_shell_command",
                          "tool_input": {"command": "echo x > migrations/001.sql"}})
    proc = subprocess.run([sys.executable, LCB, "--repo", repo, "guard", "--mode", "hook-zcode-pretool"],
                          input=payload, cwd=repo, capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow"


def test_worktree_record_survives_deleted_scope(tmp_path):
    repo = repo_at(tmp_path / "main")
    tree = tmp_path / "linked"
    lcb(repo, "worktree", "create", "linked", "--path", tree, rc=0)
    lcb(tree, "triage", "--targets", "src/app.py", "--verification-cmd", f"{sys.executable} -c pass", rc=0)
    record = tree / git(tree, "rev-parse", "--git-path", "lcb")
    assert record.is_dir() and record.resolve() != repo / ".git/lcb"
    denied(invoke(tree, "write_file", {"file_path": "README.md"}), b"allowed_paths")
    git(tree, "rm", ".lcb-policy.json")
    git(tree, "commit", "-qm", "Only the worktree record remains")
    (tree / ".lcb/scope.json").unlink()
    denied(invoke(tree, "write_file", {"file_path": "src/app.py"}), b"scope")


def shim_env(tmp_path):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for tool in ("sh", "git", "od"):
        (binaries / tool).symlink_to(shutil.which(tool))
    return clean_env(tmp_path / "home", PATH=str(binaries)), binaries / "python3"


def test_real_marks_delegate_but_clean_roots_skip_python(tmp_path):
    repo = repo_at(tmp_path / "repo", policy=False)
    env, python = shim_env(tmp_path)
    args = {"file_path": "src/app.py"}
    allowed(invoke(repo, "write_file", args, env=env))
    assert not python.exists()
    record = repo / ".git/lcb"
    os.mkfifo(record)
    denied(invoke(repo, "write_file", args, env=env), b"no valid pretool allow decision")
    record.unlink()
    scope = repo / ".lcb/scope.json"
    scope.parent.mkdir()
    scope.touch()
    allowed(invoke(repo, "write_file", args))
    os.link(scope, repo / "second")
    denied(invoke(repo, "write_file", args), b"scope")


def test_wrapper_requires_exact_bytes_and_exit_status(tmp_path):
    repo = repo_at(tmp_path / "repo")
    env, shim = shim_env(tmp_path)
    fallback = b"no valid pretool allow decision"
    args = {"file_path": "src/app.py"}
    denied(invoke(repo, "write_file", args, env=env), fallback)
    for stdout, rc in [("", 0), ("{}", 0), ("{}\\n\\n", 0), ("{}\\000\\n", 0),
                       ("garbage", 0), ("{}\\n", 1), ("{}\\n", 0)]:
        shim.write_text(f"#!/bin/sh\nprintf '{stdout}'\nexit {rc}\n")
        shim.chmod(0o755)
        result = invoke(repo, "write_file", args, env=env)
        if (stdout, rc) == ("{}\\n", 0):
            allowed(result)
        else:
            denied(result, fallback)
