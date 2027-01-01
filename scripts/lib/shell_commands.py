"""Parse wrapper options and classify shell commands without invoking the policy walker."""

from __future__ import annotations

import glob
import re
import shlex
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from . import find_args
from . import shell_tokens as shell
from .shell_work import (
    _Budget,
    _with_next,
)

_PYTHON_EXE_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?$", re.IGNORECASE)
_NEXT_EDIT_TOOLS = "make the change with the file edit tools (Write/Edit), whose target paths the guard can check."
_GIT_VALUE_OPTS = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--config-env",
        "--list-cmds",
    }
)
_GIT_ATTACHED_VAL_PREFIXES = (
    "--git-dir=",
    "--work-tree=",
    "--namespace=",
    "--super-prefix=",
    "--config-env=",
    "--exec-path=",
    "--list-cmds=",
)


def _parse_git_invocation(
    tokens: list[str],
) -> tuple[list[str], list[tuple[str, str]], str | None, list[str]]:
    """Parse git global options to extract -C dirs, global opts, subcommand, and sub_args."""
    c_dirs: list[str] = []
    global_opts: list[tuple[str, str]] = []
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok in _GIT_VALUE_OPTS:
            val = tokens[idx + 1] if idx + 1 < len(tokens) else ""
            global_opts.append((tok, val))
            if tok == "-C" and val:
                c_dirs.append(val)
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            val = tok[2:]
            global_opts.append(("-C", val))
            c_dirs.append(val)
            idx += 1
            continue
        if tok.startswith("-c") and len(tok) > 2:
            val = tok[2:]
            global_opts.append(("-c", val))
            idx += 1
            continue
        if any(tok.startswith(prefix) for prefix in _GIT_ATTACHED_VAL_PREFIXES):
            opt_name, opt_val = tok.split("=", 1)
            global_opts.append((opt_name, opt_val))
            idx += 1
            continue
        if tok.startswith("-"):
            global_opts.append((tok, ""))
            idx += 1
            continue
        return c_dirs, global_opts, tok, tokens[idx + 1 :]
    if idx < len(tokens):
        return c_dirs, global_opts, tokens[idx], tokens[idx + 1 :]
    return c_dirs, global_opts, None, []


def timed_or_sized_files(cmd: str, rest: list[str]) -> Iterator[str]:
    """Files named by `touch` or `truncate`, without the date, size or reference file an option takes.

    A value is left out only when it is certainly one word and comes before the first file. The shell can turn a
    pattern or an expansion into a value plus more files, and POSIX option order makes a later value a file.
    """
    values = {"--reference", "--date" if cmd == "touch" else "--size"}
    short_value = r"-[acfmh]*[rdt]" if cmd == "touch" else r"-[co]*[rs]"
    words = iter(rest)
    seen_file = False
    for word in words:
        if word == "--":
            yield from words
        elif word in values or re.fullmatch(short_value, word):
            value = next(words, "")
            if value and (seen_file or any(c in value for c in "*?[{($`") or getattr(value, "unresolved", False)):
                yield value
        elif not word.startswith("-"):
            seen_file = True
            yield word


def command_write_targets(segment: shell.Command) -> tuple[list[tuple[str, bool]], bool]:
    """Return (candidate_write_paths, has_mutating_command) for a single shell pipeline segment.

    Each write target is a `(path, content_write)` pair: `content_write` is True only when the operation
    rewrites an existing file's content in place (a redirect, `tee`, `sed -i`, `cp`/`install`/`rsync`/`dd`
    destination, `truncate`, `shred`, a `find -fprint` file). Removing or renaming a name (`rm`, `unlink`,
    `rmdir`, `mv`, `git rm`/`git mv`, `ln`, `git checkout`/`restore`/`switch` path operands) never changes
    the inode a hard link shares, so those are tagged False and the caller's hard-link refusal skips them.
    """
    # Descriptor operands were already removed. An ampersand still in
    # a file name is literal, even for legacy path helpers that exempt "&N".
    targets: list[tuple[str, bool]] = [
        ("./" + word if word.startswith("&") else word, True) for word in segment.outputs
    ]
    mutating = any(word not in _NULL_OUTPUTS for word in segment.outputs)
    tokens = list(segment.argv)
    tokens = _strip_env_prefix(tokens)
    if not tokens:
        return targets, mutating

    cmd = Path(tokens[0]).name
    rest = tokens[1:]

    if cmd == "tee":
        mutating = True
        targets.extend((arg, True) for arg in rest if not arg.startswith("-"))
    elif cmd == "sed":
        has_inplace = any(
            arg == "--in-place" or arg.startswith("--in-place=") or (arg.startswith("-") and not arg.startswith("--") and "i" in arg[1:])
            for arg in rest
        )
        if has_inplace:
            mutating = True
            non_flags: list[str] = []
            skip_next = False
            has_expr_flag = False
            for arg in rest:
                if skip_next:
                    skip_next = False
                    continue
                if arg in ("-e", "-f", "--expression", "--file"):
                    has_expr_flag = True
                    skip_next = True
                    continue
                if arg.startswith("-"):
                    continue
                non_flags.append(arg)
            # Without -e/-f, the first positional argument is the sed script expression.
            file_args = non_flags if has_expr_flag else non_flags[1:]
            targets.extend((arg, True) for arg in file_args)
    elif cmd in ("rm", "touch", "truncate", "unlink", "rmdir", "shred"):
        mutating = True
        # `truncate` and `shred` rewrite the file's content in place; `rm`/`unlink`/`rmdir` only remove a
        # name and `touch` only updates timestamps, so none of them changes a hard link's shared inode.
        content = cmd in ("truncate", "shred")
        files = timed_or_sized_files(cmd, rest) if cmd in ("touch", "truncate") else (
            arg for arg in rest if not arg.startswith("-"))
        targets.extend((arg, content) for arg in files)
    elif cmd == "ln":
        mutating = True
        pos: list[str] = []
        skip_next = False
        target_dir: str | None = None
        for idx, arg in enumerate(rest):
            if skip_next:
                skip_next = False
                continue
            if arg in ("-t", "--target-directory"):
                target_dir = rest[idx + 1] if idx + 1 < len(rest) else None
                skip_next = True
            elif arg.startswith("--target-directory="):
                target_dir = arg.split("=", 1)[1]
            elif arg in ("-S", "--suffix"):
                skip_next = True
            elif not arg.startswith("-") or arg == "-":
                pos.append(arg)
        symbolic = any(a in ("-s", "--symbolic") or (a.startswith("-") and not a.startswith("--") and "s" in a[1:]) for a in rest)
        if target_dir is not None:
            targets.append((target_dir, False))
        elif len(pos) >= 2:
            targets.append((pos[-1], False))
        elif pos:
            targets.append((Path(pos[0]).name, False))  # `ln -s x/y` creates ./y
        if not symbolic:
            # A hard link makes the source writable through the new name.
            targets.extend((arg, False) for arg in (pos if target_dir is not None else pos[:-1]))
    elif cmd == "rsync":
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        if pos:
            targets.append((pos[-1], True))
    elif cmd == "find":
        if _find_is_destructive(rest):
            mutating = True
        for idx, arg in enumerate(rest):
            if arg in _FIND_WRITE_ACTIONS and idx + 1 < len(rest):
                mutating = True
                targets.append((rest[idx + 1], True))
            if (
                arg in _FIND_EXEC_ACTIONS
                and idx + 1 < len(rest)
                and Path(rest[idx + 1]).name not in _READ_ONLY_CMDS - {"cd"}
            ):
                # A found-path write through -exec/-execdir/-ok/-okdir: the payload's explicit
                # destination operands become write targets; the selected paths it copies or
                # removes are covered by the traversal denial in `_check_run_command`.
                mutating = True
                targets.extend(_find_exec_write_targets(rest, idx))
    elif cmd == "xargs":
        if _xargs_command(rest) not in _READ_ONLY_CMDS:
            mutating = True
    elif cmd == "mv":
        mutating = True
        dest_dir, pos = _copy_destination_dir(rest)
        if dest_dir is not None:
            targets.extend((f"{dest_dir.rstrip('/')}/{Path(arg).name}", False) for arg in pos if arg)
        else:
            targets.extend((arg, False) for arg in pos)
    elif cmd in ("cp", "install"):
        mutating = True
        dest_dir, pos = _copy_destination_dir(rest)
        if dest_dir is not None:
            # With a destination-directory option, each operand's basename child of that
            # directory becomes a write target, derived without re-running the shell.
            targets.extend((f"{dest_dir.rstrip('/')}/{Path(arg).name}", True) for arg in pos if arg)
        elif pos:
            targets.append((pos[-1], True))
    elif cmd == "dd":
        mutating = True
        for arg in rest:
            if arg.startswith("of="):
                targets.append((arg[3:], True))
    elif cmd == "patch":
        if "--dry-run" not in rest:
            mutating = True
    elif cmd == "git" and rest:
        _c_dirs, _global_opts, sub, sub_rest = _parse_git_invocation(tokens)
        if sub in ("mv", "rm"):
            mutating = True
            targets.extend(
                (arg, False) for arg in sub_rest if not arg.startswith("-") and arg != "--"
            )
        elif sub in _GIT_PATHRESTORE_SUBS:
            # Keep the explicit paths for both the scope and the locked-file checks.
            mutating = True
            targets.extend((arg, False) for arg in _git_path_restore_operands(sub, sub_rest))
        elif sub in ("commit", "push", "reset", "clean", "apply", "am"):
            mutating = True

    return targets, mutating


def _strip_env_prefix(tokens: list[str]) -> list[str]:
    idx = 0
    while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
        name_part = tokens[idx].split("=", 1)[0]
        if name_part.isidentifier():
            idx += 1
        else:
            break
    return tokens[idx:]


# Commands that remove or move their operands; with a scope active, an operand that holds LCB state
# (`.lcb/`, `<git-dir>/lcb/`, or a directory above them) is denied.
_REMOVAL_CMDS = frozenset({"rm", "rmdir", "unlink", "shred", "mv", "trash", "trash-put"})
# Commands that read files and run nothing else; used to tell a read of LCB state from a change to it.
_READ_ONLY_CMDS = frozenset(
    {
        "cat", "head", "tail", "less", "more", "ls", "stat", "wc", "jq", "grep", "egrep", "fgrep", "diff",
        "cmp", "sha1sum", "sha256sum", "md5sum", "readlink", "realpath", "test", "[", "echo", "printf",
        "true", "pwd", "du", "basename", "dirname", "cd",
    }
)  # fmt: skip
# git subcommands that cannot remove untracked or ignored files.
_STATE_SAFE_GIT = frozenset({"status", "log", "diff", "show", "rev-parse", "ls-files", "check-ignore", "cat-file",
                             "ls-tree", "commit", "add"})  # fmt: skip
_FIND_EXEC_ACTIONS = find_args.EXEC_ACTIONS
_FIND_WRITE_ACTIONS = find_args.OUTPUT_ACTIONS
_XARGS_WRITERS = _REMOVAL_CMDS | {"find", "ln", "cp", "rsync", "tar", "touch"}
_XARGS_VALUE_OPTS = frozenset({"-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a"})
_COPY_DEST_LONG_PREFIX = re.compile(r"--target-director(?:y)?(?:=.*)?$")
_MAX_GLOB_EXPANSION = 4096
BRACE_LIMIT = 64
_BRACE_RE = re.compile(r"\{([^{}]*,[^{}]*)\}")


def _has_unsupported_constructs(seg: str | shell.Program) -> bool:
    """State reads require a proof even for syntax accepted elsewhere.

    The standalone helper also accepts a here-document *header* for callers
    examining an incomplete line. Live callers always supply a complete program.
    """
    if isinstance(seg, str):
        try:
            return shell.header_has_unknown_effects(seg, _NULL_OUTPUTS)
        except shell.ShellSyntaxError:
            return True
    return any(
        c.substitutions or (
            any(r.body is not None for r in c.redirects)
            and any(path not in _NULL_OUTPUTS for path in c.outputs)
        ) for c in seg.commands
    )


def _glob_expand_words(operand: str, seg_cwd: Path, *, write_work: _Budget | None = None) -> list[str] | None:
    """Brace- and glob-expand one operand the way the removal/state checks do; None when the expansion
    exceeds `_MAX_GLOB_EXPANSION` words, so the caller refuses instead of checking a partial view."""
    expanded = expand_braces(operand, BRACE_LIMIT)
    for word in list(expanded):
        if any(ch in word for ch in "*?["):
            if write_work is not None:
                candidates = _write_candidates(word, seg_cwd, write_work)
                if candidates is None:
                    return None
                expanded.extend(item for item in candidates if item != word)
            else:
                pattern = Path(word) if Path(word).is_absolute() else seg_cwd / word
                expanded.extend(sorted(islice(glob.iglob(str(pattern), recursive=True), _MAX_GLOB_EXPANSION + 1)))
        if len(expanded) > _MAX_GLOB_EXPANSION:
            return None
    return expanded


_POSIX_CLASS = re.compile(r"\[[!^]?\]?[^][/]*\[:[a-zA-Z]+:\]")


def _write_pattern(target: str) -> str:
    """The quote-aware pattern, also used to distinguish equal cooked argv slots."""
    token = target.token if isinstance(target, shell.Word) else None
    if token and token.quoted and token.value == target:
        return "".join(glob.escape(p.value) if p.quoted else p.value for p in token.parts)
    return str(target)


def _write_candidates(target: str, cwd: Path, work: _Budget | None, *, entry_only: bool = False) -> list[str] | None:
    """Keep the historical glob view, then check the shell's view under the same match cap.

    An unmatched pattern is passed literally even if the OTHER view matched.
    A quoted component can coexist with an active wildcard in the same word.
    """
    if not any(c in target for c in "*?["):
        return [target]
    # Historical target checks also consider the unquoted spelling. Only the
    # shell's actual pattern can select a sibling entry for removal.
    patterns = [] if entry_only and work is not None else [str(cwd / target)]
    literal = False
    if work is not None:
        token = target.token if isinstance(target, shell.Word) else None
        # Sliced operands and projected words can lack their original quote
        # map. Include the literal name in that case.
        literal = token is None or token.value != target
        pattern = _write_pattern(target)
        if work.word_denial is None and _POSIX_CLASS.search(pattern):
            # An existing, more specific scope or policy refusal takes precedence.
            work.word_denial = _with_next(
                f"Blocked write to '{target}': the guard cannot expand POSIX character classes",
                "write to literal paths below the repository root.",
            )
        # The cwd is resolved data, even if it contains brackets.
        patterns.append(str(Path(glob.escape(str(cwd))) / pattern.replace("[^", "[!")))

    candidates: dict[str, None] = {}
    matches: set[str] = set()
    for pattern in dict.fromkeys(patterns):
        paths = sorted(islice(glob.iglob(pattern, recursive=True), _MAX_GLOB_EXPANSION + 1))
        matches.update(paths)
        if len(paths) > _MAX_GLOB_EXPANSION or len(matches) > _MAX_GLOB_EXPANSION:
            return None
        candidates.update(dict.fromkeys(paths or [target]))
    if literal:
        candidates[target] = None
    return list(candidates)


def expand_braces(word: str, limit: int) -> list[str]:
    """Shell brace expansion of `{a,b}` lists (nested too; quoting ignored, so it may over-expand).
    Ranges use the additional _word_projection after the literal check. Past `limit` words
    the rest of a list are returned unexpanded."""
    done: list[str] = []
    todo = [word]
    while todo and len(done) + len(todo) <= limit:
        cur = todo.pop()
        match = _BRACE_RE.search(cur)
        if match is None:
            done.append(cur)
            continue
        todo.extend(cur[: match.start()] + alt + cur[match.end() :] for alt in match.group(1).split(","))
    return done + todo


def _find_is_destructive(args: list[str]) -> bool:
    """`find` deletes, or runs a command that is not a plain reader, on what it finds."""
    for idx, arg in enumerate(args):
        if arg == "-delete":
            return True
        if arg in _FIND_EXEC_ACTIONS:
            nxt = args[idx + 1] if idx + 1 < len(args) else ""
            if Path(nxt).name not in _READ_ONLY_CMDS - {"cd"}:
                return True
    return False


_COPY_DEST_VALUE_OPTS = frozenset({"-t", "--target-directory"})
_COPY_DEST_ATTACHED_PREFIXES = ("--target-directory=",)
_GIT_PATHRESTORE_SUBS = frozenset({"restore", "checkout", "switch"})


def _copy_destination_dir(rest: list[str]) -> tuple[str | None, list[str]]:
    """Explicit destination directory of `cp`/`install`/`mv`: the value of `-t`/`--target-directory`
    in detached or attached spelling, together with the remaining operand list.

    The destination-directory option decides the destination only when it appears in the option
    position (before the first operand): one detached value or one attached value is consumed,
    `--` ends option recognition, and only a prefix of the long spelling counts, so a differently
    spelled option can never be read as one of these.
    """
    dest: str | None = None
    operands: list[str] = []
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if arg == "--":
            operands.extend(rest[idx + 1 :])
            break
        if arg in _COPY_DEST_VALUE_OPTS:
            dest = rest[idx + 1] if idx + 1 < len(rest) else ""
            idx += 2
            continue
        if arg.startswith(_COPY_DEST_ATTACHED_PREFIXES):
            dest = arg.split("=", 1)[1]
            idx += 1
            continue
        if arg.startswith("--") and _COPY_DEST_LONG_PREFIX.match(arg):
            if "=" in arg:
                dest = arg.split("=", 1)[1]
                idx += 1
            else:
                dest = rest[idx + 1] if idx + 1 < len(rest) else ""
                idx += 2
            continue
        if arg.startswith("-") and arg != "-":
            idx += 1
            continue
        operands.append(arg)
        idx += 1
    return dest, operands


def _git_path_restore_operands(sub: str, sub_args: list[str]) -> list[str]:
    """The explicit path operands of `git restore`/`checkout`/`switch`, by the documented grammar.

    A `--` always ends option recognition, and the operands after it are paths for every verb.
    Without one, `restore` may name a source tree with -s or --source before its paths;
    `checkout` takes one optional tree-ish/commit first, so the operands after the first are
    paths (a lone operand is a branch or commit, not a path); `switch` takes only a branch, so
    it has no path operands. These operands are what the active locked-file lock compares."""
    if "--" in sub_args:
        return [a for a in sub_args[sub_args.index("--") + 1 :] if a]
    non_opts = [a for a in sub_args if not a.startswith("-") and a]
    if sub == "restore":
        # Skip only a literal revision. A shell expansion could supply more than one word.
        paths = []
        args = iter(sub_args)
        for arg in args:
            if arg in ("-s", "--source"):
                source = next(args, "")
                if not re.fullmatch(r"[\w.@][\w.@/+^~-]*", source):
                    return non_opts
            elif arg and not arg.startswith("-"):
                paths.append(arg)
        # With no named target (e.g. restore -p), keep the previous conservative check.
        return paths or non_opts
    if sub == "switch":
        return []
    return non_opts[1:] if len(non_opts) >= 2 else []


def _find_exec_write_targets(args: list[str], exec_idx: int) -> list[tuple[str, bool]]:
    """Write targets an `find -exec` payload's verbs name, expressed as selected paths.

    The selected paths are the traversal's start points (a selected directory conservatively
    covers every path under it, including protected descendants). The payload is scanned as a
    plain token list up to the terminating `;` or `+`; option-driven destination directories (`cp`/`mv`/`install`
    `-t`/`--target-directory`, detached or attached) resolve through the same centralized helper,
    and a plain destination operand resolves to the selected path's basename child. `{}` stands
    for a selected path and is kept as the generic selected-path token. Each target is a
    `(path, content_write)` pair: only `cp`/`install`/`rsync`/`tar`/`cpio` destinations rewrite
    content in place (`mv`/`ln` only move or add a name).
    """
    end = len(args)
    for j in range(exec_idx + 1, len(args)):
        if args[j] in (";", "+", "\\"):
            end = j
            break
    payload = args[exec_idx + 1 : end]
    if not payload:
        return []
    name = Path(payload[0]).name
    body = payload[1:]
    out: list[tuple[str, bool]] = []
    if name in ("cp", "mv", "install", "ln"):
        content = name in ("cp", "install")
        dest_dir, pos = _copy_destination_dir(body)
        if dest_dir is not None:
            # Copies of the selected paths land in the destination directory.
            out.append((dest_dir, content))
        elif pos:
            out.append((pos[-1], content))
    elif name in ("rsync", "tar", "cpio"):
        if body:
            out.append((body[-1], True))
    return out


def _xargs_command(args: list[str]) -> str:
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in _XARGS_VALUE_OPTS:
            skip = True
            continue
        if arg.startswith("-"):
            continue
        return Path(arg).name
    return "echo"


def _xargs_command_word_index(args: list[str]) -> int:
    """Index of the first token of the command `xargs`/`parallel` runs (len(args) when there is
    none): the first non-option token after the value options the deep check knows."""
    idx = 0
    skip = False
    for i, arg in enumerate(args):
        if skip:
            skip = False
            continue
        if arg in _XARGS_VALUE_OPTS:
            skip = True
            continue
        if arg.startswith("-"):
            continue
        idx = i
        break
    else:
        idx = len(args)
    return idx


def _is_lcb_cli(tokens: list[str]) -> bool:
    """argv runs lcb itself (`lcb.py ...` or `<python> [flags] .../lcb.py ...`)."""
    name = Path(tokens[0]).name
    if name == "lcb.py":
        return True
    if _PYTHON_EXE_RE.match(name):
        first = next((t for t in tokens[1:] if not t.startswith("-")), "")
        return Path(first).name == "lcb.py" and "-c" not in tokens[1:] and "-m" not in tokens[1:]
    return False


_NULL_OUTPUTS = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr"})


def _command_is_read_only(cmd_line: str | shell.Program | shell.Command) -> bool:
    """Classify every occurrence, including the redirects of simple commands."""
    try:
        parsed = shell.program(cmd_line)
    except shell.ShellSyntaxError:
        return False
    if _has_unsupported_constructs(parsed) or any(t.incomplete for t in parsed.tokens):
        return False
    for seg in parsed.commands:
        if any(word not in _NULL_OUTPUTS for word in seg.outputs):
            return False
        tokens = list(seg.argv)
        stripped = _strip_env_prefix(tokens)
        if not stripped or len(stripped) != len(tokens):
            return False
        name = Path(stripped[0]).name
        if name in _READ_ONLY_CMDS or _is_lcb_cli(stripped):
            continue
        if name == "find" and not _find_is_destructive(stripped[1:]) and not any(
            a in _FIND_WRITE_ACTIONS for a in stripped[1:]
        ):
            continue
        if name == "git":
            _c, global_opts, sub, _args = _parse_git_invocation(stripped)
            if sub in _STATE_SAFE_GIT and not global_opts:
                continue
        return False
    return True


_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "busybox"})
# Prefix commands that run the rest of argv as a command, with the options that take a value.
_PREFIX_CMDS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "command": frozenset(),
    "exec": frozenset({"-a"}),
    "nohup": frozenset(),
    "setsid": frozenset(),
    "strace": frozenset(),  # Uses the typed option reader below.
    "flock": frozenset({"-w", "-E", "--timeout", "--wait", "--conflict-exit-code"}),
    "taskset": frozenset(),
    "chrt": frozenset({"-T", "-P", "-D", "--sched-runtime", "--sched-period", "--sched-deadline"}),
    "time": frozenset({"-f", "-o"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "sudo": frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}),
    "doas": frozenset({"-u", "-C"}),
    "chronic": frozenset(),
    "unbuffer": frozenset(),
}
# Long options per tool, each mapped to whether it takes a value, for reading a long option the way
# GNU getopt_long does: an exact spelling wins, otherwise a unique prefix resolves (`env --ch=DIR`
# is `--chdir=DIR`, `env --un X` is `--unset X`); a value comes attached (`=VALUE`) or as the next
# word. Options whose value is optional (`--preserve-env[=list]`, `--ignore-signal[=SIG]`) take one
# only when attached, so they are listed as flags. `env` per `env --help` on this host (uutils
# coreutils, which also has `-f/--file <PATH>`) and GNU coreutils; `sudo` per sudo(1) and
# `sudo --help` (sudo-rs). A spelling that matches no option, or more than one, cannot be read
# exactly: the caller refuses instead of guessing.
_WRAPPER_LONG_OPTS: dict[str, dict[str, bool]] = {
    # strace 6.19. Optional arguments on long options require an equals sign.
    "strace": {
        **dict.fromkeys((
            "--daemonize", "--follow-forks", "--kill-on-exit", "--successful-only", "--failed-only",
            "--color", "--instruction-pointer", "--stack-trace", "--syscall-number", "--arg-names",
            "--output-append-mode", "--output-separately", "--relative-timestamps", "--absolute-timestamps",
            "--syscall-times", "--no-abbrev", "--strings-in-hex", "--decode-fds", "--always-show-pid",
            "--summary-only", "--summary", "--summary-wall-clock", "--debug", "--help", "--seccomp-bpf",
            "--tips", "--version",
        ), False),
        **dict.fromkeys((
            "--env", "--attach", "--user", "--argv0", "--detach-on", "--interruptible", "--trace",
            "--signal", "--status", "--trace-fds", "--trace-path", "--columns", "--abbrev", "--verbose",
            "--raw", "--read", "--write", "--quiet", "--kvm", "--namespace", "--stack-trace-frame-limit",
            "--output", "--string-limit", "--const-print-style", "--decode-pids", "--summary-syscall-overhead",
            "--summary-sort-by", "--summary-columns", "--syscall-limit", "--inject", "--fault",
        ), True),
    },
    "flock": {
        # --nonblock is a unique prefix of util-linux's --nonblocking.
        "--shared": False, "--exclusive": False, "--unlock": False, "--nonblocking": False,
        "--timeout": True, "--wait": True, "--conflict-exit-code": True, "--close": False,
        "--no-fork": False, "--fcntl": False, "--verbose": False, "--help": False, "--version": False,
    },
    "taskset": dict.fromkeys(("--all-tasks", "--pid", "--cpu-list", "--help", "--version"), False),
    "chrt": {
        "--batch": False, "--deadline": False, "--fifo": False, "--idle": False, "--other": False,
        "--rr": False, "--reset-on-fork": False, "--sched-runtime": True, "--sched-period": True,
        "--sched-deadline": True, "--all-tasks": False, "--max": False, "--pid": False,
        "--verbose": False, "--help": False, "--version": False,
    },
    "env": {
        "--ignore-environment": False, "--chdir": True, "--null": False, "--file": True, "--unset": True,
        "--debug": False, "--split-string": True, "--argv0": True, "--ignore-signal": False,
        "--default-signal": False, "--block-signal": False, "--list-signal-handling": False,
        "--help": False, "--version": False,
    },
    "sudo": {
        "--askpass": False, "--background": False, "--bell": False, "--chdir": True, "--chroot": True,
        "--close-from": True, "--command-timeout": True, "--edit": False, "--group": True, "--help": False,
        "--host": True, "--login": False, "--list": False, "--no-update": False, "--non-interactive": False,
        "--other-user": True, "--preserve-env": False, "--preserve-groups": False, "--prompt": True,
        "--remove-timestamp": False, "--reset-timestamp": False, "--role": True, "--set-home": False,
        "--shell": False, "--stdin": False, "--timeout": True, "--type": True, "--user": True,
        "--validate": False, "--version": False,
    },
}
# Short option letters that take a value, per tool, for reading a short-option cluster the way GNU
# getopt does: the flag letters come first, and the first value-taking letter takes the rest of the
# word or, when the word ends there, the next word. `env` per `env --help` (-u/--unset, -C/--chdir,
# -S/--split-string, -a/--argv0, and -f/--file, which this host's uutils coreutils lists as
# `-f, --file <PATH>`; GNU coreutils has no -f, and keeping it only refuses more); `sudo` per the
# sudo(1) manual and `sudo --help` (-D/--chdir, -g/--group, -h/--host, -p/--prompt, -C/--close-from,
# -r/--role, -t/--type, -T/--command-timeout, -U/--other-user, -u/--user, -R/--chroot).
_WRAPPER_SHORT_VALUE: dict[str, frozenset[str]] = {
    "env": frozenset("uCSaf"),
    "sudo": frozenset("DugChprtTUR"),
    "chrt": frozenset("TPD"),
    "flock": frozenset("wE"),
    "strace": frozenset("abeEIoOpPsSuUX"),
}
# Short option letters that are plain flags, per tool (sudo(1): -A -B -b -E -e -H -i -K -k -l -N -n
# -P -S -s -V -v; env: -i, -v, -0, and -h/-V for help and version). Any other letter makes a cluster
# unreadable, and the caller refuses instead of guessing.
_WRAPPER_SHORT_FLAGS: dict[str, str] = {
    "env": "iv0hV",
    "sudo": "ABbEeHiKklNnPsSvV",
    "taskset": "apchV",
    "chrt": "bdfiorRampvhV",
    "flock": "sxunoFhV",
    "strace": "AcCdDfhiknNqrtTvVwxyYzZ",
}


def _resolve_wrapper_long(name: str, head: str) -> str | None:
    """The long option `head` names for this tool, as getopt_long resolves it: the exact spelling,
    else the one option it is a prefix of. None when it names no option or more than one."""
    table = _WRAPPER_LONG_OPTS.get(name, {})
    if head in table:
        return head
    matches = [opt for opt in table if opt.startswith(head)]
    return matches[0] if len(matches) == 1 else None


def _read_wrapper_options(
    tokens: list[str], *, assignments: list[str] | None = None,
    observe: Callable[[str, str | None], None] | None = None,
) -> tuple[str | None, list[str] | None, str | None, int] | None:
    """Read prefix command options up to its first operand (GNU getopt).

    Short clusters: the flag letters come first, and the first value-taking letter takes the rest of
    the word or, when the word ends there, the next word. Long options resolve by exact spelling or
    unique prefix (`_resolve_wrapper_long`) and take their value attached or in the next word. `--`
    ends the options; so does `env`'s bare `-` (which also implies `-i`).

    Returns (chdir value, split-string words, argv0 value, index of the first inner-command word in
    `tokens[1:]`), or None when the words cannot be read exactly: an unknown short letter, an unknown
    or ambiguous long option, a value option at the end of argv, or two directory options that
    disagree (`sudo -D migrations -R /`). The caller then refuses instead of guessing.

    When supplied, assignments receives only env assignment operands, never option values.
    The optional observer receives each resolved flag and value in order, including clustered flags.
    The chdir value is None when the wrapper keeps the current directory. `sudo -R/--chroot DIR`
    keeps the caller's directory inside the new root, so it records `.`, never DIR. The split-string
    words are None unless `env -S` was seen; then they are the split value followed by every argv word
    after it, because env splits the value and appends the rest of argv (`env -Srm FILE` runs
    `rm FILE`), and the inner-command index is the end of argv.
    """
    name = Path(tokens[0]).name
    short_value = _WRAPPER_SHORT_VALUE.get(name, frozenset())
    short_flags = _WRAPPER_SHORT_FLAGS.get(name, "")
    long_opts = _WRAPPER_LONG_OPTS.get(name, {})
    # sudo(8) uses -h alone for help, but -h HOST before a command.
    if name == "sudo" and tokens[1:] == ["-h"]:
        if observe is not None:
            observe("-h", None)
        return None, None, None, 1
    chdir: str | None = None
    argv0: str | None = None
    rest = tokens[1:]
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if arg == "--" or (arg == "-" and name == "env"):
            return chdir, None, argv0, idx + 1
        option: str | None = None
        value: str | None = None
        step = 1
        if arg.startswith("--"):
            head, eq, attached = arg.partition("=")
            option = _resolve_wrapper_long(name, head)
            if option is None:
                return None  # an unknown or ambiguous long option
            if not long_opts[option]:
                if observe is not None:
                    observe(option, None)
                idx += 1
                continue
            if eq:
                value = attached
            elif idx + 1 < len(rest):
                value, step = rest[idx + 1], 2
            else:
                return None  # a value option at the end of argv
        elif arg.startswith("-") and len(arg) > 1:
            body = arg[1:]
            pos = 0
            while pos < len(body) and body[pos] not in short_value:
                if body[pos] not in short_flags:
                    return None  # an unknown letter: the cluster cannot be read exactly
                if observe is not None:
                    observe("-" + body[pos], None)
                pos += 1
            if pos == len(body):
                idx += 1  # only flag letters: the word is consumed
                continue
            option = "-" + body[pos]
            if body[pos + 1 :]:
                value = body[pos + 1 :]
            elif idx + 1 < len(rest):
                value, step = rest[idx + 1], 2
            else:
                return None  # a value letter at the end of argv
        elif name == "env" and "=" in arg and arg.split("=", 1)[0].isidentifier():
            if assignments is not None:
                assignments.append(arg)
            idx += 1
            continue  # a variable assignment before the command
        else:
            return chdir, None, argv0, idx
        assert value is not None
        if observe is not None:
            observe(option, value)
        if name == "env" and option in ("-S", "--split-string"):
            tail = rest[idx + step:]
            # GNU env and uutils disagree on clustered -iS. Keep the earlier
            # refusal for dollar signs and escapes when the split is ambiguous.
            if option == "-S" and not arg.startswith("-S") and any("$" in w or "\\" in w for w in tail):
                return None
            return chdir, [value, *tail], argv0, len(rest)
        new_dir: str | None = None
        if option == "--chdir" or (name, option) in (("env", "-C"), ("sudo", "-D")):
            new_dir = value
        elif name == "sudo" and option in ("-R", "--chroot"):
            new_dir = "."
        if new_dir is not None:
            if chdir is not None and chdir != new_dir:
                return None  # two directory options that disagree: which one wins is not read
            chdir = new_dir
        elif name == "env" and option in ("-a", "--argv0"):
            argv0 = value
        idx += step
    return chdir, None, argv0, idx


_SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "hush"})


def _env_split_argv(split_words: list[str]) -> list[str] | str:
    """Return the expanded argv or a denial. Split only the option value, never the tail."""
    value, *tail = split_words
    if not value or "$" in value or "\\" in value:
        return _with_next("Blocked an unreadable env -S value", _NEXT_EDIT_TOOLS)
    for word in tail:
        if "$" not in word and "\\" not in word:
            continue
        # env does not parse escapes or variables in the tail. Only trust
        # words whose original token still proves the complete literal value.
        if not (isinstance(word, shell.Word) and word.token and word.token.value == word
                and not word.unresolved and not _unknown_operand(word)):
            return _with_next("Blocked an unreadable env -S argument", _NEXT_EDIT_TOOLS)
    try:
        expanded = shlex.split(value)
    except ValueError:
        return _with_next("Blocked an incomplete env -S value", _NEXT_EDIT_TOOLS)
    return [*expanded, *tail]


@dataclass(frozen=True)
class _FileWrapper:
    """An optional wrapper-owned file plus a child argv or an explicit shell source."""

    path: str | None = None
    argv: list[str] | None = None
    script: str | None = None
    content_write: bool = False

    def write_target(self, cwd: Path, uncertain: bool) -> str | None:
        # Opening an existing lock does not rewrite its contents. Follow
        # symlinks because a dangling link can cause a new file to be created.
        if self.path is None:
            return None
        try:
            if not self.content_write and not uncertain and (cwd / self.path).exists():
                return None
        except (OSError, ValueError):
            pass
        return "./" + self.path if self.path.startswith("&") else self.path


def _check_wrapper_expansion(name: str, words: list[str]) -> None:
    # Expansion before the executable can move its argv slot. A quoted
    # wildcard or an already separated argv slot is literal data.
    for word in words:
        if isinstance(word, shell.Word) and word.token and any(
            not part.quoted and any(ch in part.value for ch in "*?[") for part in word.token.parts
        ):
            raise shell.ShellSyntaxError(f"unbounded {name} operand expansion")


def _strace_invocation(tokens: list[str]) -> _FileWrapper:
    """A final -o selects the output. Repeated -f and --output-separately add PID suffixes."""
    output = None
    forks = 0
    separate = False

    def observe(option: str, value: str | None) -> None:
        nonlocal output, forks, separate
        if option in ("-o", "--output"):
            output = value
        elif option == "-f":
            forks += 1
        elif option == "--output-separately":
            separate = True

    options = _read_wrapper_options(tokens, observe=observe)
    if options is None:
        raise shell.ShellSyntaxError("unrecognized strace options")
    index = 1 + options[3]
    _check_wrapper_expansion("strace", tokens[1:index])
    if any(_unknown_operand(word) for word in tokens[1:index]):
        raise shell.ShellSyntaxError("unresolved strace options")
    if output is not None:
        # A pipe starts a second command. Per-process files have a runtime
        # suffix. Neither is the single literal path the write check needs.
        if not output or output.startswith(("|", "!")) or separate or forks > 1:
            raise shell.ShellSyntaxError("strace requires a single literal output file")
    return _FileWrapper(output, argv=tokens[index:] or None, content_write=True)


def _flock_invocation(tokens: list[str]) -> _FileWrapper:
    """Return the lock path and either child argv or one shell source (util-linux flock)."""
    options = _read_wrapper_options(tokens)
    if options is None:
        raise shell.ShellSyntaxError("unrecognized flock options")
    index = 1 + options[3]
    _check_wrapper_expansion("flock", tokens[1:index + 1])
    if index + 1 >= len(tokens):
        # A lone operand denotes an open descriptor. With a command, even
        # a number is a path, and a missing file can be created.
        return _FileWrapper()
    lock = tokens[index]
    if any(_unknown_operand(word) for word in tokens[1:index + 1]):
        raise shell.ShellSyntaxError("unresolved flock option or lock path")
    rest = tokens[index + 1:]
    # getopt stops at the lock. Only these exact spellings select a script.
    if rest[0] in ("-c", "--command"):
        if len(rest) != 2 or _unknown_operand(rest[1]):
            raise shell.ShellSyntaxError("flock requires one literal command string")
        return _FileWrapper(lock, script=rest[1])
    return _FileWrapper(lock, argv=rest)


SCHEDULING_WRAPPERS = frozenset({"taskset", "chrt"})
_FILE_WRAPPERS = {"flock": _flock_invocation, "strace": _strace_invocation}


def unwrap_command(tokens: list[str]) -> tuple[list[str] | None, str | None]:
    """(inner argv, inner script) of a wrapper: `env/nice/timeout/sudo/... cmd`, `bash -c '<script>'`,
    `eval <words>`. (None, None) when `tokens` is not a wrapper."""
    if not tokens:
        return None, None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if name == "eval":
        # eval itself constructs a new source from its arguments.
        return None, shell.eval_source(tokens)
    if name in _SHELLS:
        if name == "busybox" and rest and rest[0] in _SHELLS:
            rest = rest[1:]
        for idx, arg in enumerate(rest):
            if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
                return None, rest[idx + 1] if idx + 1 < len(rest) else ""
            if not arg.startswith("-") and not arg.startswith("+"):
                break  # a script file: its contents are not visible
        return None, None
    if name in _FILE_WRAPPERS:
        invocation = _FILE_WRAPPERS[name](tokens)
        return invocation.argv, invocation.script
    if name in SCHEDULING_WRAPPERS:
        options = _read_wrapper_options(tokens)
        if options is None:
            raise shell.ShellSyntaxError(f"unrecognized {name} options")
        # util-linux consumes a mask/list or a priority before the executable.
        # Only chrt also accepts a separator after that operand.
        index = options[3]
        if index >= len(rest):
            return None, None
        if _unknown_operand(rest[index]):
            raise shell.ShellSyntaxError(f"unresolved {name} operand")
        index += 1
        if name == "chrt" and rest[index:index + 1] == ["--"]:
            index += 1
        return rest[index:] or None, None
    value_opts = _PREFIX_CMDS.get(name)
    if value_opts is None:
        return None, None
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if name == "env" and (arg in ("-S", "--split-string") or arg.startswith("--split-string=")):
            return None, None  # the env option reader owns this grammar
        if arg in value_opts:
            idx += 2
            continue
        if arg.startswith("-") or (name == "env" and "=" in arg and arg.split("=", 1)[0].isidentifier()):
            idx += 1
            continue
        break
    inner = rest[idx:]
    if name == "timeout" and inner:
        inner = inner[1:]  # the duration
    return (inner or None), None


def _unknown_operand(target: str) -> bool:
    if isinstance(target, shell.Word) and target.token:
        return target.dynamic or (target.startswith("~") and not target.token.parts[0].quoted)
    return any(ch in target for ch in "$`~")
