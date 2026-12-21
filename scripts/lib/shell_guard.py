"""Shell-command analysis for the PreToolUse hooks (Python 3 stdlib only).

`_check_run_command` decides whether a shell command line may run under the committed policy and the
active scope. It walks typed commands, unwraps wrappers (`env`, `timeout`, `<shell> -c`, ...),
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
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import lru_cache
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any

from . import find_args, policy_dirs
from . import shell_tokens as shell
from .git_ops import LcbError, git_state_dir, is_test_path, realpath_in_repo, run_git
from .policy import (
    creation_candidates,
    creation_directories,
    inline_write_regex,
    possible_creation_leaf,
    protected_tracked_files,
    protected_write_reason,
    relative_target_may_hit,
    wildcard_creation_hit,
)
from .positional_params import (
    creation_arguments,
    creation_words,
    is_dir_change_at,
    mksh_tty_command,
    positional_find_exec_denial,
    positional_script_denial,
    positional_xargs_denial,
    shell_arguments,
)
from .triage import _glob_to_regex, _normalize_rel, tamper_next_step
from .wrapper_writes import _charge_line as _charge_wrapper_line
from .wrapper_writes import busybox_applet_denial, init_recheck_allowance, time_output_denial

# `check_write(root, cwd, scope, raw_target, existing_nontest, *, allow_outside_tmp, policy,
# content_write)`: a deny reason for writing `raw_target`, or None. `content_write` is True only for
# operations that rewrite an existing file's content in place (the hard-link refusal needs it).
WriteCheck = Callable[..., "str | None"]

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
    sub_args: list[str], *, abbreviations: bool = False, legacy_prefix: bool = False,
) -> tuple[str | None, list[str]]:
    """Classify `git config` sub-arguments by the documented grammar: `(verb, operands)`.

    The first non-option token is the modern subcommand verb when it is one (`set`, `get`, ...);
    the legacy forms spell their verb as an option (`--get`, `--add`, ...) and leave the verb
    position to the key. Only that first positional token can be the verb: after it the key has
    been collected and ordinary value words (`get`, `set`, `list`, ...) are operands. `--` ends
    option recognition only, so every later token is an operand.
    A value-taking option consumes exactly one operand in detached spelling and none attached,
    including the common short forms `-f`/`-t` (detached and attached).
    The optional legacy-prefix pass also recognizes editor selection and short clusters
    before the first operand. It supplements the original scope checks.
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
            if legacy_prefix and verb is None and not operands:
                # Git selects the editor even with trailing words. Only the option prefix
                # counts: `user.name -e` stores a value and `-fe` names a file.
                if arg in ("--ed", "--edi"):
                    return "--edit", []
                if not arg.startswith("--"):
                    short = arg[1:].lstrip("z")  # -z takes no value, unlike -f and -t
                    if short.startswith("e"):
                        return "--edit", []
                    if short in ("f", "t"):
                        idx += 2
                        continue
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


_GIT_CONFIG_ENV = frozenset({"GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"})


def _git_config_file_write(args: list[str], assignments: list[str]) -> tuple[str, bool, bool] | None:
    """Return the selected file, whether it is edited in place and whether it is root-relative.

    The key checks retain their historical conservative readings. For a path,
    Git stops parsing options at the first operand and the last file wins.
    Ordinary updates replace the file via a lock rather than editing in place.
    """
    path = None
    use_global = use_system = False
    verb = args[0] if args and not args[0].startswith("-") and args[0] in _GIT_CONFIG_VERBS else None
    idx = int(verb is not None)
    while idx < len(args):
        arg = args[idx]
        if not arg.startswith("-") or arg == "-":
            break
        idx += 1
        if arg == "--":
            break
        if arg.startswith("--"):
            name, equal, attached = arg.partition("=")
            if name in _GIT_CONFIG_VALUE_OPTS or name in _GIT_CONFIG_VALUE_ABBREVS:
                if not equal:
                    if idx == len(args):
                        return None
                    attached = args[idx]
                    idx += 1
                if name in ("--file", "--fil"):
                    path = attached
            elif name == "--no-file":
                path = None
            elif name.startswith("--g") and "--global".startswith(name):
                use_global = True
            elif name.startswith("--s") and "--system".startswith(name):
                use_system = True
            elif name.startswith("--no-g") and "--no-global".startswith(name):
                use_global = False
            elif name.startswith("--no-s") and "--no-system".startswith(name):
                use_system = False
            elif name.startswith("--get-"):
                return None
            elif name in _GIT_CONFIG_VERBS:
                verb = name
            elif name in ("--ed", "--edi"):
                verb = "--edit"
            elif name.startswith(("--unset-", "--remo")):
                verb = name  # Abbreviated actions with a single operand.
            continue
        for pos, flag in enumerate(arg[1:], 1):
            if flag in "ft":
                value = arg[pos + 1:]
                if not value:
                    if idx == len(args):
                        return None
                    value = args[idx]
                    idx += 1
                if flag == "f":
                    path = value
                break
            if flag in "el":
                verb = "-" + flag
    if verb in _GIT_CONFIG_READ_VERBS:
        return None
    if verb is None and len(args) - idx < 2:  # A single key is a legacy query.
        return None
    # --file wins over GIT_CONFIG. Only the selected global/system file
    # uses Git's repository setup directory instead of the caller's prefix.
    from_root = path is None and (use_global or use_system)
    if path is None:
        key = "GIT_CONFIG_GLOBAL" if use_global else "GIT_CONFIG_SYSTEM" if use_system else "GIT_CONFIG"
        for assignment in reversed(assignments):
            name, _, value = assignment.partition("=")
            if name == key:
                path = value
                break
    if not path or path == "-":
        return None
    return path, verb in ("edit", "--edit", "-e"), from_root


def _git_config_file_denial(
    root: Path, cwd: Path, scope: dict[str, Any] | None, policy: dict[str, Any],
    args: list[str], dirs: list[str], uncertain: bool, existing: set[str], check_write: WriteCheck, work: _Budget,
    assignments: list[str],
) -> str | None:
    """Check command-local destinations without consulting the hook's own environment."""
    write = _git_config_file_write(args, assignments)
    if write is None:
        return None
    path, content, from_root = write
    if _unknown_operand(path) or (not Path(path).is_absolute() and (
        uncertain or any(_unknown_operand(d) for d in dirs) or (work.find_action and work.find_action.endswith("dir"))
    )):
        return _with_next("Blocked unresolved git config destination", _NEXT_EDIT_TOOLS)
    if work.find_action and "{}" in path:
        return _with_next("Blocked computed git config destination in find", _NEXT_EDIT_TOOLS)
    if from_root and not Path(path).is_absolute():
        # A nested checkout has its own setup directory. Never walk above the
        # policy root or guess the setup directory of an external repository.
        if not cwd.is_relative_to(root):
            return _with_next("Blocked unresolved git config repository", _NEXT_EDIT_TOOLS)
        while cwd != root and not (cwd / ".git").exists():
            if charge := _budget_charge(work, "git config parent directories"):
                return charge
            cwd = cwd.parent
    for word in _brace_expand("./" + path if path.startswith("&") else path):
        candidates = _write_candidates(word, cwd, work)
        if candidates is None:
            return _with_next("Blocked oversized git config file pattern", _NEXT_EDIT_TOOLS)
        for candidate in candidates:
            # A scope may carry a verified approval for a protected destination.
            # Ordinary config files remain subject to the existing Git key checks.
            denial = check_write(root, cwd, None, candidate, existing, allow_outside_tmp=True,
                                 policy=policy, content_write=content)
            if denial and scope is not None:
                denial = check_write(root, cwd, scope, candidate, existing, allow_outside_tmp=True,
                                     policy=policy, content_write=content)
            if denial:
                return denial
    return None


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


def _extract_shell_write_targets(segment: shell.Command | str) -> tuple[list[tuple[str, bool]], bool]:
    """Return (candidate_write_paths, has_mutating_command) for a single shell pipeline segment.

    Each write target is a `(path, content_write)` pair: `content_write` is True only when the operation
    rewrites an existing file's content in place (a redirect, `tee`, `sed -i`, `cp`/`install`/`rsync`/`dd`
    destination, `truncate`, `shred`, a `find -fprint` file). Removing or renaming a name (`rm`, `unlink`,
    `rmdir`, `mv`, `git rm`/`git mv`, `ln`, `git checkout`/`restore`/`switch` path operands) never changes
    the inode a hard link shares, so those are tagged False and the caller's hard-link refusal skips them.
    """
    if isinstance(segment, str):
        results = [_extract_shell_write_targets(cmd) for cmd in shell.program(segment).commands]
        return [pair for targets, _ in results for pair in targets], any(m for _, m in results)
    # Descriptor operands were already removed. An ampersand still in
    # a file name is literal, even for legacy path helpers that exempt "&N".
    targets: list[tuple[str, bool]] = [
        ("./" + word if word.startswith("&") else word, True) for word in segment.outputs
    ]
    mutating = bool(targets)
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
_FIND_EXEC_ACTIONS = find_args.EXEC_ACTIONS
_FIND_WRITE_ACTIONS = find_args.OUTPUT_ACTIONS
_XARGS_WRITERS = _REMOVAL_CMDS | {"find", "ln", "cp", "rsync", "tar", "touch"}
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
    expanded = _brace_expand(operand)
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


def _brace_expand(word: str, limit: int = 64) -> list[str]:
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


_BRACE_RANGE = re.compile(r"\{([+-]?[0-9]+|[a-zA-Z])\.\.([+-]?[0-9]+|[a-zA-Z])(?:\.\.([+-]?[0-9]+))?\}")


class _BraceOverflow(ValueError):
    """The guard cannot account for every generated word."""


def _range_values(match: re.Match[str]) -> Iterator[str]:
    left, right, stride = match.groups()
    if max(len(left), len(right), len(stride or "")) > 20:
        raise _BraceOverflow(match.string)
    letters = left.isalpha()
    start, end = (ord(left), ord(right)) if letters else (int(left), int(right))
    step = abs(int(stride or "1")) or 1
    direction = 1 if start <= end else -1
    padded = any(len(v.lstrip("+-")) > 1 and v.lstrip("+-").startswith("0") for v in (left, right))
    for number in range(start, end + direction, direction * step):
        if letters:
            yield chr(number)
        else:
            text = str(number)
            if padded and len(text) < max(len(left), len(right)):
                yield text.zfill(max(len(left), len(right)))
            yield text


def _list_boundaries(shape: str) -> list[int] | None:
    """Indices of the outer list's opening brace, top-level commas and closing brace.

    Expand the outer list first: {a,{b,c}} contributes a,b,c, never a,b,a,c.
    Quoted punctuation was masked at the word's original token boundaries.
    """
    stack: list[list[int]] = []
    first = None
    for match in re.finditer(r"[{},]", shape):
        if match[0] == "{":
            stack.append([match.start()])
        elif stack:
            if match[0] == ",":
                stack[-1].append(match.start())
            else:
                group = stack.pop()
                if len(group) > 1 and (first is None or group[0] < first[0]):
                    first = [*group, match.start()]
                if not stack and first is not None:
                    return first
    return first


def _brace_words(word: shell.Word, work: list[int]) -> Iterator[shell.Word]:
    """Project argv without reinterpreting cooked text as source or expanding a child script."""
    if "{" not in word or word.dynamic or word.unresolved or word.child is not None:
        yield word
        return
    shape = str(word)
    if word.token and word.token.quoted:
        shape = "".join("_" * len(p.value) if p.quoted else p.value for p in word.token.parts)
    todo = [(str(word), shape)]
    while todo:
        current, shape = todo.pop()
        group = _list_boundaries(shape) if "," in shape else None
        if group:
            start, end = group[0], group[-1] + 1
            choices = ((current[a + 1:b], shape[a + 1:b]) for a, b in zip(group, group[1:], strict=False))
        elif match := next((m for m in _BRACE_RANGE.finditer(current) if m[1].isalpha() == m[2].isalpha()), None):
            # Keep U12's conservative reading of ranges even in quoted text.
            start, end = match.span()
            choices = ((value, value) for value in _range_values(match))
        else:
            yield word if current == word else shell.Word(current, word.token)
            continue
        batch = []
        for value, mask in choices:
            work[0] -= 1
            size = start + len(value) + len(current) - end
            if work[0] < 0 or size > work[1]:
                raise _BraceOverflow(word)
            work[1] -= size
            batch.append((current[:start] + value + current[end:], shape[:start] + mask + shape[end:]))
        todo.extend(reversed(batch))


def _word_projection(parsed: shell.Program, work: list[int]) -> shell.Program | None:
    """One extra view after the original checks, preserving the same frames and cwd transitions."""
    if not parsed.tokens or "{" not in parsed.source:
        return None
    from dataclasses import replace

    commands = []
    for seg in parsed.commands:
        descriptors = {r.named_fd.start for r in seg.redirects if r.named_fd is not None}
        argv = tuple(
            item for word in seg.argv if word.token is None or word.token.start not in descriptors
            for item in _brace_words(word, work)
        )
        redirects = tuple(
            replace(r, target=item)
            for r in seg.redirects
            for item in (_brace_words(r.target, work) if r.writes else (r.target,))
        )
        commands.append(replace(seg, argv=argv, redirects=redirects))
    projected = tuple(commands)
    return replace(parsed, commands=projected) if projected != parsed.commands else None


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


def _find_writing_action(action: str, argv: list[str]) -> bool:
    """Only actual actions enroll the extra checks, never primary values or reader arguments."""
    return action == "-delete" or (
        action in _FIND_EXEC_ACTIONS and bool(argv) and Path(argv[0]).name not in _READ_ONLY_CMDS - {"cd"}
    )


def _find_start_views(rest: list[str]) -> Iterator[tuple[list[str], list[str]]]:
    """Preserve W24's original operands and expression, including its implicit dot.

    Before an expression GNU find accepts a lone dash, comma or closing
    parenthesis as a path. Check the additional start points with their own
    expression so a real name filter still applies to them.
    """
    k = 0
    while k < len(rest):
        tok = rest[k]
        if tok in ("-H", "-L", "-P") or (tok.startswith("-O") and tok[2:].isdigit()):
            k += 1
        elif tok == "-D":
            k += 2
        elif tok == "--":
            k += 1
            break
        else:
            break
    starts: list[str] = []
    while k < len(rest) and not rest[k].startswith("-") and rest[k] not in ("(", "!", ",", ")"):
        starts.append(rest[k])
        k += 1
    yield starts, rest[k:]
    walk = find_args.traversal(rest)
    # The old implicit-dot and expression readings remain authoritative. A
    # second view adds just the previously invisible operands with their filter.
    extra = walk.starts[len(starts):] if walk.starts[:len(starts)] == starts else walk.starts
    legacy_punctuation = k < len(rest) and rest[k] in ("-", ",", ")")
    if extra and (legacy_punctuation or any(_find_writing_action(*item) for item in walk.actions())):
        yield extra, walk.expression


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
    # Keep the original scope/state reading as well as all GNU operands.
    starts = starts or ["."]
    seen = set(starts)
    for group, _ in _find_start_views(args):
        for operand in group:
            if operand not in seen:
                starts.append(operand)
                seen.add(operand)
    return starts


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


def _xargs_reader_prefix(args: list[str], index: int) -> bool:
    """Only direct readers with self-contained options. No wrapper or command substitution."""
    if index == len(args) or args[index] not in {"cat", "echo", "printf", "wc"}:
        return False
    for i, word in enumerate(args[:index + 1]):
        if isinstance(word, shell.Word) and (word.dynamic or word.unresolved):
            return False
        if i == index or (i == index - 1 and word == "--"):
            continue
        if word not in {"-0", "-r", "-I{}"} and not re.fullmatch(r"-n[1-9][0-9]*", word):
            return False
    return True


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


def _mentions_lcb_state(root: Path, parsed: shell.Program) -> bool:
    """The command names `.lcb`, or both the git dir (`.git`, `$GIT_DIR`, `rev-parse --git-dir`, its
    absolute path) and `lcb`: a candidate for reaching LCB state through a variable, `$(...)`, `xargs`
    or a script the guard cannot follow."""
    cmd_line = parsed.source
    for cmd in parsed.commands:
        for word in (*cmd.argv, *cmd.outputs):
            if ("lcb" in word.lower() or "{" in word) and any(_LCB_DIR_MENTION_RE.search(w) for w in _brace_expand(word)):
                return True
    if _LCB_DIR_MENTION_RE.search(cmd_line):
        return True
    if not _LCB_WORD_RE.search(cmd_line):
        return False
    if _GIT_DIR_MENTION_RE.search(cmd_line):
        return True
    return any(str(state.parent) in cmd_line for state in _lcb_state_dirs(root)[1:])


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


_TAR_COMMANDS = frozenset({"tar", "bsdtar", "gtar"})
_ARCHIVE_EXTRACTORS = _TAR_COMMANDS | {"unzip", "cpio", "7z", "7za"}
_COPY_CMDS = frozenset({"cp", "rsync", "install"})
_DYNAMIC_PATH_CHARS = ("$", "`", "~")


_TAR_LIST_OPTIONS = frozenset({
    "-v", "-z", "-j", "-J", "-f", "--verbose", "--list", "--gzip", "--bzip2", "--xz", "--file",
})


def _archive_lists_only(cmd: str, args: list[shell.Word]) -> bool:
    """Only proven list/test modes are exempt from the stop lane's write prohibition."""
    if not args or any(arg.unresolved or _unknown_operand(arg) for arg in args):
        return False
    first, *later = args
    if cmd in _TAR_COMMANDS:
        listing = first == "--list" or ("t" in first and re.fullmatch(r"-?[tvfzjJ]+", first))
        return bool(listing) and all(
            not arg.startswith("-") or arg in _TAR_LIST_OPTIONS or arg.startswith("--file=")
            for arg in later
        )
    if cmd in ("7z", "7za"):
        return first in ("l", "t")
    if any(arg.startswith("-") for arg in later):
        return False
    if cmd == "unzip":
        return bool(re.fullmatch(r"-[lvtqZz1]+", first) and set(first) & set("lvtZz"))
    return cmd == "cpio" and "t" in first and bool(re.fullmatch(r"-[itv]+", first))


def _archive_destination(cmd: str, rest: list[str]) -> str | None:
    """Directory an archive command extracts into ("." when not given), or None when it does not extract."""
    if cmd in _TAR_COMMANDS:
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


def _exported_tar_options_denial(cmd: str, parsed: shell.Program) -> str | None:
    """Preserve the first-match refusal. Later exports precede an actual extraction."""
    first = True
    pending = None
    for seg in parsed.commands:
        words = list(seg.argv)
        if first:
            for word in words:
                if word.startswith("TAR_OPTIONS="):
                    first = False
                    if denial := _tar_options_env_denial(cmd, [word]):
                        return denial
                    break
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
    if cmd in _TAR_COMMANDS:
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
    check. Read the raw words, excluding the value pattern of a simple legacy query."""
    # These legacy reads take a value pattern after the key. Only recognize the
    # simple form: elsewhere even a standalone -- can be a preceding option's value.
    if sub_args and sub_args[0] in ("--get", "--get-all", "--get-regexp"):
        operands = sub_args[2:] if sub_args[1:2] == ["--"] else sub_args[1:]
        if len(operands) == 2 and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]*\.[a-zA-Z][a-zA-Z0-9-]*", operands[0]):
            return None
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
        # Keep both earlier readings: a key-like filename they refused must not
        # become allowed when a short cluster now consumes it as an option value.
        for legacy in (False, True):
            if legacy:
                if not any(arg in ("--ed", "--edi") or arg.startswith(("-e", "-z")) for arg in sub_args):
                    continue
            elif not any(arg in _GIT_CONFIG_VALUE_ABBREVS for arg in sub_args):
                continue
            verb, operands = _parse_git_config_args(sub_args, abbreviations=True, legacy_prefix=legacy)
            if _git_config_targets_hooks_path(verb, operands):
                return _with_next(
                    "Blocked git config core.hooksPath modification while LCB scope lock is active",
                    _NEXT_NO_BYPASS,
                )
            if denial := _git_config_include_denial(verb, operands):
                return denial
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
    elif cmd in ("xargs", "parallel") and _xargs_command(rest) in _XARGS_WRITERS:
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
        index = _xargs_command_word_index(rest)
        if any(
            a.startswith("-") and a not in _XARGS_VALUE_OPTS and a != "--"
            for a in rest[:index]
        ) and not (cmd == "xargs" and _xargs_reader_prefix(rest, index)):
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
        if deep_name in _XARGS_WRITERS:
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


def _entry_denial(
    root: Path, cwd: Path, scope: dict[str, Any] | None, policy: dict[str, Any] | None, entry: Path,
    prospective: set[str], check_write: WriteCheck, *, include_target: bool = False,
) -> str | None:
    """Use the write gate for the entry and retain the normal target or traversal check."""
    if not entry.is_symlink():
        return None
    try:
        # Resolve dot components and parent aliases, but never dereference the final name.
        own = entry.parent.resolve(strict=True) / entry.name
        rel = own.relative_to(root).as_posix()
    except ValueError:
        return None  # An outside entry is still subject to the normal target check.
    except (OSError, RuntimeError):
        return _with_next(
            f"Blocked removal of '{entry}': cannot resolve the link's parent",
            "use a readable path below the repository root.",
        )
    denial = check_write(root, cwd, scope, str(own), prospective, policy=policy,
                         content_write=False, count_nontest=False, entry_rel=rel)
    if denial or not include_target:
        return denial
    # The normal write list can contain just one side of a move into a directory.
    return check_write(root, cwd, scope, str(own), prospective, policy=policy,
                       allow_outside_tmp=True, content_write=False, count_nontest=False)


def _removal_operands(cmd: str, rest: list[str], cwd: Path) -> Iterator[tuple[str, Path | None]]:
    """Pair each removal with the directory where a move may replace a child of the same name."""
    if cmd == "mv":
        dest, operands = _copy_destination_dir(rest)
        flags = rest[:rest.index("--")] if "--" in rest else rest
        replace = any(w == "--no-target-directory" or re.fullmatch(r"-[^-]*T.*", w) for w in flags)
        if dest is None and operands and not replace and (cwd / operands[-1]).is_dir():
            dest = operands.pop()
        for word in operands:
            yield word, cwd / dest if dest else None
        return
    if cmd not in {"rm", "unlink", "shred"}:
        return
    flags = rest[:rest.index("--")] if "--" in rest else rest
    if cmd == "shred" and not any(
        w == "--remove" or w.startswith("--remove=") or re.fullmatch(r"-[^-]*u.*", w) for w in flags
    ):
        return
    for i, word in enumerate(rest):
        if not word.startswith("-") or i > len(flags):
            yield word, None


def _removal_candidates(operands: list[str], cwd: Path, work: _Budget) -> dict[str, bool] | None:
    """Preserve directory suffixes that glob drops. Any unsuffixed use checks the entry."""
    paths: dict[str, bool] = {}
    for operand in operands:
        for word in _brace_expand(operand):
            candidates = _write_candidates(word, cwd, work, entry_only=True)
            if candidates is None:
                return None
            follows_dir = word.endswith(("/", "/."))
            for candidate in candidates:
                paths[candidate] = follows_dir and paths.get(candidate, True)
                if len(paths) > _MAX_GLOB_EXPANSION:
                    return None
    return paths


def _removal_entry_denial(
    root: Path, cwd: Path, scope: dict[str, Any] | None, policy: dict[str, Any] | None, cmd: str, rest: list[str],
    prospective: set[str], check_write: WriteCheck, work: _Budget,
) -> str | None:
    for operand, directory in _removal_operands(cmd, rest, cwd):
        # The positional pass charges the bound words. A parameter token is
        # not itself a directory entry. Retain the older scoped rm charge.
        values = creation_words(operand, work.arguments or [])
        bound = len(values) != 1 or values[0] is not operand
        scoped_rm = scope is not None and cmd == "rm"
        if not bound or scoped_rm:
            if charge := _budget_charge(work, f"{cmd} directory entries"):
                return charge
        if bound:
            values = list({(v, _write_pattern(v)): v for v in values}.values())
        if scoped_rm:
            # Preserve the literal bracket check beside the expanded glob view.
            if "[" in operand and _is_literal_existing_path(root, cwd, operand):
                denial = check_write(root, cwd, scope, operand, prospective,
                                     allow_outside_tmp=True, policy=policy, content_write=False)
                if denial:
                    return denial
        candidates = _removal_candidates(values, cwd, work)
        if candidates is None:
            return _with_next(
                f"Blocked oversized write pattern '{operand}': the guard cannot see all its targets",
                "run it on fewer, literal paths below the repository root.",
            )
        for i, (candidate, follows_dir) in enumerate(candidates.items()):
            if i >= len(values) and (charge := _budget_charge(work, f"{cmd} directory entries")):
                return charge
            entries = [] if follows_dir else [cwd / candidate]
            if directory is not None:
                entries.append(directory / Path(candidate).name)
            for entry in entries:
                denial = _entry_denial(root, cwd, scope, policy, entry, prospective, check_write, include_target=True)
                if denial:
                    return denial
        # A literal entry can coexist with pattern matches. Keep the earlier
        # direct check even when a glob expansion did not return the word.
        if (not bound or scoped_rm) and operand not in candidates and not operand.endswith(("/", "/.")):
            denial = _entry_denial(root, cwd, scope, policy, cwd / operand, prospective, check_write, include_target=True)
            if denial:
                return denial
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
    *,
    selected: Callable[[str], bool] | None = None,
) -> str | None:
    """Destructive `find` start points go through the caller's write check, like `rm` operands.

    Scope-only: `allowed_paths` and the scope's protected-path rules exist only under a scope, and in
    policy-only mode `find . -name '*.pyc' -delete` must stay allowed. The LCB-state and
    locked-traversal denials have already run, so this adds only the write-scope view of the start
    points. A start point the guard cannot evaluate exactly (a dynamic value, an oversized expansion)
    is refused under the active scope; a glob start point is checked through its expansions, exactly
    as the write-target loop checks a glob target. A directory start point stands for the files under
    it. Even with a known name filter for the non-test cap, each file under it goes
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
        if _POSIX_CLASS.search(operand):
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
            if not follows_dir:
                denial = _entry_denial(root, seg_cwd, scope, policy, start, prospective_nontest, check_write)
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
                # Match the directory entry before link resolution. A start
                # point itself may have been spelled through an alias.
                charge = selected is None or target == word or selected(Path(target).name)
                denial = check_write(
                    root, seg_cwd, scope, target, prospective_nontest, allow_outside_tmp=True,
                    policy=policy, count_nontest=charge,
                )
                if denial is None and target != word:
                    denial = _entry_denial(root, seg_cwd, scope, policy, Path(target), prospective_nontest, check_write)
                if denial is not None:
                    return denial
                # count a non-test target exactly as the literal-target loop counts one, so a
                # covered `find src -name '*.pyc' -delete` is not denied by max_nontest_files when
                # the equivalent literal targets are not; only test files are exempt, as on main.
                rel_t, _err_t = _resolve_hook_target_rel(root, seg_cwd, target)
                if charge and rel_t is not None and not is_test_path(rel_t):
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


def _budget_charge(work_budget: list[int], what: str) -> str | None:
    """Charge one unit to the per-command work budget; an oversized refusal above the cap."""
    work_budget[0] -= 1
    if work_budget[0] < 0:
        return _with_next(
            f"Blocked {what}: the guard cannot check that many targets in one command",
            "run it on fewer, literal paths below the repository root.",
        )
    return None


def _mksh_scripts(args: list[str]) -> Iterator[str]:
    """Recover scripts obscured by mksh terminal options."""
    words = iter(args)
    script, _ = mksh_tty_command(args)
    if script is not None:
        yield script
    # Preserve W15's earlier reading of a separate -T, including a
    # possible script word that mksh itself would read as an option.
    if "-T" not in args:
        return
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
                previous = next(words, "")
                if previous is not script:
                    yield previous
            break


@dataclass
class _FishScripts:
    initializers: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    arguments: list[str] = field(default_factory=list)

    @classmethod
    def read(cls, args: list[str]) -> _FishScripts:
        """Read fish option values once. Only commands receive the argument tail."""
        result = cls()
        words = iter(args)
        for arg in words:
            if arg == "--":
                result.arguments = list(words)
                break
            if arg == "-" or not arg.startswith("-"):
                result.arguments = [arg, *words]
                break
            if arg in ("-C", "--init-command", "-c", "--command"):
                script = next(words, "")
            elif arg.startswith(("--init-command=", "--command=")):
                script = shell.Word(arg.partition("=")[2])
            elif arg.startswith(("-C", "-c")):
                script = shell.Word(arg[2:])
            else:
                if arg in ("-d", "--debug", "-o", "--debug-output", "-p", "--profile", "--profile-startup",
                           "-f", "--features"):
                    next(words, None)
                continue
            if arg.startswith(("-C", "--init-command")):
                result.initializers.append(script)
            else:
                result.commands.append(script)
        return result

    def sequence(self) -> _FishSequence | None:
        """Share the typed commands in execution order, without joining scripts as source."""
        scripts = self.initializers + self.commands
        binds = self.arguments and any("$argv" in script for script in self.commands)
        if not binds and len(scripts) < 2:
            return None
        parts = [shell.program(script) for script in scripts]
        if not binds and not any(
            is_dir_change_at(command.argv, i)
            for part in parts[:-1] for command in part.commands for i in range(len(command.argv))
        ):
            return None
        commands = tuple(command for part in parts for command in part.commands)
        start = sum(len(part.commands) for part in parts[:len(self.initializers)])
        return _FishSequence(shell.Program("", (), commands, sum(map(len, parts))), start, self.arguments)


@dataclass
class _FishSequence:
    program: shell.Program
    first_command: int
    arguments: list[str]

    def write_arguments(
        self, index: int, targets: list[tuple[str, bool]], work: list[int],
    ) -> Iterator[tuple[str, bool]]:
        """Bind whole fish operands as paths only. Never parse input data as a script."""
        if index < self.first_command or not self.arguments:
            return
        for word, content in targets:
            if not isinstance(word, shell.Word) or not word.token:
                continue
            parameter = next((p for p in word.token.parts if p.kind == "parameter" and p.value == "$argv"), None)
            if parameter is None:
                continue
            values = self.arguments
            if slot := re.fullmatch(r"\$argv\[(-?[1-9][0-9]{0,7})\]", word):
                number = int(slot[1])
                if abs(number) > len(values):
                    continue
                values = [values[number - 1 if number > 0 else number]]
            elif word != "$argv":
                raise shell.ShellSyntaxError("unresolved fish argument in write path")
            work[0] -= len(values)
            if work[0] < 0 or _charge_wrapper_line(work, shell.from_argv(values), "fish arguments"):
                raise shell.ShellSyntaxError("too many fish write arguments")
            if any(_unknown_operand(value) for value in values):
                raise shell.ShellSyntaxError("unresolved fish write argument")
            if parameter.quoted:
                # Double-quoted list expansion is one filename, never a new script.
                yield " ".join(values), content
            else:
                for value in values:
                    yield value, content


def _direct_literals(parsed: shell.Program, seg: shell.Command, depth: int) -> bool:
    """Require an unwrapped, unexpanded command in the original source."""
    return (
        depth == 0 and len(parsed.commands) == 1 and not seg.frames and not seg.redirects
        and not seg.substitutions and not seg.pipeline and seg.separator in ("", "\n")
        and "$'" not in parsed.source and '$"' not in parsed.source
        and all(w.token and not w.token.incomplete and w.token.value == w
                and all(p.kind in {"literal", "single", "double"} for p in w.token.parts)
                for w in seg.argv)
    )


def _single_static_command(child: shell.Program) -> bool:
    """U18 requires one simple command with no active argument expansion."""
    if len(child.commands) != 1:
        return False
    cmd = child.commands[0]
    if cmd.pipeline or cmd.separator not in ("", "\n"):
        return False
    # The shared reader check matches argv[0] exactly, including the '[' builtin.
    for word in islice(cmd.argv, 1, None):
        if not word.token or _unknown_operand(word):
            return False
        if any(not part.quoted and any(c in part.value for c in "*?[{") for part in word.token.parts):
            return False
    return True


def _pipefail_reader(rest: list[str], scope: dict[str, Any] | None) -> bool:
    """Match complete Bash argv shapes. Only the original three permit lists of reads."""
    match rest:
        case ["-eo" | "-euo" | "-euxo", "pipefail", "-c", script]:
            single = False
        case ["-eou", "pipefail", "-c", script] | ["-oo", "pipefail", "errexit", "-c", script]:
            if scope is not None and (scope.get("tampered") or scope.get("lane") not in ("direct", "plan", "wave")):
                return False
            single = True
        case _:
            return False
    if (not isinstance(script, shell.Word) or not script.token
            or not script.token.quoted or not all(part.quoted for part in script.token.parts)):
        return False
    # The direct-command check already excluded escapes and expansions. Exactly
    # two quote delimiters distinguish a single quoted script from joined words.
    if single and script.token.end - script.token.start != len(script) + 2:
        return False
    child = shell.program(script)
    if single and not _single_static_command(child):
        return False
    return bool(child.commands) and _command_is_read_only(child) and all(
        cmd.argv and cmd.argv[0] in _READ_ONLY_CMDS and not cmd.redirects
        and not cmd.substitutions and not cmd.frames and not any(w.dynamic or w.unresolved for w in cmd.argv)
        for cmd in child.commands
    )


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
    *,
    direct: bool = False,
) -> str | None:
    """Additional checks for shell invocations whose option spelling main's `_unwrap_command`
    cannot read: a short cluster carrying `o`/`O` (an option that takes a value, e.g. `-euo
    pipefail`, `-co pipefail`, `-oc pipefail`, `+o posix`) makes the script position impossible to
    locate exactly, and `-c` before the options makes the FIRST non-option word after all options
    and their values the script (verified against real bash). Runs in addition to main's own
    unwrapping: whatever main found is already checked; this only adds.

    Except for exact Bash pipefail readers, refuse clusters with `o`/`O` under policy or scope (without
    either, main's result stands). For `-c` before options the script is recovered and checked with
    main's own `_check_run_command`. Covers `sh/bash/zsh/dash/ksh/mksh/ash/hush` directly and after
    any number of `busybox` levels (a leading option after busybox keeps main's shell path, so
    `busybox -c '...'` is exactly what main does)."""
    if not tokens:
        return None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if name in ("fish", "mksh") and (scope is not None or policy is not None):
        # The main wrapper pass already checked this exact script from this cwd.
        _, checked = _unwrap_command(tokens)
        fish = _FishScripts.read(rest) if name == "fish" else None
        scripts = fish.initializers + fish.commands if fish else _mksh_scripts(rest)
        for extra in scripts:
            if not extra or extra is checked:
                continue
            if _depth >= 4:
                return _with_next("Blocked deeply nested wrapper commands", "run the inner command directly.")
            denial = _recurse_script(
                root, cur_cwd, scope, policy, extra, existing_nontest, check_write, _depth, work_budget,
                creation_arguments(tokens, extra) if name == "mksh" else None,
            )
            if denial is not None:
                return denial
        if fish and (sequence := fish.sequence()) is not None:
            if charge := _charge_wrapper_line(work_budget, sequence.program, "fish commands"):
                return charge
            return _check_run_command(
                root, cur_cwd, scope, sequence.program, existing_nontest, policy, check_write=check_write,
                _depth=_depth + 1, _work_budget=work_budget, _fish_sequence=sequence,
            )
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
    if direct and name == "bash" and _pipefail_reader(rest, scope):
        return _recurse_script(root, cur_cwd, scope, policy, rest[-1], existing_nontest, check_write,
                               _depth, work_budget)
    _, checked = _unwrap_command(tokens)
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
            if (script if script is not None else arg) is checked:
                return None
            return _recurse_script(
                root, cur_cwd, scope, policy, script if script is not None else arg,
                existing_nontest, check_write, _depth, work_budget,
            )
        # a script file before any -c: main already treated it as not-a-wrapper
        return None
    if script is not None and script is not checked:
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
    arguments: list[str] | None = None,
) -> str | None:
    return _check_run_command(
        root, cur_cwd, scope, script, existing_nontest, policy, check_write=check_write,
        _depth=_depth + 1, _work_budget=work_budget, _arguments=arguments,
    )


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
    stdin: shell.Redirect | None,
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
    git_line = None
    if name == "env" and read is not None and read[1] is None and (scope is not None or policy is not None):
        # The regular unwrap discards assignments. After -- or a bare - they can also
        # precede the executable in the returned tail. Never inspect its arguments as env.
        tail = tokens[1 + read[3]:]
        argv = _strip_env_prefix(tail)
        assignments.extend(tail[:len(tail) - len(argv)])
        if policy is not None and argv and Path(argv[0]).name == "git":
            config = [a for a in assignments if a.partition("=")[0] in _GIT_CONFIG_ENV]
            if config and _parse_git_invocation(argv)[2] == "config":
                git_line = shell.from_argv([*config, *argv], stdin=stdin)
        if scope is not None and argv and Path(argv[0]).name in _TAR_COMMANDS and _tar_extracts(argv[1:]):
            denial = _tar_options_env_denial(Path(argv[0]).name, assignments)
            if denial is not None:
                return denial
    if read is not None and read[0] is None and read[1] is None and git_line is None:
        if name == "sudo" and (scope is not None or policy is not None):
            # The legacy prefix reader may take an option value such as the
            # host for the command. Keep its checks and check the parsed argv too.
            argv = tokens[1 + read[3]:]
            if argv and argv != _unwrap_command(tokens)[0]:
                line = shell.from_argv(argv, stdin=stdin)
                if charge := _charge_wrapper_line(work_budget, line, "sudo argument recheck"):
                    return charge
                return _check_run_command(
                    root, cur_cwd, scope, line, existing_nontest, policy, check_write=check_write,
                    _depth=_depth + 1, _work_budget=work_budget,
                )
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
        expanded = _env_split_argv(split_words)
        if isinstance(expanded, str):
            return expanded
        prefix = ["env", *(["-C", chdir] if chdir is not None else [])]
        line = shell.from_argv([*prefix, *expanded], stdin=stdin)
        charge = _charge_wrapper_line(work_budget, line, "env -S argument recheck")
        if charge is not None:
            return charge
        return _check_run_command(
            root, cur_cwd, scope, line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
    chdir_cwds = _wrapper_chdir_cwds(cur_cwd, chdir) if chdir is not None else [cur_cwd]
    if chdir_cwds is None:
        return _with_next(
            f"Blocked `{name}` chdir to '{chdir}': the directory depends on a variable or expansion, so "
            "the guard cannot see what the inner command changes",
            "use a literal directory below the repository root.",
        )
    # Keep config assignments attached when projecting env's command, including
    # when there is no chdir. The ordinary unwrap already checked the bare argv.
    inner_line = git_line or _wrapper_inner_line(tokens, stdin)
    if inner_line is None:
        return None
    for inner_cwd in chdir_cwds:
        charge = (_charge_wrapper_line(work_budget, inner_line, "env git config recheck")
                  if git_line else _budget_charge(work_budget, "wrapper chdir fan-out"))
        if charge is not None:
            return charge
        chdir_denial = _check_run_command(
            root, inner_cwd, scope, inner_line, existing_nontest, policy, check_write=check_write,
            _depth=_depth + 1, _work_budget=work_budget,
        )
        if chdir_denial is not None:
            return chdir_denial
    return None


def _wrapper_inner_line(tokens: list[str], stdin: shell.Redirect | None) -> shell.Program | None:
    """Project an `env`/`sudo` subcommand while preserving each argv slot. Read the words after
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
    return shell.from_argv(tokens[1:][inner_idx:], stdin=stdin) or None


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
        # W14 conservatively checked the attached split value on its own.
        # A dangling directory flag cannot borrow a later positional word.
        if split_words and len(split_words) == 1:
            try:
                argv = shlex.split(split_words[0])
            except ValueError:
                return _with_next("Blocked an incomplete env -S value", _NEXT_EDIT_TOOLS)
            if _read_wrapper_options(["env", *argv]) is None:
                return _with_next("Blocked ambiguous env -S options", _NEXT_EDIT_TOOLS)
        return None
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


def _main_wrapper_inner_line(tokens: list[str]) -> shell.Program | None:
    """Project an `env`/`sudo` subcommand while preserving each argv slot. Read the words after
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
            return shell.from_argv(rest[idx + 1 :]) or None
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
        return shell.from_argv(rest[idx:]) or None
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


_FILE_WRAPPERS = {"flock": _flock_invocation, "strace": _strace_invocation}


def _unwrap_command(tokens: list[str], *, enrolled: bool = True) -> tuple[list[str] | None, str | None]:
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
        if not enrolled:
            return None, None
        invocation = _FILE_WRAPPERS[name](tokens)
        return invocation.argv, invocation.script
    if name in ("taskset", "chrt"):
        if not enrolled:
            return None, None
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


def _shell_stdin_arguments(tokens: list[str], *, enrolled: bool) -> list[str] | None:
    """None for a data reader, otherwise the positional inputs of a script on stdin."""
    for _ in range(5):
        if not tokens:
            return None
        name = Path(tokens[0]).name
        if name == "busybox" and len(tokens) > 1:
            tokens = tokens[1:]
            continue
        inner, script = _unwrap_command(tokens, enrolled=enrolled)
        if name in _SHELL_NAMES:
            command, words = shell_arguments(tokens[1:], read_stdin=True)
            if words is not None and command is None:
                return words
        if name in _SHELL_NAMES or name == "fish":
            return [] if script is None else None
        if name == "env":
            options = _read_wrapper_options(tokens)
            if options and options[1]:
                return []  # the env split-string recheck binds the actual arguments
        tokens = inner or []
    raise shell.ShellSyntaxError("unbounded input wrapper")


def _stop_lane_denial(scope: dict[str, Any], what: str) -> str:
    if scope.get("tampered"):
        return _with_next(
            f"LCB scope state was removed or replaced ({scope['tampered']}); the scope stopped for a human and "
            f"{what} are blocked",
            tamper_next_step(scope),
        )
    return _with_next(f"LCB scope lane is stop_for_human; {what} are blocked", _NEXT_STOP)


@dataclass
class _Directories:
    """Location of the next occurrence, plus bounded conditional destinations."""

    current: Path
    dynamic: bool = False
    alternatives: set[Path] = field(default_factory=set)
    jobs: set[Path] = field(default_factory=set)
    # Keep the original tracked-path decision for pushd and HOME. For a new
    # leaf we can additionally locate a single, unambiguous destination.
    creation_base: Path | None = None

    def copy(self) -> _Directories:
        return _Directories(self.current, self.dynamic, self.alternatives.copy(), self.jobs.copy(), self.creation_base)

    def include(self, dest: Path, work: list[int], *, job: bool = False) -> None:
        if dest in self.alternatives:
            if not job:
                self.jobs.discard(dest)
            return
        if len(self.alternatives) < _MAX_ALTERNATIVE_CWDS:
            self.alternatives.add(dest)
            if job:
                self.jobs.add(dest)
        elif len(work) == _CWD_OVERFLOW:
            work.append(1)

    def advance(
        self, command: shell.Command, tokens: list[str], work: list[int], *, has_policy: bool, initial: bool,
    ) -> None:
        idx = next((i for i in range(len(tokens)) if is_dir_change_at(tokens, i)), None)
        if idx is None:
            return
        args = [a for a in tokens[idx + 1:] if not a.startswith("-")]
        self.creation_base = None
        if tokens[idx] != "cd" or len(args) != 1 or any(c in args[0] for c in "$`~"):
            if has_policy and not self.dynamic and not self.alternatives:
                if (
                    initial and len(tokens) == 2 and tokens[0] == "cd"
                    and tokens[1] in {"$HOME", "${HOME}"} and tokens[1].dynamic
                    and (home := os.environ.get("HOME")) and Path(home).is_absolute()
                ):
                    self.creation_base = Path(home)
                elif (
                    tokens[idx] == "pushd" and len(tokens) == idx + 2
                    and not tokens[-1].startswith(("-", "+"))
                    and not any(c in tokens[-1] for c in "$`~*?[")
                ):
                    self.creation_base = self.current / tokens[-1]
            self.dynamic = True
            return
        dest = Path(args[0])
        if idx or command.separator in {"&", "||"} or command.pipeline:
            # Preserve W20's additional checks without moving the caller.
            for start in (self.current, *self.alternatives):
                self.include((start / dest).resolve(), work, job=command.separator == "&" or command.pipeline)
        else:
            self.current = (self.current / dest).resolve()
            self.dynamic = self.dynamic and not dest.is_absolute()
            # Background jobs never move the caller. Their extra W20 checks
            # end at the next explicit foreground change of directory.
            self.alternatives = {(base / dest).resolve() for base in self.alternatives - self.jobs}
            self.jobs.clear()


def _locations(parsed: shell.Program, base: Path, work: _Budget) -> Iterator[tuple[shell.Command, _Directories]]:
    """Leave subshells and definitions at their original cwd. Merge branch exits."""
    parent = work.location
    # Legacy loop and function checks inherit uncertainty even when all
    # alternatives are known. A new leaf can use their explicit bases.
    cwd = _Directories(base, work.uncertain)
    if parent is not None:
        cwd.alternatives = parent.alternatives.copy()
        cwd.creation_base = parent.creation_base if parent.dynamic else base
    stack: list[tuple[shell.Token, _Directories]] = []
    list_start = None
    for command in parsed.commands:
        frames = command.frames
        while stack and (len(stack) > len(frames) or stack[-1][0] is not frames[len(stack) - 1]):
            frame, parent = stack.pop()
            if frame.role == "{":
                continue  # braces execute in the caller, unlike a subshell
            if frame.role not in {"subshell", "function"}:
                if cwd.current != parent.current:
                    parent.include(cwd.current, work)
                for dest in cwd.alternatives:
                    parent.include(dest, work)
                if cwd.dynamic and cwd.creation_base != parent.creation_base:
                    parent.creation_base = None
                parent.dynamic |= cwd.dynamic
            cwd = parent
        for frame in frames[len(stack):]:
            stack.append((frame, cwd))
            cwd = cwd.copy()
        if list_start is None and command.separator in {"&&", "||"}:
            list_start = cwd.copy()
        yield command, cwd
        if command.separator == "&" and list_start is not None:
            # A job backgrounds its entire AND-OR list. Do not carry a cd
            # from its left hand side over to a later foreground command.
            if cwd.current != list_start.current:
                list_start.include(cwd.current, work, job=True)
            cwd = list_start
        if command.separator not in {"&&", "||", "|", "|&"}:
            list_start = None


@dataclass
class _Function:
    """Effects already inspected at a definition. Never expand a function call as text."""

    frame: shell.Token
    base: Path
    writes: bool = False
    exits: set[Path] = field(default_factory=set)
    dynamic: bool = False

    def apply(self, cwd: _Directories, work: list[int]) -> None:
        moved = cwd.current != self.base or cwd.dynamic or bool(cwd.alternatives)
        if moved and self.writes:
            raise shell.ShellSyntaxError("function write in a different working directory")
        if self.frame.value == "(":
            return
        for dest in self.exits:
            cwd.include(dest, work)
        if self.dynamic or (moved and self.exits):
            cwd.dynamic = True
            cwd.creation_base = None


class _Budget(list[int]):
    """Shared counters. Restore the caller's execution context on return."""

    compound = False
    uncertain = False
    location: _Directories | None = None
    arguments: list[str] | None = None
    find_action: str | None = None
    word_denial: str | None = None
    _protected: list[str] | None = None
    _tracked_dirs: set[str] | None = None
    _creation_dirs: tuple[str, ...] | None = None
    _wildcard_dirs: dict[str, tuple[str, ...]] | None = None

    def protected(self, root: Path, policy: dict[str, Any]) -> list[str]:
        """One index snapshot for this invocation and its nested shell walks only."""
        if self._protected is None:
            self._tracked_dirs = set()
            self._protected = protected_tracked_files(root, policy, directories=self._tracked_dirs)
        return self._protected

    def creation_denial(self, root: Path, policy: dict[str, Any], target: str) -> str | None:
        """Check a possible creation without treating a removal as a new file."""
        if not policy["protected_paths"] or not target or Path(target).is_absolute():
            return None
        if self.location is None or not self.location.dynamic:
            return None
        if charge := _budget_charge(self, "possible protected destinations"):
            return charge
        name = os.path.normpath(_normalize_rel(target))
        if name == ".." or name.startswith("../"):
            return _with_next("Blocked relative creation above an unknown directory near protected paths", _NEXT_LITERAL_CD)
        if self.location.creation_base is not None:
            rel, _ = _resolve_hook_target_rel(root, self.location.creation_base, target)
            if rel is None:
                return None
            candidates = iter((rel,))
        else:
            if not possible_creation_leaf(name, policy):
                return None
            if self._creation_dirs is None:
                self.protected(root, policy)
                self._creation_dirs = creation_directories(root, policy, self._tracked_dirs or set())
            candidates = creation_candidates(root, name, self._creation_dirs)
        for index, candidate in enumerate(candidates):
            if index and (charge := _budget_charge(self, "possible protected destinations")):
                return charge
            if protected_write_reason(candidate, policy) and (root / candidate).parent.is_dir():
                break
        else:
            if self.location.creation_base is not None:
                return None
            if self._wildcard_dirs is None:
                self._wildcard_dirs = {}
            try:
                if not wildcard_creation_hit(root, name, policy, self, self._wildcard_dirs):
                    return None
            except (OSError, policy_dirs.DirectoryLimit, RecursionError):
                return _with_next(
                    "Blocked creation after dynamic cd: cannot check all protected directories",
                    _NEXT_LITERAL_CD,
                )
        return _with_next(
            f"Blocked creation of '{target}' after dynamic cd/pushd/popd: it may resolve to a "
            "protected path (LCB policy protected_paths)",
            _NEXT_LITERAL_CD,
        )


def _link_creations(args: list[str]) -> Iterator[str]:
    """Read link names, including the basename created inside a destination directory."""
    directory = None
    single = False
    sources: list[str] = []
    words = iter(args)
    for word in words:
        if word == "--":
            sources.extend(words)
            break
        if word in ("-t", "--target-directory"):
            directory = next(words, "")
        elif word.startswith("--target-directory="):
            directory = word.split("=", 1)[1]
        elif word == "--suffix":
            next(words, None)
        elif word == "--no-target-directory":
            single = True
        elif word.startswith("-") and not word.startswith("--") and word != "-":
            for i, flag in enumerate(word[1:], 2):
                if flag in "St":
                    value = word[i:] or next(words, "")
                    if flag == "t":
                        directory = value
                    break
                single |= flag == "T"
        elif not word.startswith("--"):
            sources.append(word)
    if directory is None:
        if len(sources) < 2:
            if sources:
                yield Path(sources[0]).name
            return
        directory = sources.pop()
        yield directory
        if single:
            return
    for source in sources:
        yield str(Path(directory) / Path(source).name)


def _creation_targets(seg: shell.Command, cmd: str, rest: list[str], targets: list[tuple[str, bool]]) -> Iterator[str]:
    """Creation is distinct from hard-link content writes. A removed name is never a destination."""
    outputs = seg.outputs
    yield from outputs
    operands = targets[len(outputs):]
    if cmd in {"touch", "truncate"}:
        values = {"--reference", "--date" if cmd == "touch" else "--size"}
        short_value = r"-[acfmh]*[rdt]" if cmd == "touch" else r"-[co]*[rs]"
        words = iter(rest)
        for word in words:
            if word == "--":
                yield from words
                break
            if word in values or re.fullmatch(short_value, word):
                next(words, None)
            elif not word.startswith("-"):
                yield word
    elif cmd in {"tee", "dd", "rsync"} or cmd in _FILE_WRAPPERS:
        yield from (name for name, _ in operands)
    elif cmd in {"cp", "install", "mv"}:
        directory, paths = _copy_destination_dir(rest)
        if directory is not None:
            yield from (name for name, _ in operands)
        elif paths:
            dest = paths[-1]
            yield dest
            # The last operand can itself be a directory. The existing
            # parent check discards children under a nonexistent directory.
            if "-T" not in rest and "--no-target-directory" not in rest:
                for source in paths[:-1]:
                    yield str(Path(dest) / Path(source).name)
    elif cmd == "ln":
        yield from _link_creations(rest)
    elif cmd == "find":
        # Action payloads are rechecked independently with their actual argv.
        for action, args in find_args.traversal(rest).actions():
            if action in _FIND_WRITE_ACTIONS:
                yield args[0]


def _redirect_denial(parsed: shell.Program, standalone_c: bool) -> str | None:
    for seg in parsed.commands:
        for output in seg.outputs:
            # W18 permits a quoted bare named parameter under policy alone
            # in a single -c command with no argument bindings.
            if (
                standalone_c and len(parsed.commands) == 1
                and output.token and any(p.quoted and p.kind == "parameter" for p in output.token.parts)
                and re.fullmatch(r"\$\{[a-zA-Z_]\w*\}", output)
            ):
                continue
            if _unknown_operand(output) or not output or output != output.strip(" \t'\""):
                return _with_next(
                    f"Blocked write to '{output}': the guard cannot evaluate the redirect target",
                    "write to a literal path without expansions or unusual edge characters.",
                )
    return None


def _check_run_command(
    root: Path,
    base_cwd: Path,
    scope: dict[str, Any] | None,
    cmd_line: str | shell.Program,
    existing_nontest: set[str],
    policy: dict[str, Any] | None = None,
    *,
    check_write: WriteCheck,
    _depth: int = 0,
    _work_budget: list[int] | None = None,
    _standalone_c: bool = False,
    _fish_sequence: _FishSequence | None = None,
    _arguments: list[str] | None = None,
) -> str | None:
    """Validate one submitted source, child source or already-separated argv."""
    work = _work_budget if isinstance(_work_budget, _Budget) else _Budget(
        _work_budget if _work_budget is not None else [_MAX_NEW_CHECK_WORK]
    )
    if _depth > 4:
        return _with_next("Blocked deeply nested wrapper commands", "run the inner command directly.")
    init_recheck_allowance(work, cmd_line)
    compound, uncertain, location = work.compound, work.uncertain, work.location
    arguments = work.arguments
    if _arguments is not None:
        work.arguments = _arguments
    try:
        if isinstance(cmd_line, shell.Word) and cmd_line.unresolved:
            raise shell.ShellSyntaxError("unresolved shell script")
        if _depth and (charge := _budget_charge(work, "nested shell commands")):
            return charge
        parsed = shell.program(cmd_line)
        denial = _walk_program(
            root, base_cwd, scope, parsed, existing_nontest, policy, check_write, _depth, work,
            fish_sequence=_fish_sequence,
        )
        if denial or (scope is None and policy is None):
            return denial
        # A wrapper may still bind a positional redirect to a protected file.
        # Keep the new refusal pending until the original checks on the entire
        # invocation have had the chance to report the more specific reason.
        if work.word_denial is None:
            work.word_denial = _redirect_denial(parsed, _standalone_c and scope is None)
        if work.word_denial is None and (expanded := _word_projection(parsed, work)) is not None:
            work.compound, work.uncertain, work.location = compound, uncertain, location
            denial = _walk_program(
                root, base_cwd, scope, expanded, existing_nontest, policy, check_write, _depth, work,
                fish_sequence=_fish_sequence,
            )
            if denial:
                work.word_denial = denial
        return None if _depth and work is _work_budget else work.word_denial
    except _BraceOverflow as error:
        return _with_next(
            f"Blocked oversized brace range or list '{error}': the guard cannot check that many words",
            "run it on fewer, literal paths below the repository root.",
        )
    except (shell.ShellSyntaxError, RecursionError) as error:
        return _with_next(
            f"Blocked shell input with unknown effects on protected paths ({error})", _NEXT_EDIT_TOOLS,
        )
    finally:
        work.compound, work.uncertain, work.location = compound, uncertain, location
        work.arguments = arguments
        if _work_budget is not None and _work_budget is not work:
            _work_budget[:] = work


def _find_action_denial(
    root: Path, cwd: Path, scope: dict[str, Any] | None, policy: dict[str, Any] | None,
    action: str, argv: list[str], prospective: set[str], check_write: WriteCheck, depth: int, work: _Budget,
) -> str | None:
    """Check an action once as argv. Its operands are independent of traversal name filters."""
    program = shell.from_argv(argv)
    if charge := _charge_wrapper_line(work, program, "find actions"):
        return charge
    previous = work.find_action
    work.find_action = action
    try:
        return _check_run_command(
            root, cwd, scope, program, prospective, policy, check_write=check_write,
            _depth=depth + 1, _work_budget=work,
        )
    finally:
        work.find_action = previous


def _walk_program(
    root: Path, base_cwd: Path, scope: dict[str, Any] | None, parsed: shell.Program,
    existing_nontest: set[str], policy: dict[str, Any] | None,
    check_write: WriteCheck, _depth: int, _work_budget: _Budget,
    *, fish_sequence: _FishSequence | None = None,
) -> str | None:
    cmd_line = parsed.source
    enrolled = scope is not None or policy is not None
    if policy is not None and inline_write_regex(policy).search(cmd_line):
        return _with_next(
            "Blocked inline command attempting to write a protected path (LCB policy protected_paths or "
            ".lcb-policy.json)",
            f"leave protected files unchanged and {_record_hint(scope)}; write other files with an edit tool "
            "or a shell redirect, whose target the guard can see.",
        )
    if enrolled and _INLINE_LCB_WRITE_RE.search(cmd_line):
        return _with_next("Blocked inline command attempting to modify .lcb/ state", _NEXT_LCB_STATE)
    if (
        (scope is not None or (enrolled and any(t.incomplete for t in parsed.tokens)))
        and _mentions_lcb_state(root, parsed) and not _command_is_read_only(parsed)
    ):
        return _with_next(
            "Blocked command that names LCB state (.lcb/ or <git-dir>/lcb/) and does more than read it",
            _NEXT_STATE_SHELL,
        )
    if len(parsed.commands) > _MAX_SEGMENTS:
        return _with_next(
            "Blocked oversized command: the guard cannot see all its targets",
            "run it on fewer, literal paths below the repository root.",
        )
    if enrolled:
        for token in parsed.tokens:
            if token.incomplete and not (
                not _depth and len(parsed.commands) == 1 and parsed.commands[0].argv[:1] == ("echo",)
                and all(t.kind == "WORD" and all(p.kind in {"literal", "single", "double", "escaped"}
                                                for p in t.parts) for t in parsed.tokens)
            ):
                raise shell.ShellSyntaxError("incomplete shell word")
            # Historical W22 refusal is independent of grammar. A comment
            # containing a command boundary never becomes executable input.
            if token.kind == "COMMENT" and any(c in token.value for c in "&;|>"):
                return _with_next("Blocked ambiguous command text in a comment near protected paths",
                                  "put the comment on a separate line without shell operators.")
            if token.kind == "WORD" and token.quoted and "|&" in token.value:
                # W23 also bounds the inspection of quoted pipe-like text.
                charge = _charge_wrapper_line(_work_budget, shell.from_argv([token.value]), "quoted |& data")
                if charge:
                    return charge

    protected_files: list[str] | None = None
    # An action is part of the same invocation. Count its explicit targets
    # alongside the traversal and all other actions, never in the caller's set.
    prospective_nontest = existing_nontest if _work_budget.find_action else set(existing_nontest)
    functions: dict[str, _Function] = {}
    may_have_written = False
    parent_compound, parent_uncertain = _work_budget.compound, _work_budget.uncertain
    for index, (seg, cwd) in enumerate(_locations(parsed, base_cwd, _work_budget)):
        raw_tokens = list(seg.argv)
        tokens = _strip_env_prefix(raw_tokens)
        cmd = Path(tokens[0]).name if tokens else ""
        rest = tokens[1:]
        cur_cwd = cwd.current
        alternatives = set(cwd.alternatives)
        dynamic = cwd.dynamic
        cwd_uncertain = parent_uncertain or dynamic or bool(alternatives)
        _work_budget.compound = parent_compound or seg.guarded
        _work_budget.uncertain = cwd_uncertain
        _work_budget.location = cwd.copy() if cwd_uncertain else None
        if enrolled:
            if tokens and (tokens[0].unresolved or tokens[0].dynamic):
                raise shell.ShellSyntaxError("unresolved executable")
            if seg.separator == "&" and (charge := _budget_charge(_work_budget, "background commands")):
                return charge
        write_targets, is_mutating = _extract_shell_write_targets(seg)
        wrapper = _FILE_WRAPPERS[cmd](tokens) if enrolled and cmd in _FILE_WRAPPERS else None
        child_nontest = existing_nontest
        if wrapper and (output := wrapper.write_target(cur_cwd, cwd_uncertain)) is not None:
            write_targets.append((output, wrapper.content_write))
            is_mutating = True
            if scope is not None:
                # The file is opened before the child runs. Count it once,
                # without changing the caller's set or the outer write check.
                rel, _ = _resolve_hook_target_rel(root, cur_cwd, output)
                if rel is not None and not is_test_path(rel):
                    child_nontest = prospective_nontest | {rel}
        if fish_sequence and write_targets:
            write_targets += list(fish_sequence.write_arguments(index, write_targets, _work_budget))
        if _work_budget.find_action:
            # A bare placeholder is covered by the traversal. A substitution
            # inside a path can leave that traversal. Directory-local actions
            # resolve relative paths at the selected entry's parent, not here.
            write_targets = [(word, content) for word, content in write_targets if word != "{}"]
            for word, _ in write_targets:
                if "{}" in word:
                    return _with_next(
                        f"Blocked computed find {_work_budget.find_action} write to '{word}': "
                        "substitution can change the destination", _NEXT_EDIT_TOOLS,
                    )
                if _work_budget.find_action.endswith("dir") and not Path(word).is_absolute():
                    return _with_next(
                        f"Blocked relative find {_work_budget.find_action} write to '{word}': "
                        "the containing directory depends on the match", _NEXT_EDIT_TOOLS,
                    )
        if scope is not None and is_mutating:
            # P1.U1 pins conservative scope checks that used to come from
            # treating input operators and words after & as write operands.
            # Keep those decisions without manufacturing extra argv or paths.
            if seg.outputs and any(r.body is not None and ">" in r.body for r in seg.redirects):
                return _with_next("Blocked ambiguous here-document output under allowed_paths",
                                  "use the file edit tools for a body containing redirect text.")
            if cmd == "tee" and any(r.operator == "<" for r in seg.redirects):
                return _with_next("Blocked tee with redirected input under allowed_paths",
                                  "feed tee through a pipe or use an output redirect.")
            if seg.separator == "&" and index + 1 < len(parsed.commands) and (
                cmd in _REMOVAL_CMDS or any("&" in w or (";" in w and seg.outputs) for w in rest)
            ):
                return _with_next("Blocked ambiguous background write under allowed_paths",
                                  "run the write separately in the foreground.")
        if enrolled and is_mutating:
            if any(w.unresolved for w in (*tokens, *seg.outputs)):
                raise shell.ShellSyntaxError("unknown write operand")
            if _work_budget.compound and (
                any(_unknown_operand(t) for t, _ in write_targets)
                or (cwd.dynamic and any(not Path(t).is_absolute() for t, _ in write_targets))
                or (not write_targets and any(w.dynamic for w in rest))
            ):
                return _with_next("Blocked dynamic or positional write in a loop or function", _NEXT_EDIT_TOOLS)

        children = list(seg.substitutions)
        piped_input = index > 0 and parsed.commands[index - 1].separator in {"|", "|&"}
        stdin = seg.stdin_source
        inputs = _shell_stdin_arguments(tokens, enrolled=enrolled) if seg.redirects or piped_input else None
        binding = None
        if inputs is not None:
            if piped_input and stdin is None:
                raise shell.ShellSyntaxError("unbounded shell input from a pipeline")
            for redir in seg.redirects:
                if redir.body is not None:
                    if not redir.body.token.quoted and any(c in redir.body for c in "$`\\"):
                        raise shell.ShellSyntaxError("unbounded shell input from here-document")
                    children.append(redir.body)
                elif redir.operator == "<" and redir.target != "/dev/null":
                    raise shell.ShellSyntaxError("unbounded shell input from a file")
                elif redir.operator == "<<<":
                    if redir.target.dynamic:
                        raise shell.ShellSyntaxError("dynamic shell input")
                    children.append(redir.target)
            # Only the last redirect of fd 0 supplies positional script source.
            # Earlier bodies still receive U25's original structural checks.
            if inputs and stdin is not None:
                binding = (stdin.body if stdin.body is not None else stdin.target, inputs)
        for child in children:
            # Only the effective stdin script receives the words following -s.
            arguments = ["", *binding[1]] if binding and child is binding[0] else None
            denial = _recurse_script(root, cur_cwd, scope, policy, child, existing_nontest, check_write,
                                     _depth, _work_budget, arguments)
            if denial is not None:
                return denial

        # A wrapper runs another command: check that command (or script) as its own command line.
        if wrapper:
            inner_argv, inner_script = wrapper.argv, wrapper.script
        else:
            inner_argv, inner_script = _unwrap_command(tokens, enrolled=enrolled)
        if inner_script is not None or inner_argv is not None:
            # A nested prefix may change cwd or split its own arguments. Keep
            # its actual input attached for that recheck and let the innermost
            # wrapper bind the positional words once at each possible cwd.
            forward = enrolled and inner_argv and Path(inner_argv[0]).name in _PREFIX_CMDS
            if forward:
                binding = None
            inner_line = inner_script if inner_script is not None else shell.from_argv(
                inner_argv or [], stdin=stdin if forward else None,
            )
            if _depth >= 4:
                return _with_next("Blocked deeply nested wrapper commands", "run the inner command directly.")
            inner_denial = _check_run_command(
                root, cur_cwd, scope, inner_line, child_nontest, policy, check_write=check_write,
                _depth=_depth + 1, _work_budget=_work_budget,
                _standalone_c=cmd in _SHELLS and inner_script is tokens[-1],
                _arguments=creation_arguments(tokens, inner_script)
                if inner_script is not None and cmd in _SHELL_NAMES | _SHELLS else None,
            )
            if inner_denial is not None:
                return inner_denial

        # Retain the more conservative option interpretations from W1b and W14.
        direct = (
            enrolled and cmd in {"bash", "find"} and len(tokens) == len(raw_tokens)
            and tokens[0] in (cmd, f"/bin/{cmd}", f"/usr/bin/{cmd}") and _direct_literals(parsed, seg, _depth)
        )
        new_denial = _shell_option_denial(
            root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _depth, _work_budget,
            direct=direct,
        )
        if new_denial is not None:
            return new_denial
        new_denial = _wrapper_chdir_denial(
            root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _depth, _work_budget,
            stdin if enrolled else None,
        )
        if new_denial is not None:
            return new_denial

        # The command's own redirects use the incoming cwd. Changes apply
        # only to later occurrences, including after an early continue.
        cwd.advance(
            seg, tokens, _work_budget, has_policy=policy is not None,
            initial=not index and not _depth and not seg.frames and len(raw_tokens) == len(tokens),
        )
        if fish_sequence:
            if cwd.current != cur_cwd and not (cwd.current.is_dir() and os.access(cwd.current, os.X_OK)):
                # A failed cd leaves fish in the previous directory. A prior
                # write could have created the destination, so keep both then.
                if may_have_written or cwd_uncertain:
                    cwd.include(cur_cwd, _work_budget)
                else:
                    cwd.current = cur_cwd
            may_have_written |= not _command_is_read_only(seg)
        if enrolled:
            if cmd in functions:
                functions[cmd].apply(cwd, _work_budget)
            for frame in seg.frames:
                if not frame.function:
                    continue
                effect = functions.get(frame.function)
                if effect is None or effect.frame is not frame:
                    effect = functions[frame.function] = _Function(frame, cur_cwd)
                effect.writes |= not _command_is_read_only(seg)
                if cwd.current != effect.base:
                    effect.exits.add(cwd.current)
                effect.dynamic |= cwd.dynamic
        if index and parsed.commands[index - 1].separator == "&" and cwd.current != cur_cwd:
            # W20 also checked the previous location when cd followed a job.
            cwd.include(cur_cwd, _work_budget)
        if enrolled:
            if cwd_uncertain and policy is not None and protected_files is None:
                protected_files = _work_budget.protected(root, policy)
            check_cwds = {cur_cwd, *alternatives}
            if cwd_uncertain:
                check_cwds.add(base_cwd)
            denial = time_output_denial(
                root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _work_budget, _depth,
                check_cwds, protected_files if cwd_uncertain else None,
            )
            if denial:
                return denial
            denial = busybox_applet_denial(
                root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _work_budget, _depth,
            )
            if denial:
                return denial
            for here in sorted(check_cwds):
                for fn in (positional_script_denial, positional_xargs_denial, positional_find_exec_denial):
                    denial = fn(root, here, scope, policy, tokens, existing_nontest, check_write,
                                _work_budget, protected_files, cwd_uncertain)
                    if denial is not None:
                        return denial
                if binding is not None:
                    denial = positional_script_denial(
                        root, here, scope, policy, tokens, existing_nontest, check_write,
                        _work_budget, protected_files, cwd_uncertain, stdin=binding,
                    )
                    if denial is not None:
                        return denial
                for target, content in write_targets:
                    if here != cur_cwd:
                        if charge := _budget_charge(_work_budget, "alternative working directories"):
                            return charge
                        denial = check_write(root, here, scope, target, prospective_nontest,
                                             allow_outside_tmp=True, policy=policy, content_write=content)
                        if denial:
                            return denial
                denial = _removal_entry_denial(
                    root, here, scope, policy, cmd, rest, prospective_nontest, check_write, _work_budget,
                )
                if denial is not None:
                    return denial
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
            if sub == "config" and policy is not None:
                denial = _git_config_file_denial(
                    root, seg_cwd, scope, policy, sub_args, c_dirs, cwd_uncertain,
                    prospective_nontest, check_write, _work_budget, raw_tokens[:len(raw_tokens) - len(tokens)],
                )
                if denial:
                    return denial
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
                    root, seg_cwd, scope, policy, rest, prospective_nontest, check_write, _work_budget,
                    selected=find_args.delete_filter(rest) if direct else None,
                )
                if find_write_denial is not None:
                    return find_write_denial
            if cmd in _TAR_COMMANDS:
                tar_env_denial = _tar_options_env_denial(cmd, raw_tokens)
                if tar_env_denial is None:
                    tar_env_denial = _exported_tar_options_denial(cmd, parsed)
                if tar_env_denial is not None:
                    return tar_env_denial

        find_actions = []
        if enrolled and cmd == "find" and _find_is_destructive(rest):
            walk = find_args.traversal(rest)
            actions = list(walk.actions())
            find_actions = [item for item in actions if _find_writing_action(*item)]
            if find_actions and any(name == "-files0-from" for name, _ in actions):
                return _with_next(
                    "Blocked destructive find -files0-from: its roots come from a file or stdin "
                    "and may change after this check",
                    "pass literal starting paths to find.",
                )
            if find_actions and (walk.logical or any(name == "-follow" for name, _ in actions)):
                return _with_next(
                    "Blocked destructive find following symlinks: the starting paths do not "
                    "bound the files reached through links",
                    "run find on literal paths without -L or -follow.",
                )

        if scope is None and policy is not None:
            # Policy-only mode: no scope lock, but protected paths must stay untouched.
            # debt-w24: a destructive `find` (or `busybox find`) whose start point holds a
            # protected tracked file, unless its `-name` filter selects none of them.
            w24_find_rest = rest if cmd == "find" else None
            if cmd == "busybox":
                w24_applet = list(rest)
                while w24_applet and w24_applet[0] == "busybox":
                    w24_applet = w24_applet[1:]
                if w24_applet and w24_applet[0] == "find":
                    w24_find_rest = w24_applet[1:]
            if w24_find_rest is not None and _find_is_destructive(w24_find_rest):
                charge = _budget_charge(_work_budget, "destructive find traversals")
                if charge is not None:
                    return charge
                w24_protected = _work_budget.protected(root, policy)
                if w24_protected:
                    find_denial = _w24_find_start_point_denial(
                        root, seg_cwd, w24_find_rest, w24_protected, cwd_uncertain=cwd_uncertain,
                        check_entry=lambda path, cwd=seg_cwd: _entry_denial(
                            root, cwd, None, policy, path, prospective_nontest, check_write,
                        ),
                    )
                    if find_denial is not None:
                        return find_denial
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
                    protected_files = _work_budget.protected(root, policy)
                for target, _content_write in write_targets:
                    if not Path(target.strip("\"'")).is_absolute() and relative_target_may_hit(
                        target, protected_files, checkout=root.name,
                    ):
                        return _with_next(
                            f"Blocked write to '{target}' after dynamic cd/pushd/popd: it may resolve to a "
                            "protected path (LCB policy protected_paths)",
                            _NEXT_LITERAL_CD,
                        )

            if dynamic and is_mutating:
                for raw in _creation_targets(seg, cmd, rest, write_targets):
                    if _work_budget.find_action and raw == "{}":
                        continue  # Covered by the enclosing traversal.
                    for word in _brace_expand(raw):
                        for target in creation_words(word, _work_budget.arguments or []):
                            if denial := _work_budget.creation_denial(root, policy, target):
                                return denial

        if scope is not None:
            if cmd == "patch" and "--dry-run" not in rest:
                return _with_next("Blocked shell patch command while LCB scope lock is active", _NEXT_EDIT_TOOLS)
            if cwd_uncertain and (write_targets or is_mutating):
                return _with_next(
                    "Blocked mutating command after dynamic cd/pushd/popd: cannot prove allowed_paths",
                    _NEXT_LITERAL_CD,
                )
            if scope.get("lane") == "stop_for_human" and is_mutating:
                return _stop_lane_denial(scope, "mutating shell commands")

        for raw_target, content_write in write_targets:
            for target in _brace_expand(raw_target):
                candidates = _write_candidates(target, seg_cwd, _work_budget if enrolled else None)
                if candidates is None:
                    return _with_next(
                        f"Blocked oversized write pattern '{target}': the guard cannot see all its targets",
                        "run it on fewer, literal paths below the repository root.",
                    )
                for candidate in candidates:
                    denial = check_write(
                        root,
                        seg_cwd,
                        scope,
                        candidate,
                        prospective_nontest,
                        allow_outside_tmp=True,
                        policy=policy,
                        content_write=content_write,
                    )
                    if denial is not None:
                        return denial
                    rel, _err = _resolve_hook_target_rel(root, seg_cwd, candidate)
                    if rel is not None and not is_test_path(rel):
                        prospective_nontest.add(rel)

        for action, payload in find_actions:
            if action in _FIND_EXEC_ACTIONS:
                denial = _find_action_denial(
                    root, seg_cwd, scope, policy, action, payload, prospective_nontest,
                    check_write, _depth, _work_budget,
                )
                if denial:
                    return denial

        if scope is not None and scope.get("lane") == "stop_for_human" and cmd in _ARCHIVE_EXTRACTORS:
            if _work_budget.word_denial is None and not _archive_lists_only(cmd, rest):
                _work_budget.word_denial = _stop_lane_denial(scope, "mutating shell commands")

    if enrolled and _depth == 0 and len(_work_budget) > _CWD_OVERFLOW:
        return _with_next(
            f"Blocked more than {_MAX_ALTERNATIVE_CWDS} alternative working directories: "
            "the guard cannot check them all",
            "split the directory changes into separate commands.",
        )
    return None


# --- debt-w24 (deny-only): policy-only destructive `find` start points (FOLLOWUPS line 44).
# Without a scope there is no allowed_paths to enforce, but a traversal whose start point holds a
# protected tracked file deletes it; a `-name` filter that selects no protected file keeps the
# allow (`find . -name '*.pyc' -delete`). stdlib only.

_W24_ACTIONS = frozenset({"-delete", *_FIND_EXEC_ACTIONS})


def _w24_find_name_pairs(expr: list[str]) -> tuple[list[tuple[bool, str]] | None, bool]:
    """`(pairs, cleared)` for a destructive `find` expression. `pairs` are the `(case_insensitive,
    pattern)` name filters that restrict what it acts on, or None when the debt-w24 rule cannot
    clear it. One pass over a known-arity table, failing closed: an unknown word, a parenthesis,
    `,`, `!`/`-not` before anything but a plain primary, or an `-exec` without its `;`/`+` gives
    None. The expression is split at `-o`/`-or`; every branch that acts needs a positive
    `-name`/`-iname` before its first action (`find` evaluates left to right), except a branch
    whose only action is `-delete` with a positive top-level `-type d` (it removes only empty
    directories). Other filters, negated ones included, only narrow and are skipped."""
    branches: list[list[tuple[str, tuple[str, ...], bool]]] = [[]]
    k = 0
    while k < len(expr):
        tok = expr[k]
        if tok in ("-o", "-or"):
            branches.append([])
            k += 1
            continue
        negated = False
        if tok in ("!", "-not"):
            negated = True
            k += 1
            if k >= len(expr):
                return None, False
            tok = expr[k]
        if tok in _FIND_EXEC_ACTIONS:
            if negated:
                return None, False
            end = k + 1
            while end < len(expr) and expr[end] not in (";", "+"):
                end += 1
            if end >= len(expr):
                return None, False
            branches[-1].append((tok, tuple(expr[k + 1 : end]), False))
            k = end + 1
            continue
        arity = find_args.arity(tok)
        if arity is None or (arity and k + arity >= len(expr)):
            return None, False
        if negated and tok == "-delete":
            return None, False
        branches[-1].append((tok, tuple(expr[k + 1 : k + 1 + arity]), negated))
        k += 1 + arity
    pairs: list[tuple[bool, str]] = []
    acting = 0
    for branch in branches:
        first_action = next((i for i, (t, _a, _n) in enumerate(branch) if t in _W24_ACTIONS), None)
        if first_action is None:
            continue
        acting += 1
        before = branch[:first_action]
        names = [(t == "-iname", args[0]) for t, args, neg in before if t in ("-name", "-iname") and not neg]
        if names:
            pairs.extend(names)
            continue
        actions = {t for t, _a, _n in branch if t in _W24_ACTIONS}
        if actions == {"-delete"} and any(t == "-type" and args == ("d",) and not neg for t, args, neg in before):
            continue  # `-type d ... -delete` removes only empty directories: no protected file
        return None, False
    if not acting:
        return None, False
    return pairs, not pairs


def _w24_name_selects(prot: str, name_pairs: list[tuple[bool, str]]) -> bool:
    """True when a `-name`/`-iname` pattern may match a component of a protected path: `-exec rm
    -rf {}` on a matched directory removes everything below it. A bash-only bracket form Python's
    `fnmatch` does not read (`[[:digit:]]`, a backslash escape) may match anything; `[^x]` is
    bash's `[!x]`."""
    parts = PurePosixPath(prot).parts
    for insens, pat in name_pairs:
        if "\\" in pat or "[:" in pat:
            return True
        pat = pat.replace("[^", "[!")
        for part in parts:
            if fnmatchcase(part.lower(), pat.lower()) if insens else fnmatchcase(part, pat):
                return True
    return False


def _w24_find_start_point_denial(
    root: Path, seg_cwd: Path, rest: list[str], protected: list[str], *, cwd_uncertain: bool = False,
    check_entry: Callable[[Path], str | None] | None = None,
) -> str | None:
    """Deny-only (debt-w24): a destructive `find` start point is compared against the policy's
    protected tracked files, with the wave's `-name`/`-iname` rule (`find . -name '*.pyc' -delete`
    stays allowed). `rest` is the argv after the `find` word; it decides against `protected`
    directly, because policy-only mode has no `allowed_paths` to enforce."""
    for starts, expr in _find_start_views(rest):
        denial = _w24_check_starts(root, seg_cwd, starts or ["."], expr, protected, cwd_uncertain, check_entry)
        if denial:
            return denial
    return None


def _unknown_cwd_find_hit(
    basename: str, operand: str, protected: list[str], names: list[tuple[bool, str]] | None,
) -> bool:
    if names and fnmatchcase(basename, os.path.normpath(operand)) and _w24_name_selects(basename, names):
        return True
    return relative_target_may_hit(operand, protected, checkout=basename) and (
        names is None or any(_w24_name_selects(path, names) for path in protected)
    )


def _w24_check_starts(
    root: Path, seg_cwd: Path, starts: list[str], expr: list[str], protected: list[str], cwd_uncertain: bool,
    check_entry: Callable[[Path], str | None] | None = None,
) -> str | None:
    name_pairs, cleared = _w24_find_name_pairs(expr)
    if cleared:
        return None  # every acting branch is `-type d ... -delete`: only empty directories go
    root_res = root.resolve()
    for operand in starts:
        if any(ch in operand for ch in _DYNAMIC_PATH_CHARS):
            # A start point that depends on a variable, `~` or a substitution is left open in
            # policy-only mode, exactly as main leaves `rm -rf "$X"`; a scope refuses it.
            continue
        if cwd_uncertain and not Path(operand).is_absolute() and (
            _unknown_cwd_find_hit(root_res.name, operand, protected, name_pairs)
        ):
            return _with_next(
                f"Blocked destructive `find` traversal on '{operand}' after dynamic cd/pushd/popd: it may "
                "start at a protected path (LCB policy protected_paths)",
                _NEXT_LITERAL_CD,
            )
        expanded = None
        if not re.search(r"\[[!^]?\]?[^][/]*\[:[a-zA-Z]+:\]", operand):
            # POSIX classes cannot be enumerated with Python's glob (main's scope lane refuses
            # them too); bash reads `[^x]` as `[!x]`, so both readings are expanded.
            expanded = _glob_expand_words(operand, seg_cwd)
            if expanded is not None and "[^" in operand:
                shell = _glob_expand_words(operand.replace("[^", "[!"), seg_cwd)
                expanded = None if shell is None else list(dict.fromkeys([*expanded, *shell]))
        if expanded is None or len(expanded) > _MAX_GLOB_EXPANSION:
            return _with_next(
                f"Blocked destructive `find` traversal on '{operand}': the guard cannot see all the "
                "paths it starts from (LCB policy protected_paths)",
                "run it on literal paths below the repository root.",
            )
        for word in expanded:
            if any(ch in word for ch in "*?[") and not _is_literal_existing_path(root, seg_cwd, word):
                continue  # a pattern that matched nothing deletes nothing
            abs_word = Path(word) if Path(word).is_absolute() else seg_cwd / word
            if (check_entry and not operand.endswith(("/", "/.")) and not word.endswith(("/", "/."))
                    and (name_pairs is None or _w24_name_selects(abs_word.name, name_pairs))):
                denial = check_entry(abs_word)
                if denial is not None:
                    return denial
            try:
                start_res = abs_word.resolve()
                covers_root = root_res.is_relative_to(start_res)
            except OSError:
                covers_root = False
            if covers_root:
                # find compares the spelling of the starting name. Resolving
                # "." or "docs/.." must not turn it into the repository basename.
                rel = "."
                if start_res == root_res:
                    spelling = word.rstrip("/").rsplit("/", 1)[-1]
                    between = [] if spelling in (".", "..") else [spelling]
                else:
                    between = [start_res.name, *root_res.relative_to(start_res).parts]
                if name_pairs is not None and _w24_name_selects("/".join(p for p in between if p), name_pairs):
                    return _with_next(
                        f"Blocked destructive `find` traversal on '{word}': its name filter may select "
                        "the repository itself (LCB policy protected_paths)",
                        "run it on literal paths below the repository root.",
                    )
            else:
                rel, err = _resolve_hook_target_rel(root, seg_cwd, word)
                if err is not None or rel is None:
                    continue  # outside the root (or a device): the policy protects nothing there
                rel = rel.rstrip("/") or "."
            below = [p for p in protected if p == rel or p.startswith(rel + "/") or rel == "."]
            if not below:
                continue
            hit = below[0] if name_pairs is None else next(
                (prot for prot in below if _w24_name_selects(prot, name_pairs)), None
            )
            if hit is not None:
                return _with_next(
                    f"Blocked destructive `find` traversal on '{word}': it may delete or change the protected "
                    f"file '{hit}' (LCB policy protected_paths)",
                    "run it on literal paths below the repository root, or exclude the protected "
                    "files with a `-name` filter.",
                )
    return None
