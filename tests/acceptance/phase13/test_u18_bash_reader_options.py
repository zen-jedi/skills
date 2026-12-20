"""P13.U18. The hook receives command text only as JSON. Never execute the payload."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
for folder in ("tests/acceptance/phase13", "scripts"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))

from p13_helpers import LCB, PY, clean_env, lcb, new_repo  # noqa: E402

POLICY = {
    "schema_version": "1.0", "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": [],
    "verify_commands": [[PY, "-c", "pass"]], "ci_commands": [[PY, "-c", "pass"]],
}
OPTIONS = {
    "mid": ("-eou pipefail", "-e -u -o pipefail"),
    "twice": ("-oo pipefail errexit", "-o pipefail -o errexit"),
}
ACTIVE = ("policy", "scope", "both", "plan", "wave")


@pytest.fixture(scope="module")
def repos(tmp_path_factory):
    result = {}
    paths = ["src/app.py", "src/extra.py", "src/another.py", "src/last.py"]
    for mode in (*ACTIVE, "stop", "none"):
        files = dict.fromkeys(paths, "pass\n")
        files.update({".gitignore": ".lcb/\n", "migrations/001.sql": "select 1;\n"})
        if mode not in ("scope", "none"):
            files[".lcb-policy.json"] = json.dumps(POLICY)
        repo = new_repo(tmp_path_factory.mktemp("u18_" + mode) / "repo", files)
        if mode not in ("policy", "none"):
            lane = {"plan": "plan", "wave": "wave", "stop": "stop_for_human"}.get(mode, "direct")
            targets = paths[:{"plan": 2, "wave": 4}.get(mode, 1)]
            _, reply = lcb(
                repo, "triage", "--targets", *(["migrations/001.sql"] if mode == "stop" else targets),
                "--allowed-paths", "src/**", "--verification-cmd", f"{PY} -c pass", rc=4 if mode == "stop" else 0,
            )
            assert reply["scope"]["lane"] == lane, reply
        result[mode] = repo
    return result


def decision(repo, command):
    payload = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        input=json.dumps(payload), cwd=repo, env=clean_env(repo.parent / ".p13-home"),
        check=True, text=True, capture_output=True, timeout=30,
    )
    reply = json.loads(proc.stdout)
    hook = reply["hookSpecificOutput"]
    assert hook["hookEventName"] == "PreToolUse", reply
    answer = hook["permissionDecision"]
    assert answer in ("allow", "deny"), reply
    if answer == "deny":
        reason = hook["permissionDecisionReason"]
        assert reply["continue"] is False and reason == reply["reason"], reply
        assert "Next:" in reason and not reason.startswith("LCB guard failed:"), reply
        return answer, reason
    assert reply.get("continue", True) is True, reply
    return answer, ""


@pytest.mark.parametrize("mode", ACTIVE)
@pytest.mark.parametrize("option", OPTIONS)
def test_reader_exception(repos, mode, option):
    attached, _ = OPTIONS[option]
    command = f"bash {attached} -c 'ls src'"
    answer, reason = decision(repos[mode], command)
    assert answer == "allow", (mode, command, reason)


@pytest.mark.parametrize("binary", ["/bin/bash", "/usr/bin/bash"])
@pytest.mark.parametrize("option", OPTIONS)
def test_direct_paths_and_double_quotes(repos, binary, option):
    attached, _ = OPTIONS[option]
    command = f'{binary} {attached} -c "cat src/app.py"'
    answer, reason = decision(repos["both"], command)
    assert answer == "allow", (command, reason)


@pytest.mark.parametrize("mode", (*ACTIVE, "stop", "none"))
@pytest.mark.parametrize("option", OPTIONS)
def test_separate_options_unchanged(repos, mode, option):
    _, separate = OPTIONS[option]
    assert decision(repos[mode], f"bash {separate} -c 'ls src'") == ("allow", "")


@pytest.mark.parametrize("mode", ["none", "stop"])
@pytest.mark.parametrize("option", OPTIONS)
def test_unmanaged_and_stopped_do_not_change(repos, mode, option):
    attached, _ = OPTIONS[option]
    command = f"bash {attached} -c 'ls src'"
    answer, reason = decision(repos[mode], command)
    if mode == "none":
        assert (answer, reason) == ("allow", "")
    else:
        assert answer == "deny" and "shell option cluster" in reason, reason


# Source, argv and child boundaries. Every line is data sent to the hook.
REFUSALS = {
    "other-shell": "sh {options} -c 'ls src'",
    "wrapper": "busybox bash {options} -c 'ls src'",
    "extra-word": "bash {options} -c 'ls src' arg",
    "outer-output": "bash {options} -c 'ls src' > src/out",
    "dynamic": 'bash {options} -c "$script"',
    "empty": "bash {options} -c ''",
    "unquoted": "bash {options} -c ls",
    "ansi": "bash {options} -c $'ls src'",
    "assembled": "bash {options} -c 'ls 'src",
    "child-expansion": """bash {options} -c 'cat "$name"'""",
    "child-glob": "bash {options} -c 'cat src/*.py'",
    "pipeline": "bash {options} -c 'ls src | wc -l'",
    "two-reads": "bash {options} -c 'ls src; cat src/app.py'",
    "write": "bash {options} -c 'touch src/output'",
    "mixed": "bash {options} -c 'ls src; touch src/output'",
    "inner-output": "bash {options} -c 'cat src/app.py > src/out'",
    "protected": "bash {options} -c 'echo x > migrations/001.sql'",
}


@pytest.mark.parametrize("option", OPTIONS)
@pytest.mark.parametrize("case", REFUSALS)
def test_boundary(repos, option, case):
    attached, _ = OPTIONS[option]
    command = REFUSALS[case].format(options=attached)
    answer, reason = decision(repos["both"], command)
    assert answer == "deny" and "shell option cluster" in reason, (command, reason)


@pytest.mark.parametrize("mode", ["policy", "scope"])
@pytest.mark.parametrize("option", OPTIONS)
def test_writes_without_the_other_layer(repos, mode, option):
    attached, _ = OPTIONS[option]
    command = REFUSALS["protected"].format(options=attached)
    answer, reason = decision(repos[mode], command)
    assert answer == "deny" and "shell option cluster" in reason, (mode, command, reason)


@pytest.mark.parametrize("option", OPTIONS)
def test_state_stays_protected(repos, option):
    attached, _ = OPTIONS[option]
    command = f"bash {attached} -c 'cat .lcb/scope.json'"
    answer, reason = decision(repos["both"], command)
    assert answer == "deny" and "LCB state" in reason, (command, reason)


@pytest.mark.parametrize("options", ["-eou posix", "-oo errexit pipefail", "-euo posix"])
def test_no_option_family(repos, options):
    answer, reason = decision(repos["policy"], f"bash {options} -c 'ls src'")
    assert answer == "deny" and "shell option cluster" in reason, reason


@pytest.mark.parametrize("option", OPTIONS)
def test_recursive_check_and_shared_budget(repos, option, monkeypatch):
    from lib import guard, shell_guard, shell_tokens

    repo = repos["policy"]
    attached, _ = OPTIONS[option]
    command = f"bash {attached} -c 'ls src'"
    seen = []
    original = shell_tokens.tokenize

    def trace(source, *args, **kwargs):
        seen.append(source)
        return original(source, *args, **kwargs)

    def check(budget):
        return shell_guard._check_run_command(
            repo, repo, None, command, set(), POLICY, check_write=guard._check_proposed_write,
            _work_budget=budget,
        )

    monkeypatch.setattr(shell_tokens, "tokenize", trace)
    assert check([4096]) is None
    assert seen == [command, "ls src"]
    denial = check([0])
    assert denial and "nested shell commands" in denial and "Next:" in denial
