"""Shell-command analysis for the PreToolUse hooks (Python 3 stdlib only).

`_check_run_command` decides whether a shell command line may run under the committed policy and the
active scope: it splits the line into segments, unwraps wrappers (`env`, `timeout`, `<shell> -c`, ...),
tracks `cd`, finds write targets (redirects, `cp`/`mv`/`rm`/`tee`/`sed -i`/`ln`/..., `{a,b}` braces) and
denies commands that bypass git hooks or touch LCB state. Each write target goes to the caller's
`check_write` (guard.py's `_check_proposed_write`), so this module never imports guard.py.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from .git_ops import LcbError, git_state_dir, is_test_path, realpath_in_repo, run_git
from .policy import inline_write_regex, protected_tracked_files, relative_target_may_hit
from .triage import _normalize_rel, tamper_next_step

# `check_write(root, cwd, scope, raw_target, existing_nontest, *, allow_outside_tmp, policy)`: a deny
# reason for writing `raw_target`, or None.
WriteCheck = Callable[..., "str | None"]

_SHELL_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")
_REDIRECT_RE = re.compile(r"(?:^|\s)(?:\d+|&)?>>?\|?\s*([^\s;&|]+)")
_INLINE_LCB_WRITE_RE = re.compile(
    r"(?:\bopen\s*\([^)]*\.lcb|\bwrite(?:File|Text|Bytes)|unlink|rmtree|remove|rmSync|rmdir|truncate|rename)[^;\n]*\.lcb"
    r"|\.lcb[^;\n]*(?:open\s*\(|write|unlink|rmtree|remove|rmSync|rmdir|truncate|rename)",
    re.IGNORECASE,
)
_PYTHON_EXE_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?$", re.IGNORECASE)

# "Next:" hints used by shell denials; guard.py imports them for its own.
_NEXT_LCB_STATE = (
    "change LCB state only through lcb.py (`triage`, `scope lock-tests`, `scope release`, `verify`, "
    "`goldfish pack`)."
)
_NEXT_STOP = (
    "stop editing and ask a human to review the stop: they sign the approval_request from "
    "`lcb.py scope show` (`git tag -s -m \"lcb-approve <id>\" <tag>`), then run "
    "`lcb.py triage --approval <tag>`, or `lcb.py scope release --approval <tag>`."
)
_NEXT_EDIT_TOOLS = "make the change with the file edit tools (Write/Edit), whose target paths the guard can check."
_NEXT_LITERAL_CD = (
    "use a literal directory (`cd src && ...`) or a repo-relative or absolute path, so the guard can see "
    "the target."
)
_NEXT_NO_BYPASS = "run the git command without the bypass and fix what the git hooks report."


class _Hinted(str):
    """A deny reason that already ends with a code-written "Next:" hint."""


def _with_next(reason: str, hint: str) -> str:
    """`reason` followed by "Next: <hint>", unless `_with_next` already added one.

    The reason may quote agent-controlled text (a path, an error), so "Next:" inside it does not count.
    """
    if isinstance(reason, _Hinted):
        return reason
    return _Hinted(f"{reason.rstrip().rstrip('.')}. Next: {hint}")


def _record_hint(scope: dict[str, Any] | None) -> str:
    """Where the agent writes down work it may not do: QUIRKS.md, except when the scope stopped for a human."""
    if scope is not None and scope.get("lane") == "stop_for_human":
        return "report it to a human; the scope stopped for human review"
    return "record it in QUIRKS.md"


def _resolve_hook_target_rel(root: Path, base_cwd: Path, raw_target: str) -> tuple[str | None, str | None]:
    """Resolve hook target path relative to base_cwd inside root.

    Returns (relpath_or_none, error_reason_or_none). Special harmless devices like /dev/null
    or /tmp/ paths (not containing '..') return (None, None) when allowed for shell redirects.
    """
    cleaned = raw_target.strip().strip("\"'")
    if not cleaned or cleaned in ("/dev/null", "/dev/stderr", "/dev/stdout") or cleaned.startswith("&"):
        return None, None
    candidate = Path(cleaned)
    if candidate.is_absolute():
        target_arg = str(candidate)
    else:
        target_arg = str(base_cwd / candidate)
    try:
        resolved = realpath_in_repo(root, target_arg)
    except LcbError as exc:
        return None, exc.message
    rel = _normalize_rel(resolved.relative_to(root).as_posix()) if resolved != root else "."
    return rel, None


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


def _extract_shell_write_targets(segment: str) -> tuple[list[str], bool]:
    """Return (candidate_write_paths, has_mutating_command) for a single shell pipeline segment."""
    targets: list[str] = []
    mutating = False

    for match in _REDIRECT_RE.finditer(segment):
        targets.append(match.group(1))
        mutating = True

    cleaned_seg = _REDIRECT_RE.sub(" ", segment).strip()
    if not cleaned_seg:
        return targets, mutating

    try:
        tokens = shlex.split(cleaned_seg)
    except ValueError:
        tokens = cleaned_seg.split()
    if not tokens:
        return targets, mutating

    tokens = _strip_env_prefix(tokens)
    if not tokens:
        return targets, mutating

    cmd = Path(tokens[0]).name
    rest = tokens[1:]

    if cmd == "tee":
        mutating = True
        targets.extend(arg for arg in rest if not arg.startswith("-"))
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
            targets.extend(file_args)
    elif cmd in ("rm", "touch", "truncate", "unlink", "rmdir", "shred"):
        mutating = True
        targets.extend(arg for arg in rest if not arg.startswith("-"))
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
            targets.append(target_dir)
        elif len(pos) >= 2:
            targets.append(pos[-1])
        elif pos:
            targets.append(Path(pos[0]).name)  # `ln -s x/y` creates ./y
        if not symbolic:
            # A hard link makes the source writable through the new name.
            targets.extend(pos if target_dir is not None else pos[:-1])
    elif cmd == "rsync":
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        if pos:
            targets.append(pos[-1])
    elif cmd == "find":
        if _find_is_destructive(rest):
            mutating = True
        for idx, arg in enumerate(rest):
            if arg in _FIND_WRITE_ACTIONS and idx + 1 < len(rest):
                mutating = True
                targets.append(rest[idx + 1])
    elif cmd == "xargs":
        if _xargs_command(rest) not in _READ_ONLY_CMDS:
            mutating = True
    elif cmd == "mv":
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        targets.extend(pos)
    elif cmd in ("cp", "install"):
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        if pos:
            targets.append(pos[-1])
    elif cmd == "dd":
        mutating = True
        for arg in rest:
            if arg.startswith("of="):
                targets.append(arg[3:])
    elif cmd == "patch":
        if "--dry-run" not in rest:
            mutating = True
    elif cmd == "git" and rest:
        _c_dirs, _global_opts, sub, sub_rest = _parse_git_invocation(tokens)
        if sub in ("mv", "rm", "restore"):
            mutating = True
            targets.extend(arg for arg in sub_rest if not arg.startswith("-") and arg != "--")
        elif sub == "checkout":
            mutating = True
            if "--" in sub_rest:
                dash_idx = sub_rest.index("--")
                targets.extend(arg for arg in sub_rest[dash_idx + 1 :] if arg)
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


def _patch_like_command(tokens: list[str]) -> str | None:
    """Name of a patch-applying command whose target files cannot be read from argv, else None."""
    if not tokens:
        return None
    cmd = Path(tokens[0]).name
    if cmd == "patch" and "--dry-run" not in tokens[1:]:
        return "patch"
    if cmd == "git":
        _c, _g, sub, sub_args = _parse_git_invocation(tokens)
        if sub == "am":
            return "git am"
        if sub == "apply" and not any(a in ("--check", "--stat", "--numstat", "--summary") for a in sub_args):
            return "git apply"
    return None


@lru_cache(maxsize=16)
def _lcb_state_dirs(root: Path) -> tuple[Path, ...]:
    """`.lcb/` and `<git-dir>/lcb/`: the state the hooks keep every tool away from."""
    dirs = [root / ".lcb"]
    try:
        dirs.append(git_state_dir(root))
    except LcbError:
        pass
    return tuple(dirs)


@lru_cache(maxsize=16)
def _git_dirs(root: Path) -> tuple[Path, ...]:
    """`<root>/.git` (a directory, or a worktree's gitlink file), the absolute git dir and the common dir."""
    dirs = {root / ".git"}
    for flag in ("--absolute-git-dir", "--git-common-dir"):
        res = run_git(root, ["rev-parse", "--path-format=absolute", flag] if flag != "--absolute-git-dir" else
                      ["rev-parse", flag])  # fmt: skip
        if res.returncode == 0 and res.stdout.strip():
            dirs.add(Path(res.stdout.strip()).resolve())
    return tuple(sorted(dirs))


def _hits_git_dir(root: Path, base_cwd: Path, raw_target: str) -> bool:
    """True when a target is the git dir (or the `.git` gitlink) or inside it."""
    cleaned = raw_target.strip().strip("\"'")
    if not cleaned or cleaned.startswith("&"):
        return False
    lexical = Path(os.path.normpath(Path(cleaned) if Path(cleaned).is_absolute() else base_cwd / cleaned))
    forms = {lexical}
    try:
        forms.add(lexical.parent.resolve() / lexical.name if lexical.name else lexical.resolve())
        forms.add(lexical.resolve())
    except (OSError, RuntimeError):
        pass
    gits = _git_dirs(root)
    git_ids = {fid for g in gits if (fid := _file_id(g)) is not None}
    for form in forms:
        if any(form == g or form.is_relative_to(g) for g in gits):
            return True
        if git_ids and any(_file_id(q) in git_ids for q in (form, *form.parents)):
            return True
    return False


def _file_id(path: Path) -> tuple[int, int] | None:
    try:
        st = path.lstat()
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def _hits_lcb_state(root: Path, base_cwd: Path, raw_target: str, *, ancestors: bool) -> bool:
    """True when a target is LCB state (`.lcb/`, `<git-dir>/lcb/`) or inside it; with `ancestors`, also
    when it contains that state, for commands that delete or move a whole tree (`rm -rf .git`, `find .`).

    The target is compared as written (a link itself), with its parent resolved, fully resolved, and by
    inode, so another spelling (`x/../.lcb`, a symlinked directory, other letter case on a
    case-insensitive filesystem) still matches.
    """
    cleaned = raw_target.strip().strip("\"'")
    if not cleaned or cleaned.startswith("&") or cleaned in ("/dev/null", "/dev/stdout", "/dev/stderr"):
        return False
    cand = Path(cleaned) if Path(cleaned).is_absolute() else base_cwd / cleaned
    lexical = Path(os.path.normpath(cand))
    forms = {lexical}
    try:
        forms.add(lexical.parent.resolve() / lexical.name if lexical.name else lexical.resolve())
        forms.add(lexical.resolve())
    except (OSError, RuntimeError):
        pass
    states = _lcb_state_dirs(root)
    state_ids = {fid for s in states if (fid := _file_id(s)) is not None}
    above_ids = {fid for s in states for a in s.parents if (fid := _file_id(a)) is not None} if ancestors else set()
    for form in forms:
        if any(form == s or form.is_relative_to(s) or (ancestors and s.is_relative_to(form)) for s in states):
            return True
        if state_ids and any(_file_id(q) in state_ids for q in (form, *form.parents)):
            return True
        if ancestors and _file_id(form) in above_ids:
            return True
    return False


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
_FIND_EXEC_ACTIONS = ("-exec", "-execdir", "-ok", "-okdir")
_FIND_WRITE_ACTIONS = ("-fprint", "-fprint0", "-fprintf", "-fls")
_XARGS_VALUE_OPTS = frozenset({"-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a"})
_LCB_DIR_MENTION_RE = re.compile(r"(?<![\w.-])\.lcb(?![\w-])", re.IGNORECASE)
_LCB_WORD_RE = re.compile(r"(?<![\w.-])lcb(?![\w.-])", re.IGNORECASE)
_GIT_DIR_MENTION_RE = re.compile(
    r"(?<![\w.-])\.git(?![\w-])|\bGIT_DIR\b|--(?:absolute-)?git-(?:dir|path|common-dir)\b", re.IGNORECASE
)
_NEXT_STATE_SHELL = (
    "leave .lcb/ and <git-dir>/lcb/ alone and change LCB state only through lcb.py (`triage`, `scope "
    "lock-tests`, `scope release`, `verify`, `goldfish pack`); read it with `lcb.py scope show`, or delete "
    "specific files with `rm <path>` below the repository root."
)


# Bounded-analysis limits: past these the guard stops expanding and refuses instead of analyzing a
# truncated view of the command. Both are far above any documented maintenance command.
_MAX_SEGMENTS = 256
_MAX_GLOB_EXPANSION = 4096

_BRACE_RE = re.compile(r"\{([^{}]*,[^{}]*)\}")
_HEREDOC_RE = re.compile(r"(?:^|[\s;&|])<<<?\s*\S")


def _has_unsupported_constructs(seg: str) -> bool:
    """True when `seg` uses shell syntax the token-level analysis cannot represent: command or process
    substitution, or a heredoc feeding a segment that also writes a file. Such a segment is never
    classified read-only; the guard refuses rather than guessing an interpretation."""
    if any(tok in seg for tok in ("$(", "`", "<(", ">(")):
        return True
    if _HEREDOC_RE.search(seg):
        for match in _REDIRECT_RE.finditer(seg):
            if not (match.group(1).startswith("&") or match.group(1) in ("/dev/null", "/dev/stdout", "/dev/stderr")):
                return True
    return False


def _glob_expand_words(operand: str, seg_cwd: Path) -> list[str] | None:
    """Brace- and glob-expand one operand the way the removal/state checks do; None when the expansion
    exceeds `_MAX_GLOB_EXPANSION` words, so the caller refuses instead of checking a partial view."""
    expanded = _brace_expand(operand)
    for word in list(expanded):
        if any(ch in word for ch in "*?["):
            pattern = Path(word) if Path(word).is_absolute() else seg_cwd / word
            expanded.extend(sorted(glob.glob(str(pattern), recursive=True)))  # `*` skips dotfiles
        if len(expanded) > _MAX_GLOB_EXPANSION:
            return None
    return expanded


def _brace_expand(word: str, limit: int = 64) -> list[str]:
    """Shell brace expansion of `{a,b}` lists (nested too; quoting ignored, so it may over-expand).
    Ranges (`{a..c}`) are not expanded. Past `limit` words the rest are returned unexpanded."""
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


def _find_start_points(args: list[str]) -> list[str]:
    starts: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in ("-H", "-L", "-P") or arg.startswith("-O"):
            continue
        if arg == "-D":
            skip = True
            continue
        if arg.startswith("-") or arg in ("(", "!", ")", "\\(", "\\)"):
            break
        starts.append(arg)
    return starts or ["."]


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


def _is_lcb_cli(tokens: list[str]) -> bool:
    """argv runs lcb itself (`lcb.py ...` or `<python> [flags] .../lcb.py ...`)."""
    name = Path(tokens[0]).name
    if name == "lcb.py":
        return True
    if _PYTHON_EXE_RE.match(name):
        first = next((t for t in tokens[1:] if not t.startswith("-")), "")
        return Path(first).name == "lcb.py" and "-c" not in tokens[1:] and "-m" not in tokens[1:]
    return False


def _mentions_lcb_state(root: Path, cmd_line: str) -> bool:
    """The command names `.lcb`, or both the git dir (`.git`, `$GIT_DIR`, `rev-parse --git-dir`, its
    absolute path) and `lcb`: a candidate for reaching LCB state through a variable, `$(...)`, `xargs`
    or a script the guard cannot follow."""
    if "{" in cmd_line:
        cmd_line = " ".join([cmd_line, *(w for tok in cmd_line.split() if "{" in tok for w in _brace_expand(tok))])
    if _LCB_DIR_MENTION_RE.search(cmd_line):
        return True
    if not _LCB_WORD_RE.search(cmd_line):
        return False
    if _GIT_DIR_MENTION_RE.search(cmd_line):
        return True
    return any(str(state.parent) in cmd_line for state in _lcb_state_dirs(root)[1:])


def _command_is_read_only(cmd_line: str) -> bool:
    """Every segment only reads (a plain reader, a non-destructive `find`, a safe git subcommand, or lcb
    itself), without command substitution, variable assignments, or redirects to files."""
    if _has_unsupported_constructs(cmd_line):
        return False
    for seg in (s.strip() for s in _SHELL_SPLIT_RE.split(cmd_line) if s.strip()):
        for match in _REDIRECT_RE.finditer(seg):
            if not (match.group(1).startswith("&") or match.group(1) in ("/dev/null", "/dev/stdout", "/dev/stderr")):
                return False
        try:
            tokens = shlex.split(_REDIRECT_RE.sub(" ", seg))
        except ValueError:
            return False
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


_ARCHIVE_EXTRACTORS = frozenset({"tar", "bsdtar", "gtar", "unzip", "cpio", "7z", "7za"})
_COPY_CMDS = frozenset({"cp", "rsync", "install"})
_DYNAMIC_PATH_CHARS = ("$", "`", "~")


def _archive_destination(cmd: str, rest: list[str]) -> str | None:
    """Directory an archive command extracts into ("." when not given), or None when it does not extract."""
    if cmd in ("tar", "bsdtar", "gtar"):
        first = rest[0] if rest else ""
        extracting = any(a in ("--extract", "--get") or (a.startswith("-") and not a.startswith("--") and "x" in a)
                         for a in rest) or (bool(first) and not first.startswith("-") and "x" in first)  # fmt: skip
        if not extracting:
            return None
        for idx, arg in enumerate(rest):
            if arg in ("-C", "--directory") and idx + 1 < len(rest):
                return rest[idx + 1]
            if arg.startswith("--directory="):
                return arg.split("=", 1)[1]
        return "."
    if cmd == "unzip":
        for idx, arg in enumerate(rest):
            if arg == "-d" and idx + 1 < len(rest):
                return rest[idx + 1]
        return "."
    if cmd == "cpio":
        return "." if any(a in ("-i", "--extract") or (a.startswith("-") and not a.startswith("--") and "i" in a)
                          for a in rest) else None  # fmt: skip
    if cmd in ("7z", "7za"):
        if not rest or rest[0] not in ("x", "e"):
            return None
        return next((a[2:] for a in rest if a.startswith("-o") and len(a) > 2), ".")
    return None


def _git_state_denial(sub: str | None, sub_args: list[str]) -> str | None:
    """git subcommands that remove untracked or ignored files, or move or replace the git dir."""
    shorts = "".join(a[1:] for a in sub_args if a.startswith("-") and not a.startswith("--"))
    if sub == "clean":
        return _with_next(
            "Blocked git clean while an LCB scope is active: it deletes untracked and ignored files, LCB state "
            "included",
            "delete specific untracked files with `rm <path>`.",
        )
    if sub == "stash" and (
        any(a in ("--all", "--include-untracked") for a in sub_args) or "a" in shorts or "u" in shorts
    ):
        return _with_next(
            "Blocked git stash of untracked or ignored files while an LCB scope is active: it removes them, LCB "
            "state included",
            "stash tracked changes only (`git stash` without -u/-a).",
        )
    if sub == "worktree" and sub_args[:1] and sub_args[0] in ("remove", "move"):
        return _with_next(
            f"Blocked git worktree {sub_args[0]} while an LCB scope is active: it deletes or moves a worktree's "
            ".lcb/ and its record",
            "ask a human to remove or move worktrees.",
        )
    if sub == "init":
        return _with_next("Blocked git init while an LCB scope is active: it can move the git dir",
                          "ask a human.")  # fmt: skip
    if sub == "config" and any(k in a.lower() for a in sub_args for k in ("core.bare", "core.worktree")):
        return _with_next(
            "Blocked git config core.bare/core.worktree while an LCB scope is active: it changes where the guard "
            "finds the repository",
            "ask a human.",
        )
    return None


def _lcb_state_segment_denial(
    root: Path, seg_cwd: Path, tokens: list[str], sub: str | None, sub_args: list[str]
) -> str | None:
    """Deny one shell segment that would remove, move or replace LCB state (only called under a scope)."""
    if not tokens:
        return None
    cmd, rest = Path(tokens[0]).name, tokens[1:]
    operands: list[str] = []
    if cmd in _REMOVAL_CMDS:
        operands = [a for a in rest if not a.startswith("-")]
    elif cmd == "find" and _find_is_destructive(rest):
        if any(a in ("-L", "-follow") for a in rest):
            return _with_next(
                "Blocked destructive `find -L`/`-follow` while an LCB scope is active: it follows symlinks, so its "
                "start points do not show what it deletes",
                "run find without -L, on a literal directory below the repository root.",
            )
        operands = _find_start_points(rest)
    elif cmd in ("xargs", "parallel") and (
        _xargs_command(rest) in _REMOVAL_CMDS or _xargs_command(rest) in ("find", "ln", "cp", "rsync", "tar")
    ):
        return _with_next(
            f"Blocked `{cmd} {_xargs_command(rest)}` while an LCB scope is active: the paths it changes come from "
            "stdin, so the guard cannot see whether they include .lcb/ or <git-dir>/lcb/",
            "run the command on literal paths, whose targets the guard can check.",
        )
    elif cmd == "git":
        denial = _git_state_denial(sub, sub_args)
        if denial is not None:
            return denial
    elif cmd in _ARCHIVE_EXTRACTORS:
        dest = _archive_destination(cmd, rest)
        if dest is not None:
            operands = [dest]
    elif cmd in _COPY_CMDS and (cmd == "rsync" or any(
        a in ("--recursive", "--archive") or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("rRa"))
        for a in rest
    )):  # fmt: skip
        pos = [a for a in rest if not a.startswith("-")]
        operands = pos[-1:]  # a recursive copy into a directory above the state can replace it
        if operands:
            dest = operands[0]
            if not any(ch in dest for ch in _DYNAMIC_PATH_CHARS + ("*", "?", "[")):
                cand = Path(dest) if Path(dest).is_absolute() else (seg_cwd / dest)
                try:
                    if not cand.resolve(strict=False).is_relative_to(root.resolve()):
                        return _with_next(
                            f"Blocked recursive `{cmd}` destination '{dest}' escaping repository root",
                            "copy inside the repository; a human can allow an outside directory with "
                            "LCB_ALLOW_EXTERNAL_WRITE_PATHS.",
                        )
                except (OSError, RuntimeError):
                    pass
    for operand in operands:
        if any(ch in operand for ch in _DYNAMIC_PATH_CHARS):
            return _with_next(
                f"Blocked `{cmd}` on '{operand}' while an LCB scope is active: the path depends on a variable or "
                "expansion, so the guard cannot see whether it holds LCB state",
                "use a literal path below the repository root.",
            )
    for operand in operands:
        expanded = _glob_expand_words(operand, seg_cwd)
        if expanded is None:
            return _with_next(
                f"Blocked oversized `{cmd}` operand '{operand}': the guard cannot see all its targets",
                "run it on fewer, literal paths below the repository root.",
            )
        if any(
            _hits_lcb_state(root, seg_cwd, item, ancestors=True) or _hits_git_dir(root, seg_cwd, item) for item in expanded
        ):
            return _with_next(
                f"Blocked `{cmd}` on '{operand}': it would remove or move LCB state (.lcb/ or <git-dir>/lcb/)",
                _NEXT_STATE_SHELL,
            )
    return None


_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "busybox"})
# Prefix commands that run the rest of argv as a command, with the options that take a value.
_PREFIX_CMDS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "command": frozenset(),
    "exec": frozenset({"-a"}),
    "nohup": frozenset(),
    "setsid": frozenset(),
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


def _unwrap_command(tokens: list[str]) -> tuple[list[str] | None, str | None]:
    """(inner argv, inner script) of a wrapper: `env/nice/timeout/sudo/... cmd`, `bash -c '<script>'`,
    `env -S '<cmd>'`, `eval <words>`. (None, None) when `tokens` is not a wrapper."""
    if not tokens:
        return None, None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if name == "eval":
        return None, " ".join(rest)
    if name in _SHELLS:
        if name == "busybox" and rest and rest[0] in _SHELLS:
            rest = rest[1:]
        for idx, arg in enumerate(rest):
            if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
                return None, rest[idx + 1] if idx + 1 < len(rest) else ""
            if not arg.startswith("-") and not arg.startswith("+"):
                break  # a script file: its contents are not visible
        return None, None
    value_opts = _PREFIX_CMDS.get(name)
    if value_opts is None:
        return None, None
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if name == "env" and arg in ("-S", "--split-string") and idx + 1 < len(rest):
            return None, " ".join(rest[idx + 1 :])
        if name == "env" and arg.startswith("--split-string="):
            return None, " ".join([arg.split("=", 1)[1], *rest[idx + 1 :]])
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


def _stop_lane_denial(scope: dict[str, Any], what: str) -> str:
    if scope.get("tampered"):
        return _with_next(
            f"LCB scope state was removed or replaced ({scope['tampered']}); the scope stopped for a human and "
            f"{what} are blocked",
            tamper_next_step(scope),
        )
    return _with_next(f"LCB scope lane is stop_for_human; {what} are blocked", _NEXT_STOP)


def _check_run_command(
    root: Path,
    base_cwd: Path,
    scope: dict[str, Any] | None,
    cmd_line: str,
    existing_nontest: set[str],
    policy: dict[str, Any] | None = None,
    *,
    check_write: WriteCheck,
    _depth: int = 0,
) -> str | None:
    """Validate a run_command CommandLine against the committed policy and active LCB scope lock.

    With `scope=None` only write targets are checked, and only against the policy. Every write target
    found goes through `check_write`.
    """
    if not cmd_line.strip():
        return None

    if policy is not None and inline_write_regex(policy).search(cmd_line):
        return _with_next(
            "Blocked inline command attempting to write a protected path (LCB policy protected_paths or "
            ".lcb-policy.json)",
            f"leave protected files unchanged and {_record_hint(scope)}; write other files with an edit tool "
            "or a shell redirect, whose target the guard can see.",
        )

    # Check inline script `.lcb` tampering.
    if (scope is not None or policy is not None) and _INLINE_LCB_WRITE_RE.search(cmd_line):
        return _with_next("Blocked inline command attempting to modify .lcb/ state", _NEXT_LCB_STATE)
    # Variables, `$(...)`, `xargs` and scripts hide their targets; a command that names LCB state must
    # only read.
    if scope is not None and _mentions_lcb_state(root, cmd_line) and not _command_is_read_only(cmd_line):
        return _with_next(
            "Blocked command that names LCB state (.lcb/ or <git-dir>/lcb/) and does more than read it",
            _NEXT_STATE_SHELL,
        )

    protected_files: list[str] | None = None

    cur_cwd = base_cwd
    cwd_uncertain = False
    prospective_nontest = set(existing_nontest)

    segments = [seg.strip() for seg in _SHELL_SPLIT_RE.split(cmd_line) if seg.strip()]
    if len(segments) > _MAX_SEGMENTS:
        return _with_next(
            "Blocked oversized command: the guard cannot see all its targets",
            "run it on fewer, literal paths below the repository root.",
        )
    for seg in segments:
        try:
            raw_tokens = shlex.split(seg)
        except ValueError:
            # Ambiguous quoting: fall back for unguarded target extraction, but a segment that names
            # LCB state under a scope or policy is never read-only on the strength of this fallback.
            raw_tokens = seg.split()
            if (scope is not None or policy is not None) and _mentions_lcb_state(root, seg):
                return _with_next(
                    "Blocked command with ambiguous quoting that names LCB state (.lcb/ or <git-dir>/lcb/)",
                    _NEXT_STATE_SHELL,
                )
        tokens = _strip_env_prefix(raw_tokens)
        cmd = Path(tokens[0]).name if tokens else ""
        rest = tokens[1:] if tokens else []

        write_targets, is_mutating = _extract_shell_write_targets(seg)

        # A wrapper runs another command: check that command (or script) as its own command line.
        inner_argv, inner_script = _unwrap_command(tokens)
        if inner_script is not None or inner_argv is not None:
            inner_line = inner_script if inner_script is not None else shlex.join(inner_argv or [])
            if _depth >= 4:
                return _with_next("Blocked deeply nested wrapper commands", "run the inner command directly.")
            inner_denial = _check_run_command(
                root, cur_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write, _depth=_depth + 1
            )
            if inner_denial is not None:
                return inner_denial

        # Update tracked working directory for cd / pushd / popd before enforcing writes.
        if cmd == "cd":
            pos = [arg for arg in rest if arg != "--" and not arg.startswith("-")]
            if len(pos) == 1:
                dest = pos[0]
                if any(ch in dest for ch in ("$", "`", "~")):
                    cwd_uncertain = True
                else:
                    cand = Path(dest) if Path(dest).is_absolute() else (cur_cwd / dest)
                    cur_cwd = cand.resolve(strict=False)
                    cwd_uncertain = False
            elif len(pos) == 0:
                cwd_uncertain = True
            else:
                cwd_uncertain = True
            # Note: `cd -` has '-' skipped by startswith("-"), giving len(pos) == 0 -> uncertain.
            if not write_targets:
                continue
        elif cmd in ("pushd", "popd"):
            cwd_uncertain = True
            if not write_targets:
                continue

        seg_cwd = cur_cwd
        if cmd == "git":
            c_dirs, global_opts, sub, sub_args = _parse_git_invocation(tokens)
            for c_dir in c_dirs:
                cand_c = Path(c_dir) if Path(c_dir).is_absolute() else (seg_cwd / c_dir)
                seg_cwd = cand_c.resolve(strict=False)
                if scope is not None and write_targets:
                    try:
                        if not seg_cwd.is_relative_to(root.resolve()):
                            return _with_next(
                                f"Blocked path escaping repository root: {c_dir}",
                                "keep the write inside the repository; a human can allow an outside directory "
                                "with LCB_ALLOW_EXTERNAL_WRITE_PATHS.",
                            )
                    except (OSError, RuntimeError):
                        pass
            # Bypass checks apply only under a scope lock; policy-only mode checks write targets below.
            if scope is not None:
                for opt_name, opt_val in global_opts:
                    if opt_name == "-c" and "core.hookspath" in opt_val.lower():
                        return _with_next(
                            "Blocked git -c core.hooksPath override while LCB scope lock is active", _NEXT_NO_BYPASS
                        )

                if sub in ("commit", "push") and "--no-verify" in sub_args:
                    return _with_next("Blocked git --no-verify while LCB scope lock is active", _NEXT_NO_BYPASS)
                if sub == "commit" and any(
                    a == "-n" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:])
                    for a in sub_args
                ):
                    return _with_next(
                        "Blocked git commit -n (--no-verify) while LCB scope lock is active", _NEXT_NO_BYPASS
                    )
                if sub == "push":
                    if any(
                        a in ("-f", "--force", "--force-with-lease", "--force-if-includes")
                        or (a.startswith("-") and not a.startswith("--") and "f" in a[1:])
                        or a.startswith("+")
                        for a in sub_args
                    ):
                        return _with_next(
                            "Blocked force push while LCB scope lock is active",
                            "push without force; if history must be rewritten, ask a human.",
                        )
                if sub == "config" and any("core.hookspath" in a.lower() for a in sub_args):
                    return _with_next(
                        "Blocked git config core.hooksPath modification while LCB scope lock is active",
                        _NEXT_NO_BYPASS,
                    )
                if sub == "apply" and not any(
                    a in ("--check", "--stat", "--numstat", "--summary") for a in sub_args
                ):
                    return _with_next("Blocked git apply while LCB scope lock is active", _NEXT_EDIT_TOOLS)
                if sub == "am":
                    return _with_next("Blocked git am while LCB scope lock is active", _NEXT_EDIT_TOOLS)
        if scope is not None:
            git_sub, git_args = (_parse_git_invocation(tokens)[2:] if cmd == "git" else (None, []))
            state_denial = _lcb_state_segment_denial(root, seg_cwd, tokens, git_sub, git_args)
            if state_denial is not None:
                return state_denial

        if scope is None and policy is not None:
            # Policy-only mode: no scope lock, but protected paths must stay untouched.
            patch_like = _patch_like_command(tokens)
            if patch_like is not None:
                return _with_next(
                    f"Blocked {patch_like}: the files it changes are unknown and the LCB policy has protected paths",
                    _NEXT_EDIT_TOOLS,
                )
            if cwd_uncertain and write_targets:
                if protected_files is None:
                    protected_files = protected_tracked_files(root, policy)
                for target in write_targets:
                    if not Path(target.strip("\"'")).is_absolute() and relative_target_may_hit(target, protected_files):
                        return _with_next(
                            f"Blocked write to '{target}' after dynamic cd/pushd/popd: it may resolve to a "
                            "protected path (LCB policy protected_paths)",
                            _NEXT_LITERAL_CD,
                        )

        if scope is not None:
            if cmd == "patch" and "--dry-run" not in rest:
                return _with_next("Blocked shell patch command while LCB scope lock is active", _NEXT_EDIT_TOOLS)
            if cwd_uncertain and (write_targets or is_mutating):
                return _with_next(
                    "Blocked mutating command after dynamic cd/pushd/popd while LCB scope lock is active",
                    _NEXT_LITERAL_CD,
                )
            if scope.get("lane") == "stop_for_human" and is_mutating:
                return _stop_lane_denial(scope, "mutating shell commands")

        for target in (word for raw in write_targets for word in _brace_expand(raw)):
            has_glob = any(ch in target for ch in ("*", "?", "["))
            if has_glob:
                pat_path = Path(target) if Path(target).is_absolute() else (seg_cwd / target)
                matches = sorted(glob.glob(str(pat_path), recursive=True))
                if len(matches) > _MAX_GLOB_EXPANSION:
                    return _with_next(
                        f"Blocked oversized write pattern '{target}': the guard cannot see all its targets",
                        "run it on fewer, literal paths below the repository root.",
                    )
                if matches:
                    for match_path in matches:
                        denial = check_write(
                            root,
                            seg_cwd,
                            scope,
                            match_path,
                            prospective_nontest,
                            allow_outside_tmp=True,
                            policy=policy,
                        )
                        if denial is not None:
                            return denial
                        rel, _err = _resolve_hook_target_rel(root, seg_cwd, match_path)
                        if rel is not None and not is_test_path(rel):
                            prospective_nontest.add(rel)
                    continue

            denial = check_write(
                root,
                seg_cwd,
                scope,
                target,
                prospective_nontest,
                allow_outside_tmp=True,
                policy=policy,
            )
            if denial is not None:
                return denial
            rel, _err = _resolve_hook_target_rel(root, seg_cwd, target)
            if rel is not None and not is_test_path(rel):
                prospective_nontest.add(rel)

    return None
