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
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from .git_ops import LcbError, git_state_dir, is_test_path, realpath_in_repo, run_git
from .policy import inline_write_regex, protected_tracked_files, relative_target_may_hit
from .positional_params import (
    background_segments,
    is_dir_change_at,
    positional_find_exec_denial,
    positional_script_denial,
    positional_xargs_denial,
    quote_aware_segments,
)
from .triage import _glob_to_regex, _matches_glob, _normalize_rel, tamper_next_step
from .wrapper_writes import _charge_line as _charge_wrapper_line
from .wrapper_writes import busybox_applet_denial, init_recheck_allowance, time_output_denial

# `check_write(root, cwd, scope, raw_target, existing_nontest, *, allow_outside_tmp, policy,
# content_write)`: a deny reason for writing `raw_target`, or None. `content_write` is True only for
# operations that rewrite an existing file's content in place (the hard-link refusal needs it).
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


# Protected Git hook-policy options: `--no-verify` and `core.hooksPath`. Git's documented behavior at
# the parser position decides, and the two token kinds are matched differently. A long option is
# accepted when its spelling is a prefix of exactly one known long option; because the guard cannot
# re-run Git's parser to learn the ambiguity set, option names are matched conservatively as any
# prefix of the protected spelling. A configuration key, by contrast, is compared as the exact
# case-insensitive key before `=`: prefixes and differently dashed spellings are distinct keys, and
# values are never parsed as keys. An attached `=value` is stripped before comparing, so the decision
# is on the token name, not the value.
_NO_VERIFY = "--no-verify"
_HOOKS_PATH_KEY = "core.hookspath"  # compared lowercased; prefixes and dash variants are distinct keys


def _is_no_verify_spelling(arg: str) -> bool:
    """True when `arg` could be Git's `--no-verify` option: an exact, abbreviated or
    `=value`-attached spelling, conservatively including any prefix Git might resolve to it."""
    if not arg.startswith("--"):
        return False
    name = arg.split("=", 1)[0]
    return _NO_VERIFY.startswith(name) and name != "--"


def _hits_hooks_path(token: str) -> bool:
    """True when `token` names Git's `core.hooksPath` config key exactly: the case-insensitive key
    portion before `=`. Prefixes and differently dashed spellings are distinct keys and stay benign;
    a value after `=` is never parsed as a key; long options are never keys."""
    key = token.split("=", 1)[0].lower()
    if key.startswith("-") or key == "":
        return False
    return key == _HOOKS_PATH_KEY


def _git_hooks_path_option(opt_name: str, opt_val: str) -> bool:
    """True when one parsed global option could set `core.hooksPath` (`-c`, attached `-c`,
    `--config-env`, attached `--config-env`)."""
    if opt_name in ("-c", "--config-env") and _hits_hooks_path(opt_val):
        return True
    if opt_name.startswith("--config-env=") and _hits_hooks_path(opt_val):
        return True
    return False


# `git config` grammar, from `git config -h` (safe, read-only): options that take exactly one
# value, in detached (`-f x`) or attached (`-f=x`, `--file=x`) spelling; and the read verbs.
# Everything else in the verb set is a mutation verb (`set`, `unset`, `rename-section`,
# `remove-section`, `edit`, and their legacy option spellings). Keys are compared exactly, so a
# key prefix or a differently dashed spelling stays benign (the no-config-key-prefix policy).
_GIT_CONFIG_VALUE_OPTS = frozenset(
    {"-f", "--file", "--blob", "-t", "--type", "--value", "--default", "--url", "--comment"}
)
_GIT_CONFIG_READ_VERBS = frozenset(
    {"list", "get", "--list", "-l", "--get", "--get-all", "--get-regexp", "--get-colorbool", "--get-color"}
)
_GIT_CONFIG_VERBS = _GIT_CONFIG_READ_VERBS | frozenset(
    {"set", "unset", "rename-section", "remove-section", "edit",
     "--set", "--unset", "--unset-all", "--replace-all", "--add", "--rename-section",
     "--remove-section", "--edit"}
)


# Git accepts unambiguous long-option prefixes. --f/--fi also match --fixed-value,
# --b matches --bool, and --u can mean --unset. Keep the original parse as well:
# even a filename that looks like a protected key must retain its earlier refusal.
_GIT_CONFIG_VALUE_ABBREVS = frozenset(
    option[:length]
    for option in _GIT_CONFIG_VALUE_OPTS if option.startswith("--")
    for length in range({"--file": 5, "--blob": 4, "--url": 4}.get(option, 3), len(option))
)


def _parse_git_config_args(
    sub_args: list[str], *, abbreviations: bool = False,
) -> tuple[str | None, list[str]]:
    """Classify `git config` sub-arguments by the documented grammar: `(verb, operands)`.

    The first non-option token is the modern subcommand verb when it is one (`set`, `get`, ...);
    the legacy forms spell their verb as an option (`--get`, `--add`, ...) and leave the verb
    position to the key. Only that first positional token can be the verb: after it the key has
    been collected and ordinary value words (`get`, `set`, `list`, ...) are operands. `--` ends
    option recognition only, so every later token is an operand.
    A value-taking option consumes exactly one operand in detached spelling and none attached,
    including the common short forms `-f`/`-t` (detached and attached).
    """
    verb: str | None = None
    operands: list[str] = []
    opts_done = False
    idx = 0
    while idx < len(sub_args):
        arg = sub_args[idx]
        if not opts_done and arg == "--":
            opts_done = True
            idx += 1
            continue
        if not opts_done and arg.startswith("-") and arg != "-":
            name = arg.split("=", 1)[0]
            if name in _GIT_CONFIG_VERBS:
                if verb is None:
                    verb = name
                idx += 1
            elif arg.startswith("--"):
                valued = name in _GIT_CONFIG_VALUE_OPTS or (abbreviations and name in _GIT_CONFIG_VALUE_ABBREVS)
                idx += 2 if valued and "=" not in arg else 1
            else:  # short option: a valued one consumes its value detached or attached
                idx += 1 if arg not in ("-f", "-t") else 2  # an exact match has no `=value`
            continue
        if not opts_done and verb is None and not operands and arg in _GIT_CONFIG_VERBS:
            verb = arg
            idx += 1
            continue
        operands.append(arg)
        idx += 1
    return verb, operands


def _git_hooks_path_config_arg(sub_args: list[str]) -> bool:
    """True when `git config` could write the `core.hooksPath` key.

    Read verbs (`get`, `list`, `--get`, ...) read the key and never set it. For every other form
    the key is the first operand; a later operand is a value and is never parsed as a key. The
    historical bare-key refusal (the key spelling with no value) is preserved, and `--` ends
    option recognition only, so operands after it are still classified.
    """
    return _git_config_targets_hooks_path(*_parse_git_config_args(sub_args))


def _git_config_targets_hooks_path(verb: str | None, operands: list[str]) -> bool:
    if verb in _GIT_CONFIG_READ_VERBS:
        return False
    if not operands:
        return False
    if verb in ("rename-section", "--rename-section") and len(operands) >= 2:
        return _hits_hooks_path(operands[0]) or _hits_hooks_path(operands[1])
    return _hits_hooks_path(operands[0])


def _git_option_tokens(sub_args: list[str]) -> list[str]:
    """Option tokens of a git subcommand before `--`: the terminator ends option recognition
    only, so later tokens stay benign positional names (paths, refspecs, messages)."""
    out: list[str] = []
    for arg in sub_args:
        if arg == "--":
            break
        if arg.startswith("-") and arg != "-":
            out.append(arg)
    return out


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


def _extract_shell_write_targets(segment: str) -> tuple[list[tuple[str, bool]], bool]:
    """Return (candidate_write_paths, has_mutating_command) for a single shell pipeline segment.

    Each write target is a `(path, content_write)` pair: `content_write` is True only when the operation
    rewrites an existing file's content in place (a redirect, `tee`, `sed -i`, `cp`/`install`/`rsync`/`dd`
    destination, `truncate`, `shred`, a `find -fprint` file). Removing or renaming a name (`rm`, `unlink`,
    `rmdir`, `mv`, `git rm`/`git mv`, `ln`, `git checkout`/`restore`/`switch` path operands) never changes
    the inode a hard link shares, so those are tagged False and the caller's hard-link refusal skips them.
    """
    targets: list[tuple[str, bool]] = []
    mutating = False

    for match in _REDIRECT_RE.finditer(segment):
        targets.append((match.group(1), True))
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
        targets.extend((arg, content) for arg in rest if not arg.startswith("-"))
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
            # Path restoration: only the explicit path operands after `--` name files; before it,
            # operands name refs or trees, whose files are unknown at argv level, and the dedicated
            # locked-file check below compares the explicit path operands against the lock.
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
_COPY_DEST_LONG_PREFIX = re.compile(r"--target-director(?:y)?(?:=.*)?$")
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
# truncated view of the command.
_MAX_SEGMENTS = 256
_MAX_ALTERNATIVE_CWDS = 16
# The shared budget holds remaining work and the recheck character allowance in slots
# 0 and 1. Append a sticky overflow marker only after both have been initialized.
_CWD_OVERFLOW = 2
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
    Without one: `restore` takes pathspecs only, so every non-option operand is a path;
    `checkout` takes one optional tree-ish/commit first, so the operands after the first are
    paths (a lone operand is a branch or commit, not a path); `switch` takes only a branch, so
    it has no path operands. These operands are what the active locked-file lock compares."""
    if "--" in sub_args:
        return [a for a in sub_args[sub_args.index("--") + 1 :] if a]
    non_opts = [a for a in sub_args if not a.startswith("-") and a]
    if sub == "restore":
        return non_opts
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


def _xargs_deep_command(args: list[str]) -> tuple[str | None, str | None]:
    """(command name, inline script) `xargs`/`parallel` runs when that command is itself a wrapper
    (`env`, `sudo`, `<shell> -c`, `busybox <applet>`), by unwrapping it with `_unwrap_command`.

    (None, None) when it runs no wrapper, in which case the plain `_xargs_command` result already
    covers it, or when the wrapper ends in a script file whose contents are not visible.
    """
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
        return None, None
    argv = args[idx:]
    if Path(argv[0]).name not in _PREFIX_CMDS and Path(argv[0]).name not in _SHELLS:
        return None, None
    for _ in range(4):
        inner_argv, inner_script = _unwrap_command(argv)
        if inner_script is not None:
            return None, inner_script
        if not inner_argv:
            return None, None
        name = Path(inner_argv[0]).name
        if name not in _PREFIX_CMDS and name not in _SHELLS:
            return name, None
        argv = inner_argv
    return None, None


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


def _tar_member_denial(cmd: str, what: str) -> str | None:
    return _with_next(
        f"Blocked `{cmd}` extraction with {what} while an LCB scope is active: members can resolve "
        "outside the extraction directory, so the guard cannot see whether they write .lcb/ or "
        "<git-dir>/lcb/",
        _NEXT_STATE_SHELL,
    )


def _exported_tar_options_denial(cmd: str, cmd_line: str) -> str | None:
    """Preserve the original first-match refusal, then check later actual assignments."""
    for seg in cmd_line.split("&&") + cmd_line.split(";"):
        seg = seg.strip()
        if not seg:
            continue
        try:
            words = shlex.split(seg)
        except ValueError:
            continue
        for word in words:
            if word == "export":
                continue
            if word.startswith("TAR_OPTIONS="):
                return _tar_options_env_denial(cmd, [word]) or _later_tar_options_denial(cmd, cmd_line)
    return None


def _later_tar_options_denial(cmd: str, cmd_line: str) -> str | None:
    """Check further assignments only before extraction. An argument to echo is not an export."""
    pending = None
    for segment in quote_aware_segments(cmd_line):
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
        command = _strip_env_prefix(words)
        if not command or command[0] == "export":
            pending = pending or _tar_options_env_denial(cmd, words)
        elif pending and Path(command[0]).name == cmd and _tar_extracts(command[1:]):
            return pending
    return None


def _tar_options_env_denial(cmd: str, raw_tokens: list[str]) -> str | None:
    """`TAR_OPTIONS` in the command's environment prefix (`env TAR_OPTIONS=... tar ...`) carries
    options the argv does not show (`-P`, `--absolute-names`, `--transform`, `--xform`, `-s`). The
    value is shlex-split and run through the same member check as the argv; a value that cannot be
    split or read exactly is refused. Under a policy or an active scope only."""
    for tok in raw_tokens:
        if not tok.startswith("TAR_OPTIONS="):
            continue
        val = tok.split("=", 1)[1]
        try:
            words = shlex.split(val)
        except ValueError:
            return _tar_member_denial(cmd, "an unsplittable TAR_OPTIONS in the environment")
        member_denial = _archive_absolute_member_denial(cmd, words) or _archive_absolute_member_denial(
            cmd, ["--extract", *words]
        )
        if member_denial is not None:
            return _tar_member_denial(cmd, "options from TAR_OPTIONS in the environment")
        if any(ch in val for ch in "$`~"):
            return _tar_member_denial(cmd, "an unreadable TAR_OPTIONS in the environment")
    return None


def _tar_extracts(rest: list[str]) -> bool:
    """Use the same extraction grammar for explicit arguments and options from env."""
    first = rest[0] if rest else ""

    def _is_extract_flag(a: str) -> bool:
        if a in ("--extract", "--get"):
            return True
        if a.startswith("--"):
            head = a.split("=", 1)[0]
            return head != "--" and ("--extract".startswith(head) or "--get".startswith(head))
        return a.startswith("-") and "x" in a[1:]

    return any(_is_extract_flag(a) for a in rest) or (
        bool(first) and not first.startswith("-") and "x" in first
    )  # fmt: skip


def _archive_absolute_member_denial(cmd: str, rest: list[str]) -> str | None:
    """Deny an archive extraction whose member names the extraction directory does not bound.

    tar/bsdtar/gtar `-P` (a short option cluster with `P`) or `--absolute-names` keep absolute member
    names, `--transform`/`--xform` (and bsdtar `-s`) rewrite them, and `cpio -i` without
    `--no-absolute-filenames` strips nothing: each can write `<repo>/.lcb/scope.json` and
    `<repo>/.git/lcb/scope.json` from an extraction directory outside the repository, a forged
    matching pair. Only extraction is denied; creating an archive with these options writes nothing
    the extraction directory bounds. Scope-only, like the rest of the archive state lane.
    """
    if cmd in ("tar", "bsdtar", "gtar"):
        first = rest[0] if rest else ""
        if not _tar_extracts(rest):
            return None
        for arg in rest:
            if arg.startswith("--"):
                head = re.split(r"[=,]", arg, maxsplit=1)[0]
                if head != "--" and any(
                    long_opt.startswith(head) for long_opt in ("--absolute-names", "--transform", "--xform")
                ):  # fmt: skip
                    return _tar_member_denial(cmd, "absolute or rewritten member names")
            elif arg.startswith("-"):
                body = arg[1:]
                if "P" in body:
                    return _tar_member_denial(cmd, "absolute member names (-P)")
                if "s" in body:
                    # bsdtar's `-s` rewrites member names; plain GNU tar has no `-s`, so denying it
                    # there too only refuses a spelling GNU tar rejects anyway.
                    return _tar_member_denial(cmd, "rewritten member names (-s)")
            elif arg == first and "P" in arg:
                # old-style bundled letters (`tar xPf a.tar`): the first word carries the mode.
                return _tar_member_denial(cmd, "absolute member names (P)")
        return None
    if cmd == "cpio":
        extracting = any(
            a in ("-i", "--extract")
            or (a.startswith("-") and not a.startswith("--") and "i" in a)
            or (a.startswith("--") and a != "--" and "--extract".startswith(a))
            for a in rest
        )  # fmt: skip
        if extracting and not any(a == "--no-absolute-filenames" for a in rest):
            return _with_next(
                "Blocked `cpio -i` without --no-absolute-filenames while an LCB scope is active: absolute "
                "member names can resolve outside the extraction directory, so the guard cannot see whether "
                "they write .lcb/ or <git-dir>/lcb/",
                _NEXT_STATE_SHELL,
            )
    return None


def _git_config_include_denial(verb: str | None, operands: list[str]) -> str | None:
    """Under a scope, `git config` can move the guard's view of the repository without naming
    `core.bare`/`core.worktree` on the command line: an included file (`include.path`,
    `includeIf.<condition>.path`) can set them, and the `edit` verb hands every key to an editor.
    Read verbs (`get`, `list`, ...) stay allowed, and keys are compared exactly, so a key prefix or a
    differently dashed spelling stays benign."""
    if verb in _GIT_CONFIG_READ_VERBS:
        return None
    if verb in ("edit", "--edit", "-e") or (verb is None and not operands):
        # `git config -e`: the parser leaves the unknown short option out, so a verbless config with
        # no operands is the edit form (every other verbless spelling has a key operand).
        return _with_next(
            "Blocked git config --edit/-e while an LCB scope is active: the editor can set any key, "
            "core.bare/core.worktree included",
            "ask a human.",
        )
    section_verbs = ("rename-section", "--rename-section", "copy-section", "--copy-section")

    def _is_section_verb(word: str) -> bool:
        return any(v.startswith(word) for v in section_verbs)

    if (verb is not None and _is_section_verb(verb)) or (
        verb is None and operands and _is_section_verb(operands[0])
    ):
        # either operand can be the include/includeIf section that carries the path key
        for operand in operands[:3]:
            key = operand.split("=", 1)[0].strip().lower()
            if key in section_verbs:
                continue
            if key == "include" or key == "include.path" or key.startswith("includeif."):
                return _with_next(
                    "Blocked git config rename/copy of the include/includeIf section while an LCB scope is "
                    "active: the moved section can set core.bare/core.worktree and change where the guard "
                    "finds the repository",
                    "ask a human.",
                )
        return None
    if operands:
        key = operands[0].split("=", 1)[0].strip().lower()
        if key == "include.path" or key.startswith("includeif."):
            return _with_next(
                "Blocked git config include.path/includeIf while an LCB scope is active: an included file can "
                "set core.bare/core.worktree and change where the guard finds the repository",
                "ask a human.",
            )
    return None


def _git_config_abbrev_denial(sub_args: list[str]) -> str | None:
    """`git config --rename-sec…`/`--copy-sec…` (unambiguous abbreviations): the arg parser, which
    is main's and untouched, drops unknown long options, so the verb never reaches the include
    check. This additive pass reads the raw words for those abbreviations."""
    for arg in sub_args:
        if arg.startswith("--") and arg != "--":
            head = re.split(r"[=,]", arg, maxsplit=1)[0]
            if head != "--" and (
                "--rename-section".startswith(head) or "--copy-section".startswith(head)
            ):
                return _with_next(
                    "Blocked git config rename/copy-section (abbreviated) while an LCB scope is active: the "
                    "moved section can set core.bare/core.worktree and change where the guard finds the "
                    "repository",
                    "ask a human.",
                )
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
    if sub == "config":
        _verb, _operands = _parse_git_config_args(sub_args)
        if _operands and any(k in a.lower() for a in _operands for k in ("core.bare", "core.worktree")):
            return _with_next(
                "Blocked git config core.bare/core.worktree while an LCB scope is active: it changes where the "
                "guard finds the repository",
                "ask a human.",
            )
        include_denial = _git_config_include_denial(_verb, _operands)
        if include_denial is None:
            include_denial = _git_config_abbrev_denial(sub_args)
        if include_denial is not None:
            return include_denial
        if any(arg in _GIT_CONFIG_VALUE_ABBREVS for arg in sub_args):
            # Only a detached value can shift the key. The same parser consumes option
            # values and respects --, so a flag-looking filename is never parsed twice.
            verb, operands = _parse_git_config_args(sub_args, abbreviations=True)
            if _git_config_targets_hooks_path(verb, operands):
                return _with_next(
                    "Blocked git config core.hooksPath modification while LCB scope lock is active",
                    _NEXT_NO_BYPASS,
                )
            return _git_config_include_denial(verb, operands)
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
        absolute_denial = _archive_absolute_member_denial(cmd, rest)
        if absolute_denial is not None:
            return absolute_denial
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
    if cmd == "busybox" and rest and not rest[0].startswith("-"):
        # `busybox <applet> ...` (repeated `busybox` levels peeled): the applet's own argv, which
        # main's lane never looked past. Only adds: a denial for the applet's operands.
        applet_rest = rest
        while applet_rest and applet_rest[0] == "busybox":
            applet_rest = applet_rest[1:]
        if applet_rest and applet_rest[0] in _REMOVAL_CMDS:
            operands = [a for a in applet_rest[1:] if not a.startswith("-")]
        elif applet_rest and applet_rest[0] == "find" and _find_is_destructive(applet_rest[1:]):
            operands = _find_start_points(applet_rest[1:])
    if cmd in ("xargs", "parallel"):
        # An option the deep check does not know could hide the command that runs on the stdin
        # paths (GNU long abbreviations, `-j`, `--max-procs`): refuse it under the active scope.
        if any(
            a.startswith("-") and a not in _XARGS_VALUE_OPTS and a != "--"
            for a in rest[: _xargs_command_word_index(rest)]
        ):
            return _with_next(
                f"Blocked `{cmd}` with an option the guard does not know while an LCB scope is active: it "
                "cannot see the command that runs on the paths from stdin",
                "run the command on literal paths, whose targets the guard can check.",
            )
        # A wrapper under xargs hides the command that runs on the stdin paths (`xargs env rm -rf`,
        # `xargs sh -c '...'`): look through it and refuse what the guard cannot see.
        deep_name, deep_script = _xargs_deep_command(rest)
        if deep_script is not None:
            return _with_next(
                f"Blocked `{cmd}` running a shell script on paths from stdin while an LCB scope is active: "
                "the guard cannot see whether they include .lcb/ or <git-dir>/lcb/",
                "run the command on literal paths, whose targets the guard can check.",
            )
        if deep_name in _REMOVAL_CMDS or deep_name in ("find", "ln", "cp", "rsync", "tar"):
            return _with_next(
                f"Blocked `{cmd} {deep_name}` while an LCB scope is active: the paths it changes come from "
                "stdin, so the guard cannot see whether they include .lcb/ or <git-dir>/lcb/",
                "run the command on literal paths, whose targets the guard can check.",
            )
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


def _glob_literal_prefix(pattern: str) -> str:
    """The leading portion of a glob pattern before its first glob character; conservative for
    `find` traversal coverage: a selected directory at or under it may hold matching files."""
    for idx, ch in enumerate(pattern):
        if ch in "*?[":
            return _normalize_rel(pattern[:idx].rstrip("/"))
    return _normalize_rel(pattern)


def _locked_traversal_denial(
    root: Path, scope: dict[str, Any] | None, seg_cwd: Path, tokens: list[str]
) -> str | None:
    """Deny a destructive traversal whose selected directory conservatively covers a locked file.

    A selected start point cannot be reduced to exact paths without walking the tree at decision
    time, so a start point that covers (equals or contains) a locked test's literal path, or whose
    glob may match one, fails closed under the active lock: the locked file may live anywhere
    under it. Only the explicit path operands are used, as with the locked-file check for
    path-restoration commands.
    """
    locked = [str(p) for p in (scope or {}).get("locked_test_paths") or []]
    if not locked or not tokens:
        return None
    cmd, rest = Path(tokens[0]).name, tokens[1:]
    operands: list[str] = []
    if cmd == "find" and _find_is_destructive(rest):
        operands = _find_start_points(rest)
    if not operands:
        return None
    for operand in operands:
        if any(ch in operand for ch in _DYNAMIC_PATH_CHARS):
            return _with_next(
                f"Blocked destructive `{cmd}` traversal on '{operand}' while locked tests are active: the path "
                "depends on a variable or expansion, so the guard cannot see which files it covers",
                "run it on literal paths below the repository root.",
            )
        expanded = _glob_expand_words(operand, seg_cwd)
        if expanded is None:
            return _with_next(
                f"Blocked oversized `{cmd}` operand '{operand}': the guard cannot see all its targets",
                "run it on fewer, literal paths below the repository root.",
            )
        for word in expanded:
            rel, err = _resolve_hook_target_rel(root, seg_cwd, word)
            if err is not None or rel is None:
                continue  # outside the root: the LCB/git-dir state checks own that boundary
            for pat in locked:
                if not any(ch in pat for ch in "*?["):
                    if rel == pat or rel.startswith(f"{pat}/") or pat.startswith(f"{rel}/"):
                        return _with_next(
                            f"Blocked destructive `{cmd}` traversal on '{operand}': it covers locked test path "
                            f"'{pat}' (it may live anywhere under the selected directory)",
                            "leave the locked test unchanged; delete specific files with `rm <path>` below the "
                            "repository root.",
                        )
                else:
                    prefix = _glob_literal_prefix(pat)
                    covered = (
                        bool(prefix)
                        and (rel == prefix or rel.startswith(f"{prefix}/"))
                        or _glob_to_regex(pat).match(rel) is not None
                    )
                    if covered:
                        return _with_next(
                        f"Blocked destructive `{cmd}` traversal on '{operand}': it may cover locked test pattern "
                        f"'{pat}' (it may live anywhere under the selected directory)",
                        "leave the locked tests unchanged; delete specific files with `rm <path>` below the "
                        "repository root.",
                    )
    return None


def _files_under(directory: Path, limit: int = _MAX_GLOB_EXPANSION) -> list[str] | None:
    """Every file, symlink and directory under `directory` (tracked or not) — an empty
    subdirectory or a symlink is deleted by the traversal just like a file — as absolute paths the
    caller passes to the write check; None past `limit` entries, so the caller refuses instead of
    checking a partial view. Symlinked directories are not followed: `find` without `-L` deletes the
    link, not the tree it points at (and `-L` is denied earlier by the state lane)."""
    out: list[str] = []
    for cur, dirs, files in os.walk(directory):
        for name in files:
            out.append(str(Path(cur) / name))
        for name in dirs:
            out.append(str(Path(cur) / name))
        if len(out) > limit:
            return None
    return out


_MAX_NEW_CHECK_WORK = 4096


def _symlink_own_path_denial(
    root: Path, seg_cwd: Path, scope: dict[str, Any] | None, target: str
) -> str | None:
    """A `find -delete` traversal unlinks a symlink at its own path; the write check resolves
    through it, so the link's own relative path is matched against the scope here (allowed_paths,
    locked test paths, stop lane). Scope-only, additive, never called for a non-symlink."""
    if scope is None:
        return None
    link = Path(target)
    try:
        own = link.relative_to(root)
    except ValueError:
        return None
    rel = _normalize_rel(own.as_posix())
    if scope.get("lane") == "stop_for_human":
        return _stop_lane_denial(scope, "all file modifications")
    locked = [str(p) for p in scope["locked_test_paths"]]
    if any(_matches_glob(rel, pat) or _matches_glob(pat, rel) for pat in locked):
        return _with_next(
            f"Blocked modification to locked test path: '{rel}'",
            "leave the locked test unchanged and fix the code under test; if the test itself is wrong, "
            "record it in QUIRKS.md.",
        )
    from .scope_rules import allowed_by_scope  # local to avoid the junit import cycle

    if not allowed_by_scope(rel, scope):
        return _with_next(
            f"Blocked write outside allowed_paths: '{rel}'",
            "if the file belongs to this task, commit or revert your edits, run `lcb.py scope release`, and "
            "triage again with `lcb.py triage --allowed-paths`; otherwise record it in QUIRKS.md.",
        )
    return None


def _rm_entry_scope_denial(
    root: Path, cwd: Path, scope: dict[str, Any], policy: dict[str, Any] | None,
    operand: str, prospective: set[str], check_write: WriteCheck, work_budget: list[int],
) -> str | None:
    """Supplement the glob/target pass for the actual name removed by rm."""
    charge = _budget_charge(work_budget, "rm directory entries")
    if charge is not None:
        return charge
    # Path strips a trailing slash or /., which requires a directory and
    # cannot unlink the link itself. The target still goes through check_write.
    entry = cwd / operand
    if not operand.endswith(("/", "/.")) and entry.is_symlink():
        # The parent can itself be an alias. Do not resolve the final component.
        try:
            own = entry.parent.resolve(strict=True) / entry.name
        except (OSError, RuntimeError):
            return _with_next(
                f"Blocked rm on '{operand}': cannot resolve the link's parent",
                "use a readable path below the repository root.",
            )
        denial = _symlink_own_path_denial(root, cwd, scope, str(own))
        if denial is not None:
            return denial
    # Quotes are gone here. When a bracket pattern and a literal entry both
    # exist, the original write pass may have seen only the class matches.
    if "[" in operand and _is_literal_existing_path(root, cwd, operand):
        return check_write(
            root, cwd, scope, operand, prospective, allow_outside_tmp=True, policy=policy, content_write=False,
        )
    return None


def _is_literal_existing_path(root: Path, seg_cwd: Path, word: str) -> bool:
    """True when `word`, metacharacters and all, names an existing path: a shell that found no glob
    match passes the word to `find` verbatim, and `find` treats it as a literal path (Next.js
    bracket directories like `app/users/[id]`), so the start point must be checked as that path.
    A word naming nothing is left to the caller's skip: nothing exists to delete."""
    candidate = Path(word.strip().strip("\"'"))
    if not candidate.is_absolute():
        candidate = seg_cwd / candidate
    try:
        return candidate.exists() or candidate.is_symlink()
    except OSError:
        return False


def _find_start_point_write_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any],
    policy: dict[str, Any] | None,
    rest: list[str],
    prospective_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int] | None = None,
) -> str | None:
    """Destructive `find` start points go through the caller's write check, like `rm` operands.

    Scope-only: `allowed_paths` and the scope's protected-path rules exist only under a scope, and in
    policy-only mode `find . -name '*.pyc' -delete` must stay allowed. The LCB-state and
    locked-traversal denials have already run, so this adds only the write-scope view of the start
    points. A start point the guard cannot evaluate exactly (a dynamic value, an oversized expansion)
    is refused under the active scope; a glob start point is checked through its expansions, exactly
    as the write-target loop checks a glob target. A directory start point stands for the files under
    it (the traversal deletes them, whatever the predicate selects), so each file under it goes
    through `check_write` — the same view `rm -rf <dir>`'s operands get through the protected-path
    directory expansion — never the directory name alone, which `allowed_paths` patterns like `src/**`
    do not match.
    """
    if work_budget is None:
        work_budget = [_MAX_NEW_CHECK_WORK]  # direct unit calls only; the run lane passes the shared budget
    for operand in _find_start_points(rest):
        if any(ch in operand for ch in _DYNAMIC_PATH_CHARS):
            return _with_next(
                f"Blocked destructive `find` traversal on '{operand}': the path depends on a variable or "
                "expansion, so the guard cannot see which files it deletes",
                "run it on literal paths below the repository root.",
            )
        # Bash supports POSIX classes anywhere in a bracket expression, including
        # [x[:alpha:]]. Python glob cannot enumerate those targets reliably.
        if re.search(r"\[[!^]?\]?[^][/]*\[:[a-zA-Z]+:\]", operand):
            return _with_next(
                f"Blocked destructive `find` on '{operand}': the guard cannot expand POSIX character classes",
                "use literal start points below the repository root.",
            )
        expanded = _glob_expand_words(operand, seg_cwd)
        if expanded is not None and "[^" in operand:
            # Bash reads [^s] as [!s]. Keep all Python matches and literal
            # candidates as well. Multiple classes need one extra expansion.
            shell = _glob_expand_words(operand.replace("[^", "[!"), seg_cwd)
            if shell is None:
                expanded = None
            else:
                seen = set(expanded)
                expanded.extend(word for word in dict.fromkeys(shell) if word not in seen)
                if len(expanded) > _MAX_GLOB_EXPANSION:
                    expanded = None
        if expanded is None:
            return _with_next(
                f"Blocked oversized `find` operand '{operand}': the guard cannot see all its targets",
                "run it on fewer, literal paths below the repository root.",
            )
        for word in expanded:
            if any(ch in word for ch in "*?[") and not _is_literal_existing_path(root, seg_cwd, word):
                # a pattern that matched nothing deletes nothing, as for a glob write target; a word
                # that still holds a metacharacter but names an existing path is the literal path a
                # shell passes when the glob matches nothing (bash hands `find` the word verbatim),
                # so it is checked as that path, exactly like a start point without metacharacters
                continue
            # find can unlink the starting link itself, even when a directory
            # walk below expands only its target. Resolve the parent, never
            # the last component, relative to this segment's working directory.
            # A final slash or /. addresses the directory, not the link.
            # Path strips both, including from the pattern used to glob.
            follows_dir = operand.endswith(("/", "/.")) or word.endswith(("/", "/."))
            start = seg_cwd / word
            if not follows_dir and start.is_symlink():
                try:
                    own = start.parent.resolve(strict=True) / start.name
                except (OSError, RuntimeError):
                    return _with_next(
                        f"Blocked destructive `find` on '{word}': cannot resolve the link's parent",
                        "use a readable start point below the repository root.",
                    )
                denial = _symlink_own_path_denial(root, seg_cwd, scope, str(own))
                if denial is not None:
                    return denial
            rel, err = _resolve_hook_target_rel(root, seg_cwd, word)
            if err is not None or rel is None:
                # outside the root (or a special device): the start point itself goes through the
                # write check, exactly like `rm -rf` on the same path
                words_to_check = [word]
            else:
                words_to_check = [word]
                if (root / rel).is_dir():
                    under = _files_under(root / rel)
                    if under is None:
                        return _with_next(
                            f"Blocked oversized `find` operand '{operand}': the guard cannot see all its targets",
                            "run it on fewer, literal paths below the repository root.",
                        )
                    # an empty directory is itself deleted by the traversal: the directory word
                    # is checked too; a non-empty one stands for its entries (rm -rf's view)
                    words_to_check = under or [word]
            for target in words_to_check:
                denial = check_write(
                    root, seg_cwd, scope, target, prospective_nontest, allow_outside_tmp=True, policy=policy
                )
                if denial is None and Path(target).is_symlink():
                    # a symlink is deleted at its own path (find unlinks the link, not the target),
                    # but check_write resolves through it; the link's own relative path is checked
                    # against the same scope rules the write check applies to a resolved rel
                    denial = _symlink_own_path_denial(root, seg_cwd, scope, target)
                if denial is not None:
                    return denial
                # count a non-test target exactly as the literal-target loop counts one, so a
                # covered `find src -name '*.pyc' -delete` is not denied by max_nontest_files when
                # the equivalent literal targets are not; only test files are exempt, as on main.
                rel_t, _err_t = _resolve_hook_target_rel(root, seg_cwd, target)
                if rel_t is not None and not is_test_path(rel_t):
                    prospective_nontest.add(rel_t)
                work_budget[0] -= 1
                if work_budget[0] < 0:
                    return _with_next(
                        "Blocked destructive `find` traversal over too many files: the guard cannot check "
                        "them all",
                        "run it on fewer, literal paths below the repository root.",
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


# Long options per tool, each mapped to whether it takes a value, for reading a long option the way
# GNU getopt_long does: an exact spelling wins, otherwise a unique prefix resolves (`env --ch=DIR`
# is `--chdir=DIR`, `env --un X` is `--unset X`); a value comes attached (`=VALUE`) or as the next
# word. Options whose value is optional (`--preserve-env[=list]`, `--ignore-signal[=SIG]`) take one
# only when attached, so they are listed as flags. `env` per `env --help` on this host (uutils
# coreutils, which also has `-f/--file <PATH>`) and GNU coreutils; `sudo` per sudo(1) and
# `sudo --help` (sudo-rs). A spelling that matches no option, or more than one, cannot be read
# exactly: the caller refuses instead of guessing.
_WRAPPER_LONG_OPTS: dict[str, dict[str, bool]] = {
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
}
# Short option letters that are plain flags, per tool (sudo(1): -A -B -b -E -e -H -i -K -k -l -N -n
# -P -S -s -V -v; env: -i, -v, -0, and -h/-V for help and version). Any other letter makes a cluster
# unreadable, and the caller refuses instead of guessing.
_WRAPPER_SHORT_FLAGS: dict[str, str] = {
    "env": "iv0hV",
    "sudo": "ABbEeHiKklNnPsSvV",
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
) -> tuple[str | None, list[str] | None, str | None, int] | None:
    """Read an `env`/`sudo` option word sequence the way the tool itself reads it (GNU getopt).

    Short clusters: the flag letters come first, and the first value-taking letter takes the rest of
    the word or, when the word ends there, the next word. Long options resolve by exact spelling or
    unique prefix (`_resolve_wrapper_long`) and take their value attached or in the next word. `--`
    ends the options; so does `env`'s bare `-` (which also implies `-i`).

    Returns (chdir value, split-string words, argv0 value, index of the first inner-command word in
    `tokens[1:]`), or None when the words cannot be read exactly: an unknown short letter, an unknown
    or ambiguous long option, a value option at the end of argv, or two directory options that
    disagree (`sudo -D migrations -R /`). The caller then refuses instead of guessing.

    When supplied, assignments receives only env assignment operands, never option values.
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
        if name == "env" and option in ("-S", "--split-string"):
            return chdir, [value, *rest[idx + step :]], argv0, len(rest)
        new_dir: str | None = None
        if option in ("--chdir", "-C" if name == "env" else "-D"):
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


def _budget_charge(work_budget: list[int], what: str) -> str | None:
    """Charge one unit to the per-command work budget; an oversized refusal above the cap."""
    work_budget[0] -= 1
    if work_budget[0] < 0:
        return _with_next(
            f"Blocked {what}: the guard cannot check that many targets in one command",
            "run it on fewer, literal paths below the repository root.",
        )
    return None


def _additional_shell_scripts(name: str, args: list[str]) -> Iterator[str]:
    """Recover option scripts obscured by fish initialization or a separate mksh tty.

    Stop before a script file or --. Each yielded script is checked separately
    with the caller's existing recursion and shared work limit.
    """
    words = iter(args)
    if name == "fish":
        for arg in words:
            if arg in ("--", "-") or not arg.startswith("-"):
                break
            if arg in ("-C", "--init-command", "-c", "--command"):
                yield next(words, "")
            elif arg.startswith(("--init-command=", "--command=")):
                yield arg.partition("=")[2]
            elif arg.startswith(("-C", "-c")):
                yield arg[2:]
            elif arg in ("-d", "--debug", "-o", "--debug-output", "-p", "--profile", "--profile-startup",
                         "-f", "--features"):
                next(words, None)
    elif name == "mksh":
        tty = False
        for arg in words:
            if arg in ("--", "-", "+") or not arg.startswith(("-", "+")):
                break
            if arg == "-T":
                next(words, None)
                tty = True
            elif arg in ("-o", "+o"):
                next(words, None)
            elif arg.startswith("-") and "c" in arg[1:]:
                if tty:
                    yield next(words, "")
                break


def _shell_option_denial(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
) -> str | None:
    """Deny-only addition for shell invocations whose option spelling main's `_unwrap_command`
    cannot read: a short cluster carrying `o`/`O` (an option that takes a value, e.g. `-euo
    pipefail`, `-co pipefail`, `-oc pipefail`, `+o posix`) makes the script position impossible to
    locate exactly, and `-c` before the options makes the FIRST non-option word after all options
    and their values the script (verified against real bash). Runs in addition to main's own
    unwrapping: whatever main found is already checked; this only adds.

    For a cluster with `o`/`O` the line is refused under a policy or an active scope (without
    either, main's result stands). For `-c` before options the script is recovered and checked with
    main's own `_check_run_command`. Covers `sh/bash/zsh/dash/ksh/mksh/ash/hush` directly and after
    any number of `busybox` levels (a leading option after busybox keeps main's shell path, so
    `busybox -c '...'` is exactly what main does)."""
    if not tokens:
        return None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if (name == "fish" or (name == "mksh" and "-T" in rest)) and (scope is not None or policy is not None):
        # The main wrapper pass already checked this exact script from this cwd.
        _, checked = _unwrap_command(tokens)
        for extra in _additional_shell_scripts(name, rest):
            if not extra or extra == checked:
                continue
            if _depth >= 4:
                return _with_next("Blocked deeply nested wrapper commands", "run the inner command directly.")
            denial = _recurse_script(
                root, cur_cwd, scope, policy, extra, existing_nontest, check_write, _depth, work_budget,
            )
            if denial is not None:
                return denial
    if name == "busybox":
        while rest and rest[0] == "busybox":
            rest = rest[1:]
        if not rest or rest[0].startswith("-"):
            return None  # main's shell path already ran on exactly these words
        if rest[0] not in _SHELL_NAMES:
            return None  # an applet: main's whole-line checks cover it
        rest = rest[1:]
    elif name not in _SHELL_NAMES:
        return None
    # debt-w15: a leading long or `+` option word (or a script word starting with `-`/`+`) hides
    # the script bash runs from main's `_unwrap_command`; refuse it before reading the options.
    leading = _shell_leading_option_denial(scope, policy, tokens)
    if leading is not None:
        return leading
    skip_next = False
    seen_c = False
    script: str | None = None
    for idx, arg in enumerate(rest):
        if skip_next:
            skip_next = False
            continue
        if arg in ("-o", "+o", "-O", "+O"):
            if idx + 1 < len(rest) and not rest[idx + 1].startswith("-"):
                skip_next = True
            continue
        if arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
            body = arg[1:]
            if "o" in body or "O" in body:
                if scope is not None or policy is not None:
                    return _with_next(
                        f"Blocked `{name}` with a shell option cluster the guard cannot read exactly (an "
                        "option that takes a value): it cannot see the script the shell runs",
                        "spell the options separately (`-o pipefail`), or run the script from a file the "
                        "guard can read.",
                    )
                return None
            if "c" in body:
                seen_c = True
                nxt = rest[idx + 1] if idx + 1 < len(rest) else ""
                if script is None and not nxt.startswith("-"):
                    script = nxt
            continue
        if arg.startswith("--"):
            continue
        if seen_c:
            return _recurse_script(
                root, cur_cwd, scope, policy, script if script is not None else arg,
                existing_nontest, check_write, _depth, work_budget,
            )
        # a script file before any -c: main already treated it as not-a-wrapper
        return None
    if script is not None:
        return _recurse_script(root, cur_cwd, scope, policy, script, existing_nontest, check_write, _depth, work_budget)
    return None


_BASH_LONG_OPTIONS = frozenset({
    "debug", "debugger", "dump-po-strings", "dump-strings", "help", "init-file", "login",
    "noediting", "noprofile", "norc", "posix", "pretty-print", "protected", "rcfile",
    "restricted", "verbose", "version", "wordexp",
})
# bash long options that take the NEXT word as their value (bash 5.3 `parse_long_options`).
_BASH_LONG_VALUE_OPTIONS = frozenset({"rcfile", "init-file"})


def _shell_leading_option_denial(
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
) -> str | None:
    """Deny-only addition (debt-w15) for a shell whose leading words hide the `-c` script from
    main's `_unwrap_command`. Bash first runs `parse_long_options` over the leading words: it
    accepts `--name` and single-dash long names (`-login`, `-posix`, `-norc`, `-rcfile`, ...), and
    `rcfile`/`init-file` take the NEXT word as their value. A `+` option word is an option to bash
    too, and after `-c` a word starting with `-` or `+` is still parsed as an option, so the script
    bash runs is the next NON-option word, not the word main reads.

    Where main's reading consumes a word exactly as bash does, nothing is denied: a `--word` or
    single-dash long name without a `c` and without a value is skipped by both, so a plain
    `bash --norc -c '...'` keeps main's answer. Refused under a policy or an active scope (without
    either, main's result stands), with a `Next:` hint, when a leading word is:
    - a long option that takes a value (`--rcfile x`, `--init-file x`, `-rcfile x`, `-init-file x`):
      bash consumes the value word, main reads it as the script or as the end of the options;
    - a single-dash long name holding a `c` (`-norc`, `-restricted`, `-protected`, `-rcfile`):
      main's `-c` scan matches the `c` inside the name and takes the NEXT word as the script;
    - a `+` option word (`+e`, `+x...`, but not `+o`/`+O`, which `_shell_option_denial` already
      reads): bash parses it as an option, main's reader stops there;
    - or the word main takes as the script after `-c` starts with `-` or `+` (`bash -c +e '...'`,
      `bash -c -e '...'`, `bash -c -- '...'`): bash keeps reading options, so the script bash runs
      is a later word.
    Only the shell set `_shell_option_denial` already covers (`sh/bash/zsh/dash/ksh/mksh/ash/hush`,
    after any number of `busybox` levels); `--` ends bash's option reading exactly as main's."""
    if scope is None and policy is None:
        return None
    if not tokens:
        return None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if name == "busybox":
        while rest and rest[0] == "busybox":
            rest = rest[1:]
        if not rest or rest[0].startswith("-"):
            return None  # main's shell path already ran on exactly these words
        if rest[0] not in _SHELL_NAMES:
            return None  # an applet: main's whole-line checks cover it
        rest = rest[1:]
    elif name not in _SHELL_NAMES:
        return None
    skip_next = False
    for idx, arg in enumerate(rest):
        if skip_next:
            skip_next = False
            continue
        if arg == "--":
            return None  # bash stops reading options: the next word is a script file, as main reads
        if arg in ("-o", "+o", "-O", "+O"):
            if idx + 1 < len(rest) and not rest[idx + 1].startswith("-"):
                skip_next = True  # the option's value: not a leading word of the command
            continue
        if arg.startswith("+") and len(arg) > 1:
            return _deny_leading_shell_option(name)
        if arg.startswith("--") and len(arg) > 2:
            if arg[2:] in _BASH_LONG_VALUE_OPTIONS:
                return _deny_leading_shell_option(name)
            if name == "zsh":
                # zsh's own long options differ from bash's and one takes a value (`--emulate sh`),
                # so a zsh `--word` is never read as a skip: fail closed
                return _deny_leading_shell_option(name)
            continue  # a no-value long option (or a word bash rejects): main skips it as bash does
        if arg.startswith("-") and len(arg) > 1:
            body = arg[1:]
            if body in _BASH_LONG_OPTIONS:
                if body in _BASH_LONG_VALUE_OPTIONS or "c" in body:
                    return _deny_leading_shell_option(name)
                continue  # a no-value long name: main skips it as bash does
            if "c" in body:
                # The word main takes as the script: after `-c`, bash still parses `-`/`+` words as
                # options, so the script bash runs is a later word.
                nxt = rest[idx + 1] if idx + 1 < len(rest) else ""
                if nxt.startswith("-") or nxt.startswith("+"):
                    return _deny_leading_shell_option(name)
            continue  # a short option cluster main reads exactly
        return None  # the first non-option word: a script file, exactly as main reads it
    return None


def _deny_leading_shell_option(name: str) -> str:
    return _with_next(
        f"Blocked `{name}` with a leading long or `+` option the guard cannot read exactly: it "
        "cannot see the script the shell runs",
        "spell the options main reads (`bash -c '...'`, `bash -e -c '...'`), or run the script "
        "from a file the guard can read.",
    )


def _recurse_script(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    script: str,
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
) -> str | None:
    charge = _budget_charge(work_budget, "deeply nested shell scripts")
    if charge is not None:
        return charge
    return _check_run_command(
        root, cur_cwd, scope, script, existing_nontest, policy, check_write=check_write,
        _depth=_depth + 1, _work_budget=work_budget,
    )


def _wrapper_chdir_denial(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
) -> str | None:
    """Deny-only addition for wrappers that change directory (`env -C`/`--chdir`, `sudo -D`/
    `--chdir`) or re-split a string (`env -S`): the inner command is checked AGAIN from the changed
    directory (or the split string as its own command line), in addition to main's check from the
    outer cwd. A chdir value that cannot be evaluated exactly (dynamic, or an oversized glob) is
    refused under a policy or an active scope; without either, main's result stands."""
    if not tokens:
        return None
    name = Path(tokens[0]).name
    if name not in ("env", "sudo"):
        return None
    main_denial = _main_wrapper_chdir_denial(
        root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _depth, work_budget,
    )
    if main_denial is not None:
        return main_denial
    assignments: list[str] = []
    read = _read_wrapper_options(tokens, assignments=assignments)
    if scope is not None and name == "env" and read is not None and read[1] is None:
        # The regular unwrap discards assignments. After -- or a bare - they can also
        # precede the executable in the returned tail. Never inspect its arguments as env.
        tail = tokens[1 + read[3]:]
        argv = _strip_env_prefix(tail)
        if argv and Path(argv[0]).name in ("tar", "gtar", "bsdtar") and _tar_extracts(argv[1:]):
            assignments.extend(tail[:len(tail) - len(argv)])
            denial = _tar_options_env_denial(Path(argv[0]).name, assignments)
            if denial is not None:
                return denial
    if read is not None and read[0] is None and read[1] is None:
        return None
    if scope is None and policy is None:
        return None
    if read is None:
        # debt-w14: option words the guard cannot read exactly (an unknown letter or long option,
        # an ambiguous abbreviation, a value option at the end of argv, two directory options that
        # disagree) — deny-only, fail closed, instead of guessing at the chdir or split string.
        return _with_next(
            f"Blocked `{name}` with option words the guard cannot read exactly (a value option at the "
            "end of the command, an unknown letter or long option, an ambiguous abbreviation, or two "
            "directory options): it cannot see the directory or split string they hide",
            "spell each option in full and separately (`-i -S 'words'`, `--chdir DIR`), with at most "
            "one directory option, so the guard can read each value.",
        )
    chdir, split_words, _argv0, _inner_idx = read
    if split_words is not None:
        # `env -S WORDS`: split with env's rules and re-parse as env's own arguments, so a `-C`
        # inside the string is honored. Unreadable strings are refused.
        words = split_words
        joined = " ".join(words)
        if any(tok in joined for tok in ("$", "${", "\\")) or not words:
            return _with_next(
                "Blocked `env -S` with a string the guard cannot read exactly: it cannot see what the "
                "command changes",
                "spell the command directly, without env -S.",
            )
        try:
            split_argv = shlex.split(joined)
        except ValueError:
            return _with_next(
                "Blocked `env -S` with a string the guard cannot split exactly: it cannot see what the "
                "command changes",
                "spell the command directly, without env -S.",
            )
        charge = _budget_charge(work_budget, "env -S re-parsing")
        if charge is not None:
            return charge
        inner_line = " ".join(split_argv)
        inner_denial = _check_run_command(
            root, cur_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
        if inner_denial is not None:
            return inner_denial
        # the split words can themselves carry a chdir (`env -S '-C .git rm ...'`), and a chdir
        # given before `-S` applies to the split command (`env -C migrations -S'rm 001.sql'`)
        prefix = ["env", *(["-C", chdir] if chdir is not None else [])]
        nested_denial = _wrapper_chdir_denial(
            root, cur_cwd, scope, policy, [*prefix, *split_argv],
            existing_nontest, check_write, _depth + 1, work_budget,
        )
        if nested_denial is not None:
            return nested_denial
        # env splits only the option's value. Preserve a quoted word inside
        # it and each subsequent argv element, including whitespace and empty
        # arguments. Keep both earlier checks for compatibility.
        try:
            argv = [*shlex.split(words[0]), *words[1:]]
        except ValueError:
            return _with_next(
                "Blocked an incomplete env -S string: the guard cannot split the option value",
                "spell the command directly, without env -S.",
            )
        if argv == split_argv and argv == inner_line.split():
            return None
        # Use the regular env path for assignments and chdir in either position.
        # Charge the extra reading against the same text budget as time and busybox.
        line = shlex.join([*prefix, *argv])
        charge = _charge_wrapper_line(work_budget, line, "env -S argument recheck")
        if charge is not None:
            return charge
        return _check_run_command(
            root, cur_cwd, scope, line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
    assert chdir is not None
    chdir_cwds = _wrapper_chdir_cwds(cur_cwd, chdir)
    if chdir_cwds is None:
        return _with_next(
            f"Blocked `{name}` chdir to '{chdir}': the directory depends on a variable or expansion, so "
            "the guard cannot see what the inner command changes",
            "use a literal directory below the repository root.",
        )
    # the inner command: everything after the wrapper's options (main's unwrap already checked it
    # from the outer cwd; here it is checked from each candidate directory)
    inner_line = _wrapper_inner_line(tokens)
    if inner_line is None:
        return None
    for inner_cwd in chdir_cwds:
        charge = _budget_charge(work_budget, "wrapper chdir fan-out")
        if charge is not None:
            return charge
        chdir_denial = _check_run_command(
            root, inner_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
        if chdir_denial is not None:
            return chdir_denial
    return None


def _wrapper_inner_line(tokens: list[str]) -> str | None:
    """The command an `env`/`sudo` prefix runs, as a line (None when there is none): the words after
    the wrapper's options and their values, read by `_read_wrapper_options` the same way the tool
    itself reads them (GNU getopt), but never guessing at unknown options — an unreadable cluster
    yields None (main's unwrap already checked that reading; this line is only re-checked from the
    changed directory, so a shorter line is a miss, never a bypass of the chdir view)."""
    name = Path(tokens[0]).name
    if name not in ("env", "sudo"):
        return None
    read = _read_wrapper_options(tokens)
    if read is None:
        return None
    _chdir, split_words, _argv0, inner_idx = read
    if split_words is not None:
        return None  # the split string is handled by the -S branch
    return shlex.join(tokens[1:][inner_idx:]) or None


# debt-w14: main's own env/sudo option reading (81abba6), kept verbatim apart from the renamed
# names and run first inside `_wrapper_chdir_denial` (before the getopt reading), so the wave stays strictly
# deny-only: every input main's reading refuses is still refused, whatever the new reading says
# (main took a `C`/`D` anywhere in a cluster as a chdir and skipped some options without their value).
_MAIN_WRAPPER_VALUE_OPTS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-S", "--split-string"}),
    "sudo": frozenset(
        {"-u", "-g", "-h", "-p", "-C", "-r", "-t", "-T", "-R", "-U", "--user", "--group", "--host",
         "--prompt", "--close-from", "--role", "--type", "--other-user", "--timeout"}
    ),
}


def _main_wrapper_chdir_value(tokens: list[str]) -> tuple[str | bool | None, list[str] | None]:
    """(chdir value, split-string words) of an `env`/`sudo` prefix, or (None, None).

    The chdir value is the directory the wrapper changes to before running its command: `env -C DIR`
    (also attached `-CDIR` and inside a cluster `-iC DIR`, where a `C` that ends the cluster takes
    the next word and an earlier `C` carries the rest of the cluster), `env --chdir DIR`/`--chdir=DIR`
    and unambiguous abbreviations, `sudo -D DIR`/`-DDIR`/`--chdir DIR`/`--chdir=DIR`. The boolean
    True means `env -S WORDS`: the split string is returned as the second element. Options that take
    a value but never change the directory (`env -u NAME`, `sudo -u USER`, ...) are skipped with
    their value, attached or detached. None when the wrapper keeps the current directory."""
    if not tokens:
        return None, None
    name = Path(tokens[0]).name
    if name not in ("env", "sudo"):
        return None, None
    value_opts = _MAIN_WRAPPER_VALUE_OPTS.get(name, frozenset())
    chdir_letter = "C" if name == "env" else "D"
    rest = tokens[1:]
    skip_next = False
    for idx, arg in enumerate(rest):
        if skip_next:
            skip_next = False
            continue
        if arg == "--":
            return None, None
        if arg.startswith("--"):
            head = arg.split("=", 1)[0]
            if head != "--" and "--chdir".startswith(head):
                if "=" in arg:
                    return arg.split("=", 1)[1], None
                return (rest[idx + 1] if idx + 1 < len(rest) else ""), None
            if name == "env" and head != "--" and "--split-string".startswith(head):
                if "=" in arg:
                    return True, [arg.split("=", 1)[1]]
                return True, (rest[idx + 1 :] or None)
            if arg in value_opts:
                skip_next = "=" not in arg
            continue
        if arg.startswith("-") and len(arg) > 1:
            body = arg[1:]
            if name == "env" and body[0] == "S":
                # `-S<words>` (attached) or `-S <words>`: the split string, re-parsed by the caller
                return True, ([body[1:]] if len(body) > 1 else rest[idx + 1 :] or None)
            if arg in value_opts:
                skip_next = True
                continue
            if any(arg.startswith(o) for o in value_opts):
                continue  # an attached value (`-uROOT`): not a chdir, keep scanning
            pos = next((i for i, ch in enumerate(body) if ch == chdir_letter), None)
            if pos is not None:
                if body[pos + 1 :]:
                    return body[pos + 1 :], None
                return (rest[idx + 1] if idx + 1 < len(rest) else ""), None
            continue
        if name == "env" and "=" in arg and arg.split("=", 1)[0].isidentifier():
            continue  # a variable assignment before the command
        return None, None  # the inner command: the wrapper's options are done
    return None, None


def _main_wrapper_chdir_denial(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
) -> str | None:
    """Deny-only addition for wrappers that change directory (`env -C`/`--chdir`, `sudo -D`/
    `--chdir`) or re-split a string (`env -S`): the inner command is checked AGAIN from the changed
    directory (or the split string as its own command line), in addition to main's check from the
    outer cwd. A chdir value that cannot be evaluated exactly (dynamic, or an oversized glob) is
    refused under a policy or an active scope; without either, main's result stands."""
    if not tokens:
        return None
    name = Path(tokens[0]).name
    if name not in ("env", "sudo"):
        return None
    chdir, split_words = _main_wrapper_chdir_value(tokens)
    if chdir is None and split_words is None:
        return None
    if scope is None and policy is None:
        return None
    if chdir is True:
        # `env -S WORDS`: split with env's rules and re-parse as env's own arguments, so a `-C`
        # inside the string is honored. Unreadable strings are refused.
        words = split_words or []
        joined = " ".join(words)
        if any(tok in joined for tok in ("$", "${", "\\")) or not words:
            return _with_next(
                "Blocked `env -S` with a string the guard cannot read exactly: it cannot see what the "
                "command changes",
                "spell the command directly, without env -S.",
            )
        try:
            split_argv = shlex.split(joined)
        except ValueError:
            return _with_next(
                "Blocked `env -S` with a string the guard cannot split exactly: it cannot see what the "
                "command changes",
                "spell the command directly, without env -S.",
            )
        charge = _budget_charge(work_budget, "env -S re-parsing")
        if charge is not None:
            return charge
        inner_line = " ".join(split_argv)
        inner_denial = _check_run_command(
            root, cur_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
        if inner_denial is not None:
            return inner_denial
        # the split words can themselves carry a chdir (`env -S '-C .git rm ...'`)
        return _main_wrapper_chdir_denial(
            root, cur_cwd, scope, policy, ["env", *split_argv], existing_nontest, check_write,
            _depth + 1, work_budget,
        )
    assert isinstance(chdir, str)
    chdir_cwds = _wrapper_chdir_cwds(cur_cwd, chdir)
    if chdir_cwds is None:
        return _with_next(
            f"Blocked `{name}` chdir to '{chdir}': the directory depends on a variable or expansion, so "
            "the guard cannot see what the inner command changes",
            "use a literal directory below the repository root.",
        )
    # the inner command: everything after the wrapper's options (main's unwrap already checked it
    # from the outer cwd; here it is checked from each candidate directory)
    inner_line = _main_wrapper_inner_line(tokens)
    if inner_line is None:
        return None
    for inner_cwd in chdir_cwds:
        charge = _budget_charge(work_budget, "wrapper chdir fan-out")
        if charge is not None:
            return charge
        chdir_denial = _check_run_command(
            root, inner_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
        if chdir_denial is not None:
            return chdir_denial
    return None


def _main_wrapper_inner_line(tokens: list[str]) -> str | None:
    """The command an `env`/`sudo` prefix runs, as a line (None when there is none): the words after
    the wrapper's options and their values, using the same option knowledge as `_main_wrapper_chdir_value`
    but never guessing at unknown options — an unknown option word ends the scan conservatively at
    the next word (main's unwrap already checked that reading; this line is only re-checked from the
    changed directory, so a shorter line is a miss, never a bypass of the chdir view)."""
    name = Path(tokens[0]).name
    value_opts = _MAIN_WRAPPER_VALUE_OPTS.get(name, frozenset())
    chdir_letter = "C" if name == "env" else "D"
    rest = tokens[1:]
    skip_next = False
    for idx, arg in enumerate(rest):
        if skip_next:
            skip_next = False
            continue
        if arg == "--":
            return shlex.join(rest[idx + 1 :]) or None
        if arg.startswith("--"):
            head = arg.split("=", 1)[0]
            if head != "--" and "--chdir".startswith(head):
                skip_next = "=" not in arg
                continue
            if name == "env" and head != "--" and "--split-string".startswith(head):
                if "=" in arg:
                    continue
                return None  # the split string is handled by the -S branch
            if arg in value_opts:
                skip_next = "=" not in arg
            continue
        if arg.startswith("-") and len(arg) > 1:
            body = arg[1:]
            if name == "env" and body[0] == "S":
                return None  # the split string is handled by the -S branch
            if arg in value_opts:
                skip_next = True
                continue
            if any(arg.startswith(o) for o in value_opts):
                continue
            if chdir_letter in body:
                if body[-1] == chdir_letter:
                    skip_next = True
                continue
            continue
        if name == "env" and "=" in arg and arg.split("=", 1)[0].isidentifier():
            continue
        return shlex.join(rest[idx:]) or None
    return None


def _wrapper_chdir_cwds(base_cwd: Path, chdir: str) -> list[Path] | None:
    """Candidate working directories a wrapper's `-C`/`-D` value stands for: the literal directory,
    or every glob expansion of a pattern. None when the value cannot be evaluated exactly (a dynamic
    value, an oversized expansion), so the caller refuses instead of checking a partial view."""
    if not chdir or any(ch in chdir for ch in _DYNAMIC_PATH_CHARS):
        return None
    words = [chdir]
    if any(ch in chdir for ch in "*?["):
        expanded = _glob_expand_words(chdir, base_cwd)
        if expanded is None:
            return None
        words = expanded
    out: list[Path] = []
    for word in words:
        cand = Path(word) if Path(word).is_absolute() else base_cwd / word
        try:
            out.append(cand.resolve(strict=False))
        except (OSError, RuntimeError):
            out.append(cand)
    return out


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
    _work_budget: list[int] | None = None,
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
    if _work_budget is None:
        _work_budget = [_MAX_NEW_CHECK_WORK]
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
                root, cur_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write,
                _depth=_depth + 1, _work_budget=_work_budget,
            )
            if inner_denial is not None:
                return inner_denial

        # --- debt-w1b additions: separate deny-only checks, each in addition to main's flow above.
        new_denial = _shell_option_denial(
            root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _depth, _work_budget
        )
        if new_denial is not None:
            return new_denial
        new_denial = _wrapper_chdir_denial(
            root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _depth, _work_budget
        )
        if new_denial is not None:
            return new_denial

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
                    if _git_hooks_path_option(opt_name, opt_val):
                        return _with_next(
                            "Blocked git -c core.hooksPath override while LCB scope lock is active", _NEXT_NO_BYPASS
                        )

                if sub in ("commit", "push") and any(_is_no_verify_spelling(a) for a in _git_option_tokens(sub_args)):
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
                if sub == "config" and _git_hooks_path_config_arg(sub_args):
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
            traversal_denial = _locked_traversal_denial(root, scope, seg_cwd, tokens)
            if traversal_denial is not None:
                return traversal_denial
            if cmd == "find" and _find_is_destructive(rest):
                find_write_denial = _find_start_point_write_denial(
                    root, seg_cwd, scope, policy, rest, prospective_nontest, check_write, _work_budget
                )
                if find_write_denial is not None:
                    return find_write_denial
            if cmd in _ARCHIVE_EXTRACTORS:
                tar_env_denial = _tar_options_env_denial(cmd, raw_tokens)
                if tar_env_denial is None:
                    tar_env_denial = _exported_tar_options_denial(cmd, cmd_line)
                if tar_env_denial is not None:
                    return tar_env_denial

        if scope is None and policy is not None:
            # Policy-only mode: no scope lock, but protected paths must stay untouched.
            if cmd == "busybox" and rest and not rest[0].startswith("-"):
                applet_rest = rest
                while applet_rest and applet_rest[0] == "busybox":
                    applet_rest = applet_rest[1:]
                if applet_rest and applet_rest[0] in _REMOVAL_CMDS:
                    for operand in [a for a in applet_rest[1:] if not a.startswith("-")]:
                        applet_denial = check_write(
                            root, seg_cwd, None, operand, prospective_nontest,
                            allow_outside_tmp=True, policy=policy,
                        )
                        if applet_denial is not None:
                            return applet_denial
            patch_like = _patch_like_command(tokens)
            if patch_like is not None:
                return _with_next(
                    f"Blocked {patch_like}: the files it changes are unknown and the LCB policy has protected paths",
                    _NEXT_EDIT_TOOLS,
                )
            if cwd_uncertain and write_targets:
                if protected_files is None:
                    protected_files = protected_tracked_files(root, policy)
                for target, _content_write in write_targets:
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

        for raw_target, content_write in write_targets:
            for target in _brace_expand(raw_target):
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
                                content_write=content_write,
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
                    content_write=content_write,
                )
                if denial is not None:
                    return denial
                rel, _err = _resolve_hook_target_rel(root, seg_cwd, target)
                if rel is not None and not is_test_path(rel):
                    prospective_nontest.add(rel)

    # --- debt-w18 additions (review round 2): a `-c` script's trailing words are checked as
    # write targets, after the segment loop so the pinned body above is untouched. The UNION of
    # main's own `_SHELL_SPLIT_RE` segments and a quote-aware split runs (extra segments only add
    # checks; main's regex split is quote-blind and cuts a `-c` script at a `;` inside quotes, so
    # the quote-aware pass recovers those). Each segment's tokens are re-derived exactly as the
    # loop derives them, and the tracked working directory is re-walked with the same
    # cd/pushd/popd reading, so every segment is checked with its OWN cwd (`bash -c 'rm "$1"' x
    # migrations/001.sql ; cd src` must not resolve the word under src/). The work budget is the
    # shared one, and the protected tracked files are computed once per call.
    if scope is not None or policy is not None:
        w18_protected: list[str] | None = None
        seg_cwd = base_cwd
        cwd_uncertain = False
        all_segments = list(segments)
        # debt-w18's walk visits main's segments and the quote-aware extras WITHOUT the `&`
        # split, and moves `seg_cwd` exactly as before; debt-w20 never changes that walk.
        w18_walked = list(segments)
        for extra in quote_aware_segments(cmd_line, amp=False):
            if extra not in all_segments:
                all_segments.append(extra)
                w18_walked.append(extra)
        # debt-w20 adds segments split at a single `&`, and a sticky set of ALTERNATIVE cwds: the
        # targets of directory changes that may or may not take effect in this shell (a `cd`
        # that a single `&` backgrounds, one found only by the `&` split or inside a fragment
        # main's quote-blind split cut open, a `builtin`/`command` prefixed one). Once there is
        # one, every later segment is ALSO checked at each alternative and at the base cwd with
        # the uncertain-cwd rule: a superset of debt-w18's checks (deny-only).
        w20_background = background_segments(cmd_line)
        # debt-w22: the quote-aware pieces main's own loop never saw as segments (only when the
        # line has an unquoted single `&`; a piece is one quote-aware segment, so it holds no
        # separator `&` and the re-check below cannot recurse into itself). Pieces are taken
        # PER MAIN SEGMENT, so each is re-checked at the cwd the walk has at that segment
        # (`true & rm migrations/001.sql; cd src` must not resolve the word under src/, and a
        # piece is compared only with the segment that holds it). The line-level remainder
        # covers fragments main's quote-blind split cut open.
        w22_seg_pieces: dict[str, list[str]] = {}
        w22_pieces: set[str] = set()
        w22_protected: list[list[str]] = []  # computed once per call, on first need
        w22_done: set[tuple[str, Path, bool, bool]] = set()
        if w20_background:
            for main_seg in dict.fromkeys(segments):
                if background_segments(main_seg):
                    w22_seg_pieces[main_seg] = [
                        piece for piece in quote_aware_segments(main_seg) if piece != main_seg
                    ]
            covered = {piece for pieces in w22_seg_pieces.values() for piece in pieces}
            w22_pieces = set(quote_aware_segments(cmd_line)) - set(segments) - covered
            # Main's own segment cap counts the commands behind a single `&` too: bash runs
            # each of them, and each is re-checked below (`a; b; …` past the cap is refused).
            pieces_total = len(segments) + len(w22_pieces) + sum(
                len(quote_aware_segments(main_seg)) - 1
                for main_seg in segments if main_seg in w22_seg_pieces
            )
            if pieces_total > _MAX_SEGMENTS:
                return _with_next(
                    "Blocked oversized command: the guard cannot see all its targets",
                    "run it on fewer, literal paths below the repository root.",
                )
        for extra in quote_aware_segments(cmd_line):
            if extra not in all_segments:
                all_segments.append(extra)
        # Preserve check order and count distinct paths even when a later cd merges them.
        w20_alt_cwds: dict[Path, None] = {}
        w20_uncertain = False
        w23_done: set[tuple[str, tuple[Path, ...], bool, bool]] = set()
        for seg in all_segments:
            odd_quotes = bool(seg.count("'") % 2 or seg.count('"') % 2)
            # --- debt-w23 addition (deny-only): `_SHELL_SPLIT_RE` splits `|&` at the `|`, so the
            # remainder of the pipe is a MAIN segment that begins with `&` (not `&&`, `&>` or
            # `&>>`): its command word is `&`, so main's segment loop extracts no target from it
            # and the write behind a `|&` was never checked (`true |& rm migrations/001.sql`
            # was allow/allow). debt-w20's quote-aware reader treats `|&` as one pipe, so
            # debt-w22 (gated on a single `&`) never sees it either. The segment without its
            # leading `&` is ALSO checked as its own command line through
            # `_check_run_command` itself, at the same cwds debt-w22 uses for that segment
            # (its own cwd, plus the base cwd when debt-w18 or debt-w20 marks it uncertain),
            # whether or not the line has a single `&`. Same `_depth`: the rest is strictly shorter and has
            # no leading single `&`, so the recursive call never takes this path for it again.
            if seg in segments and seg.startswith("&") and not seg.startswith(("&&", "&>")):
                # Strip EVERY leading single `&` in one step (`|& & & … x` from quoted text would
                # otherwise recurse once per `&`, re-reading the whole remainder each time).
                rest = seg
                while rest.startswith("&") and not rest.startswith(("&&", "&>")):
                    rest = rest[1:].lstrip()
                rest_cwds = [seg_cwd, base_cwd] if cwd_uncertain else [seg_cwd]
                if w20_uncertain:
                    rest_cwds.append(base_cwd)
                rest_key = (rest, tuple(dict.fromkeys(rest_cwds)), cwd_uncertain, w20_uncertain)
                if rest and rest_key not in w23_done:
                    w23_done.add(rest_key)
                    # The shared work budget, as the debt-w21 re-checks: one unit per segment
                    # of the re-read line and its characters against the allowance; running
                    # out refuses the command.
                    init_recheck_allowance(_work_budget, cmd_line)
                    charge = _charge_wrapper_line(_work_budget, rest, "commands after a |&")
                    if charge is not None:
                        return charge
                    for rest_cwd in dict.fromkeys(rest_cwds):
                        rest_denial = _check_run_command(
                            root, rest_cwd, scope, rest, existing_nontest, policy,
                            check_write=check_write, _depth=_depth, _work_budget=_work_budget,
                        )
                        if rest_denial is not None:
                            return rest_denial
            # --- debt-w22 addition (deny-only): a single unquoted `&` separates commands exactly
            # as `;` does, but main's own quote-blind split does not cut there, so `true & rm
            # migrations/001.sql` was ONE main segment whose command is `true`. Each piece is
            # ALSO checked as its own command line through `_check_run_command` itself, so it
            # passes every main segment check (write targets, scope, policy, `sh -c` recursion,
            # ...), at debt-w18's cwds for the segment that holds it (its own cwd, plus the base
            # when the walk marks it uncertain) — NOT at every debt-w20 alternative (multiplying
            # re-checks by the alternatives can push the hook past its timeout, which harnesses
            # treat as allow). A piece after a backgrounded directory change (in this segment or
            # earlier) is ALSO checked under main's own uncertain-cwd rule. A piece has no
            # unquoted single `&`, so the recursive call normally never takes this path again.
            # It runs before the shlex split below, so a segment shlex cannot read still has its
            # pieces checked. A repeated identical segment is checked again at its own cwd.
            line_level = seg in w22_pieces
            w22_key = (seg, seg_cwd, cwd_uncertain, w20_uncertain)
            if w22_key in w22_done:
                pieces_here = []
            elif seg in w22_seg_pieces:
                pieces_here = w22_seg_pieces[seg]
            elif line_level:
                pieces_here = [seg]
            else:
                pieces_here = []
            w22_done.add(w22_key)
            # A line-level piece comes from a fragment main's quote-blind split cut open; the walk
            # reaches it only after every main segment, so its true cwd is not known: it is also
            # checked at the base cwd and under the uncertain-cwd rule.
            bg_dir_change = w20_uncertain or line_level
            seen_pieces: set[tuple[str, bool]] = set()
            for piece in pieces_here:
                if (piece, bg_dir_change) in seen_pieces:
                    continue  # the same piece at the same cwd has the same answer
                seen_pieces.add((piece, bg_dir_change))
                charge = _budget_charge(_work_budget, "commands behind a single &")
                if charge is not None:
                    return charge
                piece_cwds = [seg_cwd, base_cwd] if cwd_uncertain else [seg_cwd]
                if w20_uncertain or line_level:
                    piece_cwds.append(base_cwd)
                for piece_cwd in dict.fromkeys(piece_cwds):
                    # Same `_depth`: `a & b` split into `a` and `b` is not nesting. Each piece
                    # is strictly shorter than the segment it came from and the budget is
                    # shared, so the recursion ends.
                    piece_denial = _check_run_command(
                        root, piece_cwd, scope, piece, existing_nontest, policy,
                        check_write=check_write, _depth=_depth, _work_budget=_work_budget,
                    )
                    if piece_denial is not None:
                        return piece_denial
                if bg_dir_change:
                    uncertain_denial = _backgrounded_cwd_piece_denial(
                        root, policy, piece, w22_protected,
                    )
                    if uncertain_denial is not None:
                        return uncertain_denial
                try:
                    piece_tokens = _strip_env_prefix(shlex.split(piece))
                except ValueError:
                    piece_tokens = []
                if any(is_dir_change_at(piece_tokens, k) for k in range(len(piece_tokens))):
                    bg_dir_change = True  # a later piece may or may not run in its target
            try:
                seg_tokens = shlex.split(seg)
            except ValueError:
                # Ambiguous quoting: main's own checks already ran on the fallback tokens; this
                # additional pass needs correct tokens only, and the quote-aware union re-reads
                # the line, so the fragment is skipped here.
                continue
            seg_tokens = _strip_env_prefix(seg_tokens)
            seg_cmd = Path(seg_tokens[0]).name if seg_tokens else ""
            seg_rest = seg_tokens[1:] if seg_tokens else []
            check_cwds = [seg_cwd, base_cwd] if cwd_uncertain else [seg_cwd]
            if w20_uncertain:
                for alt in [*w20_alt_cwds, base_cwd]:
                    if alt not in check_cwds:
                        check_cwds.append(alt)
            # debt-w21 additions (after the pinned body above): `time`'s output file is a write
            # target, and `busybox <applet>` is checked as the applet's own command line. They
            # run at debt-w18's cwds only (the segment's own, plus the base when it is uncertain),
            # not at every debt-w20 alternative: each re-checks a whole command line, and main
            # checks a plain applet only at its own cwd too.
            init_recheck_allowance(_work_budget, cmd_line)
            for check_cwd in ([seg_cwd, base_cwd] if cwd_uncertain else [seg_cwd]):
                new_denial = time_output_denial(
                    root, check_cwd, scope, policy, seg_tokens, existing_nontest, check_write,
                    _work_budget, _depth,
                )
                if new_denial is not None:
                    return new_denial
                new_denial = busybox_applet_denial(
                    root, check_cwd, scope, policy, seg_tokens, existing_nontest, check_write,
                    _work_budget, _depth,
                )
                if new_denial is not None:
                    return new_denial
            if scope is not None and seg_cmd == "rm":
                entries, _ = _extract_shell_write_targets(seg)
                for operand, content_write in entries:
                    if content_write:  # redirections do not unlink their destination
                        continue
                    for check_cwd in check_cwds:
                        denial = _rm_entry_scope_denial(
                            root, check_cwd, scope, policy, operand, prospective_nontest, check_write, _work_budget,
                        )
                        if denial is not None:
                            return denial
            for check_cwd in check_cwds:
                uncertain_here = cwd_uncertain or w20_uncertain
                new_denial = positional_script_denial(
                    root, check_cwd, scope, policy, seg_tokens, existing_nontest, check_write,
                    _work_budget, w18_protected, uncertain_here,
                )
                if new_denial is not None:
                    return new_denial
                new_denial = positional_xargs_denial(
                    root, check_cwd, scope, policy, seg_tokens, existing_nontest, check_write,
                    _work_budget, w18_protected, uncertain_here,
                )
                if new_denial is not None:
                    return new_denial
                new_denial = positional_find_exec_denial(
                    root, check_cwd, scope, policy, seg_tokens, existing_nontest, check_write,
                    _work_budget, w18_protected, uncertain_here,
                )
                if new_denial is not None:
                    return new_denial
            # debt-w20: a directory change that may or may not run in this shell adds its target
            # (from the current cwd and every alternative) to the alternatives.
            dir_idx = next(
                (k for k in range(len(seg_tokens)) if is_dir_change_at(seg_tokens, k)), None,
            )
            w18_walks_seg = seg in w18_walked and not odd_quotes
            if dir_idx is not None and (
                not w18_walks_seg or dir_idx > 0 or seg in w20_background
            ):
                w20_uncertain = True
                dests = [
                    arg for arg in seg_tokens[dir_idx + 1:] if arg != "--" and not arg.startswith("-")
                ]
                if seg_tokens[dir_idx] == "cd" and dests and not any(
                    ch in dests[0] for ch in ("$", "`", "~")
                ):
                    for start in [seg_cwd, *w20_alt_cwds]:
                        cand = Path(dests[0]) if Path(dests[0]).is_absolute() else (start / dests[0])
                        cand = cand.resolve(strict=False)
                        if cand not in w20_alt_cwds and len(w20_alt_cwds) >= _MAX_ALTERNATIVE_CWDS:
                            # Keep checking the bounded set so existing write and work-budget
                            # refusals take precedence. Later convergence cannot clear this flag.
                            if len(_work_budget) == _CWD_OVERFLOW:
                                _work_budget.append(1)
                            break
                        w20_alt_cwds[cand] = None
            if not w18_walks_seg:
                continue
            # debt-w18's walk, unchanged: re-walk the tracked cwd exactly as the pinned body above
            # does. A literal `cd` it resolves also moves every debt-w20 alternative.
            if seg_cmd == "cd":
                pos = [arg for arg in seg_rest if arg != "--" and not arg.startswith("-")]
                if len(pos) == 1:
                    dest = pos[0]
                    if any(ch in dest for ch in ("$", "`", "~")):
                        cwd_uncertain = True
                    else:
                        cand = Path(dest) if Path(dest).is_absolute() else (seg_cwd / dest)
                        seg_cwd = cand.resolve(strict=False)
                        cwd_uncertain = False
                        w20_alt_cwds = dict.fromkeys(
                            (Path(dest) if Path(dest).is_absolute() else (alt / dest)).resolve(strict=False)
                            for alt in w20_alt_cwds
                        )
                else:
                    cwd_uncertain = True
            elif seg_cmd in ("pushd", "popd"):
                cwd_uncertain = True

        # Let enclosing wrapper checks spend the shared budget and report any earlier
        # denial. Only the top-level walk may turn an otherwise successful check into a refusal.
        if _depth == 0 and len(_work_budget) > _CWD_OVERFLOW:
            return _with_next(
                f"Blocked more than {_MAX_ALTERNATIVE_CWDS} alternative working directories: "
                "the guard cannot check them all",
                "split the directory changes into separate commands.",
            )

    return None


def _backgrounded_cwd_piece_denial(
    root: Path,
    policy: dict[str, Any] | None,
    piece: str,
    protected_cache: list[list[str]],
) -> str | None:
    """Main's own uncertain-cwd rule (the one a dynamic `cd "$X"` triggers), applied to a piece
    behind a single `&` when debt-w20 marked the cwd uncertain: a relative write target the
    guard cannot locate is compared against every protected file, because it cannot know which
    file a later relative word names (`cd migrations & rm 001.sql`)."""
    if policy is None:
        return None
    targets, _mutating = _extract_shell_write_targets(piece)
    if not targets:
        return None
    if not protected_cache:  # `git ls-files` once per call, not once per piece
        protected_cache.append(protected_tracked_files(root, policy))
    protected = protected_cache[0]
    if not protected:
        return None
    for raw_target, _content_write in targets:
        for target in _brace_expand(raw_target):
            if not target or Path(target.strip("\"'")).is_absolute():
                continue
            if relative_target_may_hit(target, protected):
                return _with_next(
                    f"Blocked write to '{target}' after a backgrounded cd/pushd/popd: it may "
                    "resolve to a protected path (LCB policy protected_paths)",
                    _NEXT_LITERAL_CD,
                )
    return None
