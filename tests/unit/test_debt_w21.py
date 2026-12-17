"""debt-w21: `time -o FILE` writes and `busybox <applet>` under a scope.

Two deny-only holes on main, measured through the real hook (`guard --mode hook-zcode-pretool`)
on a repo with a committed policy protecting `migrations/**` (and, under a scope, one allowing
`src/**`):

- `_PREFIX_CMDS["time"]` treats `-o` as an option whose value is skipped, so the file GNU time
  writes (`-o FILE`/`-oFILE`/`--output FILE`/`--output=FILE`, an unambiguous abbreviation of
  `--output`, a bundle ending in `o` like `-ao FILE`/`-aoFILE`) was never a write target. It now
  goes through main's own write check (`check_write`), in policy-only AND scope modes, wherever
  main unwraps `time` as a prefix (bare, a path to it, after `command`/`env`/`nice`/...). A
  dynamic file (`$`, backtick, `~`) denies (fail closed); `-f FORMAT` stays a value to skip; the
  command after `time` keeps today's check.
- `busybox <applet> ...`: policy-only mode checks a removal applet's operands, but the scope path
  never did, so `busybox rm migrations/001.sql` escaped the scope. Under a scope the applet's
  whole argv is now checked as if it were the command line, through main's own scope path, in
  addition to today's checks.

Main's measured answers (both modes) that these tests pin as CONTROLS: every control below is
`allow` in policy-only mode on main, and `allow` under a scope on main — including
`time -o src/timing.log pytest -q` (inside `src/**`) and `/usr/bin/time -o /tmp/claude-time.log`
(main's own /tmp answer). Of the RED rows, main already denies `busybox rm migrations/001.sql`,
`busybox rm -f migrations/001.sql` and `busybox busybox rm migrations/001.sql` in POLICY-ONLY
mode (its removal-applet check); every other RED row is `allow` on main in both modes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

# Rows main allows in both modes (the measured table), plus the extra spellings. The three
# busybox rows are main-denied in policy-only mode only; the comment on each marks it.
RED = [
    "time -o migrations/001.sql true",  # main: allow/allow
    "/usr/bin/time -o migrations/001.sql true",  # main: allow/allow
    "time --output=migrations/001.sql true",  # main: allow/allow
    "time -ao migrations/001.sql true",  # main: allow/allow
    "command time -o migrations/001.sql ls",  # main: allow/allow
    "busybox rm migrations/001.sql",  # main: DENY policy-only, allow scope
    "time --out=migrations/001.sql true",  # main: allow/allow
    "time -aomigrations/001.sql true",  # main: allow/allow
    "env time -o migrations/001.sql true",  # main: allow/allow
    "nice time -o migrations/001.sql true",  # main: allow/allow
    'time -o "$F" true',  # main: allow/allow
    "busybox rm -f migrations/001.sql",  # main: DENY policy-only, allow scope
    "busybox busybox rm migrations/001.sql",  # main: DENY policy-only, allow scope
    # Supervisor additions: long-option abbreviations before `--output`, a `--` after the file,
    # a state file, and non-removal busybox applets writing a protected path (policy-only mode
    # checked only removal applets).
    "time --verb --outp migrations/001.sql true",  # main: allow/allow
    "time -o migrations/001.sql -- true",  # main: allow/allow
    "time -o .lcb/scope.json true",  # main: allow policy-only, deny scope
    "busybox cp src/a.py migrations/x.sql",  # main: allow/allow
    "busybox sed -i s/a/b/ migrations/001.sql",  # main: allow/allow
    "busybox tee migrations/001.sql",  # main: allow/allow
    # Review round 1: a redirect word before the options (bash removes it from time's argv),
    # and a timed command main's unwrap misreads after `--output F` / `-ao F` / `-vf FMT`.
    "/usr/bin/time 2>/dev/null -o migrations/001.sql true",  # main: allow/allow
    "command time >/dev/null -o migrations/001.sql true",  # main: allow/allow
    "busybox 2>/dev/null rm migrations/001.sql",  # main: allow/allow
    "time --output /tmp/t.log rm migrations/001.sql",  # main: allow/allow
    "time -ao /tmp/t.log rm migrations/001.sql",  # main: allow/allow
    "time -vf %e rm migrations/001.sql",  # main: allow/allow
    "time -ao /tmp/t.log /usr/bin/time -o migrations/001.sql true",  # main: allow/allow
    # Review round 2: a redirect word alone before the timed command, and a quoted format that
    # looks like a redirect once unquoted.
    "time 2>/dev/null rm migrations/001.sql",  # main: allow/allow
    "/usr/bin/time >/dev/null rm migrations/001.sql",  # main: allow/allow
    "/usr/bin/time -f '>%e' -o migrations/001.sql true",  # main: allow/allow
    "time --format '<%e>' -o migrations/001.sql true",  # main: allow/allow
]

# Controls: main's measured answer is `allow` in BOTH modes for every one of these.
CONTROLS = [
    "time ls src",
    "time -p ls src",
    "time -f %e ls src",
    "/usr/bin/time -o /tmp/claude-time.log ls src",
    "time -o src/timing.log pytest -q",
    "time pytest -q",
    "busybox ls src",
    "busybox rm src/a.py",
    "busybox --help",
    "busybox sh -c 'ls src'",
    # GNU time's other long options and flags are read, not refused.
    "time --verbose ls",
    "time --format=%e ls",
    "/usr/bin/time -v python3 -c pass",
    "time -V",
    "busybox cp src/a.py src/b.py",
    'busybox rm "src/a b.py"',
    'time -o "src/timing log.txt" pytest -q',
    "time -o /tmp/t.log pytest -q",
    "time --format %e ls src",
    "time 2>/dev/null ls src",
    "time -f '>%e' ls src",
    "time -p pytest -q >/dev/null",
]


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORKTREE", "GIT_INDEX_FILE")}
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
            "src/a.py": "a\n",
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
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _bash(repo: Path, command: str, *, scoped: bool) -> tuple[str, str]:
    """Run the command through the pretool hook, as the existing shell-guard tests do."""
    if scoped:
        _scope(repo)
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORKTREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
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
    """Every RED form is denied in policy-only mode (main already denies the three busybox rows
    here; the time rows are new denials) and the reason names the path or the cause."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"red{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "migrations" in reason
            or "protected" in reason
            or "`time`" in reason
            or "evaluated statically" in reason
            or "LCB state" in reason  # the `.lcb/scope.json` row: main's own state-file reason
        ), (command, reason)


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every RED form is denied under a scope allowing only src/** (each is a new denial under a
    scope except the `.lcb/scope.json` row, which main's state-file rule already denies there)."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "migrations" in reason
            or "protected" in reason
            or "`time`" in reason
            or "evaluated statically" in reason
            or "LCB state" in reason  # the `.lcb/scope.json` row: main's own state-file reason
        ), (command, reason)


def test_controls_keep_main_answers(tmp_path: Path) -> None:
    """Controls: main's measured answer (`allow` in both modes) is kept — the timed command is
    checked exactly as today, `-f FORMAT` stays a value to skip, /tmp and src/** get main's own
    answers, and busybox read/applet forms are untouched."""
    for command in CONTROLS:
        for scoped in (False, True):
            decision, reason = _bash(
                _repo(tmp_path / f"ctl-{int(scoped)}-{abs(hash(command))}"), command, scoped=scoped
            )
            assert decision == "allow", (command, scoped, reason)


def test_time_option_reader() -> None:
    """GNU time's option reading: files, the timed command's position, and refusals."""
    from lib.wrapper_writes import _time_output_files, _without_redirects

    assert _time_output_files(["-o", "f", "ls"]) == (["f"], 2)
    assert _time_output_files(["-fo", "ls"]) == ([], 1)  # `-f o`: the format is "o"
    assert _time_output_files(["-of", "ls"]) == (["f"], 1)
    assert _time_output_files(["--output", "f", "--", "ls"]) == (["f"], 3)
    assert _time_output_files(["--form=%e", "--outp=f", "ls"]) == (["f"], 2)
    assert _time_output_files(["-vao", "f", "ls"]) == (["f"], 2)
    assert _time_output_files(["ls", "-o", "x"]) == ([], 0)  # options after the command are its own
    assert _time_output_files(["-o"]) is None  # a missing value
    assert _time_output_files(["--v", "ls"]) is None  # ambiguous: --verbose / --version
    assert _time_output_files(["--append=x", "ls"]) is None  # a flag given a value
    assert _time_output_files(["-O", "ls"]) is None  # unknown
    assert _without_redirects(["2>/dev/null", "-o", "f", ">", "log", "ls", "2>&1"]) == ["-o", "f", "ls"]


def test_nested_busybox_fan_out_is_bounded(tmp_path: Path) -> None:
    """Nested `busybox sh -c` scripts that fan out over many alternative cwds are charged to the
    shared work budget and the nesting depth: the hook answers quickly, and fails closed."""
    import shlex as _shlex
    import time as _time

    inner = "ls"
    for _ in range(3):
        cds = " & ".join(f"cd d{i}" for i in range(16))
        inner = "busybox sh -c " + _shlex.quote(cds + " & " + inner)
    repo = _repo(tmp_path / "fan")
    start = _time.monotonic()
    decision, reason = _bash(repo, inner + " ; rm migrations/001.sql", scoped=False)
    assert decision == "deny", reason
    assert _time.monotonic() - start < 20.0


def test_wide_busybox_fan_out_is_bounded(tmp_path: Path) -> None:
    """Review round 2: a WIDE two-level busybox nesting after many `&`-backgrounded `cd`s (each
    re-check covers a whole long line) is charged per segment and runs at debt-w18's cwds only, so
    the hook still answers in seconds and the trailing positional write is denied."""
    import time as _time

    def cds(prefix: str) -> str:
        return " & ".join(f"cd {prefix}{i}" for i in range(16)) + " & "

    inner = cds("e") + " & ".join(f"true{i}" for i in range(200))
    level1 = cds("d") + " & ".join(f'busybox sh -c "{inner}"' for _ in range(12))
    command = cds("c") + "busybox sh -c '" + level1 + "' & bash -c 'rm \"$1\"' x migrations/001.sql"
    repo = _repo(tmp_path / "wide")
    start = _time.monotonic()
    decision, reason = _bash(repo, command, scoped=False)
    assert decision == "deny", reason
    assert _time.monotonic() - start < 30.0


def _cds(prefix: str) -> str:
    return " & ".join(f"cd {prefix}{i}" for i in range(16)) + " & "


def _wide_busybox(width: int, *, tail: str = "") -> str:
    inner = _cds("e") + " & ".join(f"true{i}" for i in range(width))
    level1 = _cds("d") + " & ".join(f'busybox sh -c "{inner}"' for _ in range(12))
    return _cds("c") + "busybox sh -c '" + level1 + "'" + tail


def _rechecked_chars(repo: Path, command: str, monkeypatch) -> tuple[str, int, list[int]]:
    """Run the hook in-process and add up the characters the debt-w21 re-checks charge."""
    import contextlib
    import importlib.util
    import io

    import lib.wrapper_writes as ww

    spec = importlib.util.spec_from_file_location("lcb_w21_entry", LCB_ENTRYPOINT)
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    charged: list[int] = []
    real = ww._charge_line

    def counting(work_budget, line, what):
        charged.append(len(line))
        return real(work_budget, line, what)

    monkeypatch.setattr(ww, "_charge_line", counting)
    for key in ("GIT_DIR", "GIT_WORKTREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        monkeypatch.delenv(key, raising=False)
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        entry.main(["--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"])
    decision = "deny" if '"permissionDecision": "deny"' in out.getvalue().replace('":"', '": "') else "allow"
    return decision, sum(charged), charged


def test_recheck_work_is_linear_in_the_command(tmp_path: Path, monkeypatch) -> None:
    """Parent condition (W21 last round): the re-checks' work is bounded by a counter, not a clock.
    Whatever the nesting, the characters they re-read stay within twice the command plus a fixed
    allowance, and doubling the input at most about doubles them (no superlinear growth)."""
    from lib.wrapper_writes import _RECHECK_FACTOR, _RECHECK_SLACK

    repo = _repo(tmp_path / "lin")
    totals = []
    for width in (50, 100, 200):
        command = _wide_busybox(width)
        decision, total, _ = _rechecked_chars(repo, command, monkeypatch)
        assert total > 0  # the re-checks did run
        # The allowance is checked after a line is charged, so the last line may overshoot it.
        assert total <= _RECHECK_FACTOR * len(command) + _RECHECK_SLACK + len(command), decision
        totals.append((len(command), total))
    for (len_a, tot_a), (len_b, tot_b) in zip(totals, totals[1:], strict=False):
        # characters re-read per character of input do not grow with the input
        assert tot_b / len_b <= 1.25 * tot_a / len_a + _RECHECK_SLACK / len_b


def test_recheck_allowance_exhaustion_denies(tmp_path: Path, monkeypatch) -> None:
    """Running out of the debt-w21 allowance refuses the command (fail closed), never skips."""
    from lib.wrapper_writes import _charge_line

    assert _charge_line([4096, 100], "x" * 100, "busybox applets") is None
    reason = _charge_line([4096, 100], "x" * 101, "busybox applets")
    assert reason is not None and "cannot check that many" in reason
    assert _charge_line([0, 10**6], "ls", "busybox applets") is not None  # the shared budget too
    # End to end: main allows this wide nesting (it never reads inside the quotes); the branch
    # re-reads more than its allowance and refuses with the budget reason.
    repo = _repo(tmp_path / "exh")
    # Width 200 (216 commands per inner script): debt-w22 counts the commands behind a single
    # `&` against main's 256-segment cap, so a 416-command inner script is now refused as
    # oversized before any budget runs out.
    decision, reason = _bash(repo, _wide_busybox(200), scoped=False)
    assert decision == "deny"
    assert "cannot check that many" in reason
