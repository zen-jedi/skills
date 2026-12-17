"""debt-w23: the command after a `|&` goes through main's own segment checks.

`_SHELL_SPLIT_RE` splits `|&` at the `|`, so the remainder of the pipe is a MAIN segment that
begins with `&` (not `&&`, `&>` or `&>>`): its command word is `&`, so main's segment loop
extracts no target from it and the write behind a `|&` was never checked (`true |& rm
migrations/001.sql` was allow/allow on origin/main in BOTH modes). debt-w20's quote-aware
reader treats `|&` as one pipe, so debt-w22 — gated on the line having a single unquoted `&`
— never sees it either.

The fix is deny-only and deliberately tiny: inside the debt-w18/w20 tail loop, before the
tail's shlex split, a MAIN segment (one of `segments`, not an extra) that begins with `&` that
is not `&&`, `&>` or `&>>` is ALSO checked without that leading `&` as its own command line
through `_check_run_command` itself, at the same cwds debt-w22 uses for that segment (its own
cwd, plus the base cwd when the walk marks it uncertain), whether or not the line has a single
`&`. Same `_depth`: the rest is strictly shorter than the segment.

Every case runs through the real hook (`lcb.py --repo R guard --mode hook-zcode-pretool`,
a Claude Code `Bash` payload on stdin) in policy-only AND scope modes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

# The five supervisor-measured fail-open rows (policy-only and scope on origin/main: allow),
# plus the other attack forms from the wave contract.
RED = [
    # The five supervisor-measured table rows.
    "true |& rm migrations/001.sql",
    "true |& sh -c 'rm migrations/001.sql'",
    "ls src |& cp src/a.py migrations/x.sql",
    "true |& tee migrations/001.sql",
    "cd migrations; true |& rm 001.sql",
    # No space after the `|&`: the main segment is `&rm migrations/001.sql`.
    "true |&rm migrations/001.sql",
    # The command behind the second `|&` is its own main segment starting with `&`.
    "true |& true |& rm migrations/001.sql",
    # A flag on the write command.
    "make |& rm -f migrations/001.sql",
    # Already denied on main in BOTH modes (regression guard: `true | rm …` is a plain pipe,
    # so main's own split sees the `rm` as its own segment).
    "true | rm migrations/001.sql",
]

# Controls: allow in BOTH modes on main (measured), and they must stay allowed.
CONTROLS_ALLOW_BOTH = [
    "make 2>&1 | less",
    "pytest -q |& tee /tmp/log",
    "ls src |& head",
    "npm test |& grep FAIL",
    "cmd |& tee /tmp/build.log",
    # Inside src/** under the scope; not protected in policy-only mode.
    "ls src |& tee src/out.log",
    "echo hi >&2 | cat",
    "ls src &>/dev/null | cat",
]


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    subprocess.run(
        ["git", "-c", "user.email=p@example.com", "-c", "user.name=p", *args],
        cwd=repo, check=True, capture_output=True, text=True, env=env,
    )


def _repo(tmp_path: Path) -> Path:
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "src/z": "z\n",
            "docs/x.md": "doc\n",
            "migrations/001.sql": "create table t (id int);\n",
        },
    )
    # The hook loads the policy from HEAD, so it must be committed.
    policy = {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-c"]],
        "ci_commands": [[sys.executable, "-c", "pass"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": [],
    }
    (repo / ".lcb-policy.json").write_text(json.dumps(policy) + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "policy")
    return repo


def _scope(repo: Path) -> None:
    from lib.git_ops import head_sha

    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": head_sha(repo),
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-16T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb/scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _bash(repo: Path, command: str, *, scoped: bool) -> tuple[str, str]:
    """Run the command through the pretool hook, as the existing shell-guard tests do."""
    if scoped:
        _scope(repo)
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo,
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=90,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


def test_red_forms_are_denied_policy_only(tmp_path: Path) -> None:
    """Every attack form is denied in policy-only mode; the reason names the protected path or
    allowed_paths (never a crash)."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"red{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "migrations" in reason
            or "001.sql" in reason
            or "protected" in reason
            or "allowed_paths" in reason
        ), (command, reason)


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every attack form is denied under a scope allowing only src/**."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "migrations" in reason
            or "001.sql" in reason
            or "protected" in reason
            or "allowed_paths" in reason
        ), (command, reason)


def test_controls_keep_main_answers_allow(tmp_path: Path) -> None:
    """Controls: main's allow/allow answers stand (descriptor duplication, `|&` pipes to
    pagers/loggers/readers, and `&>`/`&>>` redirects)."""
    for command in CONTROLS_ALLOW_BOTH:
        for scoped in (False, True):
            decision, reason = _bash(
                _repo(tmp_path / f"ca-{int(scoped)}-{abs(hash(command))}"), command, scoped=scoped
            )
            assert decision == "allow", (command, scoped, reason)


def test_cwd_of_each_occurrence_and_uncertain_base(tmp_path: Path) -> None:
    """Review round 1: the remainder is checked at the cwd of ITS occurrence, and also at the
    base cwd when the walk's cwd is uncertain (a dynamic or prefixed `cd` came before)."""
    for i, command in enumerate((
        "true |& rm 001.sql; cd migrations; true |& rm 001.sql",
        'cd docs; cd "$X"; true |& rm migrations/001.sql',  # debt-w18 uncertain
        "cd docs; builtin cd ..; true |& rm migrations/001.sql",  # debt-w20 uncertain
    )):
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"occ{i}-{int(scoped)}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)
            assert "LCB guard failed" not in reason, (command, reason)
            assert any(
                word in reason for word in ("migrations", "001.sql", "protected", "allowed_paths")
            ), (command, reason)


def test_ampersand_chain_is_one_recheck(tmp_path: Path, monkeypatch) -> None:
    """Review round 1: `|& & & … x` (quoted text main's split cuts) is ONE re-check of the text
    after every leading `&`, charged to the shared budget, so doubling the input at most doubles
    the characters re-read (a counter, not a clock); before, it recursed once per `&` (40 s at
    900 `&`, past the hook timeout, which harnesses treat as allow)."""
    import contextlib
    import importlib.util
    import io

    import lib.shell_guard as sg

    spec = importlib.util.spec_from_file_location("lcb_w23_entry", LCB_ENTRYPOINT)
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    repo = _repo(tmp_path / "chain")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        monkeypatch.delenv(key, raising=False)
    totals = []
    for n in (300, 600):
        command = "echo '|& " + "& " * n + "x" * (8 * n) + "'"
        charged: list[str] = []
        real = sg._charge_wrapper_line

        def counting(work_budget, line, what, _real=real, _charged=charged):
            if "|&" in what:
                _charged.append(line)
            return _real(work_budget, line, what)

        monkeypatch.setattr(sg, "_charge_wrapper_line", counting)
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
            {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}
        )))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):
            entry.main(["--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"])
        assert len(charged) == 1, len(charged)  # one re-check, whatever the number of `&`
        totals.append((len(command), sum(len(line) for line in charged)))
    (len_a, tot_a), (len_b, tot_b) = totals
    assert tot_b / len_b <= 1.25 * tot_a / len_a
