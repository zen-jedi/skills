"""Check positional inputs without interpolating values into shell source.

All invocations use the guard's projected argv. A child script belongs to
one Word occurrence. Its syntax is shared across directory, write-target
and read-only checks, while each decision uses the current directory.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import shell_tokens as shell

if TYPE_CHECKING:  # shell_guard imports this module; its types are needed only for annotations
    from .shell_guard import WriteCheck, _Budget

# GNU xargs/parallel long options that take a value and main's `_XARGS_VALUE_OPTS` lacks; used
# only as an ADDITIONAL reading of where the command word starts (extra readings only add checks).
_XARGS_GNU_VALUE_OPTS = frozenset({
    "--max-procs", "--max-args", "--max-chars", "--arg-file", "--delimiter", "--replace",
    "--max-load", "--jobs", "-j",
})


def quote_aware_segments(line: str, *, amp: bool = True) -> list[str]:
    return [seg for seg, _ in shell.segments(line, amp=amp)]


def background_segments(line: str) -> set[str]:
    return {seg for seg, background in shell.segments(line) if background}


_DYNAMIC_CHARS = "$`~\t\n'\" "


def _dynamic(word: str) -> bool:
    return any(ch in word for ch in _DYNAMIC_CHARS)


def _script_is_writing(script: str) -> bool:
    from .shell_guard import _command_is_read_only

    parsed = shell.program(script)
    # W20 also checked positional inputs of a combined stdout/stderr pipeline.
    return any(c.separator == "|&" for c in parsed.commands) or not _command_is_read_only(parsed)


def _words_are_write_targets(script: str) -> bool:
    """An unlocated write in ANY command may use the positional inputs."""
    from .shell_guard import _command_is_read_only, _extract_shell_write_targets

    for command in shell.program(script).commands:
        if command.separator == "|&":
            return True
        if _command_is_read_only(command):
            continue
        targets, _ = _extract_shell_write_targets(command)
        if not targets or any(any(ch in t for ch in "$`~") for t, _ in targets):
            return True
    return False


def shell_arguments(rest: list[str], *, read_stdin: bool = False) -> tuple[str | None, list[str] | None]:
    """Read shell options once per argv view. In the stdin view -s has no script-name slot.

    The legacy -c view remains conservative even for apparent options after --.
    An explicit -c before the end of options selects command text even with -s.
    """
    stdin = False
    skip_next = False
    for idx, arg in enumerate(rest):
        if skip_next:
            skip_next = False
            continue
        if arg in ("-o", "+o", "-O", "+O"):
            skip_next = idx + 1 < len(rest) and not rest[idx + 1].startswith("-")
            continue
        if read_stdin and arg in ("--", "-"):
            return None, rest[idx + 1:] if stdin else None
        if arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
            if "c" in arg[1:]:
                script = rest[idx + 1] if idx + 1 < len(rest) else ""
                return script, rest[idx + 2:]
            if read_stdin and "s" in arg[1:]:
                stdin = True
            continue
        if arg.startswith(("--", "+")):
            continue
        return None, rest[idx:] if stdin else None
    return None, [] if stdin else None


def mksh_tty_command(args: list[str]) -> tuple[str | None, list[str] | None]:
    """Locate the command and its actual positional words after mksh's terminal option.

    T and o consume the rest of the cluster or one detached value. A preceding
    c selects command mode, but the script comes after the remaining options.
    Keep the original word objects so a quoted argument stays data.
    """
    tty = command = False
    words = iter(args)
    for arg in words:
        if arg == "--":
            arg = next(words, None)
            break
        if arg in ("-", "+") or not arg.startswith(("-", "+")):
            break
        for i, flag in enumerate(arg[1:], 1):
            if flag in "To":
                tty |= flag == "T"
                if i == len(arg) - 1:
                    next(words, None)
                break
            if flag == "c" and arg.startswith("-"):
                command = True
    else:
        return None, None
    if tty and command and arg is not None:
        return arg, list(words)
    return None, None


def _trailing_words(tokens: list[str]) -> tuple[str | None, list[str] | None]:
    """(script, trailing words) of the `-c` invocation `tokens` runs, using main's own wrapper
    reader `_unwrap_command` at every level (busybox stripped as main does). (None, None) when
    `tokens` runs no shell with a `-c` script. The trailing words start at `$0` (the first word
    after the script)."""
    from .shell_guard import _SHELL_NAMES, _unwrap_command

    argv = tokens
    for _ in range(4):  # main's nesting cap
        if not argv:
            return None, None
        name = Path(argv[0]).name
        if name == "busybox":
            rest = argv[1:]
            while rest and Path(rest[0]).name == "busybox":
                rest = rest[1:]
            if not rest or rest[0].startswith("-") or rest[0] not in _SHELL_NAMES:
                return None, None  # an applet or a leading option: main's own paths cover it
            argv = ["sh", *rest[1:]]
            continue
        if name == "fish":
            for i, arg in enumerate(argv[1:], 1):
                if arg in ("-c", "--command") and i + 1 < len(argv):
                    return argv[i + 1], argv[i + 2:]
            return None, None
        if name in _SHELL_NAMES:
            script, words = shell_arguments(argv[1:])
            if name == "mksh" and script is None:
                return mksh_tty_command(argv[1:])
            return script, words
        inner_argv, inner_script = _unwrap_command(argv)
        if inner_script is not None:
            # A wrapper's split string (`env -S`) or `eval` words: read them as a command line.
            return None, None  # evaluated code is checked in its own source
        if inner_argv is None:
            return None, None
        argv = inner_argv
    return None, None


def creation_arguments(tokens: list[str], script: str) -> list[str]:
    """Positional slots for the very same script occurrence the guard is entering."""
    source, words = _trailing_words(tokens)
    if source is not script and tokens and Path(tokens[0]).name == "mksh":
        # With -cT the conservative reading also checks the tty word. Bind
        # the recovered script to its own slots, never to that earlier view.
        source, words = mksh_tty_command(tokens[1:])
    if source is not script or words is None:
        return []
    # Fish has no name slot. Keep its first argument at index one like stdin.
    return ["", *words] if Path(tokens[0]).name == "fish" else words


def creation_words(word: str, arguments: list[str]) -> list[str]:
    """Project whole parameter operands as data, never interpolate them into shell source."""
    if not arguments or (isinstance(word, shell.Word) and word.token and not word.dynamic):
        return [word]
    if word in ("$@", "${@}", "$*", "${*}"):
        return arguments[1:]
    slot = re.fullmatch(r"\$(?:([0-9])|\{([0-9]{1,8})\})", word)
    if slot:
        index = int(slot[1] or slot[2])
        if index < len(arguments):
            return [arguments[index]]
    return [word]


def _check_word(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    word: str,
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: _Budget,
    protected_files: list[str] | None,
    cwd_uncertain: bool,
    option: str,
) -> str | None:
    """Check one trailing word exactly as main checks a literal write operand: dynamic words
    deny, glob/brace words go through main's expansion (None or oversized denies, each expansion
    checked), and under an unknown cwd a relative word goes through `relative_target_may_hit`."""
    from .policy import relative_target_may_hit
    from .shell_guard import _budget_charge, _glob_expand_words

    if _dynamic(word):
        return _pos_reason(
            f"Blocked '{word}', a positional argument of a `{option}` script: it cannot be evaluated "
            "statically, and the script writes through a positional parameter"
        )
    charge = _budget_charge(work_budget, f"positional arguments of a {option} script")
    if charge is not None:
        return charge
    expanded = _glob_expand_words(word, seg_cwd, write_work=work_budget)
    if expanded is None:
        return _pos_reason(
            f"Blocked '{word}', a positional argument of a `{option}` script: the guard cannot see all "
            "the paths it expands to"
        )
    for target in expanded:
        if cwd_uncertain and not Path(target.strip("\"'")).is_absolute():
            if protected_files and relative_target_may_hit(target, protected_files, checkout=root.name):
                return _pos_reason(
                    f"Blocked write to '{target}', a positional argument of a `{option}` script, after "
                    "dynamic cd/pushd/popd: it may resolve to a protected path (LCB policy "
                    "protected_paths)"
                )
        denial = check_write(
            root, seg_cwd, scope, target, existing_nontest, allow_outside_tmp=True, policy=policy,
            content_write=True,
        )
        if denial is not None:
            return f"Blocked '{target}', a positional argument of a `{option}` script: {denial}"
    return None


def _pos_reason(reason: str) -> str:
    from .shell_guard import _with_next  # local: shell_guard imports this module

    return _with_next(
        reason,
        "substitute the argument literally in the script, or run it on a literal path below the "
        "repository root.",
    )


def positional_script_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: _Budget,
    protected_files: list[str] | None,
    cwd_uncertain: bool,
    *,
    stdin: tuple[shell.Word, list[str]] | None = None,
) -> str | None:
    """Check -c or -s positional inputs with the same cwd, work budget and write rules."""
    if scope is None and policy is None:
        return None
    script, words = stdin if stdin is not None else _trailing_words(tokens)
    if script is None or words is None or not words:
        return None
    if not _script_is_writing(script):
        return None
    if not _words_are_write_targets(script):
        return None
    # Redirects never enter argv. A quoted operator can be $0 like
    # any other word. Fish has no Bash-style name slot in its $argv.
    if stdin is None and scope is not None:
        refs = ("$0", "${0", "${!", "${@:", "${*:", "$argv", "${argv", "$@", "$*", "${@}", "${*}")
        if not any(ref in script for ref in refs):
            words = words[1:]
    if not words:
        return None
    uncertain = cwd_uncertain or _script_changes_dir(script)
    prot = protected_files
    if uncertain and prot is None and policy is not None:
        prot = work_budget.protected(root, policy)
    # Preserve W18's 12,000 repeated operands without merging quoted and
    # active patterns that happen to have the same cooked spelling.
    from .shell_guard import _write_pattern

    seen: set[tuple[str, str]] = set()
    for word in words:
        key = (word, _write_pattern(word))
        if key in seen:
            continue
        seen.add(key)
        denial = _check_word(
            root, seg_cwd, scope, policy, word, existing_nontest, check_write, work_budget, prot,
            uncertain, "-s" if stdin is not None else "-c",
        )
        if denial is not None:
            return denial
    return None


_DIR_CHANGE_CMDS = ("cd", "pushd", "popd")
_DIR_CHANGE_PREFIXES = ("builtin", "command")
# Tokens after which a word is at command position in a token list (`&` included: a single `&`
# separates commands exactly as `;` does).
_SEGMENT_STARTERS = (";", "&&", "||", "|", "&", "do", "then", "else", "{", "}", "(")


def is_dir_change_at(toks: list[str], i: int) -> bool:
    """`toks[i]` is `cd`/`pushd`/`popd` run as a command: at command position, or after any chain
    of `builtin`/`command` prefixes and their options (`command -p cd`, `builtin command cd`)
    that itself starts at command position."""
    if toks[i] not in _DIR_CHANGE_CMDS:
        return False
    j = i - 1
    while j >= 0 and (toks[j] in _DIR_CHANGE_PREFIXES or (toks[j].startswith("-") and j > 0)):
        j -= 1
    if j < i - 1 and toks[j + 1] not in _DIR_CHANGE_PREFIXES:
        return False  # an option word with no prefix before it (`ls -l cd`)
    return j < 0 or toks[j] in _SEGMENT_STARTERS


def _script_changes_dir(script: str) -> bool:
    """The script itself runs `cd`/`pushd`/`popd` (bare, or after `builtin`/`command` prefixes at
    command position), so its arguments resolve from an unknown directory (`cd . && dd of="$1"`
    keeps the cwd, but the guard cannot prove which `cd` runs)."""
    return any(
        is_dir_change_at(command.argv, i)
        for command in shell.program(script).commands for i in range(len(command.argv))
    )


def _xargs_wrapper_denial(tokens: list[str], index: int, work: _Budget) -> str | None:
    """Follow the input command through applets and split strings as argv.

    This scope-only view supplements the old checks on the original command.
    One env invocation can split its options repeatedly before it runs a program.
    """
    from .shell_guard import (
        _PREFIX_CMDS,
        _XARGS_VALUE_OPTS,
        _XARGS_WRITERS,
        _env_split_argv,
        _read_wrapper_options,
        _unwrap_command,
    )
    from .wrapper_writes import _charge_line

    parallel = Path(tokens[0]).name == "parallel"
    argv = tokens[index + 1:]
    if parallel and ":::" in argv:
        argv = argv[:argv.index(":::")]
    replacement = "{}" if parallel else None
    options = iter(tokens[1:index + 1])
    for option in options:
        if option in _XARGS_VALUE_OPTS:
            value = next(options, None)
            if option == "-I":
                replacement = value

    depth = splits = 0
    while argv:
        # GNU xargs replaces arguments, not the initial executable name.
        if (depth or parallel) and replacement and replacement in argv[0]:
            return _pos_reason("Blocked an input-dependent command under xargs/parallel")
        if splits and argv[0].startswith("#"):
            return _pos_reason("Blocked an ambiguous env -S comment at the command position")
        name = Path(argv[0]).name
        if name != "busybox" and name not in _PREFIX_CMDS:
            if depth:
                script, _ = _trailing_words(argv)
                if name in _XARGS_WRITERS or (script is not None and _script_is_writing(script)):
                    return _pos_reason(f"Blocked xargs/parallel running {name} on unknown input paths")
            return None
        if depth == 4:
            return _pos_reason("Blocked deeply nested xargs/parallel wrappers")
        if name == "busybox":
            argv = argv[1:]
        elif name == "env":
            options_read = _read_wrapper_options(argv)
            if options_read is None:
                return _pos_reason("Blocked unreadable env options under xargs/parallel")
            _, split, _, inner = options_read
            if split is not None:
                if splits == 4:
                    return _pos_reason("Blocked too many env -S splits under xargs/parallel")
                expanded = _env_split_argv(split)
                if isinstance(expanded, str):
                    return expanded
                argv = ["env", *expanded]
                if charge := _charge_line(work, shell.from_argv(argv), "xargs/parallel env -S"):
                    return charge
                splits += 1
                continue
            # env accepts names that are not shell identifiers, including after --.
            start = 1 + inner
            while start < len(argv) and "=" in argv[start]:
                start += 1
            argv = argv[start:]
        else:
            inner_argv, _ = _unwrap_command(argv)
            argv = inner_argv or []
        depth += 1
    if splits:
        return _pos_reason("Blocked xargs/parallel env -S with no fixed command")
    return None


def positional_xargs_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: _Budget,
    protected_files: list[str] | None,
    cwd_uncertain: bool,
) -> str | None:
    """Deny-only addition (debt-w18) for `xargs`/`parallel` running a shell `-c` script: the
    script's positional arguments come from stdin (or the `:::` list), so a writing script is
    denied — the arguments cannot be evaluated. Uses main's own xargs option walk to find the
    command word, so `--max-procs 2`, `--replace`, `-t` and `:::` are read as main reads them."""
    if scope is None and policy is None:
        return None
    if not tokens or Path(tokens[0]).name not in ("xargs", "parallel"):
        return None
    from .shell_guard import _xargs_command_word_index

    rest = tokens[1:]
    readings = [_xargs_command_word_index(rest)]
    if scope is not None and (denial := _xargs_wrapper_denial(tokens, readings[0], work_budget)):
        return denial
    # GNU long value options main's walk does not know (`--max-procs 2`, `--replace {}`): an
    # additional reading that skips their values too — extra readings only add checks.
    gnu_idx: int | None = None
    skip = False
    for i, arg in enumerate(rest):
        if skip:
            skip = False
            continue
        if arg.split("=", 1)[0] in _XARGS_GNU_VALUE_OPTS:
            if "=" not in arg:
                skip = True
            continue
        if arg.startswith("-"):
            continue
        gnu_idx = i
        break
    if gnu_idx is not None and gnu_idx not in readings:
        readings.append(gnu_idx)
    for idx in readings:
        if idx >= len(rest):
            continue
        argv = rest[idx:]
        # parallel's `:::` list ends the command words; the words before it run per item.
        if ":::" in argv:
            argv = argv[: argv.index(":::")]
        script, _words = _trailing_words(argv)
        if script is None or not _script_is_writing(script):
            continue
        return _pos_reason(
            f"Blocked the arguments of a `-c` script ('{script[:60]}') run under "
            f"'{Path(tokens[0]).name}': they come from stdin or the tool's item list and cannot "
            "be evaluated, and the script writes through a positional parameter"
        )
    return None


def positional_find_exec_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: _Budget,
    protected_files: list[str] | None,
    cwd_uncertain: bool,
) -> str | None:
    """Deny-only addition (debt-w18) for `find -exec/-execdir/-ok/-okdir <shell> -c '<script>'`:
    the script's positional arguments are the found paths, so a writing script is denied — the
    arguments cannot be evaluated. Uses main's `_FIND_EXEC_ACTIONS` spellings and its payload
    boundary (`;`/`+`)."""
    if scope is None and policy is None:
        return None
    if not tokens or Path(tokens[0]).name != "find":
        return None
    from .shell_guard import _FIND_EXEC_ACTIONS

    rest = tokens[1:]
    for idx, arg in enumerate(rest):
        if arg not in _FIND_EXEC_ACTIONS:
            continue
        end = len(rest)
        for j in range(idx + 1, len(rest)):
            if rest[j] in (";", "+", "\\"):
                end = j
                break
        payload = rest[idx + 1 : end]
        script, _words = _trailing_words(payload)
        if script is None or not _script_is_writing(script):
            continue
        return _pos_reason(
            f"Blocked the arguments of a `-c` script ('{script[:60]}') run by find: they are the "
            "found paths and cannot be evaluated, and the script writes through a positional "
            "parameter"
        )
    return None
