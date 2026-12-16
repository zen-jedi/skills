"""Core Git, path-safety, exit-code, and JSON-output primitives (Python 3 stdlib only)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import ExitStack, contextmanager
from enum import IntEnum
from fnmatch import fnmatch
from functools import cache, partial
from pathlib import Path, PurePosixPath
from typing import Any, TextIO


class ExitCode(IntEnum):
    """Deterministic LCB CLI exit codes."""

    OK = 0
    INTERNAL = 1
    CLI_ERROR = 2
    POLICY_FAIL = 3
    STOP_FOR_HUMAN = 4
    MISSING_BINARY = 5


EXIT_OK = int(ExitCode.OK)
EXIT_INTERNAL = int(ExitCode.INTERNAL)
EXIT_CLI_ERROR = int(ExitCode.CLI_ERROR)
EXIT_POLICY_FAIL = int(ExitCode.POLICY_FAIL)
EXIT_STOP_FOR_HUMAN = int(ExitCode.STOP_FOR_HUMAN)
EXIT_MISSING_BINARY = int(ExitCode.MISSING_BINARY)

_TEST_DIR_SEGMENTS = frozenset({"tests", "__tests__", "__mocks__"})
# `test/` and `spec/` hold tests only at a test root: the first path segment (`test/`, `spec/`) or right
# under `src/` (`src/test/java/`), so `src/commands/test/run.ts` stays a source file.
_TEST_ROOT_SEGMENTS = frozenset({"test", "spec"})
# Directories that test and lint tools fill on every run. Untracked files inside them are not part of
# the change: `verify` does not count them as tree mutation and the guard does not count them as edits.
TOOL_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"})


def is_tool_cache_file(relpath: str) -> bool:
    """True when a repo-relative file lies inside a tool cache directory.

    Only directory components count, never the file name, so a file or symlink named `__pycache__`
    is not a cache. Inside `__pycache__` only `*.pyc` counts: a `.py` there is importable source.
    Callers apply this to untracked files only; a tracked file in a cache directory always counts.
    """
    # git separates with `/` on every platform; a backslash is part of a name, never a separator.
    parts = PurePosixPath(str(relpath)).parts
    for idx, part in enumerate(parts[:-1]):
        if part in TOOL_CACHE_DIRS:
            return part != "__pycache__" or (idx == len(parts) - 2 and parts[-1].endswith(".pyc"))
    return False


class LcbError(Exception):
    """Structured error carrying a deterministic exit code for JSON emission."""

    def __init__(
        self,
        message: str,
        exit_code: int = EXIT_INTERNAL,
        *,
        code: str = "lcb_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = int(exit_code)
        self.code = code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Serialize error into a machine-readable JSON payload."""
        payload: dict[str, Any] = {
            "ok": False,
            "error": self.message,
            "code": self.code,
            "exit_code": self.exit_code,
        }
        if self.details:
            payload["details"] = self.details
        if "violations" in self.details:  # a refusal reads like the guard's own violations
            payload["violations"] = self.details["violations"]
        return payload


def diag(message: str) -> None:
    """Emit a diagnostic line to stderr so stdout remains strict JSON."""
    sys.stderr.write(f"{message}\n")
    sys.stderr.flush()


def json_emit(
    payload: Any,
    pretty: bool = False,
    stream: TextIO | None = None,
) -> None:
    """Emit compact single-line JSON (or indented JSON when pretty=True) to stdout.

    A stream that cannot carry non-ASCII characters (PYTHONIOENCODING=ascii:strict) gets the same JSON
    with backslash-u escapes instead of crashing mid-emit (CU-06); every other stream keeps the raw
    characters.
    """
    out = stream if stream is not None else sys.stdout

    def serialize(ensure_ascii: bool) -> str:
        return (
            json.dumps(payload, indent=2, ensure_ascii=ensure_ascii)
            if pretty
            else json.dumps(payload, separators=(",", ":"), ensure_ascii=ensure_ascii)
        )

    serialized = serialize(False)
    try:
        out.write(f"{serialized}\n")
    except UnicodeEncodeError:
        serialized = serialize(True)
        out.write(f"{serialized}\n")
    out.flush()


# Passed to every git call: lcb runs outside the sandbox (hooks, `triage`, `scope`), so repository config
# must not make git run a program. `-c` outranks every config file. The last pair only silences the hint git
# prints for the empty graft file every call reads (`GIT_GRAFT_ENV`).
GIT_SAFETY_ARGS = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                   "-c", "advice.graftFileDeprecated=false")

# Set on every git process lcb starts, over any caller's value: git takes its graft file from here, so a planted
# `<git-dir>/info/grafts` (or a `GIT_GRAFT_FILE` in lcb's own environment) changes no parent lcb sees. `/dev/null`
# always reads as empty, where a missing path could be created later. Commands lcb runs for the human
# (`verify_commands`, `ci_commands`, the prove-test runner) do not get it (`without_graft_env`; see
# `guard.run_verification`, `ci_guard._run_ci_commands`, `prove_test._run_in`).
GIT_GRAFT_ENV = {"GIT_GRAFT_FILE": os.devnull}

# Removed from the environment of every git process lcb starts: git reads `GIT_SHALLOW_FILE` in place of
# `<git-dir>/shallow`, so a caller's value would cut history short without the file `check_shallow` looks for.
GIT_ENV_UNSET = ("GIT_SHALLOW_FILE",)

# The only `GIT_*` variables of lcb's own environment that reach a git process lcb starts: config file
# locations with git's `~/.gitconfig` authority, a limit on discovery, git's trace, and identity (none
# changes an object lcb reads); everything else is dropped, so whoever controls lcb's environment cannot
# redirect git at another object store, index or config; `GIT_INDEX_FILE` passes only in `pre-commit` mode.
GIT_ENV_ALLOW = frozenset(
    ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_CEILING_DIRECTORIES", "GIT_TRACE",
     "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
     "GIT_COMMITTER_DATE"))
_ALLOW_INDEX_FILE = [False]  # `guard --mode pre-commit` sets it; `forget_git_dirs` resets it


def allow_git_index_file(allowed: bool) -> None:
    """Let `run_git` pass the caller's `GIT_INDEX_FILE` (`guard --mode pre-commit` only)."""
    _ALLOW_INDEX_FILE[0] = allowed


def _base_git_env() -> dict[str, str]:
    """`os.environ` without the caller's `GIT_*` except `GIT_ENV_ALLOW` (and `GIT_INDEX_FILE` when allowed)."""
    keep = GIT_ENV_ALLOW | ({"GIT_INDEX_FILE"} if _ALLOW_INDEX_FILE[0] else frozenset())
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in keep}


# lcb runs `git` and `ssh-keygen` from fixed system directories, never from the caller's PATH: a fake
# binary earlier on PATH could answer anything (a "not a repository", a good signature). Windows keeps
# the PATH lookup.
SYSTEM_BIN_PATH = os.pathsep.join(("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin"))


def system_binary(name: str) -> str | None:
    """Absolute path of `name` in the system directories (PATH on Windows), or None."""
    return shutil.which(name, path=None if os.name == "nt" else SYSTEM_BIN_PATH)


def bin_search_path() -> str:
    """Where `system_binary` looks, for error messages."""
    return "PATH" if os.name == "nt" else SYSTEM_BIN_PATH


WORKTREE_RECORDS = "worktrees"  # `<common dir>/lcb/worktrees/<key>.json`: each worktree `lcb worktree create` made

# Name of the per-creation generation marker written inside a recorded worktree's git admin dir, and the shape
# of the token itself (`secrets.token_hex(16)`: 32 lowercase hex digits of cryptographic randomness).
GENERATION_MARKER = "lcb-generation"
_VALID_GENERATION = re.compile(r"[0-9a-f]{32}\Z")


def _foreign_git_dir(top: Path, why: str) -> LcbError:
    reason = f"lcb cannot tell which git dir belongs to {top}: {why}"
    hint = (
        "work in the main repository, or in a worktree made by `lcb.py worktree create <name>` (lcb recognises a "
        "linked worktree only from the record that command writes, never from the .git file the agent can rewrite)"
    )
    return LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="foreign_git_dir",
                    details={"repo_root": str(top), "reason": reason, "next": hint})


def _is_real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def _looks_like_a_git_dir(path: Path) -> bool:
    """What git's discovery requires of a `.git` directory before using it: `HEAD`, `objects/` and `refs/`."""
    return (path / "HEAD").is_file() and _is_real_dir(path / "objects") and _is_real_dir(path / "refs")


def worktree_index_dir() -> Path | None:
    """`$HOME/.local/state/lcb/worktrees`: where `lcb worktree create` notes which main git dir holds a worktree's
    record. It is outside every repository, so an agent sandboxed to its project cannot add to it."""
    home = os.environ.get("HOME", "")
    return Path(home) / ".local" / "state" / "lcb" / "worktrees" if os.path.isabs(home) else None


def worktree_key(top: Path) -> str:
    """File name (without `.json`) of the index entry and the record for the worktree at `top` (resolved)."""
    return hashlib.sha256(str(top).encode("utf-8")).hexdigest()[:32]


def _read_json_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(read_regular_file(path).decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _recorded_worktree_git_dirs(top: Path) -> tuple[Path, Path]:
    """(git dir, common dir) of a linked worktree `lcb worktree create` recorded; its `.git` file is never read.

    The per-user index entry names the main git dir; that git dir's `lcb/worktrees` record must name the same
    path and its admin dir `<common>/worktrees/<id>`, whose `gitdir` must name `top/.git` back (only checked:
    a rewritten one makes lcb refuse, never choose another directory). Anything else is `foreign_git_dir`.
    """
    key, index = worktree_key(top), worktree_index_dir()
    entry = _read_json_file(index / f"{key}.json") if index is not None else None
    raw_common = entry.get("git_common_dir") if entry and entry.get("path") == str(top) else None
    common = Path(raw_common) if isinstance(raw_common, str) and os.path.isabs(raw_common) else None
    if common is None or not (_is_real_dir(common) and _looks_like_a_git_dir(common) and _is_real_dir(common / "lcb")):
        raise _foreign_git_dir(top, "its .git is a file (a linked worktree), which lcb never reads, and "
                                    "`lcb worktree create` has no record of it")
    record = _read_json_file(common / "lcb" / WORKTREE_RECORDS / f"{key}.json")
    raw_own = record.get("git_dir") if record and record.get("path") == str(top) else None
    own = Path(raw_own) if isinstance(raw_own, str) else None
    if own is None or own != common / "worktrees" / own.name or not _is_real_dir(own):
        raise _foreign_git_dir(top, f"the worktree record under {common / 'lcb'} does not name its git dir")
    if record.get("git_dir_id") != _dir_id(own):  # a plain `git worktree add` reusing the name gets a new dir
        raise _foreign_git_dir(top, f"{own} is not the git dir `lcb worktree create` recorded for it")
    # New records carry a per-creation generation token, mirrored by a private marker file in the admin dir:
    # a git admin dir recreated at the same path with the same inode would no longer carry the marker. Records
    # without the field (written before the token existed) keep their previous behaviour.
    if "generation" in record:  # only an absent key is legacy; an explicit null is malformed
        generation = record["generation"]
        if not isinstance(generation, str) or not _VALID_GENERATION.fullmatch(generation):
            raise _foreign_git_dir(top, f"the worktree record under {common / 'lcb'} has an invalid generation token")
        try:
            marker = read_regular_file(own / GENERATION_MARKER).decode("utf-8")
        except (OSError, UnicodeDecodeError):
            marker = None
        if marker != generation + "\n":
            raise _foreign_git_dir(top, f"{own / GENERATION_MARKER} does not match the recorded generation token")
    try:
        backlink = Path(read_regular_file(own / "gitdir").decode("utf-8").strip())
    except (OSError, UnicodeDecodeError):
        backlink = None
    if backlink is None or not backlink.is_absolute() or backlink.resolve() != top / ".git":
        raise _foreign_git_dir(top, f"{own / 'gitdir'} does not name {top / '.git'}")
    return own, common


def _dir_id(path: Path) -> str | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    return f"{st.st_dev}:{st.st_ino}"


def record_worktree(top: Path, own: Path, common: Path) -> None:
    """Record a worktree `lcb worktree create` just made: under `<common>/lcb/worktrees` and in the index."""
    index = worktree_index_dir()
    if index is None:
        raise LcbError("HOME is not an absolute path, so lcb cannot record the worktree it made", EXIT_CLI_ERROR,
                       code="no_worktree_index", details={"path": str(top)})
    key = worktree_key(top)
    generation = secrets.token_hex(16)  # fresh per creation: never a timestamp, ref name or git activity
    write_state_file(own, GENERATION_MARKER, generation + "\n")
    write_state_file(common, f"lcb/{WORKTREE_RECORDS}/{key}.json",
                     json.dumps({"path": str(top), "git_dir": str(own), "git_dir_id": _dir_id(own),
                                 "generation": generation}, sort_keys=True) + "\n")
    index.mkdir(parents=True, exist_ok=True)
    write_state_file(index, f"{key}.json", json.dumps({"path": str(top), "git_common_dir": str(common)},
                                                      sort_keys=True) + "\n")


def forget_worktree(top: Path, common: Path) -> None:
    """Drop the record and index entry of a removed worktree. Best effort: a record left behind matches no
    later worktree at that path, since it names the removed git dir's identity (`git_dir_id`)."""
    index, key = worktree_index_dir(), worktree_key(top)
    for path in (common / "lcb" / WORKTREE_RECORDS / f"{key}.json", *([index / f"{key}.json"] if index else [])):
        try:
            path.unlink()
        except OSError:
            pass


def git_dirs(path: str | Path) -> tuple[Path, Path, Path] | None:
    """(work tree, git dir, common dir) of the repository around `path`, without reading a file the agent can write.

    The work tree is the nearest directory at or above `path` (resolved) holding `.git`. A real `.git`
    directory is both git dirs; a `commondir` planted in it is never followed (`check_commondir`). A `.git`
    file is never read either: only a worktree `lcb worktree create` recorded is recognised
    (`_recorded_worktree_git_dirs`). Any other `.git` raises `foreign_git_dir`; None when there is no `.git`.
    """
    start = Path(path).resolve()
    for top in (start, *start.parents):
        dot_git = top / ".git"
        try:
            mode = dot_git.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            raise _foreign_git_dir(top, f"{dot_git} cannot be read ({exc})") from exc
        if stat.S_ISDIR(mode):
            if not _looks_like_a_git_dir(dot_git):
                continue  # as git's own discovery: an empty `src/.git` must not hide the repository above
            return top, dot_git, dot_git
        if not stat.S_ISREG(mode):
            raise _foreign_git_dir(top, f"{dot_git} is a symlink or not a regular file")
        return (top, *_recorded_worktree_git_dirs(top))
    return None


# Every (git dir, common dir) this process ran git in; `recheck_git_dirs` checks them again at the end.
_CHECKED_GIT_DIRS: dict[tuple[Path, Path], None] = {}
# `guard --mode ci` only: CI checkouts are commonly shallow, and the agent cannot plant files in one.
_ALLOW_SHALLOW = [False]


def allow_shallow(allowed: bool = True) -> None:
    """Let this invocation run git in a shallow repository (`guard --mode ci`); `forget_git_dirs` resets it."""
    _ALLOW_SHALLOW[0] = allowed


# The test-only crash hook: with `LCB_TEST_HOOKS=1`, `LCB_CRASH_AT=<point>` makes lcb kill itself with SIGKILL
# at that point (`crash_point`). Without the gate it is ignored.
#
# Where these two variables go, stated once here for the child-starting sites known at debt-w11:
# - Through `without_crash_hook`, so the child never sees them: the commands lcb runs for the human
#   (`guard.run_verification`, `ci_guard._run_ci_commands`, `prove_test._run_in`, `ground._run_tsc_projects`)
#   and lcb's own `ssh-add`/`ssh-keygen` calls (`project_spec.dedicated_keys`). The three runners' environments
#   differ from the caller's in more ways; see the named function.
# - A fixed or allow-listed environment, so the child never sees them either: reviewers and probes
#   (`findings._ENV`), `isolation._client_env`, `host_verify`'s `env={}` namespace probe, and driver workers
#   (`driver_adapters.worker_env`, the caller's environment without `GIT_*` and without `LCB_*` other than
#   `GUARD_ENV`).
# - Git children never see them: `run_git` ends with `without_crash_hook` (its `GIT_*` handling is stated in
#   its docstring), `approval._verify_signature`'s `git verify-tag` goes through `without_crash_hook` with only
#   `_GIT_ENV_KEEP` of the caller's `GIT_*`, and `project_spec.valid_ref`'s `git check-ref-format` runs with
#   only `LC_ALL=C`.
# - The caller's environment, so the child does see them: lcb starting itself (`coordinator`'s bounded
#   `verify` runs, `host_verify.driven_host_verification`'s `host_verify_child.py`), deliberately, so a crash
#   point such as `verify-before-receipt` fires in the child lcb; and `interpreter_check._check_probe`'s probed
#   interpreter, a known gap (docs/FOLLOWUPS.md) that only an interpreter reading these names could notice.
CRASH_HOOK_ENV = ("LCB_CRASH_AT", "LCB_TEST_HOOKS")


def crash_point(name: str) -> None:
    """Kill this process with SIGKILL when the crash hook names `name` (`run-before-publish`,
    `run-after-publish`, `verify-before-receipt`); otherwise do nothing."""
    if os.environ.get("LCB_TEST_HOOKS") == "1" and os.environ.get("LCB_CRASH_AT") == name:
        os.kill(os.getpid(), signal.SIGKILL)


def without_crash_hook(env: dict[str, str]) -> dict[str, str]:
    """`env` without `CRASH_HOOK_ENV`, for every command lcb runs, so a command under test never inherits it."""
    for key in CRASH_HOOK_ENV:
        env.pop(key, None)
    return env


def without_graft_env(env: dict[str, str]) -> dict[str, str]:
    """`env` without `GIT_GRAFT_ENV`'s keys, for the commands lcb runs on the human's behalf (`verify`, CI)."""
    for key in GIT_GRAFT_ENV:
        env.pop(key, None)
    return env


def _commondir_problem(own: Path, common: Path) -> str | None:
    """Why `own/commondir` could send git's ref reads to another repository; None when it cannot.

    Git reads refs through `<git dir>/commondir` even when `GIT_COMMON_DIR` is set. Git never writes one in a
    main git dir, and a linked worktree's must resolve to the main git dir.
    """
    path = own / "commondir"
    try:
        if not stat.S_ISDIR(own.lstat().st_mode):
            return f"{own} is no longer a directory"
    except FileNotFoundError:
        return None  # removed (e.g. by `worktree remove`): nothing left for git to follow
    except OSError as exc:
        return f"{own} cannot be read ({exc})"
    if own == common:
        return f"{path} exists, but git never writes one in a main git dir" if os.path.lexists(path) else None
    try:
        raw = read_regular_file(path).decode("utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        return f"{path} is not a readable regular file ({exc})"
    target = Path(raw) if Path(raw).is_absolute() else own / raw
    if not raw or target.resolve() != common.resolve():
        return f"{path} names {raw!r}, not the main git dir {common}"
    return None


def _shallow_file(own: Path, common: Path) -> str | None:
    """The first `shallow` entry (of any type) in the git dir or the common dir; None when there is none."""
    for d in dict.fromkeys((own, common)):
        if os.path.lexists(d / "shallow"):
            return str(d / "shallow")
    return None


def check_shallow(own: Path, common: Path) -> None:
    """Refuse (exit 3 `unexpected_shallow`) a `shallow` file outside `guard --mode ci`.

    Git has no stable switch to ignore `<git-dir>/shallow`, and an agent that plants one cuts history short:
    `HEAD~1`, `merge-base` and the policy at a base could then be missing or read from the wrong commit.
    """
    path = None if _ALLOW_SHALLOW[0] else _shallow_file(own, common)
    if path is None:
        return
    reason = (f"unexpected_shallow: {path} exists; git treats the commits it names as having no parents, so the "
              "history lcb reads (HEAD~1, merge-base, the policy at a base) could be cut short")
    hint = (
        f"stop and ask a human to check how {path} got there: for a clone that really is shallow, run "
        "`git fetch --unshallow`; otherwise remove the file. Then run the lcb command again"
    )
    violation = {"code": "unexpected_shallow", "message": reason, "path": path, "next": hint}
    raise LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="unexpected_shallow",
                   details={"path": path, "reason": reason, "next": hint, "violations": [violation]})


def check_commondir(own: Path, common: Path) -> None:
    """Refuse (exit 3 `unexpected_commondir`) a `commondir` that could redirect git's refs, and (outside
    `guard --mode ci`, exit 3 `unexpected_shallow`) a `shallow` file; else remember the pair."""
    problem = _commondir_problem(own, common)
    if problem is None:
        check_shallow(own, common)
        _CHECKED_GIT_DIRS[(own, common)] = None
        return
    path = str(own / "commondir")
    reason = (f"unexpected_commondir: {problem}; git follows it to read refs, so HEAD and the policy could come "
              "from another repository")
    hint = (
        f"stop and ask a human to inspect {path} and remove it (in a linked worktree's git dir, write `../..` "
        "back instead, as `git worktree add` does), then run the lcb command again"
    )
    violation = {"code": "unexpected_commondir", "message": reason, "path": path, "next": hint}
    raise LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="unexpected_commondir",
                   details={"path": path, "reason": reason, "next": hint, "violations": [violation]})


def recheck_git_dirs() -> None:
    """Check every git dir this process ran git in once more: a `commondir` planted after the first check, while
    git was reading, still refuses the result."""
    for own, common in list(_CHECKED_GIT_DIRS):
        check_commondir(own, common)


def forget_git_dirs() -> None:
    """Start a new lcb invocation (in-process callers run several)."""
    _CHECKED_GIT_DIRS.clear()
    _ALLOW_SHALLOW[0] = False
    _ALLOW_INDEX_FILE[0] = False


def run_git(
    repo: str | Path,
    args: Sequence[str],
    env: Mapping[str, str] | None = None,
    check: bool = False,
    stdin: str | None = None,
    *,
    binary_output: bool = False,
) -> subprocess.CompletedProcess[Any]:
    """Run git against ``repo`` via ``git -C <repo>`` without mutating ambient env.

    Unless `env` names `GIT_DIR`, git gets `GIT_DIR`, `GIT_COMMON_DIR` and `GIT_WORK_TREE` from `git_dirs`, so
    it never follows a `.git` file the agent can rewrite (`foreign_git_dir` when they cannot be found that way).
    Git still reads refs through `<git dir>/commondir`, so `check_commondir` runs before every call
    (`unexpected_commondir`, and `unexpected_shallow` outside `guard --mode ci`). An ambient value (e.g. from a
    parent git hook) is never used, and no ambient `GIT_*` outside `GIT_ENV_ALLOW` reaches the child
    (`_base_git_env`; `GIT_INDEX_FILE` only in `pre-commit`). `GIT_GRAFT_ENV` is set last, over `env` and the
    caller's environment, and `GIT_ENV_UNSET` (`GIT_SHALLOW_FILE`) is removed from both. The crash-hook
    rule is the one stated above `CRASH_HOOK_ENV`: `without_crash_hook` drops `LCB_CRASH_AT` and
    `LCB_TEST_HOOKS`, from the caller's environment and from `env` alike.

    With `binary_output`, `stdin` is written as UTF-8 and stdout and stderr stay bytes.
    """
    proc_env = _base_git_env()
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"):
        if env is None or key not in env:
            proc_env.pop(key, None)
    dirs = git_dirs(repo) if env is None or "GIT_DIR" not in env else None
    if dirs is not None:
        check_commondir(dirs[1], dirs[2])
        proc_env.update(GIT_WORK_TREE=str(dirs[0]), GIT_DIR=str(dirs[1]), GIT_COMMON_DIR=str(dirs[2]))
    # An allowlisted `extensions.partialClone` would make a read of a missing object fetch through a remote
    # helper taken from PATH. Git >= 2.44 honours this; lcb never needs a lazy fetch.
    if env is not None:
        proc_env.update(env)
    # Set last, over `env` and the caller's environment, like `GIT_GRAFT_ENV`: a caller's `0` must not survive.
    proc_env["GIT_NO_LAZY_FETCH"] = "1"
    proc_env["GIT_NO_REPLACE_OBJECTS"] = "1"
    proc_env.update(GIT_GRAFT_ENV)
    for key in GIT_ENV_UNSET:
        proc_env.pop(key, None)
    without_crash_hook(proc_env)  # the contract above `CRASH_HOOK_ENV`: no crash-hook variable reaches git

    git = system_binary("git")
    if git is None:
        raise LcbError(
            f"git executable not found in {bin_search_path()}",
            EXIT_MISSING_BINARY,
            code="missing_binary",
            details={"binary": "git", "searched": bin_search_path()},
        )
    cmd = [git, *GIT_SAFETY_ARGS, "-C", str(repo), *args]
    try:
        proc = subprocess.run(
            cmd,
            env=proc_env,
            input=stdin.encode("utf-8") if binary_output and stdin is not None else stdin,
            capture_output=True,
            text=not binary_output,
            encoding=None if binary_output else "utf-8",
            errors=None if binary_output else "replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise LcbError(
            f"git executable could not run from {git}",
            EXIT_MISSING_BINARY,
            code="missing_binary",
            details={"binary": "git", "searched": bin_search_path()},
        ) from exc

    if check and proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace") if binary_output else proc.stderr
        raise LcbError(
            f"git {' '.join(args)} failed (exit {proc.returncode}): {stderr.strip()}",
            EXIT_INTERNAL,
            code="git_error",
            details={
                "args": list(args),
                "returncode": proc.returncode,
                "stderr": stderr.strip(),
            },
        )
    return proc


def require_files_ref_storage(repo: str | Path) -> None:
    """Only files-backed repositories keep the protected refs in their own directories."""
    dirs = git_dirs(repo)
    if dirs is None:
        return
    top = dirs[0]
    result = run_git(top, ["config", "--local", "--get", "extensions.refStorage"])
    if result.returncode == 1:
        return  # No extension: Git uses loose and packed files.
    if result.returncode != 0:
        reason = f"git cannot read the git config of {top} ({result.stderr.strip()[:200]})"
        hint = "stop and ask a human to fix the config (`git config --list --show-origin` shows the error)"
        raise LcbError(
            f"{reason}; lcb cannot tell how this repository stores its refs. Next: {hint}.",
            EXIT_POLICY_FAIL,
            code="unsafe_git_config",
            details={"keys": [], "origins": [], "reason": reason, "next": hint},
        )
    storage = result.stdout.removesuffix("\n")
    if storage.lower() != "files":
        raise LcbError(f"LCB needs files-backed refs. This repository reports {storage!r}.",
                       EXIT_POLICY_FAIL, code="unsupported_ref_storage", details={"ref_storage": storage})


@contextmanager
def _open_ref_file(common: Path, rel: Path):
    """Open an existing regular file below the common Git dir without following links."""
    with ExitStack() as stack:
        if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
            directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(common, directory)
            stack.callback(os.close, fd)
            for part in rel.parts[:-1]:
                fd = os.open(part, directory, dir_fd=fd)
                stack.callback(os.close, fd)
            leaf = os.open(rel.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        else:  # Platforms without directory descriptors.
            path = common
            for part in rel.parts[:-1]:
                path /= part
                if not stat.S_ISDIR(path.lstat().st_mode):
                    raise OSError(f"{path} is not a real directory")
            path /= rel.name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise OSError(f"{path} is not a regular file")
            leaf = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        stack.callback(os.close, leaf)
        if not stat.S_ISREG(os.fstat(leaf).st_mode):
            raise OSError(f"{rel} is not a regular file")
        yield stack.enter_context(os.fdopen(leaf, "rb", closefd=False))


def trusted_ref(root: Path, name: str) -> str | None:
    """Read an LCB ref in this worktree. Git's packed fallback is never authoritative."""
    dirs = git_dirs(root)
    if dirs is None:
        raise LcbError(f"Cannot locate the Git directory of {root}", EXIT_POLICY_FAIL, code="run_ref_error")
    _, own, common = dirs
    try:
        try:
            with _open_ref_file(common, Path("packed-refs")) as packed:
                refname = name.encode("ascii")
                for line in packed:
                    if line.startswith((b"#", b"^")):
                        continue
                    fields = line.split()
                    if len(fields) == 2 and fields[1] == refname:
                        raise LcbError(f"LCB does not adopt a packed value for {name}. Stop and ask a human.",
                                       EXIT_POLICY_FAIL, code="run_changed")
        except FileNotFoundError:
            pass
        with _open_ref_file(common, own.relative_to(common) / name) as loose:
            value = loose.read(66)  # SHA-256, newline and one byte to detect trailing data.
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise LcbError(f"Cannot read {name} through regular ref files: {exc}. Stop and ask a human.",
                       EXIT_POLICY_FAIL, code="run_changed") from exc
    algorithm = run_git(root, ["rev-parse", "--show-object-format"], check=True).stdout.strip()
    width = {"sha1": 40, "sha256": 64}.get(algorithm)
    oid = value.removesuffix(b"\n")
    if len(oid) != width or not re.fullmatch(rb"[0-9a-fA-F]+", oid):
        raise LcbError(f"{name} must hold a direct {algorithm} object ID. Stop and ask a human.",
                       EXIT_POLICY_FAIL, code="run_changed")
    return oid.decode("ascii").lower()


def repo_root(path: str | Path = ".") -> Path:
    """Resolve the physical top-level directory of the git repository or worktree."""
    candidate = Path(path)
    if not candidate.exists():
        raise LcbError(
            f"Repository path does not exist: {path}",
            EXIT_CLI_ERROR,
            code="invalid_repo_path",
            details={"path": str(path)},
        )
    search_dir = candidate if candidate.is_dir() else candidate.parent
    res = run_git(search_dir, ["rev-parse", "--show-toplevel"])
    if res.returncode != 0 or not res.stdout.strip():
        raise LcbError(
            f"Not a git repository: {path}",
            EXIT_CLI_ERROR,
            code="not_a_git_repo",
            details={"path": str(path), "stderr": res.stderr.strip()},
        )
    return Path(res.stdout.strip()).resolve()


def head_sha(repo: str | Path) -> str | None:
    """Return resolved 40-char HEAD SHA, or None when HEAD is unborn."""
    root = repo_root(repo)
    res = run_git(root, ["rev-parse", "--verify", "HEAD"])
    if res.returncode != 0:
        return None
    sha = res.stdout.strip()
    return sha or None


def resolve_git_index(repo: str | Path) -> Path | None:
    """Resolve the real git index file path via ``git rev-parse --git-path index``.

    Handles linked worktrees (where ``.git`` is a file) and unborn repositories
    (where no index file exists on disk yet, returning ``None``).
    """
    root = repo_root(repo)
    res = run_git(root, ["rev-parse", "--git-path", "index"], check=True)
    raw = res.stdout.strip()
    if not raw:
        return None
    idx = Path(raw)
    if not idx.is_absolute():
        idx = root / idx
    resolved = idx.resolve(strict=False)
    return resolved if resolved.exists() else None


def git_can_store(root: Path, rel: str) -> bool:
    """Whether git can store `root/rel`: a regular file, a symlink or a directory (e.g. a nested repository).

    A path that is gone counts as storable; git decides then. So does a name with U+FFFD: `run_git` decodes
    git's output with `errors="replace"`, so it may name another file (an agent's FIFO called `x\ufffd.py` must
    not hide the untracked `x\xff.py` git listed).
    """
    if "\ufffd" in rel:
        return True
    try:
        mode = os.lstat(Path(root) / rel).st_mode
    except OSError:
        return True
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode)


# Paths relative to any working directory, from Claude Code 2.1.337.
CLAUDE_PROTECTED_PATHS = frozenset({
    ".gitconfig", ".gitmodules", ".bashrc", ".bash_profile", ".zshrc", ".zprofile",
    ".profile", ".ripgreprc", ".mcp.json", ".vscode", ".idea",
    ".claude/commands", ".claude/agents", ".claude/skills", ".claude/hooks", ".claude/settings.json",
    ".claude/settings.local.json", ".claude/launch.json", ".claude/workflows", ".claude/routines",
    ".claude/output-styles", ".claude/scheduled_tasks.json", ".claude/loop.md",
})


def is_empty_mount_point(st: os.stat_result) -> bool:
    """Host-side mount point shape, from lstat. The caller checks the path and context."""
    return stat.S_ISREG(st.st_mode) and st.st_size == 0 and st.st_nlink == 1


def _profile_denied_paths(root: Path) -> set[str]:
    from .sandbox import profile_denied_paths  # sandbox uses git_ops to read the committed policy

    return profile_denied_paths(root)


def is_sandbox_placeholder(
    root: Path, rel: str, *, untracked: bool = False, denied_paths: Callable[[Path], set[str]] = _profile_denied_paths
) -> bool:
    """Recognise a /dev/null bind, or its empty host file at a protected untracked path."""
    if "\ufffd" in rel:  # A lossy Git path is ambiguous (see git_can_store).
        return False
    try:
        st = os.lstat(Path(root) / rel)
        if stat.S_ISCHR(st.st_mode):
            return st.st_rdev == os.stat(os.devnull).st_rdev
    except OSError:
        return False
    if not untracked or not is_empty_mount_point(st):
        return False
    path = PurePosixPath(rel)
    if path.name in CLAUDE_PROTECTED_PATHS or "/".join(path.parts[-2:]) in CLAUDE_PROTECTED_PATHS:
        return True

    return rel in denied_paths(root)


def untracked_placeholder_test(root: Path) -> Callable[[str], bool]:
    """Build a predicate for one untracked listing; only candidate paths need the policy at HEAD."""
    return partial(is_sandbox_placeholder, root, untracked=True, denied_paths=cache(_profile_denied_paths))


def is_unstorable(root: Path, rel: str) -> bool:
    """Whether git cannot store `root/rel` (`git_can_store`) and it is not a sandbox placeholder."""
    return not git_can_store(root, rel) and not is_sandbox_placeholder(root, rel)


def is_unreadable_dir(root: Path, rel: str) -> bool:
    """Whether `root/rel` is a directory the tree walk cannot read (mode 000 as an ordinary user): git cannot
    list what is inside it, so the tree hash cannot bind it either. Root reads anything, so it is never one.
    `rel` is the raw relative path (a non-UTF-8 name reaches git as a surrogate-escaped str, which `lstat`
    takes as is); a display name (`\xff`) would fail `lstat` and fall back to the wrong text."""
    try:
        return stat.S_ISDIR(os.lstat(os.path.join(root, rel)).st_mode) and not os.access(
            os.path.join(root, rel), os.R_OK
        )
    except OSError:
        return False


def is_unreadable_target_link(root: Path, rel: str) -> bool:
    """Whether `root/rel` is a symlink whose target directory lcb cannot read (`os.access` follows the link):
    the walk reports the link when it cannot descend it, so the report must say what it is, not the FIFO text."""
    try:
        if not stat.S_ISLNK(os.lstat(os.path.join(root, rel)).st_mode):
            return False
        return not os.access(os.path.join(root, rel), os.R_OK)
    except OSError:
        return False


def is_uninspectable_path(root: Path, rel: str) -> bool:
    """Whether `root/rel` cannot even be `lstat`ed (EACCES on a parent that is readable but not searchable):
    nothing about the path itself can be said, only that lcb cannot inspect it."""
    try:
        os.lstat(os.path.join(root, rel))
    except PermissionError:
        return True
    except OSError:
        return False
    return False


def is_out_of_tree_link(root: Path, rel: str) -> bool:
    """Whether `root/rel` is a directory symlink that resolves outside the repository: the sourceless-bytecode
    walk reports the link instead of walking the foreign tree, so its report must not advise deleting a `.pyc`.
    `rel` is the raw relative path (see `is_unreadable_dir`)."""
    path = os.path.join(root, rel)
    try:
        if not stat.S_ISLNK(os.lstat(path).st_mode) or not stat.S_ISDIR(os.stat(path).st_mode):
            return False
        resolved_root = Path(root).resolve()
        target = Path(path).resolve()
    except OSError:
        return False
    return target != resolved_root and resolved_root not in target.parents


def _sourceless_messages(root: Path, paths: Sequence[str]) -> list[str]:
    """One report line per sourceless-bytecode finding, each saying what the path is: a `.pyc` outside
    `__pycache__` (delete it), or a directory symlink that resolves outside the repository (lcb does not walk
    foreign trees, so bytecode behind it cannot be checked; remove the link or point it inside). Names are
    classified raw and rendered with `_display_path`, so a non-UTF-8 link name gets the link text too."""
    lines = []
    for rel in paths:
        if is_out_of_tree_link(root, rel):
            lines.append(f"'{_display_path(rel)}' is a directory symlink that resolves outside the repository; "
                         "lcb does not walk foreign trees, so bytecode behind it cannot be checked")
        else:
            lines.append(f"'{_display_path(rel)}' is bytecode outside __pycache__; Python runs it instead of "
                         "any source")
    return lines


def sourceless_error(root: Path, paths: Sequence[str]) -> LcbError:
    """Exit 3 `sourceless_bytecode`: what would run instead of the code in the tree. A refusal holding only
    real `.pyc` files is byte-identical to origin/main's (bare paths, the same `Next:` hint); the descriptive
    per-path line and the two-group hint appear only when a directory symlink that resolves outside the
    repository is present, so a link is never told to be deleted as a `.pyc`. `details` stays
    `{"paths": [...]}` (pinned by tests/acceptance/phase7)."""
    raw = sorted(set(paths))
    paths = sorted({_display_path(rel) for rel in raw})  # a non-UTF-8 name must not break the JSON output
    links = [rel for rel in raw if is_out_of_tree_link(root, rel)]
    pyc = [rel for rel in raw if rel not in links]
    if not links:
        summary = ", ".join(paths[:5])  # origin/main's text exactly, whatever the count
        hint = "delete these .pyc files (`git rm` if tracked), then run `verify` again"
    elif not pyc:
        summary = ", ".join(_sourceless_messages(root, links)[:5])
        hint = "remove the link or point it inside the repository, then run `verify` again"
    else:
        lines = _sourceless_messages(root, raw)
        summary = ", ".join(lines[:5]) + (f" and {len(lines) - 5} more" if len(lines) > 5 else "")
        hint = (f"delete these .pyc files (`git rm` if tracked): "
                f"{', '.join(_display_path(p) for p in pyc[:5])}; remove the link or point it inside the "
                f"repository: {', '.join(_display_path(p) for p in links[:5])}; then run `verify` again")
    return LcbError(f"Bytecode without its source would run instead of the code in the tree: {summary}. "
                    f"Next: {hint}.", EXIT_POLICY_FAIL, code="sourceless_bytecode", details={"paths": paths})


def sourceless_violations(root: Path, paths: Sequence[str]) -> list[dict[str, str]]:
    """CI's one `sourceless_bytecode` violation per path, each saying what the path is and what to do next:
    a `.pyc` outside `__pycache__` (delete it with `git rm`), or a directory symlink that resolves outside
    the repository (lcb does not walk foreign trees; remove the link or point it inside)."""
    violations = []
    raw = sorted(set(paths), key=_display_path)  # origin/main's order: sorted by the name it shows
    for rel, line in zip(raw, _sourceless_messages(root, raw), strict=True):
        if is_out_of_tree_link(root, rel):
            hint = "remove the link or point it inside the repository"
        else:
            hint = "delete it with `git rm`"
        violations.append({"code": "sourceless_bytecode", "path": _display_path(rel),
                           "message": f"{line}. Next: {hint}."})
    return violations


def _readable_hint() -> str:
    return "make it readable or remove it, then run the lcb command again"


def unstorable_error(paths: Sequence[str], root: Path | None = None) -> LcbError:
    """Exit 3 `unstorable_path`: git cannot store these paths, so no tree hash binds what the tests read.

    Classification runs on the raw relative path (a non-UTF-8 name reaches git as a surrogate-escaped str,
    which `lstat` takes as is; a display name would fail `lstat` and fall back to the wrong text) and is
    rendered with `_display_path`, so a non-UTF-8 name never breaks the JSON output. A directory the walk
    cannot read (mode 000) — and a symlink whose target directory lcb cannot read, and a path lcb cannot
    even `lstat` (EACCES on a readable-but-not-searchable parent) — gets its own truth and its own next
    step (make it readable or remove it); every other path (a FIFO, a socket) keeps the special-file text.
    `root` is None for callers whose paths git listed (it never lists what it cannot read), so no path
    there is an unreadable directory."""
    raw = sorted(set(paths))
    paths = sorted({_display_path(rel) for rel in raw})  # a non-UTF-8 name must not break the JSON output
    shown = ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")
    dirs = {rel for rel in raw if root is not None and is_unreadable_dir(root, rel)}
    target_links = {rel for rel in raw if root is not None and is_unreadable_target_link(root, rel)}
    uninspectable = {rel for rel in raw if root is not None and is_uninspectable_path(root, rel)}
    unreadable = dirs | target_links | uninspectable
    files = [rel for rel in raw if rel not in unreadable]
    file_hint = (
        "remove these files (they are not regular files, symlinks or directories: git cannot store them, and "
        "the tests must not read them), then run the lcb command again"
    )
    if files and unreadable:
        reason = f"unstorable_path: git cannot store {shown}, so the tree hash cannot bind it"
        hint = (f"remove these files: {', '.join(_display_path(p) for p in files[:5])}; make these readable "
                f"or remove them: {', '.join(_display_path(p) for p in sorted(unreadable)[:5])}; "
                "then run the lcb command again")
    elif unreadable:
        reason = f"unstorable_path: git cannot list what is inside {shown}, so the tree hash cannot bind it"
        hint = "make these readable or remove them, then run the lcb command again"
    else:
        reason = f"unstorable_path: git cannot store {shown}, so the tree hash cannot bind it"
        hint = file_hint
    violations = []
    shown_names: set[str] = set()
    for rel in sorted(raw, key=_display_path):  # origin/main's order and one entry per shown name
        if _display_path(rel) in shown_names:
            continue
        shown_names.add(_display_path(rel))
        if rel in dirs:
            message = f"'{_display_path(rel)}' is a directory lcb cannot read, so git cannot list what is inside it"
        elif rel in target_links:
            message = f"'{_display_path(rel)}' is a symlink whose target directory lcb cannot read"
        elif rel in uninspectable:
            message = f"'{_display_path(rel)}' is a path lcb cannot inspect (permission denied on its parent)"
        else:
            message = f"'{_display_path(rel)}' is not a regular file, a symlink or a directory; git cannot store it"
        violations.append({
            "code": "unstorable_path", "path": _display_path(rel), "message": message,
            "next": _readable_hint() if rel in unreadable else file_hint,
        })
    return LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="unstorable_path",
                    details={"paths": paths, "next": hint, "violations": violations})


def _ignored(root: Path, paths: list[str]) -> set[str]:
    """The paths `git check-ignore` reports as ignored (a `!` pattern re-includes). Each name goes to git as
    `:(top)<name>`, so pathspec magic in the name (`:x`, `:/x`) is never applied (check-ignore rejects `literal`;
    it never expands globs). Results are read by position, never by decoded name; a git failure reports none, so
    the caller refuses them all (fail closed). A name that is not UTF-8 would reach git lossily (`run_git` encodes
    with `errors="replace"`), so it is never sent and never ignored."""
    sent = [rel for rel in paths if _utf8_clean(rel)]
    if not sent:
        return set()
    res = run_git(root, ["check-ignore", "-v", "-n", "-z", "--stdin"], stdin="".join(f":(top){p}\0" for p in sent))
    fields = res.stdout.split("\0")
    if res.returncode not in (0, 1) or len(fields) < 4 * len(sent):
        return set()
    return {
        rel for j, rel in enumerate(sent) if fields[4 * j] and not fields[4 * j + 2].startswith("!")
    }


def _utf8_clean(name: str) -> bool:
    """Whether `name` encodes to UTF-8 as is (no surrogate-escaped bytes from a non-UTF-8 file name)."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _display_path(name: str) -> str:
    """`name` safe for JSON on a UTF-8 stream: bytes that are not UTF-8 become `\\xNN` (e.g. `\\xffx`)."""
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def _venv_skippable(root: Path, rel: str) -> bool:
    """Whether the walked directory `rel` (repo-relative, `/`-separated) is a virtualenv both tree walks skip:
    it holds a `pyvenv.cfg`, `git check-ignore` reports the directory itself ignored through a pattern whose
    source is not an untracked file in the work tree, and git tracks no path under it. Every other directory
    is walked (P13.U10): a planted `pyvenv.cfg` alone hides nothing. The name goes to git as `:(top)<rel>`, as
    `_ignored` sends names; a name that is not UTF-8 is never sent, so such a directory is never skippable.
    Any git failure or short output skips nothing (fail closed). A source is judged by location, never by its
    basename: `<git-dir>/info/exclude` and a `core.excludesFile` outside the work tree always count (the spec
    trusts them), while any other source inside the work tree (a `.gitignore`, or an in-tree excludes file)
    counts only when git tracks exactly that path. Relative sources are relative to the work-tree top level;
    the comparison stays lexical, so a symlinked source inside the tree never looks outside it."""
    if not _utf8_clean(rel):
        return False
    res = run_git(root, ["check-ignore", "-v", "-n", "-z", "--stdin"], stdin=f":(top){rel}\0")
    fields = res.stdout.split("\0")
    if res.returncode not in (0, 1) or len(fields) < 4 or not fields[0]:
        return False  # not ignored, or git failed / answered short: never skipped
    source, pattern = fields[0], fields[2]
    if pattern.startswith("!"):
        return False  # a `!` pattern re-includes the directory
    dirs = git_dirs(root)
    if dirs is None:
        return False
    work, git_dir, common_dir = dirs
    src = Path(os.path.normpath(Path(source) if Path(source).is_absolute() else work / source))
    if not src.is_relative_to(git_dir) and not src.is_relative_to(common_dir) and src.is_relative_to(work):
        # A work-tree source counts only when git tracks exactly that path: the pathspec also lists
        # staged entries below it (`.gitignore/x` beside an untracked `.gitignore` file), so the
        # output is compared with `<source>\0`, not just checked for being non-empty.
        rel_source = src.relative_to(work).as_posix()
        if not _utf8_clean(rel_source):
            return False
        tracked = run_git(root, ["ls-files", "-z", "--", f":(top,literal){rel_source}"])
        if tracked.returncode != 0 or tracked.stdout != f"{rel_source}\0":
            return False
    listed = run_git(root, ["ls-files", "-z", "--", f":(top,literal){rel}"])
    return listed.returncode == 0 and listed.stdout == ""


def _walk_work_tree(root: Path, *, unstorable_files: bool, prune: AbstractSet[str] | None = None) -> list[str]:
    """The one work-tree walk behind `unstorable_in_tree` and the tree hash's unreadable-directory refusal:
    `os.walk` skipping `.git`, the root `.lcb/` and virtualenvs (`pyvenv.cfg`), as `_sourceless_bytecode`
    does. Returns every finding before the ignore pass: with `unstorable_files` also each unstorable file
    (FIFOs and sockets git never lists), and always a directory the walk cannot read (mode 000) — it is
    reported, not the paths inside it (they cannot be listed); `is_unstorable` never sees it, so the walk's
    own finding is used. Callers drop what `git check-ignore` reports as ignored (`_ignored`).

    `prune=None` (the default) is `unstorable_in_tree`'s walk, unchanged. A set — the tree hash's
    unreadable-directory pass only — additionally skips each repo-relative directory in it and any directory
    holding its own `.git` entry (a submodule or nested clone: the hash stores one gitlink, never the
    contents, and `check-ignore` dies on paths inside one), so `unstorable_in_tree`'s results never change.
    """
    found: list[str] = []

    def unreadable(err: OSError) -> None:
        try:
            rel = Path(err.filename).relative_to(root).as_posix()
        except (TypeError, ValueError):
            return  # not under the root: nothing lcb can name, leave it to the walk's own behavior
        found.append(rel)

    for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
        dirnames[:] = [
            d for d in dirnames
            if d != ".git" and not (d == ".lcb" and Path(dirpath) == Path(root))
            and not (os.path.isfile(Path(dirpath, d, "pyvenv.cfg"))  # os.path swallows OSError (EACCES on 3.11/3.12 pathlib)
                     and _venv_skippable(root, Path(dirpath, d).relative_to(root).as_posix()))
            and (prune is None or (Path(dirpath, d).relative_to(root).as_posix() not in prune
                                   and not os.path.lexists(Path(dirpath, d, ".git"))))
        ]
        if unstorable_files:
            for name in filenames:
                rel = Path(dirpath, name).relative_to(root).as_posix()
                if is_unstorable(root, rel):
                    found.append(rel)
    return found


def _walk_skips(root: Path, rel: str, prune: AbstractSet[str]) -> bool:
    """Whether the walk never descends into `root/rel`, so a warning about it is not the hash's business
    (the race fallback in `_unreadable_dirs` drops such paths instead of refusing on them). Mirrors the
    walk's own dirnames filter: the root `.lcb/`, anything inside a `.git` entry, and — with `prune`, the
    hash's pass — a gitlink or a directory holding its own `.git` entry, at `rel` or above it."""
    parts = rel.split("/")
    for depth, name in enumerate(parts):
        if name == ".git":
            return True
        prefix = "/".join(parts[: depth + 1])
        if depth == 0 and name == ".lcb":
            return True
        if prefix in prune or os.path.lexists(Path(root, prefix, ".git")):
            return True
    return False


def _not_ignored(root: Path, found: list[str]) -> list[str]:
    """The findings git does not ignore, sorted; an empty list needs no git call at all."""
    if not found:
        return []
    ignored = _ignored(root, found)
    return sorted(rel for rel in found if rel not in ignored)


def unstorable_in_tree(root: Path) -> list[str]:
    """Every unstorable path in the work tree that git does not ignore, sorted, including FIFOs and sockets git
    never lists (`.git`, `.lcb/` and virtualenvs are skipped, as `_sourceless_bytecode` does).

    A directory `os.walk` cannot read (mode 000) is not skipped silently: it goes into the findings, so the
    refusal fails closed unless git ignores it (the same `check-ignore` pass as every other finding); the
    tree hash closes the same gap (`_unreadable_dirs`)."""
    return _not_ignored(root, _walk_work_tree(root, unstorable_files=True))


def _gitlink_dirs(root: Path) -> set[str]:
    """The repo-relative directories git stores as a gitlink (mode 160000): submodules and nested clones
    git tracked as one entry. The hash binds only that entry, never their contents, so the unreadable-
    directory walk skips them (`git check-ignore` dies on such paths: "path is in submodule")."""
    res = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-z", "-s"])
    if res.returncode != 0:
        return set()  # fail closed: with no list, no directory is pruned
    gitlinks = set()
    for entry in res.stdout.split("\0"):
        fields = entry.split(" ", 3)
        if len(fields) == 4 and fields[0] == "160000":
            gitlinks.add(fields[3].rstrip("/"))
    return gitlinks


def _unreadable_dirs(root: Path, *, warned: Sequence[str] = (), prune: AbstractSet[str] = frozenset()) -> list[str]:
    """Every directory in the work tree that lcb cannot read and git does not ignore, sorted (debt-w17).

    Git only warns when it cannot open a directory, so `compute_tree_hash`'s untracked list never names
    anything inside one and the hash would bind an empty tree there. The walk is the same one as
    `unstorable_in_tree`'s (without its per-file check, so the hash pays no `lstat` per file), pruned the
    same way plus `prune` (gitlinks and nested clones: the hash stores only the gitlink, never the
    contents). `warned` holds the directory paths parsed from git's own warnings
    (`_unreadable_warnings`); when the walk finds nothing (a race: the directory became readable, or the
    walk pruned it) those are returned anyway, so the hash still refuses (fail closed) instead of binding
    an empty tree.
    """
    found = _walk_work_tree(root, unstorable_files=False, prune=prune)
    if not found and warned:
        # A race (the directory became readable) or a directory the walk never descends into (the root
        # `.lcb/`, a gitlink): only the first kind refuses, naming what git itself could not open.
        return sorted({rel for rel in warned if not _walk_skips(root, rel, prune)})
    return _not_ignored(root, found)


def _unreadable_warnings(stderr: str) -> list[str]:
    """The directory paths git itself could not open, from `ls-files --others`'s stderr (`LC_ALL=C`).

    Git words it `warning: could not open directory '<path>/': <errno>` and prints the path raw (a `'` in a
    name is not escaped, a non-UTF-8 one stays raw bytes), so the line is cut at the `'/': ` after the path
    (a `/` cannot be part of a directory name, so the first one ends the path) and the trailing `/` dropped;
    anything else on stderr is not a directory git failed to open. Only paths git tried to list reach here:
    it never opens an ignored directory and never descends into a submodule, so this is git's own view of
    the work tree, not a walk of it.
    """
    warned = []
    prefix = "warning: could not open directory '"
    marker = "/': "
    for line in stderr.splitlines():
        if not line.startswith(prefix):
            continue
        cut = line.find(marker, len(prefix))
        if cut < 0:
            continue
        warned.append(line[len(prefix):cut])
    return warned


def compute_tree_hash(repo: str | Path, exclude_lcb: bool = True) -> str:
    """Compute working-tree OID without mutating the repository's real git index.

    Copies any non-empty existing index into a temporary ``GIT_INDEX_FILE`` (or
    uses an absent temp path for unborn repos so Git creates a valid index
    without a 0-byte index error), stages all tracked/untracked non-ignored
    files (excluding ``.lcb`` when ``exclude_lcb=True``, and untracked files inside tool cache
    directories, see ``is_tool_cache_file``), and runs ``git write-tree``. An untracked sandbox placeholder
    is left out; any other untracked path git lists but cannot store refuses the hash (exit 3
    ``unstorable_path``, ``unstorable_error``). A work-tree directory lcb cannot read (mode 000) is
    refused the same way: git only warns about it, so without this the hash would bind an empty tree for
    what is inside it. Git's own warning is the trigger (``_unreadable_warnings``), so no walk of the work
    tree runs unless git itself could not open a directory it does not ignore.
    """
    root = repo_root(repo)
    real_index = resolve_git_index(root)
    with tempfile.TemporaryDirectory(prefix="lcb-idx-") as tmpdir:
        temp_index = Path(tmpdir) / "index"
        if real_index is not None and real_index.is_file() and real_index.stat().st_size > 0:
            shutil.copy2(real_index, temp_index)

        git_env = {"GIT_INDEX_FILE": str(temp_index)}
        add_args = ["add", "-A", "--", "."]
        # Git rejects `add` when any pathspec (even an exclude) names an ignored path, and an ignored `.lcb` is
        # already skipped by `add -A`. `--no-index` asks the ignore rules only: a `.lcb` committed once and
        # ignored later counts as ignored, so it gets no exclude (`rm --cached` below drops what `add` staged).
        if exclude_lcb and run_git(root, ["check-ignore", "--no-index", "-q", ".lcb"]).returncode != 0:
            add_args.append(":!.lcb")
        # Untracked files are listed against the real index, before `add` stages them. `LC_ALL=C` and an
        # empty `LANGUAGE` pin git's wording, so the unreadable-directory trigger below reads the same
        # line whatever the caller's locale is.
        listed = run_git(
            root,
            ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"],
            env={"LC_ALL": "C", "LANGUAGE": ""},
            check=True,
        )
        untracked = [rel for rel in listed.stdout.split("\0") if rel]
        # Git only warns when it cannot open a directory it does not ignore (it never descends into a
        # submodule), so its warning is the only trigger for the walk: without one, no walk runs.
        warned = _unreadable_warnings(listed.stderr)
        # A gitlink's contents are never the hash's business (it stores only the entry).
        gitlinks = _gitlink_dirs(root) if warned else frozenset()
        caches = [rel for rel in untracked if is_tool_cache_file(rel)]
        # Only a sandbox placeholder is left out; anything else git cannot store refuses the hash.
        unstorable = [rel for rel in untracked if is_unstorable(root, rel)]
        if unstorable:
            raise unstorable_error(unstorable)
        # Git could not open a directory it does not ignore: refuse it, or the hash would bind an empty
        # tree for what is inside it. Nothing else triggers the walk (a race still refuses, fail closed).
        if warned:
            unreadable = _unreadable_dirs(root, warned=warned, prune=gitlinks)
            if unreadable:
                raise unstorable_error(unreadable, root)
        is_placeholder = untracked_placeholder_test(root)
        placeholders = [rel for rel in untracked if is_placeholder(rel)]
        if placeholders:  # never handed to `git add`, which fails on them ("can only add regular files")
            add_spec = Path(tmpdir) / "add-pathspec"
            specs = [*add_args[3:], *(f":(exclude,literal){rel}" for rel in placeholders)]
            add_spec.write_text("".join(f"{spec}\0" for spec in specs), encoding="utf-8")
            add_args = ["add", "-A", f"--pathspec-from-file={add_spec}", "--pathspec-file-nul"]
        run_git(root, add_args, env=git_env, check=True)
        if caches:
            spec_file = Path(tmpdir) / "tool-caches"
            spec_file.write_text("".join(f":(literal){rel}\0" for rel in caches), encoding="utf-8")
            run_git(
                root,
                ["rm", "-q", "--cached", "--ignore-unmatch", f"--pathspec-from-file={spec_file}", "--pathspec-file-nul"],
                env=git_env,
                check=True,
            )

        if exclude_lcb and real_index is not None:
            # Ensure `.lcb` cannot leak in from a copied index if previously tracked.
            run_git(
                root,
                ["rm", "-r", "-f", "--cached", "--ignore-unmatch", "--quiet", "--", ".lcb"],
                env=git_env,
                check=True,
            )

        tree_res = run_git(root, ["write-tree"], env=git_env, check=True)
        return tree_res.stdout.strip()


def is_test_path(relpath: str | Path) -> bool:
    """Return True if ``relpath`` matches LCB test-file classification rules."""
    normalized = str(relpath).replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.rstrip("/")
    if not normalized or normalized == ".":
        return False

    posix = PurePosixPath(normalized)
    parts = posix.parts
    if any(part in _TEST_DIR_SEGMENTS for part in parts[:-1]):
        return True
    dirs = parts[:-1]
    if dirs and dirs[0] in _TEST_ROOT_SEGMENTS:
        return True
    if any(seg in _TEST_ROOT_SEGMENTS and dirs[i - 1] == "src" for i, seg in enumerate(dirs) if i > 0):
        return True

    name = posix.name.lower()
    if fnmatch(name, "*.spec.*") or fnmatch(name, "*.test.*") or fnmatch(name, "*.type-test.*"):
        return True
    if fnmatch(name, "test_*.py") or fnmatch(name, "*_test.*"):
        return True
    return False


def realpath_in_repo(repo: str | Path, target: str | Path) -> Path:
    """Resolve ``target`` physically and assert it remains inside ``repo`` root."""
    root = repo_root(repo)
    try:
        target_path = Path(target)
        candidate = target_path if target_path.is_absolute() else (root / target_path)
        resolved = candidate.resolve(strict=False)
    except (OSError, ValueError) as exc:
        raise LcbError(
            f"Invalid path inside repository: {target}",
            EXIT_CLI_ERROR,
            code="invalid_path",
            details={"target": str(target), "error": str(exc)},
        ) from exc

    if not resolved.is_relative_to(root):
        raise LcbError(
            f"Path escapes repository root: {target}",
            EXIT_POLICY_FAIL,
            code="path_escapes_repo",
            details={
                "target": str(target),
                "resolved": str(resolved),
                "repo_root": str(root),
            },
        )
    return resolved


def git_state_dir(repo: str | Path) -> Path:
    """`<git-dir>/lcb`: where lcb records the active scope, outside the working tree.

    The git dir comes from `git rev-parse --absolute-git-dir` (per worktree) and is resolved
    physically; `lcb` below it is not resolved, so a planted symlink there stays visible.
    """
    root = repo_root(repo)
    res = run_git(root, ["rev-parse", "--absolute-git-dir"])
    raw = res.stdout.strip()
    if res.returncode != 0 or not raw:
        raise LcbError(
            f"Cannot locate the git dir of {root}",
            EXIT_CLI_ERROR,
            code="not_a_git_repo",
            details={"path": str(root), "stderr": res.stderr.strip()},
        )
    return Path(raw).resolve() / "lcb"


_STATE_TEMP_PREFIX = ".lcb-tmp-"


def _refuse_link(path: Path, what: str) -> LcbError:
    return LcbError(
        f"Refusing to write LCB state through {path}: {what}. Next: ask a human to remove it "
        "(lcb never writes its state through a symlink), then run the lcb command again.",
        EXIT_POLICY_FAIL,
        code="invalid_path",
        details={"path": str(path)},
    )


def write_state_file(base: Path, rel: str, text: str) -> Path:
    """Atomically write `base/rel` without following a symlink at or below `base`.

    `base` is trusted (a physical repo root or git dir). Missing directories in `rel` are created;
    an existing component that is a symlink or not a directory, or a final path that is anything but
    a regular file, is refused (`invalid_path`). The file is written to a fresh temp name in the same
    directory and renamed over the target, so a link planted at the last moment is replaced, never
    followed. With `dir_fd` support (POSIX) each directory is opened with `O_NOFOLLOW`.
    """
    recheck_git_dirs()  # state computed from git reads is never written after a planted `commondir`
    parts = PurePosixPath(rel).parts
    if not parts or any(p in ("", ".", "..", "/") for p in parts):
        raise LcbError(f"Invalid state path: {rel}", EXIT_CLI_ERROR, code="invalid_path", details={"path": rel})
    data = text.encode("utf-8")
    target = base.joinpath(*parts)
    use_fd = os.open in os.supports_dir_fd and os.replace in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW")
    if not use_fd:  # pragma: no cover - Windows
        return _write_state_file_by_path(base, parts, data)
    nofollow_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    fd = os.open(base, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        cur = base
        for name in parts[:-1]:
            cur = cur / name
            try:
                os.mkdir(name, dir_fd=fd)
            except FileExistsError:
                pass
            try:
                nfd = os.open(name, nofollow_dir, dir_fd=fd)
            except OSError as exc:
                raise _refuse_link(cur, "it is a symlink or not a directory") from exc
            os.close(fd)
            fd = nfd
        name = parts[-1]
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            st = None
        if st is not None and not stat.S_ISREG(st.st_mode):
            raise _refuse_link(target, "it is a symlink or not a regular file")
        tmp = f"{_STATE_TEMP_PREFIX}{os.getpid()}-{os.urandom(6).hex()}"
        tfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=fd)
        try:
            with os.fdopen(tfd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=fd)
            except OSError:
                pass
            raise
    finally:
        os.close(fd)
    return target


def _write_state_file_by_path(base: Path, parts: tuple[str, ...], data: bytes) -> Path:  # pragma: no cover
    cur = base
    for name in parts[:-1]:
        cur = cur / name
        if cur.is_symlink() or (cur.exists() and not cur.is_dir()):
            raise _refuse_link(cur, "it is a symlink or not a directory")
        cur.mkdir(exist_ok=True)
    target = cur / parts[-1]
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise _refuse_link(target, "it is a symlink or not a regular file")
    fd, tmp = tempfile.mkstemp(prefix=_STATE_TEMP_PREFIX, dir=cur)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


def read_regular_file(path: Path) -> bytes:
    """Bytes of `path` if it is a regular file with one link, opened without following a symlink.

    Raises OSError otherwise (missing, symlink, FIFO, directory, hard link), and never blocks on a FIFO.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if not hasattr(os, "O_NOFOLLOW") and path.is_symlink():  # pragma: no cover - Windows
        raise OSError(f"{path} is a symlink")
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{path} is not a regular file")
        if st.st_nlink != 1:
            raise OSError(f"{path} has {st.st_nlink} links")
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


# The largest argument file (`run start --plan`, `project ... --brief`) lcb reads.
ARGUMENT_FILE_LIMIT = 1 << 20


def read_argument_file(path: Path, *, what: str, code: str, limit: int = ARGUMENT_FILE_LIMIT) -> str:
    """UTF-8 text of an argument file a command outside the sandbox reads (exit 2 `code` otherwise).

    `lstat` must show a regular file with one link and at most `limit` bytes; it is opened with
    `O_NOFOLLOW | O_NONBLOCK` and checked again with `fstat`, so a symlink, FIFO, device, directory or hard
    link is refused and nothing blocks. The error names the path and the reason, never a byte of the file.
    """

    def refuse(reason: str) -> LcbError:
        return LcbError(f"Cannot read {what} {path}: {reason}.", EXIT_CLI_ERROR, code=code)

    def check(st: os.stat_result) -> None:
        if stat.S_ISLNK(st.st_mode):
            raise refuse("it is a symlink")
        if not stat.S_ISREG(st.st_mode):
            raise refuse("it is not a regular file")
        if st.st_nlink != 1:
            raise refuse(f"it has {st.st_nlink} links")
        if st.st_size > limit:
            raise refuse(f"it is larger than {limit} bytes")

    try:
        before = os.lstat(path)
        check(before)
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                     | getattr(os, "O_CLOEXEC", 0))
    except OSError as exc:
        raise refuse(exc.strerror or type(exc).__name__) from None
    try:
        st = os.fstat(fd)
        check(st)
        if (st.st_dev, st.st_ino) != (before.st_dev, before.st_ino):
            raise refuse("it was replaced while it was opened")
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(fd, min(1 << 16, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError as exc:
        raise refuse(exc.strerror or type(exc).__name__) from None
    finally:
        os.close(fd)
    if size > limit:
        raise refuse(f"it is larger than {limit} bytes")
    try:
        return b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise refuse(f"it is not UTF-8 text (at byte offset {exc.start})") from None


def parse_argument_json(text: str, path: Path, *, what: str, code: str) -> Any:
    """`json.loads(text)` of an argument file; a parse error names the path and position, never the content."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        reason = f"it is not JSON ({exc.msg} at line {exc.lineno} column {exc.colno})"
    except (ValueError, RecursionError):
        reason = "it is not JSON lcb can parse"
    raise LcbError(f"Cannot read {what} {path}: {reason}.", EXIT_CLI_ERROR, code=code)


def ref_write_denied(root: Path, ref: str) -> str | None:
    """Why this process cannot write loose `ref` of `root`'s worktree (`Read-only file system`, as under the
    sandbox's deny, or `Permission denied`); None when its nearest existing directory is writable."""
    dirs = git_dirs(root)
    if dirs is None:
        return None
    own = dirs[1]
    directory = own.joinpath(*ref.split("/")[:-1])
    while directory != own and not directory.is_dir():
        directory = directory.parent
    try:
        if os.statvfs(directory).f_flag & os.ST_RDONLY:
            return os.strerror(errno.EROFS)
        effective = os.access in os.supports_effective_ids
        if not os.access(directory, os.W_OK | os.X_OK, effective_ids=effective):
            return os.strerror(errno.EACCES)
    except OSError:
        return None
    return None
