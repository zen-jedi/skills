"""Substitution of a shell `-c` script's positional parameters (debt-w18).

A shell invoked as `<shell> -c '<script>' name arg1 arg2 ...` runs the script with `$0` set to
`name` and `$1..$N` set to the words after it. The guard's script checks see only the script
text, so a positional parameter in a write position (`rm "$1"`) hid the real target. This module
substitutes the argv words into the script before it is checked, or refuses the command when the
value a positional stands for cannot be determined statically.

The public entry points:

- `positional_c_script(tokens)` — the (script, argv) pair of a shell `-c` invocation in a token
  list, reading bash's option words exactly as `_shell_option_denial` does.
- `positional_script_denial(...)` — the deny-only addition: substitute, then re-check the script
  through the caller's checker; an unresolvable positional in a write position refuses the line.
- `positional_find_exec_denial(...)` — the same for `find -exec <shell> -c '<script>' ...`,
  whose positionals are find-supplied and therefore always unresolvable.

Everything here is additive: a script with no positional-parameter syntax returns None before any
substitution, and a resolved script is only checked in addition to the caller's own checks.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .shell_guard import WriteCheck



# Every spelling a positional parameter can take in a shell script. `$10` is `${1}0` in bash (a
# multi-digit number is read digit by digit outside `${...}`), so `$N` outside braces matches a
# single digit only; `${N}` (any number of digits) is the braced form. `$@`/`$*` and their braced
# forms are the all-arguments spellings; `$#` is the count.
_POS_RE = re.compile(r"\$(?:(?P<digit>[0-9])|(?P<star>@|\*)|(?P<hash>#)|\{(?P<braced>[0-9]+|@|\*)\})")
# `${...}` with anything but a plain number, `@` or `*` inside: an expansion with an operator
# (`${1:-x}`, `${1#pat}`, `${@:2}`, `${1/x/y}`) whose value the guard cannot compute.
_BRACED_OP_RE = re.compile(r"\$\{[^}]*[^0-9@*}][^}]*\}")
# A script that re-binds the positional parameters: `shift`, `set --`/`set -`/`set x`, `getopts`,
# or a `for` loop over the positionals (`for f; do`, `for f do`). After any of these, `$1` is not
# the argv word, so every positional in the script is unresolvable.
_REBIND_RE = re.compile(r"(?:^|[;&|\s])(?:shift\b|set\s+(?:--|-|\S)|getopts\b)|\bfor\s+\w+\s*(?:;|\bdo\b)")
# A function definition: positionals inside the body refer to the function's arguments.
_FUNC_DEF_RE = re.compile(r"\bfunction\s+[\w.-]+\s*\(|\b[\w.-]+\s*\(\s*\)\s*\{")
# Words that end a find payload.
_FIND_END = (";", "+", "\\;")
# Characters the shell would re-parse in an unquoted word: whitespace, glob, quotes, expansions.
_UNQUOTED_BAD = " \t\n*?[]\"'`$\\;&|<>(){}~#!"

_SHELL_NAMES = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "hush"})
_SCRIPT_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")
# Shell keywords that can start a segment without being the command (`do rm x`, `then rm x`).
_LEADING_KEYWORDS = frozenset({"do", "then", "else", "!", "{", "}", "if", "fi", "in"})


def script_has_positionals(script: str) -> bool:
    """True when the script mentions any positional-parameter syntax at all."""
    return _POS_RE.search(script) is not None or _BRACED_OP_RE.search(script) is not None


def script_rebinds_positionals(script: str) -> bool:
    """True when the script changes or re-binds the positionals (`shift`, `set --`, `getopts`,
    `for f; do`), so `$1` is no longer an argv word."""
    return _REBIND_RE.search(script) is not None


def _in_function_body(script: str, pos: int) -> bool:
    """True when `script[pos]` sits inside a function definition's body."""
    for match in _FUNC_DEF_RE.finditer(script):
        open_pos = script.find("{", match.start())
        if open_pos == -1:
            continue
        close = script.find("\n}", open_pos)
        close = len(script) if close == -1 else close + 1
        if open_pos <= pos <= close:
            return True
    return False


def _quoted_form(word: str) -> str:
    """The word as one single-quoted shell word, with embedded quotes closed and reopened."""
    return "'" + word.replace("'", "'\\''") + "'"


def _unquoted_ok(word: str) -> bool:
    """True when the word can stand unquoted in a script: no whitespace, glob, quote or other
    character the shell would re-parse."""
    return not any(ch in word for ch in _UNQUOTED_BAD)


def _occurrence_is_quoted(script: str, start: int) -> bool:
    """True when the occurrence at `script[start:]` sits inside double quotes in `script`."""
    in_single = False
    in_double = False
    for i in range(start):
        ch = script[i]
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
    return in_double


def _substitute(script: str, argv: list[str]) -> tuple[str | None, str | None]:
    """Substitute the positionals of `script` from `argv` (the words after the script, `$0` first).

    Returns (substituted, None) when every positional resolves: a quoted occurrence (`"$1"`)
    becomes exactly one single-quoted word with the argument's literal value, so the checker sees
    that literal and never re-parses it as shell syntax; an unquoted occurrence of a plain word
    substitutes as is. Returns (None, token) when an occurrence is unresolvable: a value with
    characters the shell would split or glob, or a missing argument (bash gives the empty string,
    which the caller refuses only in a write position). `$#` substitutes as the argument count.
    """
    out: list[str] = []
    last = 0
    for match in _POS_RE.finditer(script):
        token = match.group(0)
        quoted = _occurrence_is_quoted(script, match.start())
        if match.group("digit") is not None:
            # `$10` reads as `${1}0`: a single digit, the rest of the digits are literal text.
            # The spelling is ambiguous to any reader (bash means ${1}0, a human may read ${10}),
            # so a multi-digit occurrence is unresolvable and refuses a write position.
            index = int(match.group("digit"))
            end = match.end()
            trailing = ""
            if end < len(script) and script[end].isdigit():
                return None, match.group(0) + script[end]
            word = argv[index] if 0 <= index < len(argv) else None
            if word is None:
                return None, token
            if quoted or _unquoted_ok(word):
                out.append(script[last : match.start()])
                out.append(_quoted_form(word + trailing) if quoted else word + trailing)
                last = end
                continue
            return None, token
        if match.group("hash") is not None:
            out.append(script[last : match.start()])
            out.append(_quoted_form(str(len(argv) - 1)) if quoted else str(len(argv) - 1))
            last = match.end()
            continue
        if match.group("braced") is not None and match.group("braced") not in ("@", "*"):
            index = int(match.group("braced"))
            word = argv[index] if 0 <= index < len(argv) else None
            if word is None:
                return None, token
            if quoted or _unquoted_ok(word):
                out.append(script[last : match.start()])
                out.append(_quoted_form(word) if quoted else word)
                last = match.end()
                continue
            return None, token
        # `$@`/`$*` (bare or braced): every argv word after `$0`.
        words = argv[1:]
        if not words:
            out.append(script[last : match.start()])
            out.append("''" if quoted else "")
            last = match.end()
            continue
        if quoted:
            out.append(script[last : match.start()])
            out.append(" ".join(_quoted_form(w) for w in words))
            last = match.end()
            continue
        if all(_unquoted_ok(w) for w in words):
            out.append(script[last : match.start()])
            out.append(" ".join(words))
            last = match.end()
            continue
        return None, token
    out.append(script[last:])
    return "".join(out), None


def positional_c_script(tokens: list[str]) -> tuple[str | None, list[str] | None]:
    """(script, argv) of a shell `-c` invocation in `tokens`, or (None, None).

    Reads bash's option words exactly as `_shell_option_denial` does: option clusters before the
    script, `o`/`O` taking the next word as their value, the first non-option word after `-c` as
    the script, and every word after it as the script's argv (`$0` first). A leading long or `+`
    option word is left to the debt-w15 denial; a script word that starts with `-`/`+` likewise.
    """
    if not tokens:
        return None, None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if name == "busybox":
        while rest and rest[0] == "busybox":
            rest = rest[1:]
        if not rest or rest[0].startswith("-") or rest[0] not in _SHELL_NAMES:
            return None, None
        rest = rest[1:]
    elif name not in _SHELL_NAMES:
        return None, None
    skip_next = False
    seen_c = False
    script: str | None = None
    script_idx = -1
    for idx, arg in enumerate(rest):
        if skip_next:
            skip_next = False
            continue
        if arg in ("-o", "+o", "-O", "+O"):
            if idx + 1 < len(rest) and not rest[idx + 1].startswith("-"):
                skip_next = True
            continue
        if arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
            if "c" in arg[1:]:
                seen_c = True
                nxt = rest[idx + 1] if idx + 1 < len(rest) else ""
                if script is None and not nxt.startswith("-") and not nxt.startswith("+"):
                    script = nxt
                    script_idx = idx + 1
            continue
        if arg.startswith("--"):
            continue
        if seen_c and script is not None:
            # argv[0] is $0: the first word after the script word, which is rest[idx-1] when the
            # script was read from an option cluster's next word, else the word before `arg`.
            return script, rest[script_idx + 1 :]
        if seen_c and script is None:
            script = arg
            script_idx = idx
            continue
        return None, None  # a script file or a leading non-option word: not a -c invocation
    if script is not None and seen_c:
        return script, []
    return None, None


def _write_positions(script: str) -> list[tuple[str, str]]:
    """The (verb, target) pairs of the write or delete positions in `script`, read with main's own
    write-target extraction: every segment of the script, each target it names."""
    from .shell_guard import _extract_shell_write_targets  # local: shell_guard imports this module

    out: list[tuple[str, str]] = []
    for seg in (s.strip() for s in _SCRIPT_SPLIT_RE.split(script) if s.strip()):
        # Strip leading shell keywords (`do`, `then`, ...) so `for f; do rm "$f"; done` exposes the
        # `rm` the way a plain `rm "$f"` segment does; main's own extraction stops at the keyword.
        words = seg.split()
        while words and words[0] in _LEADING_KEYWORDS:
            words = words[1:]
        seg = " ".join(words)
        if not seg:
            continue
        targets, _mutating = _extract_shell_write_targets(seg)
        cmd = words[0] if words else ""
        out.extend((cmd, target) for target, _content in targets)
    return out


# Any `$name` in a write target: a positional, a loop variable bound from the positionals
# (`for f; do rm "$f"; done`), or an expansion the guard cannot resolve.
_ANY_VAR_RE = re.compile(r"\$[\w{@*#]")


def _unresolved_denial(cause: str, script: str) -> str | None:
    """The refusal for an unresolvable positional that reaches a write position, or None when no
    write position mentions a positional (today's answer stands)."""
    from .shell_guard import _with_next  # local: shell_guard imports this module

    for verb, target in _write_positions(script):
        if _ANY_VAR_RE.search(target):
            return _with_next(
                f"Blocked `{verb}` on '{target}': the command uses {cause} in a `-c` script, so the "
                "guard cannot see the path it changes",
                "substitute the argument literally in the script, or run it on a literal path below "
                "the repository root.",
            )
    return None


def positional_script_denial(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
    recurse: Callable[..., str | None],
) -> str | None:
    """Deny-only addition (debt-w18) for a shell `-c` script that mentions a positional parameter.

    The script's positionals are substituted from the words after it and the substituted script is
    checked again through `recurse` (the caller's own script checker), so the substituted targets
    go through exactly the checks a literal script goes through. A positional the guard cannot
    resolve — a value the shell would split or glob, a missing argument, an expansion with an
    operator (`${1:-x}`), a script that re-binds the positionals (`shift`, `set --`, `getopts`,
    `for f; do`), a positional inside a function body, or argv words that come from xargs or find —
    refuses the line when it reaches a write position; otherwise today's answer stands. Without a
    policy or a scope, main's result stands.
    """
    if scope is None and policy is None:
        return None
    script, argv = positional_c_script(tokens)
    if script is None or argv is None:
        return None
    if script_rebinds_positionals(script):
        # A script that re-binds the positionals (`shift`, `set --`, `for f; do rm "$f"`) feeds
        # them into its variables, so any variable in a write position is unresolvable — even
        # when no `$1` spelling appears (the loop variable holds the positionals).
        return _unresolved_denial("a positional parameter the guard cannot resolve", script)
    if not script_has_positionals(script):
        return None
    if _BRACED_OP_RE.search(script):
        return _unresolved_denial("a positional parameter the guard cannot resolve", script)
    for match in _POS_RE.finditer(script):
        if _in_function_body(script, match.start()):
            return _unresolved_denial("a positional parameter inside a function body", script)
    substituted, cause = _substitute(script, argv)
    if substituted is None:
        return _unresolved_denial(f"positional parameter {cause} the guard cannot resolve", script)
    if substituted == script:
        return None
    return recurse(
        root, cur_cwd, scope, policy, substituted, existing_nontest, check_write, _depth, work_budget
    )


def positional_xargs_denial(
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
) -> str | None:
    """Deny-only addition (debt-w18) for `xargs`/`parallel` running a shell `-c` script: the
    script's positionals come from stdin (unknown statically), so any positional in a write
    position refuses the line."""
    if scope is None and policy is None:
        return None
    if not tokens or Path(tokens[0]).name not in ("xargs", "parallel"):
        return None
    rest = tokens[1:]
    # Skip xargs's own options (the same value options the deep check knows) to the command word.
    idx = 0
    skip = False
    for i, arg in enumerate(rest):
        if skip:
            skip = False
            continue
        if arg in ("-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a"):
            skip = True
            continue
        if arg.startswith("-"):
            continue
        idx = i
        break
    else:
        return None
    argv = rest[idx:]
    script, _argv = positional_c_script(argv)
    if script is None or not script_has_positionals(script):
        return None
    return _unresolved_denial("an xargs-supplied positional parameter the guard cannot resolve", script)


def positional_line_denial(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    cmd_line: str,
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
    recurse: Callable[..., str | None],
) -> str | None:
    """Deny-only addition (debt-w18) run once per command line: the segment split is quote-blind
    (it cuts a `-c` script at a `;` inside quotes), so the per-segment view can miss the script's
    positionals. This re-splits the WHOLE line with shlex, which understands the quotes, and runs
    the same positional check on the true token list."""
    if scope is None and policy is None:
        return None
    try:
        tokens = shlex.split(cmd_line)
    except ValueError:
        return None
    return positional_script_denial(
        root, cur_cwd, scope, policy, tokens, existing_nontest, check_write, _depth, work_budget, recurse
    )


def positional_find_exec_denial(
    root: Path,
    cur_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    _depth: int,
    work_budget: list[int],
    recurse: Callable[..., str | None],
) -> str | None:
    """Deny-only addition (debt-w18) for `find ... -exec <shell> -c '<script>' ...`: the script's
    positionals are find-supplied (the selected paths), so any positional in a write position
    refuses the line; a script with no positionals keeps today's answer."""
    if scope is None and policy is None:
        return None
    if not tokens or Path(tokens[0]).name != "find":
        return None
    rest = tokens[1:]
    for idx, arg in enumerate(rest):
        if arg not in ("-exec", "-execdir", "-ok", "-okdir"):
            continue
        end = len(rest)
        for j in range(idx + 1, len(rest)):
            if rest[j] in _FIND_END:
                end = j
                break
        payload = rest[idx + 1 : end]
        if not payload:
            continue
        script, _argv = positional_c_script(payload)
        if script is None or not script_has_positionals(script):
            # The segment split can mangle the payload's quoting (`\;` ends the segment with a
            # lone backslash, so the token list loses the quotes and the script word is cut in
            # half); re-join the words and re-split them, which restores the script word.
            joined = " ".join(payload)
            try:
                re_tokens = shlex.split(joined.rstrip("\\"))
            except ValueError:
                re_tokens = None
            if re_tokens is not None:
                script, _argv = positional_c_script(re_tokens)
            if script is None or not script_has_positionals(script):
                continue
        denial = _unresolved_denial("a find-supplied positional parameter the guard cannot resolve", script)
        if denial is not None:
            return denial
    return None
