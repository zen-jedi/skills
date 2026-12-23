"""Worker drivers for `run drive` (P11.U6): one start / poll / cancel interface over OpenCode 2.4 HTTP, the Claude
CLI and the Antigravity CLI, plus the deterministic no-progress (stall) rule and per-wave read-only paths.

Every driver feeds the same per-worktree compare-and-swap journal (`refs/worktree/lcb-runs/<id>`, `run.py`); a wave
is integrated only through `run resume`'s own host verification (`host_verify`), whatever produced it."""

from __future__ import annotations

import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path

from . import process_group
from .git_ops import EXIT_POLICY_FAIL, LcbError, run_git

SUBPROCESS_KINDS = ("claude-cli", "antigravity-cli")
KINDS = ("opencode-http", *SUBPROCESS_KINDS)
# The wave variables lcb sets for a subprocess worker.
WAVE_ENV = ("LCB_RUN_ID", "LCB_WAVE_TASK", "LCB_WAVE_TOKEN", "LCB_WAVE_BASE")
# The caller's guard configuration, passed on so the worker's own hooks enforce what the caller's do: read by
# `guard.py` / `run.py` (`LCB_REQUIRE_SCOPE`) and by the packed hooks (`adapters/antigravity/hooks.json`,
# `adapters/git-hooks/pre-commit`: `LCB_ROOT`, `LCB_BIN`). Every other `LCB_*` (lcb-internal state and test hooks)
# and every `GIT_*` variable is dropped. `LCB_ALLOW_EXTERNAL_WRITE_PATHS` is dropped on purpose: it widens what
# the guard lets a write outside the repo root reach, an allow-list the operator set for their own session, not
# for an untrusted worker.
GUARD_ENV = ("LCB_REQUIRE_SCOPE", "LCB_ROOT", "LCB_BIN")
# Tree entries that name more than themselves: a symlink and a gitlink (submodule pointer).
_LINK_MODES = ("120000", "160000")
_OUTPUT_TAIL = 2000
_DRAIN_CHUNKS = 16  # reads of up to 64 KiB per `SubprocessDriver._drain` call


def kind(plan: dict) -> str | None:
    if "opencode" in plan:
        return "opencode-http"
    return plan["driver"]["kind"] if "driver" in plan else None


def worker_name(plan: dict) -> str | None:
    """The claim's worker for a hosted plan, or None for a manual one."""
    from .opencode import WORKER

    found = kind(plan)
    if found == "opencode-http":
        return WORKER
    return found if found in SUBPROCESS_KINDS else None


def valid_driver(value) -> bool:
    return (
        isinstance(value, dict)
        and value.keys() == {"kind", "command", "max_attempts"}
        and value["kind"] in SUBPROCESS_KINDS
        and isinstance(value["command"], list)
        and bool(value["command"])
        and all(isinstance(arg, str) and arg and "\0" not in arg for arg in value["command"])
        and type(value["max_attempts"]) is int
        and 1 <= value["max_attempts"] <= 20
    )


def valid_readonly_glob(glob) -> bool:
    """A glob that can match a repository path: nonempty after normalisation, relative, without `..` or NUL, and
    compiled by the matcher as written and case-folded (`tests/[z-a]*` would raise on every integration)."""
    from .triage import _glob_to_regex, _normalize_rel

    if not isinstance(glob, str) or "\0" in glob:
        return False
    norm = _normalize_rel(glob)
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        return False
    try:
        _glob_to_regex(glob)
        _glob_to_regex(_fold(glob))
    except re.error:
        return False
    return True


def max_attempts(plan: dict) -> int:
    return (plan.get("opencode") or plan.get("driver"))["max_attempts"]


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def empty_diff_hash(base_tree: str | None) -> str:
    """The failure identity of a round that committed nothing on the base tree."""
    return _digest({"reason": "empty_diff", "tree": base_tree})


def verification_hash(tree: str, summary: dict) -> str:
    """The failure identity of a committed tree that failed `verify` with this exit code, test count and code."""
    return _digest({"reason": "verification_failed", "tree": tree, **summary})


# The stable outcome of a hosted build candidate that `build.check_candidate` failed: the public test's counts, or
# the failed contract criteria. Diagnostics (unittest timings, checker nonces) are left out: one candidate, one
# identity.
_CANDIDATE_OUTCOME = {"public_test_failed": ("tests", "errors", "failures"), "contract_failed": ("criteria",)}


def candidate_hash(attempt: dict, tree: str | None) -> str:
    """The failure identity of a hosted build candidate: its reason, its tree (or, for a reply that delivered no
    source, the reply itself) and its stable outcome."""
    verification = attempt.get("verification") or {}
    outcome = {key: verification.get(key) for key in _CANDIDATE_OUTCOME.get(attempt.get("reason"), ())}
    if tree:
        candidate = {"tree": tree}
    else:
        candidate = {"reply_sha256": hashlib.sha256(attempt.get("text", "").encode("utf-8")).hexdigest()}
    return _digest({"reason": attempt.get("reason"), **candidate, "outcome": outcome})


def failure_hash(attempt: dict) -> str | None:
    """The failure identity of a failed attempt: its stored `error_hash`, else its reason and error."""
    if attempt.get("status") != "failed":
        return None
    return attempt.get("error_hash") or _digest({"reason": attempt.get("reason"), "error": attempt.get("error")})


def stalled(attempts: list, rounds) -> bool:
    """True when the last `rounds` attempts all failed with one failure identity (same error or an empty diff)."""
    if type(rounds) is not int or rounds < 1 or len(attempts) < rounds:
        return False
    hashes = {failure_hash(attempt) for attempt in attempts[-rounds:]}
    return len(hashes) == 1 and None not in hashes


def _fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def readonly_match(path: str, glob: str) -> bool:
    """`triage._matches_glob` (literal `[id]` paths included), widened to case and Unicode-normalisation variants:
    on a case-insensitive checkout `Tests/x.py` is `tests/x.py`."""
    from .triage import _matches_glob

    return _matches_glob(path, glob) or _matches_glob(_fold(path), _fold(glob))


def _concrete_segments(norm: str) -> list[str] | None:
    """The segments of a normalized glob with every wildcard outside a bracket expression made concrete (`x`),
    bracket text untouched: `_glob_to_regex` reads a bracket expression as a class or as its own literal text,
    so `tests/[*?]*.py` matches a path spelled `tests/[*?]x.py`. An unclosed `[`, and `[]` / `[!]` / `[^]` with
    no class member, are literal text with the wildcards after them free. None when a bracket expression spans
    a `/`, where this segment split cannot follow the matcher."""
    out: list[str] = []
    i = 0
    while i < len(norm):
        ch = norm[i]
        if ch == "[":
            end = norm.find("]", i + 1)
            body = norm[i + 1 : end] if end != -1 else ""
            members = body[1:] if body[:1] in ("!", "^") else body
            if end != -1 and members:
                if "/" in norm[i : end + 1]:
                    return None
                out.append(norm[i : end + 1])
                i = end + 1
                continue
            out.append(ch)
        elif ch == "*":
            while i + 1 < len(norm) and norm[i + 1] == "*":
                i += 1
            out.append("x")
        elif ch == "?":
            out.append("x")
        else:
            out.append(ch)
        i += 1
    return "".join(out).split("/")


def _covers_below(path: str, glob: str) -> bool:
    """True when `glob` matches a path under `path`: `path` followed by each tail of the glob's segments, with
    `*` and `?` outside a bracket expression made concrete and bracket text left to match itself, or by one
    plain name. A glob whose bracket text spans a `/` cannot be classified against the segment split, so it
    counts as covering (the read-only check fails closed)."""
    from .triage import _normalize_rel

    segments = _concrete_segments(_normalize_rel(glob))
    if segments is None:
        return True
    tails = {"x", *("/".join(segments[k:]) for k in range(len(segments)))}
    return any(readonly_match(f"{path}/{tail}", glob) for tail in tails)


def _changed_entries(root: Path, base: str | None, head: str) -> list[tuple[str, bool]]:
    """(path, is a symlink or gitlink on either side) for every path changed between `base` and `head`."""
    if base is None:
        listed = run_git(root, ["ls-tree", "-r", "-z", "--full-tree", head], check=True).stdout
        entries = []
        for record in listed.split("\0"):
            meta, _, path = record.partition("\t")
            if path:
                entries.append((path, meta.split(" ", 1)[0] in _LINK_MODES))
        return entries
    listed = run_git(
        root,
        ["diff-tree", "-r", "--no-renames", "--no-commit-id", "-z", "--ignore-submodules=none", base, head],
        check=True,
    ).stdout.split("\0")
    entries = []
    for meta, path in zip(listed[0::2], listed[1::2], strict=False):
        if meta.startswith(":") and path:
            old_mode, new_mode = meta[1:].split(" ", 2)[:2]
            entries.append((path, old_mode in _LINK_MODES or new_mode in _LINK_MODES))
    return entries


def readonly_violations(root: Path, base: str | None, head: str, globs: list[str]) -> list[str]:
    """Paths changed between `base` and `head` that match a wave's `readonly_paths`. Rename detection is off, so a
    rename away from a read-only path names the old path; mode, type (symlink) and submodule changes count. A
    symlink or gitlink (either side) also counts when a glob matches something under it: retargeting a symlinked
    `tests` or bumping a `vendor/lib` submodule changes what `tests/**` or `vendor/lib/**` names. A regular path
    needs no such check: `-r` lists every file of a directory it replaces or is replaced by."""
    if not globs:
        return []
    return sorted({
        path
        for path, link in _changed_entries(root, base, head)
        if any(readonly_match(path, g) or (link and _covers_below(path, g)) for g in globs)
    })


def readonly_error(task: str, paths: list[str]) -> LcbError:
    return LcbError(
        f"Wave {task} changed read-only paths {', '.join(paths)}; lcb did not verify or integrate it and the "
        "journal is unchanged. Next: drop those changes from the wave's commit, then `run resume` again.",
        EXIT_POLICY_FAIL,
        code="readonly_path_modified",
        details={"task": task, "paths": paths},
    )


def resolve_command(plan: dict) -> str:
    """The absolute path of the driver's argv[0] on PATH, or exit 3 `driver_unavailable`."""
    driver = plan["driver"]
    found = shutil.which(driver["command"][0])
    if found is None:
        raise LcbError(
            f"The {driver['kind']} driver needs `{driver['command'][0]}` on PATH; lcb started no worker.",
            EXIT_POLICY_FAIL,
            code="driver_unavailable",
            details={"kind": driver["kind"], "command": list(driver["command"])},
        )
    return os.path.abspath(found)


def worker_env(extra: dict[str, str]) -> dict[str, str]:
    """The caller's environment without `GIT_*` and `LCB_*` (except its guard configuration, `GUARD_ENV`), plus
    exactly the wave variables in `extra`."""
    if set(extra) - set(WAVE_ENV):
        raise ValueError(f"unexpected worker variables {sorted(set(extra) - set(WAVE_ENV))}")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "LCB_")) or k in GUARD_ENV}
    env.update(extra)
    return env


class SubprocessDriver:
    """A CLI worker (Claude CLI, Antigravity CLI) run in the run's worktree in its own process group, with the
    prompt on stdin (never in argv). The whole group is killed at the deadline and once the worker has exited.

    Its stdout and stderr go to one pipe that `poll` drains while it waits, keeping only the last `_OUTPUT_TAIL`
    bytes: a chatty worker neither blocks on a full pipe nor grows anything lcb stores. The wait for output is a
    `selectors` selector (epoll on Linux), not `select.select`, which refuses any descriptor at or above
    `FD_SETSIZE` (1024): a host process holding many descriptors gets a pipe numbered above it."""

    def __init__(self, plan: dict):
        self.plan = plan
        self.kind = plan["driver"]["kind"]
        self.command = list(plan["driver"]["command"])
        self.proc: subprocess.Popen | None = None
        self._owns_group = False
        self._output: int | None = None  # the pipe's read end, non-blocking; None once at EOF or closed
        self._selector: selectors.BaseSelector | None = None  # watches `_output`; closed with it
        self._tail = bytearray()

    def start(self, root: Path, attempt: dict, env_extra: dict[str, str]) -> None:
        exe = resolve_command(self.plan)
        env = worker_env(env_extra)
        # The prompt is a file, not a pipe: a worker that never reads stdin cannot block lcb.
        with tempfile.TemporaryFile() as prompt:
            prompt.write(attempt["prompt"].encode("utf-8"))
            prompt.seek(0)
            try:
                self.proc = subprocess.Popen(
                    [exe, *self.command[1:]],
                    cwd=root,
                    env=env,
                    stdin=prompt,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                raise LcbError(
                    f"The {self.kind} driver `{exe}` could not start ({exc.strerror or exc}); lcb started no worker.",
                    EXIT_POLICY_FAIL,
                    code="driver_unavailable",
                    details={"kind": self.kind, "command": self.command},
                ) from exc
        self._owns_group = True
        self._output = self.proc.stdout.fileno()
        self._tail = bytearray()
        try:
            os.set_blocking(self._output, False)
            self._selector = selectors.DefaultSelector()
            self._selector.register(self._output, selectors.EVENT_READ)
        except BaseException:
            self.cancel()  # no worker, pipe or selector outlives a start that failed
            raise

    def _drain(self, timeout: float) -> bool:
        """Read what the pipe holds (at most `_DRAIN_CHUNKS` reads, so a worker that writes as fast as lcb reads
        cannot hold `poll` past its deadline), waiting up to `timeout` for the first byte; keep only the last
        `_OUTPUT_TAIL` bytes. True when anything was read; at EOF the pipe is closed."""
        if self._output is None:
            if timeout > 0:
                time.sleep(timeout)
            return False
        if timeout > 0:
            assert self._selector is not None
            self._selector.select(timeout)
        got = False
        for _ in range(_DRAIN_CHUNKS):
            try:
                chunk = os.read(self._output, 65536)
            except BlockingIOError:
                return got
            if not chunk:
                self._close_output()
                return got
            got = True
            self._tail += chunk[-_OUTPUT_TAIL:]
            del self._tail[:-_OUTPUT_TAIL]
        return got

    def _close_output(self) -> None:
        """Unregister the pipe, close the selector, then close the pipe; safe to call on any path."""
        fd, self._output = self._output, None
        selector, self._selector = self._selector, None
        try:
            if selector is not None:
                try:
                    if fd is not None and fd in selector.get_map():
                        selector.unregister(fd)
                finally:
                    selector.close()
        finally:
            if self.proc is not None and self.proc.stdout is not None:
                self.proc.stdout.close()

    def _exited(self) -> bool:
        """Never reap here. The result is consumed only after the group sweep."""
        assert self.proc is not None
        if self.proc.returncode is not None or not self._owns_group:
            self._owns_group = False
            raise process_group.OwnershipLost()
        try:
            return process_group.exited(self.proc.pid)
        except process_group.OwnershipLost:
            self._owns_group = False
            raise

    def poll(self, deadline: float) -> tuple[str, dict]:
        assert self.proc is not None
        while not self._exited():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.cancel()
                return "pending", {"reason": "wait_timeout"}
            self._drain(min(0.05, remaining))
        code = self._finish_group(exited=True)
        # The group is gone, so what it wrote is in the pipe; a process that left the group may keep it open (no
        # EOF) and keep writing, so drain only until the pipe is empty, for at most one second.
        settle = time.monotonic() + 1.0
        while self._drain(0) and time.monotonic() < settle:
            pass
        if self._output is not None:
            self._close_output()
        text = bytes(self._tail).decode("utf-8", "replace")
        self._tail = bytearray()
        return "answered", {"exit_code": code, "text": text}

    def _finish_group(self, *, exited: bool = False) -> int:
        assert self.proc is not None and self._owns_group
        self._owns_group = False
        try:
            if not exited:
                process_group.exited(self.proc.pid)  # cancel can run before the first poll
            process_group.send(self.proc, signal.SIGKILL)
        except process_group.OwnershipLost:
            raise
        except LcbError:
            process_group.abort_leader(self.proc)
            raise
        return self.proc.wait()

    def cancel(self) -> None:
        try:
            if self._owns_group and self.proc is not None and self.proc.returncode is None:
                self._finish_group()
        finally:
            self._close_output()


class OpenCodeDriver:
    """OpenCode 2.4 HTTP (`opencode.py`), unchanged: one immutable prompt per session, observed until idle."""

    kind = "opencode-http"

    def __init__(self, plan: dict, *, receive=None):
        from . import opencode

        self._receive = opencode.receive if receive is None else receive
        self.server = plan["opencode"]["server"]
        self.root: Path | None = None
        self.attempt: dict | None = None

    def start(self, root: Path, attempt: dict, env_extra: dict[str, str] | None = None) -> None:
        self.root, self.attempt = root, attempt

    def poll(self, deadline: float) -> tuple[str, dict]:
        assert self.root is not None and self.attempt is not None
        return self._receive(self.server, self.root, self.attempt, deadline)

    def cancel(self) -> None:
        """The session keeps its single turn; a later `run drive` observes it again instead of resubmitting."""


def for_plan(plan: dict, *, receive=None):
    found = kind(plan)
    if found == "opencode-http":
        return OpenCodeDriver(plan, receive=receive)
    if found in SUBPROCESS_KINDS:
        return SubprocessDriver(plan)
    raise LcbError("The run plan has no driver.", EXIT_POLICY_FAIL, code="no_opencode_host")
