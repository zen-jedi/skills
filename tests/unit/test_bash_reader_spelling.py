"""Public decisions for the remaining U18/U23 reader spellings."""

from __future__ import annotations

import io
import json
import os
import subprocess

import pytest

import lcb
from conftest import init_git_repo
from lib import sandbox

# A shared option state in Bash does not imply the guard supports both spellings.
OPTION_PAIRS = (
    ("-eou pipefail", "-e -u -o pipefail"),
    ("-oo pipefail errexit", "-o pipefail -o errexit"),
)


@pytest.mark.parametrize("attached,separate", OPTION_PAIRS)
def test_bash_reports_the_same_options_and_arguments(tmp_path, attached, separate):
    def observe(options):
        proc = subprocess.run(
            ["bash", *options.split(), "-c", 'set -o; printf "%s|%s|%s\\n" "$-" "$0" "$1"', "sample", "arg"],
            cwd=tmp_path, env={"LC_ALL": "C", "PATH": os.defpath}, stdin=subprocess.DEVNULL,
            check=True, capture_output=True, text=True, timeout=10,
        )
        assert proc.stdout.endswith("|sample|arg\n")
        return proc.stdout

    assert observe(attached) == observe(separate)


@pytest.mark.parametrize("mode", ["policy", "scope", "both"])
def test_pretool_reader_decisions(tmp_path, run_lcb, clean_home, monkeypatch, capsys, mode):
    files = {"src/app.py": "pass\n", "migrations/001.sql": "SELECT 1;\n", ".gitignore": ".lcb/\n"}
    if mode != "scope":
        files[".lcb-policy.json"] = json.dumps({
            "schema_version": "1.0", "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": [],
            "verify_commands": [["python3", "-m", "pytest"]], "ci_commands": [["python3", "-m", "pytest"]],
        })
    repo = init_git_repo(tmp_path / "repo", files=files)
    if mode != "policy":
        proc = run_lcb("--repo", str(repo), "triage", "--targets", "src/app.py",
                       "--allowed-paths", "src/**", "--verification-cmd", "python3 -m pytest", cwd=repo)
        assert proc.returncode == 0, proc.stdout
        assert json.loads(proc.stdout)["scope"]["lane"] == "direct"

    # Exercise the CLI dispatcher for each row without starting a new interpreter for every row.
    # The CLI caches the first repo for diagnostic hints across invocations.
    monkeypatch.setattr(sandbox, "_hint_root", None)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("HOME", str(clean_home))
    monkeypatch.setenv("GIT_NO_REPLACE_OBJECTS", "1")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        monkeypatch.delenv(key, raising=False)

    def decide(command):
        payload = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert lcb.main(["--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"]) == 0
        result = json.loads(capsys.readouterr().out)
        hook = result["hookSpecificOutput"]
        assert hook["hookEventName"] == "PreToolUse", result
        if hook["permissionDecision"] == "deny":
            assert result["continue"] is False
            assert "shell option cluster" in hook["permissionDecisionReason"]
            assert "Next:" in hook["permissionDecisionReason"]
        else:
            assert result.get("continue", True) is True
        return hook["permissionDecision"]

    expected = {}
    for attached, separate in OPTION_PAIRS:
        expected[f"bash {attached} -c 'ls src'"] = "allow"
        expected[f"bash {separate} -c 'ls src'"] = "allow"
    # Vary the first command separately from the spaces around the separator.
    for first in ("ls", "ls src"):
        for separator in (";", "; ", " ;", " ; "):
            expected[f"bash -euo pipefail -c '{first}{separator}cat src/app.py'"] = "allow"
    assert {cmd: decide(cmd) for cmd in expected} == expected
