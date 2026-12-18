"""`run resume`'s own verification (P8.U2): the Bubblewrap namespace a verifier runs in, and lcb's own
`review check`, whose published result is re-read and then replayed privately in a namespace (P10.U6).
`guard.run_verification` calls `prepare_isolated` and `replay_review_check`; the receipt is built there as for
`verify`.

The driven budget (TD-28) supervises the whole second verification — preparation, the replay and the command
— as one trusted child (`driven_host_verification` + `_driven_child`): nothing inside it is changed, only its
process boundary is bounded, so a wedged verifier can no longer hold the coordinator lock forever."""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stdout, suppress
from pathlib import Path
from typing import Any

from . import verify_budget
from .ci_guard import _PYTEST_ENV_OVERRIDES
from .git_ops import (
    EXIT_INTERNAL,
    EXIT_MISSING_BINARY,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    git_dirs,
    json_emit,
    system_binary,
)

# `run resume`'s own verification (P8.U2) runs in a Bubblewrap namespace that sees nothing of the host by default:
# these system trees and /etc entries, the checkout, its git dirs and the verifier's own Python installation, all
# read-only; a private tmpfs at /tmp; fresh /dev and /proc; no network, IPC or host PID; an allowlisted environment.
_NS_TMP = "/tmp"
_NS_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
_NS_ETC = ("alternatives", "ca-certificates", "group", "hosts", "ld.so.cache", "ld.so.conf", "ld.so.conf.d",
           "localtime", "nsswitch.conf", "passwd", "pki", "ssl")
_NS_ENV = ("PATH", "LANG", "LANGUAGE", "TZ")  # and every LC_* variable
_NS_CACHES = {"PYTHONPYCACHEPREFIX": "/tmp/lcb-pycache", "RUFF_CACHE_DIR": "/tmp/lcb-ruff-cache",
              "MYPY_CACHE_DIR": "/tmp/lcb-mypy-cache"}


def _isolation_unavailable(why: str) -> LcbError:
    return LcbError(
        f"lcb runs the verification itself in a Bubblewrap namespace before it integrates a wave, and {why}. "
        "Next: run `run resume` on a host where `bwrap` can create a user namespace, or ask a human.",
        EXIT_POLICY_FAIL,
        code="isolation_unavailable",
    )


def _allowed_env(run_env: dict[str, str], **fixed: str) -> dict[str, str]:
    """The environment a host verification gets: `_NS_ENV` and `LC_*` from lcb's, the pytest variables emptied,
    then `fixed`. Everything else (tokens, sockets' addresses, PYTHONPATH, ...) is dropped."""
    env = {k: v for k, v in run_env.items() if k in _NS_ENV or k.startswith("LC_")}
    env.update(dict.fromkeys(_PYTEST_ENV_OVERRIDES, ""))
    env.update(fixed)
    return env


def _verifier_executable(root: Path, cmd: list[str], path: str | None) -> Path:
    """argv[0] as the namespace will run it, resolved on the host first so a missing one is `missing_binary`."""
    name = cmd[0]
    if "/" in name:
        candidate = Path(name) if os.path.isabs(name) else root / name
        found = str(candidate) if candidate.is_file() and os.access(candidate, os.X_OK) else None
    else:
        found = shutil.which(name, path=path)
    if found is None:
        raise LcbError(f"Verification executable not found: {name}", EXIT_MISSING_BINARY, code="missing_binary",
                       details={"executable": name, "cmd": cmd})
    return Path(os.path.abspath(found))


_PYTHON_NAME = re.compile(r"python3(\.\d+)?")


def _home_dirs() -> set[Path]:
    homes = {Path(os.path.expanduser("~")).resolve()}
    with suppress(KeyError, ImportError):
        import pwd

        homes.add(Path(pwd.getpwuid(os.getuid()).pw_dir).resolve())
    return homes


def _under_home(path: Path) -> bool:
    return any(path == h or h in path.parents for h in _home_dirs())


def _python_trees(executable: Path) -> list[Path]:
    """The installation a Python interpreter needs, taken from the executable alone and never from a file in it:
    the directory two levels above it as named, when that holds `pyvenv.cfg` (a virtualenv; the file is not read),
    and two levels above the file it resolves to, when that holds `lib/python3*`. Nothing for any other program,
    and never `/`, a home directory or a directory above one."""
    if not _PYTHON_NAME.fullmatch(executable.resolve().name):
        return []
    venv, installed = executable.parent.parent, executable.resolve().parent.parent
    trees = [venv] if (venv / "pyvenv.cfg").is_file() else []
    if any((installed / "lib").glob("python3*")):
        trees.append(installed)
    homes = _home_dirs()
    # Compared resolved: a virtualenv reached through a link into a home directory is not bound either.
    return [t for t in dict.fromkeys(trees)
            if t.resolve() != Path("/") and not any(t.resolve() == h or t.resolve() in h.parents for h in homes)]


def _host_namespace(root: Path, argv: list[str], env: dict[str, str],
                    extra: tuple[tuple[Path, Path], ...] = ()) -> list[str]:
    """The bwrap argv for `argv` (whose argv[0] is already absolute); probes the namespace with a no-op first.
    `extra` is (host path, path inside) pairs bound read-only on top: lcb's own review's (`_own_review`)."""
    from . import isolation

    isolation.assert_supported_role("host verification")
    bwrap = system_binary("bwrap")
    if bwrap is None:
        raise _isolation_unavailable("`bwrap` is not installed")
    command = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
               "--dev", "/dev", "--proc", "/proc", "--tmpfs", _NS_TMP]
    covered = [Path(t) for t in _NS_SYSTEM]
    for tree in _NS_SYSTEM:
        if os.path.islink(tree):
            command.extend(["--symlink", os.readlink(tree), tree])
        elif os.path.isdir(tree):
            command.extend(["--ro-bind", tree, tree])
    for name in _NS_ETC:
        entry = os.path.join("/etc", name)
        if os.path.islink(entry):  # a link into /run stays dangling: /run is not there
            command.extend(["--symlink", os.readlink(entry), entry])
        elif os.path.exists(entry):
            command.extend(["--ro-bind", entry, entry])
    executable = Path(argv[0])
    binds = [root, *(git_dirs(root) or ())[1:], *_python_trees(executable)]
    for path in dict.fromkeys(Path(p) for p in binds):
        if not any(path == c or c in path.parents for c in covered):
            command.extend(["--ro-bind", str(path), str(path)])
            covered.append(path)
    if not any(c in executable.parents for c in covered):
        command.extend(["--ro-bind", str(executable), str(executable)])
    for source, inside in extra:
        command.extend(["--ro-bind", str(source), str(inside)])
    command.extend(["--chdir", str(root)])
    # The probe: a no-op in the same namespace, with no variable at all and stdin closed.
    no_op = "/usr/bin/true" if os.path.exists("/usr/bin/true") else "/bin/true"
    probe = subprocess.run([*command, "--", no_op], env={}, stdin=subprocess.DEVNULL, capture_output=True,
                           check=False)
    if probe.returncode:
        why = probe.stderr.decode(errors="replace").strip()[:200]
        raise _isolation_unavailable(f"`bwrap` cannot create the namespace here ({why})")
    for key, value in env.items():
        command.extend(["--setenv", key, value])
    return [*command, "--", *argv]


_LCB_ROOT = Path(__file__).resolve().parents[2]
_LCB_SCRIPT = _LCB_ROOT / "scripts" / "lcb.py"
_MAX_REVIEW_INPUT = 16 << 20


def _lcb_parser() -> argparse.ArgumentParser:
    """scripts/lcb.py's own parser (the module already loaded, as `__main__` or `lcb`, else loaded from its file):
    a command is judged as lcb itself would parse it, never by token positions."""
    for name in ("__main__", "lcb"):
        module = sys.modules.get(name)
        file = getattr(module, "__file__", None)
        if file and Path(file).resolve() == _LCB_SCRIPT and hasattr(module, "build_parser"):
            return module.build_parser()
    spec = importlib.util.spec_from_file_location("lcb", _LCB_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build_parser()


def _own_review(root: Path, cmd: list[str], executable: Path) -> argparse.Namespace | None:
    """`cmd` parsed by lcb's own parser when it is lcb's own `review start` or `review check`: argv[0] is the
    interpreter running lcb, argv[1] (against the checkout) is this lcb.py, and the effective `--repo`, at
    whatever parser level it was given, is the checkout. None for anything else, which gets the plain namespace.
    The argv still comes from the plan, so this grants no host process and no bind of a path the plan names."""
    if len(cmd) < 2:
        return None
    script = Path(cmd[1]) if os.path.isabs(cmd[1]) else root / cmd[1]
    try:
        if not (os.path.samefile(executable, sys.executable) and os.path.samefile(script, _LCB_SCRIPT)):
            return None
    except OSError:
        return None
    from .sandbox import require_parsed_repo, require_single_repo

    tail = cmd[2:]
    try:
        with redirect_stdout(io.StringIO()):  # `--help` must not print into lcb's own answer
            require_single_repo(tail)
            args = _lcb_parser().parse_args(tail)
            require_parsed_repo(tail, str(getattr(args, "repo", ".")))
    except (LcbError, SystemExit):
        return None
    if args.command != "review" or getattr(args, "operation", None) not in ("start", "check"):
        return None
    repo = Path(args.repo) if os.path.isabs(args.repo) else root / args.repo
    return args if repo.resolve() == root.resolve() else None


def _refused(what: str, why: str) -> LcbError:
    """A review input lcb will not read. The message names the input and the rule, never a byte of the file."""
    return LcbError(f"lcb did not read the review {what}: {why}.", EXIT_POLICY_FAIL, code="review_input_refused")


def _pseudo_devices() -> set[int]:
    return {os.stat(p).st_dev for p in ("/proc", "/sys") if os.path.isdir(p)}


def _under_pseudo(canonical: str | Path) -> bool:
    """A canonical path on or under /proc or /sys, whatever is mounted there (cgroup2 at /sys/fs/cgroup has a
    device of its own, so `st_dev` alone does not see it)."""
    return any(Path(canonical) == Path(p) or Path(p) in Path(canonical).parents for p in ("/proc", "/sys"))


def _admit(fd: int, what: str) -> os.stat_result:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise _refused(what, "it is not a regular file")
    if info.st_nlink != 1:
        raise _refused(what, "it has more than one hard link")
    if info.st_dev in _pseudo_devices():
        raise _refused(what, "it is on or under /proc or /sys")
    if info.st_size > _MAX_REVIEW_INPUT:
        raise _refused(what, "it is larger than 16 MiB")
    return info


def _read_fd(fd: int) -> bytes:
    chunks, size = [], 0
    while size <= _MAX_REVIEW_INPUT and (chunk := os.read(fd, 1 << 20)):
        chunks.append(chunk)
        size += len(chunk)
    if size > _MAX_REVIEW_INPUT:
        raise OSError("larger than 16 MiB")
    return b"".join(chunks)


def _pinned_input(path: Path, what: str) -> bytes:
    """The bytes of a review input (`review check` follows links to it): its resolved path, outside every home
    directory, opened once without following a link there, admitted on the open fd (`_admit`), and confirmed
    through /proc to be the inode at that path, then read through the same fd."""
    real = Path(os.path.realpath(path))
    if _under_home(real):
        raise _refused(what, "it is in a home directory")
    if _under_pseudo(real):  # before it is opened: nothing there is read
        raise _refused(what, "it is on or under /proc or /sys")
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise _refused(what, f"it cannot be opened ({exc.strerror})") from None
    try:
        _admit(fd, what)
        if os.readlink(f"/proc/self/fd/{fd}") != str(real):
            raise _refused(what, "its path changed while lcb opened it")
        try:
            return _read_fd(fd)
        except OSError:
            raise _refused(what, "it grew past 16 MiB") from None
    finally:
        os.close(fd)


@contextmanager
def _pinned_result(output: Path) -> Iterator[tuple[list[str], Callable[[str], bytes]]]:
    """The entries of a published `review check` result and a reader for its JSON files, through one fd on the
    directory (`review check` does not follow a link there): no link at it or in it is followed."""
    if _under_pseudo(output):  # `output_location` resolved its parent; the last component is not a link
        raise _refused("result", "it is on or under /proc or /sys")
    try:
        dirfd = os.open(output, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise LcbError(f"No published `review check` result at {output} ({exc.strerror}); publish a complete "
                       "result before `run resume` privately replays and verifies it.", EXIT_POLICY_FAIL,
                       code="review_not_published") from None
    try:
        canonical = os.readlink(f"/proc/self/fd/{dirfd}")
        if os.fstat(dirfd).st_dev in _pseudo_devices() or _under_pseudo(canonical):
            raise _refused("result", "it is on or under /proc or /sys")
        if _under_home(Path(canonical)):
            raise _refused("result", "it is in a home directory")

        def read(name: str) -> bytes:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dirfd)
            try:
                member = os.readlink(f"/proc/self/fd/{fd}")
                if member != os.path.join(canonical, name) or _under_pseudo(member):
                    raise _refused("result", "it is not the file in the result directory, or is under /proc or /sys")
                _admit(fd, "result")
                return _read_fd(fd)
            except LcbError as exc:
                raise OSError(str(exc)) from None  # `published_report` takes it as no complete result
            finally:
                os.close(fd)

        yield os.listdir(dirfd), read
    finally:
        os.close(dirfd)


def _json_equal(findings_mod: Any, left: Any, right: Any) -> bool:
    try:
        return bool(findings_mod._equal(left, right))
    except (TypeError, ValueError, RecursionError):
        return False


def replay_review_check(root: Path, args: argparse.Namespace) -> subprocess.CompletedProcess[str]:
    """lcb's own `review check`, as `run resume` verifies it (P8.U2 + P10.U6).

    Validates inputs and the published `--output` directory through pinned fd reads, then privately re-executes
    `findings._report` in an isolated namespace into a fresh host-owned TemporaryDirectory and verifies that
    the verdict, snapshot and reviewer record agree with the published result. Isolation
    failures propagate as `isolation_unavailable`; any missing, partial, or disagreeing result fails closed.
    """
    from . import findings

    out = io.StringIO()
    try:
        output = findings.output_location(args, root, root)
        contract_raw = _pinned_input(args.contract if args.contract.is_absolute() else root / args.contract,
                                     "contract")
        try:
            # Decoded here, as UTF-8 only: json's own detection would try UTF-16/32 and its errors name a byte.
            contract_text = contract_raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise _refused("contract", "it is not UTF-8 text") from None
        try:
            contract = findings.contract_from_bytes(contract_text)
        except RecursionError:
            raise _refused("contract", "it nests too deeply") from None
        reviewer = _pinned_input(args.reviewer if args.reviewer.is_absolute() else root / args.reviewer,
                                 "reviewer")
        published_snapshot: Any = None
        with _pinned_result(output) as (names, read):
            published = findings.published_review(root, args.ref, names, read, contract, reviewer)
            if published is not None:
                try:
                    published_snapshot = json.loads(read("snapshot.json"))
                except (OSError, ValueError, RecursionError):
                    published = None
        if published is None:
            raise LcbError(f"No complete published `review check` result for this ref, contract and reviewer at "
                           f"{output}; publish a complete result before `run resume` privately replays and "
                           "verifies it.", EXIT_POLICY_FAIL, code="review_not_published")
        published_report, published_reviewer = published
        with tempfile.TemporaryDirectory(prefix="lcb-host-review-") as tmp:
            private_dest = Path(tmp) / "result"
            private_dest.mkdir()
            replayed = findings._report(args, root, private_dest, contract, reviewer_bytes=reviewer)
            replayed_snapshot = json.loads((private_dest / "snapshot.json").read_text(encoding="utf-8"))
            try:
                replayed_reviewer = json.loads((private_dest / "reviewer.json").read_bytes())
            except (OSError, ValueError, RecursionError):
                replayed_reviewer = None
        if "isolation_unavailable" in replayed.get("problems", ()):
            raise _isolation_unavailable("`bwrap` cannot create the namespace for independent review replay")
        if replayed.get("status") != "complete":
            raise LcbError(
                f"Independent host replay of `review check` did not complete (status={replayed.get('status')}); "
                "the published result is not trusted.",
                EXIT_POLICY_FAIL,
                code="review_replay_mismatch",
                details={"replayed_status": replayed.get("status"), "replayed_problems": replayed.get("problems", [])},
            )
        for name, saved, actual in (
            ("report", published_report, replayed),
            ("snapshot", published_snapshot, replayed_snapshot),
            ("reviewer", published_reviewer, replayed_reviewer),
        ):
            if not _json_equal(findings, saved, actual):
                raise LcbError(
                    f"Independent host replay of `review check` disagreed with the published {name}.",
                    EXIT_POLICY_FAIL,
                    code="review_replay_mismatch",
                    details={"reason": f"{name}_differs"},
                )
        with redirect_stdout(out):
            json_emit(replayed, pretty=bool(getattr(args, "pretty", False)))
        code = 0
    except LcbError as exc:
        if exc.code == "isolation_unavailable":
            raise
        with redirect_stdout(out):
            json_emit(exc.to_dict())
        code = exc.exit_code
    return subprocess.CompletedProcess(["review", "check"], code, out.getvalue(), "")


@contextmanager
def unlinked_report() -> Iterator[Path]:
    """A report file with no name on any file system, passed to pytest as `/proc/self/fd/<n>`: no other process
    can find or replace it. Code the run loads can still write it (`docs/FOLLOWUPS.md` line 21)."""
    with tempfile.TemporaryFile() as report:
        yield Path(f"/proc/self/fd/{report.fileno()}")


NS_PYCACHE = _NS_CACHES["PYTHONPYCACHEPREFIX"]


def prepare_isolated(root: Path, cmd: list[str], run_argv: list[str], run_env: dict[str, str], reply: str | None,
                     report: Path | None) -> tuple[list[str], dict[str, Any], argparse.Namespace | None]:
    """The argv and `subprocess.run` arguments for `run_argv` in the namespace, or, for lcb's own `review check`,
    its parsed arguments to give `replay_review_check` instead. Only fds 0-2 and the report's reach the run;
    stdin is the reply or /dev/null; the environment is `_allowed_env`'s."""
    launch: dict[str, Any] = {"pass_fds": (int(report.name),) if report is not None else (),  # /proc/self/fd/<n>
                              **({"input": reply} if reply is not None else {"stdin": subprocess.DEVNULL})}
    executable = _verifier_executable(root, cmd, run_env.get("PATH"))
    own = _own_review(root, cmd, executable)
    if own is not None and own.operation == "check":
        return run_argv, launch, own
    env = _allowed_env(run_env, TMPDIR=_NS_TMP, HOME=_NS_TMP, **_NS_CACHES)
    extra = ((_LCB_ROOT, _LCB_ROOT),) if own is not None else ()  # `review start`: lcb's tree
    return _host_namespace(root, [str(executable), *run_argv[1:]], env, extra), {**launch, "env": {}}, None


# --- TD-28: the driven second verification, supervised as one trusted child -------------------------------------


def _driven_child() -> int:
    """The private child half of `driven_host_verification` (never a registered subcommand).

    Reads one JSON request ({"cmd": [...], "reply": str | null, "allow_tree_mutation": bool}) on stdin, runs
    exactly `guard.run_verification` with `isolated=True` (preparation, the `review check` replay and the
    command, unchanged), and writes one JSON envelope on stdout: {"receipt": ..., "empty_oracle": bool} on
    success, or the typed {"lcb_error": <exc.to_dict()>} of the first refusal. The exit code is 0 in both
    cases (the envelope carries the outcome); anything else is a crash of the child itself.
    """
    from . import guard

    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Exactly the host verification `run resume` runs: nothing is written to the worktree, so the
    # `.lcb/verify_receipt.json` hint is left exactly as it was (only `verify` writes a receipt).
    receipt, empty_oracle = guard.run_verification(
        Path(request["root"]), list(request["cmd"]), reply=request["reply"],
        allow_tree_mutation=bool(request["allow_tree_mutation"]), isolated=True,
    )
    json_emit({"receipt": receipt, "empty_oracle": empty_oracle})
    return 0


def _child_main() -> int:
    """`_driven_child` wrapped so every refusal is the typed envelope, not a crash."""
    try:
        return _driven_child()
    except LcbError as exc:
        json_emit({"lcb_error": exc.to_dict()})
        return 0
    except Exception as exc:  # the child crashed; the supervisor reports it as its own infrastructure error
        json_emit({"lcb_error": {"ok": False, "error": str(exc), "code": "internal_error",
                                 "exit_code": 5}})
        return 0


def timeout_diagnostic(cmd: list[str], output_tail: str, budget: float) -> dict[str, Any]:
    """The attempt diagnostic for a second verification that hit its budget (TD-28). Not a verify receipt and
    never written as one: `passed` is false, `timed_out` is true, and no exit code, tree hash or test count is
    invented — the verification was cut, not judged."""
    return {"cmd": list(cmd), "passed": False, "timed_out": True, "verify_budget_seconds": budget,
            "output_tail": output_tail[-4000:]}


def driven_host_verification(root: Path, cmd_list: list[str], *, reply: str | None,
                             allow_tree_mutation: bool, budget: float) -> dict[str, Any]:
    """`guard.run_verification(root, cmd, reply=..., isolated=True)` under a positive finite `budget` (TD-28).

    The whole trusted second verification — `prepare_isolated`, the `review check` replay and the command
    itself — runs unchanged inside one child of this process, reusing the exact code `run resume` already
    trusts; only its process boundary is bounded. The request and the envelope travel on the child's
    stdin/stdout through `verify_budget.run_bounded` (temporary files: no pipe can block). The child never
    writes `.lcb/verify_receipt.json` (the isolated host path never did), so any receipt already on disk from
    the wave check's own `verify` run remains as it was: a timeout can neither replace it nor trust it.

    Returns the receipt dict, or raises `LcbError` with the child's own typed error. A timeout raises
    `LcbError` code `verification_timeout`: it is an attempt diagnostic, never a passing receipt, so nothing
    integrates and no stale receipt is trusted."""
    argv = [sys.executable, "-I", "-B",
            str(Path(__file__).resolve().parents[1] / "host_verify_child.py")]
    request = json.dumps({"root": str(root), "cmd": list(cmd_list), "reply": reply,
                          "allow_tree_mutation": allow_tree_mutation})
    code, out, _err, hit = verify_budget.run_bounded(argv, budget, cwd=root,
                                                     input_bytes=request.encode("utf-8"))
    if hit:
        raise LcbError(
            "lcb's own verification of this wave ran longer than the coordinator's --verify-seconds budget "
            f"({budget} s) and was stopped; nothing was integrated and no receipt was written. Next: raise "
            "--verify-seconds for a slow verifier and repeat `run drive --id`.",
            EXIT_STOP_FOR_HUMAN, code="verification_timeout",
            details={"timeout": timeout_diagnostic(cmd_list, out, budget)},
        )
    if code != 0:
        raise LcbError(
            f"lcb's own verification child exited {code} without an answer; nothing was integrated.",
            EXIT_INTERNAL, code="internal_error",
        )
    try:
        envelope = json.loads(out)
    except (ValueError, RecursionError):
        envelope = None
    if not isinstance(envelope, dict):
        raise LcbError(
            "lcb's own verification child produced no readable answer; nothing was integrated.",
            EXIT_INTERNAL, code="internal_error",
        )
    if "lcb_error" in envelope:
        failure = envelope["lcb_error"]
        raise LcbError(failure.get("error", "verification failed"),
                       int(failure.get("exit_code", EXIT_POLICY_FAIL)), code=failure.get("code", "verify_failed"),
                       details=failure.get("details") if failure.get("details") is not None else {})
    return envelope["receipt"]
