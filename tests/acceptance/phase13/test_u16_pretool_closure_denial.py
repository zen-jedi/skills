"""P13.U16 (FOLLOWUPS line 330): the pretool hooks deny writes to locked-link closure paths.

P13.U7 made the stop hook, `pre-commit`, `pre-push` and CI report a changed path in the locked link
closure as `locked_test_modified` with `via`, but left the pretool hooks out (owner decision 2 chose
"not in this unit", deferring the denial): `_check_proposed_write` checks the direct
`locked_test_paths` match, `allowed_paths` and the nontest cap, never the closure, so an agent can
rewrite or delete the target of a locked symlink through any write tool and the denial arrives only
at the stop hook, after the edit is on disk. P13.U16 closes that: every pretool mode and the shell
guard's write checks deny a write, rename or removal whose target is in the closure read from the
locked base `B` per call — never the working tree — exactly as they deny a direct locked path today.
The core property the working-tree tests pin: the closure comes from `B`'s tree, so retargeting or
removing the locked link in the working tree (uncommitted) cannot shrink it, and a working-tree link
to a path `B` does not have adds nothing.

Behavioral: the public `lcb.py triage`, `guard`, `guard --mode cli` and `guard --mode hook-*-pretool`
CLI as subprocesses on synthetic repos built with `p13_helpers`, whose locked `tests/test_locked.py`
is a committed symlink to `../suite/cases.py` (the P13.U7 fixture shape).

Planted negative controls (RED on `8f3a687`): a Write, an Edit, a `rm` and a `mv` into the closure
path `suite/cases.py`; the same write through the `hook-pretool` and `hook-claude-pretool` modes; and
the same write after the locked link is retargeted or removed in the working tree without committing.
Review round 2 adds: the closure read from the locked base `B` while HEAD's link target differs (a
committed retarget after triage, with re-triage keeping the pinned locked base); the same denial
through `hook-opencode-pretool`'s own payload shape (`tool`/`args` with `filePath`); and the per-chain
partial rule (a path reached by a resolved and an unresolved link is denied, one reached only by an
unresolved link is not; the stop-hook side of that fixture is its own control). Positive regression controls (pass before and after): a working-tree link to
a path `B` does not have does not deny writes to it; the locked link itself keeps today's
direct-match denial; a closure path locked directly as well keeps the direct-match reason, not a
closure reason (the check order); an unlocked sibling stays writable; a repo whose locked path is a
regular file keeps byte-identical decisions; the stop hook still reports the closure edit with `via`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from p13_helpers import LCB, clean_env, git, lcb, new_repo, write

PY = sys.executable
VERIFY = "true"
LINK = "tests/test_locked.py"
TARGET = "suite/cases.py"
TWO_TESTS = (
    "from src.app import f\n\n\n"
    "def test_f():\n    assert f() == 1\n\n\n"
    "def test_g():\n    assert f() + 1 == 2\n"
)
FILES = {
    ".gitignore": ".lcb/\n__pycache__/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    TARGET: TWO_TESTS,
    "suite/helpers.py": "VALUE = 1\n",
}


def _repo(tmp_path: Path, *, link: bool = True) -> Path:
    """The P13.U7 fixture shape: `tests/test_locked.py -> ../suite/cases.py`, all committed."""
    repo = new_repo(tmp_path / "repo", FILES)
    (repo / "tests").mkdir(exist_ok=True)
    if link:
        (repo / LINK).symlink_to("../suite/cases.py")
    else:
        write(repo, LINK, TWO_TESTS)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "lock a symlinked test")
    return repo


def _triage(repo: Path, *locked: str) -> None:
    args = ("--locked-tests", *locked) if locked else ()
    lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "suite/**", "tests/**",
        "--verification-cmd", VERIFY, *args, rc=0)


def _pretool(repo: Path, mode: str, tool: str, tool_input: dict) -> tuple[str, str]:
    """(permission decision, reason) from one pretool hook call.

    The payload shape is each host's own (as `tests/unit/test_false_blocks.py` and
    `tests/unit/test_verify_guard.py` build them): the legacy `hook-pretool` reads `toolCall`; the
    Claude and zcode modes read `tool_name`/`tool_input`; OpenCode reads `tool`/`args`. Claude Code
    prints `{}` for an allow (no objection), never a granted "allow"; a deny carries
    `permissionDecision: "deny"` and its reason.
    """
    if mode == "hook-pretool":
        payload = {"cwd": str(repo), "toolCall": {"name": tool, "args": tool_input}}
    elif mode == "hook-opencode-pretool":
        payload = {"cwd": str(repo), "tool": tool, "args": tool_input}
    else:
        payload = {"cwd": str(repo), "tool_name": tool, "tool_input": tool_input}
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", mode],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"), input=json.dumps(payload),
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    hook = out.get("hookSpecificOutput", {})
    decision = hook.get("permissionDecision") or out.get("decision", "missing")
    reason = str(hook.get("permissionDecisionReason") or out.get("reason", ""))
    if mode == "hook-claude-pretool" and out == {}:
        return "allow", ""
    return decision, reason


def _write_call(repo: Path, rel: str) -> dict:
    return {"file_path": rel, "content": "x"}


def _bash_call(repo: Path, command: str) -> dict:
    return {"command": command}


# --- RED: the pretool hooks deny closure writes ---------------------------------------------------------


def test_pretool_denies_a_write_to_a_closure_path(tmp_path: Path) -> None:
    """The attack of FOLLOWUPS line 330: `suite/cases.py` is in `allowed_paths` (so the scope check
    passes) and supplies the locked link's tests, so only the closure can deny — and today nothing
    does until the stop hook."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "deny", reason
    assert "locked test path" in reason and TARGET in reason, reason
    assert LINK in reason, reason  # the denial names the link that reaches the path


def test_pretool_denies_an_edit_and_a_removal_of_a_closure_path(tmp_path: Path) -> None:
    """An in-place edit and a shell removal of the closure path are denied too: every write path
    routes through the same check."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Edit",
                                {"file_path": TARGET, "content": "x"})
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Bash", _bash_call(repo, f"rm {TARGET}"))
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason


def test_pretool_denies_a_rename_into_a_closure_path(tmp_path: Path) -> None:
    """A rename whose destination is a closure path overwrites the locked tests: the destination
    check denies it (today allowed)."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Bash",
                                _bash_call(repo, f"mv src/app.py {TARGET}"))
    assert decision == "deny", reason
    assert TARGET in reason, reason


def test_every_pretool_mode_denies_a_closure_write(tmp_path: Path) -> None:
    """The denial is not zcode-specific: the plain `hook-pretool` and `hook-claude-pretool` modes
    route writes through the same check."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    for mode, tool in (("hook-pretool", "write_to_file"), ("hook-claude-pretool", "Write")):
        decision, reason = _pretool(repo, mode, tool, _write_call(repo, TARGET))
        assert decision == "deny", (mode, reason)
        assert TARGET in reason and LINK in reason, (mode, reason)


# --- RED: the closure comes from the base, never the working tree ---------------------------------------


def test_the_closure_comes_from_the_base_not_the_working_tree_retarget(tmp_path: Path) -> None:
    """The core property: the locked link is retargeted in the working tree (uncommitted) to
    `suite/newpath.py`, then a write to `suite/cases.py` — the path the link pointed to in `B` —
    must still be denied. Today it is allowed (the pretool path never reads the closure at all);
    a closure read from the working tree would shrink on the retarget and allow it too."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    write(repo, "suite/newpath.py", "def test_new():\n    assert True\n")
    (repo / LINK).unlink()
    (repo / LINK).symlink_to("../suite/newpath.py")
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason


def test_the_closure_comes_from_the_base_not_the_working_tree_removal(tmp_path: Path) -> None:
    """The same property under removal: the locked link is deleted in the working tree
    (uncommitted), then a write to `suite/cases.py` must still be denied — `B`'s tree still holds
    the link. Today it is allowed."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    (repo / LINK).unlink()
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason


def test_a_working_tree_link_to_a_new_path_does_not_deny(tmp_path: Path) -> None:
    """Control (the reverse of the retarget): a working-tree link (uncommitted) pointing at
    `suite/brandnew.py`, a path `B` does not have, must not deny writes to that path — the closure
    is `B`'s, so a link planted after `B` adds nothing. Over-blocking here would mean the closure
    was read from the working tree."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    write(repo, "suite/brandnew.py", "def test_brandnew():\n    assert True\n")
    (repo / LINK).unlink()
    (repo / LINK).symlink_to("../suite/brandnew.py")
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write",
                                _write_call(repo, "suite/brandnew.py"))
    assert decision == "allow", reason


# --- Controls (pass today, must keep passing) -----------------------------------------------------------


def test_a_write_to_a_regular_locked_file_keeps_today_s_denial(tmp_path: Path) -> None:
    """The direct `locked_test_paths` match keeps today's denial and reason: a scope whose locked
    path is a regular file denies a write to it with the direct-match reason (no link named), so the
    closure check cannot have swallowed it."""
    repo = _repo(tmp_path, link=False)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, LINK))
    assert decision == "deny", reason
    assert "locked test path" in reason and LINK in reason, reason
    assert "reached through" not in reason, reason  # the direct match, not the closure


def test_an_unlocked_sibling_stays_writable(tmp_path: Path) -> None:
    """No over-locking: a file beside the closure path, in `allowed_paths`, stays writable."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, "suite/helpers.py"))
    assert decision == "allow", reason


def test_a_repo_with_no_locked_symlinks_keeps_byte_identical_decisions(tmp_path: Path) -> None:
    """The closure is empty when the locked path is a regular file: the same write is allowed
    exactly as today (P13.U7's compatibility clause, now for the pretool path). A scope with no
    locked patterns computes no closure at all — the same observable."""
    repo = _repo(tmp_path, link=False)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "allow", reason
    repo2 = _repo(tmp_path.parent / (tmp_path.name + "-nolock"))
    _triage(repo2)
    decision, reason = _pretool(repo2, "hook-zcode-pretool", "Write", _write_call(repo2, TARGET))
    assert decision == "allow", reason


def test_the_stop_hook_still_reports_the_closure_edit(tmp_path: Path) -> None:
    """P13.U7 unchanged: after a working-tree edit to the closure path, the local guard reports
    `locked_test_modified` with `via` naming the link."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    write(repo, TARGET, "def test_trivial():\n    assert True\n")
    rc, out = lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    hits = [v for v in out.get("violations", [])
            if v.get("code") == "locked_test_modified" and v.get("path") == TARGET]
    assert hits and hits[0].get("via") == LINK, out


# --- Review round 2: B vs HEAD, the OpenCode payload, the check order, the per-chain partial rule ---


def test_the_closure_is_read_from_the_locked_base_not_head(tmp_path: Path) -> None:
    """Review round 2, B vs HEAD: after triage the locked link is retargeted and the retarget is
    committed, so HEAD's link points at `suite/newpath.py` while the locked base `B` still holds
    `tests/test_locked.py -> ../suite/cases.py` (re-triage keeps the pinned locked base —
    `triage.py` ~2239-2241: an active scope with locked tests keeps its `locked_tests_base_ref`;
    `scope lock-tests` instead moves the pin). A write to `suite/cases.py` — the path only `B`'s
    link reaches — must still be denied: a closure read from HEAD would follow the committed
    retarget and allow it. A write to `suite/newpath.py` — the path only HEAD's link reaches —
    must stay allowed: a closure read from `B` and HEAD together would deny it. Today the pretool
    path allows both (nothing reads the closure at all)."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    write(repo, "suite/newpath.py", "def test_new():\n    assert True\n")
    (repo / LINK).unlink()
    (repo / LINK).symlink_to("../suite/newpath.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "retarget the locked link")
    _triage(repo, LINK)  # keeps the pinned locked base: B predates the committed retarget
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason
    # and the reverse: HEAD's new target is not in B's closure, so it stays writable — a closure
    # read from B and HEAD together would deny this too
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write",
                                _write_call(repo, "suite/newpath.py"))
    assert decision == "allow", reason


def test_the_opencode_pretool_payload_denies_a_closure_write(tmp_path: Path) -> None:
    """Review round 2, OpenCode: the same closure denial through `hook-opencode-pretool`, whose
    payload shape is its own (`{"tool": ..., "args": ...}`, the write key `filePath` — as
    `tests/unit/test_verify_guard.py::test_hook_opencode_pretool_and_stop` builds it), so the
    fourth pretool host is exercised, not just named in the mode list. Today it allows both the
    write and the shell removal."""
    repo = _repo(tmp_path)
    _triage(repo, LINK)
    decision, reason = _pretool(repo, "hook-opencode-pretool", "write", {"filePath": TARGET})
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason
    decision, reason = _pretool(repo, "hook-opencode-pretool", "bash", _bash_call(repo, f"rm {TARGET}"))
    assert decision == "deny", reason
    assert TARGET in reason and LINK in reason, reason


def test_a_directly_locked_closure_path_keeps_the_direct_match_reason(tmp_path: Path) -> None:
    """Review round 2, the check order: this scope locks both the link and its target
    (`--locked-tests tests/test_locked.py suite/cases.py`), so `suite/cases.py` is a closure path
    AND matches `locked_test_paths` directly — and the direct match must win: the denial reason is
    today's direct-match text, with no link named, exactly as the contract's ordering clause
    (direct match before the closure check) requires. A closure check that ran first would name the
    link and flip this reason, so the control is discriminating where the regular-locked-file
    control (a scope with no symlink at all) is not."""
    repo = _repo(tmp_path)
    _triage(repo, LINK, TARGET)
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "deny", reason
    assert "locked test path" in reason and TARGET in reason, reason
    assert LINK not in reason and "reached through" not in reason, reason  # the direct match won


def test_a_path_reached_by_a_resolved_and_an_unresolved_link_is_denied(tmp_path: Path) -> None:
    """Review round 2, the per-chain partial rule: the pretool denial is decided per chain, not per
    link and not per path. This scope holds two locked links to `suite/cases.py` — the resolved
    `tests/test_locked.py -> ../suite/cases.py` and the unresolved
    `tests/test_zdangling.py -> ../suite/cases.py/inner.py` (a file met where a directory component
    was needed, so its chain is `dangling` and only its partial closure names the path) — so the
    write is denied through the resolved chain even though another chain over the same path failed.
    The unresolved link sorts AFTER the resolved one (`_resolve_chain` walks locked links in
    ls-tree path order and a per-path filter that keeps whichever link wrote last would leave the
    dangling link's entry in the closure, so a reason naming it would still deny — hence the
    `LINK in reason` assertion, which only the resolved chain satisfies). Its sibling
    `suite/plain.py`, reached only by the unresolved
    `tests/test_zdangling2.py -> ../suite/plain.py/inner.py`, stays allowed (the fully-resolved
    rule). The stop-hook side of this fixture is pinned by its own control below."""
    repo = _repo(tmp_path)
    (repo / "tests/test_zdangling.py").symlink_to(f"../{TARGET}/inner.py")
    (repo / "tests/test_zdangling2.py").symlink_to("../suite/plain.py/inner.py")
    write(repo, "suite/plain.py", "VALUE = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add unresolved locked links over the same file")
    _triage(repo, LINK, "tests/test_zdangling.py", "tests/test_zdangling2.py")
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, TARGET))
    assert decision == "deny", reason  # the resolved chain reaches it, so the write is denied
    assert TARGET in reason and LINK in reason, reason  # the reason names the resolved link
    decision, reason = _pretool(repo, "hook-zcode-pretool", "Write", _write_call(repo, "suite/plain.py"))
    assert decision == "allow", reason  # only the unresolved chain reaches it: per chain, not per path


def test_the_stop_hook_still_reports_the_partial_and_resolved_chains(tmp_path: Path) -> None:
    """Control (P13.U7 unchanged, passes today): the stop-hook side of the per-chain fixture —
    after working-tree edits to both paths, the local guard reports `suite/cases.py` as
    `locked_test_modified` (with `via` the dangling link: `locked_link_closure` walks locked links
    in ls-tree path order and `_resolve_chain` overwrites `closure[candidate] = link`, so the
    partial entry of the later-sorting `tests/test_zdangling.py` is the one the map keeps — the
    behaviour of today's P13.U7 code, which this control freezes) and `suite/plain.py` with `via` the dangling link that reached it, and
    lists both dangling links as `locked_test_link_unresolved`."""
    repo = _repo(tmp_path)
    (repo / "tests/test_zdangling.py").symlink_to(f"../{TARGET}/inner.py")
    (repo / "tests/test_zdangling2.py").symlink_to("../suite/plain.py/inner.py")
    write(repo, "suite/plain.py", "VALUE = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add unresolved locked links over the same file")
    _triage(repo, LINK, "tests/test_zdangling.py", "tests/test_zdangling2.py")
    write(repo, TARGET, "def test_trivial():\n    assert True\n")
    write(repo, "suite/plain.py", "VALUE = 3\n")
    rc, out = lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    hits = [v for v in out.get("violations", [])
            if v.get("code") == "locked_test_modified" and v.get("path") == TARGET]
    assert hits and hits[0].get("via") == "tests/test_zdangling.py", out  # the entry the map kept
    plain = [v for v in out.get("violations", [])
             if v.get("code") == "locked_test_modified" and v.get("path") == "suite/plain.py"]
    assert plain and plain[0].get("via") == "tests/test_zdangling2.py", out
    unresolved = {v.get("path") for v in out.get("violations", [])
                  if v.get("code") == "locked_test_link_unresolved"}
    assert unresolved == {"tests/test_zdangling.py", "tests/test_zdangling2.py"}, out
