"""debt-w18 (review round 1): check a shell `-c` script's trailing arguments as write targets.

A shell invoked as `<shell> -c '<script>' name arg1 ...` runs the script with `$0` = `name` and
`$1..$N` = the words after it, so `bash -c 'rm "$1"' x migrations/001.sql` deletes the migration
while every guard check saw only `rm "$1"` — a dynamic operand policy-only mode ignored. The first
draft substituted the words into the script text; the review showed that rewriting the text opens
quotes of its own (a single quote injected inside a double-quoted word, `rm "./$1"`, `rm "$1"/001.sql`,
`rm "$@"` with several words, a backslash-escaped quote, a nested `bash -c`). This round checks the
arguments instead of rewriting the script: when the script text contains positional syntax
anywhere (`$[0-9@*#]`, `${[0-9@*#]`, `$argv`) and contains a write (main's own write-target
extraction, a removal/copy verb anywhere in the script, or a redirect), every trailing word is
checked as a write target with main's own write check, resolved against the segment's own cwd, and
a word that is an ancestor directory of a protected pattern or of `.lcb`, or that escapes the
repository, is denied too. Arguments the guard cannot evaluate — xargs- or find-supplied words, or
a word holding `$`, a backtick or `~` — deny when the script has positional syntax and a write.
A script with no positional syntax, or with no write, keeps today's answer byte-for-byte.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # shell_guard imports this module; its types are needed only for annotations
    from .shell_guard import WriteCheck

# Positional syntax anywhere in the script text, quoting context ignored (an over-approximation is
# fine: this only gates whether the trailing words are checked). `$argv` is fish's spelling.
_POS_ANYWHERE_RE = re.compile(r"\$[0-9@*#]|\$\{[0-9@*#]|\$argv\b")

# A word the guard cannot evaluate statically: shell syntax that expands at run time.
_DYNAMIC_WORD_RE = re.compile(r"[$`~]")

# Split a script into parts at shell separators, quote-blind but conservative: a part that holds a
# write verb is enough, and quotes never hide a verb from this split (the verb is a bare word).
_SCRIPT_PARTS_RE = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")

# Words that begin a compound statement and may precede a command inside one part.
_LEADING_WORDS_RE = re.compile(r"^(?:[{}]\s+|!\s+|then\s+|else\s+|elif\s+.*?\s+|do\s+|in\s+)+")

# A write verb anywhere in a script part (main's extractor checks only the first token, so
# `nice rm $1`, `f() { rm "$1"; }` and `for f in "$@"; do rm "$f"` need this scan).
_WRITE_VERB_RE = re.compile(
    r"(?:^|[\s;&|({'\"])(?:rm|rmdir|shred|trash|trash-put|unlink|mv|cp|install|rsync|tee)(?=$|[\s;&|)}'\"])"
)

# A redirect to a file, or a pipe into a writer.
_REDIRECT_RE = re.compile(r"(?:^|[\s;&|)])(?:>>?|2>>?)\s*\S|\|\s*(?:tee|cp|mv|rm)\b")

# Shell long options that take a value (the same reading `_shell_option_denial` uses).
_SHELL_LONG_VALUE = {"--init-file", "--rcfile", "-D", "-o"}

# Value options of the wrapper commands `_PREFIX_CMDS` knows (mirrored so this module can unwrap
# them without importing shell_guard's private dict at module load).
_WRAPPER_VALUE_OPTS: dict[str, frozenset[str]] = {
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
_WRAPPERS = frozenset(_WRAPPER_VALUE_OPTS)
_SHELL_NAMES = frozenset({
    "bash", "sh", "dash", "zsh", "ksh", "ksh93", "mksh", "busybox", "fish", "csh", "tcsh",
    "ash", "bsh", "lksh", "pdksh", "yash",
})


def quote_aware_segments(line: str) -> list[str]:
    """Split a command line at shell separators (`;`, `&&`, `||`, `|`, newline) OUTSIDE quotes,
    unlike main's quote-blind regex split, which cuts a `-c` script at a `;` inside quotes. A
    backslash outside quotes escapes the next character (`find -exec ... backslash-semicolon`)."""
    segments: list[str] = []
    cur: list[str] = []
    in_single = in_double = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and not in_single:
            cur.append(ch)
            if i + 1 < n:
                cur.append(line[i + 1])
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            two = line[i : i + 2]
            if ch in (";", "|", "\n") or two in ("&&", "||"):
                segments.append("".join(cur))
                cur = []
                i += 2 if two in ("&&", "||") else 1
                continue
        cur.append(ch)
        i += 1
    segments.append("".join(cur))
    return [s.strip() for s in segments if s.strip()]


def _tokens(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def positional_c_script(tokens: list[str]) -> tuple[str | None, list[str] | None]:
    """(script, trailing words) of a shell `-c` invocation in `tokens`, unwrapping wrappers
    (`env`, `nice`, `timeout`, ...) and `busybox sh` first. (None, None) when `tokens` runs no
    shell with a `-c` script. The trailing words start at `$0` (the first word after the script)."""
    argv = tokens
    while argv and "=" in argv[0] and argv[0].split("=", 1)[0].isidentifier():
        argv = argv[1:]  # a leading environment assignment (X=1 bash -c ...)
    for _ in range(4):
        if not argv:
            return None, None
        name = Path(argv[0]).name
        if name in _SHELL_NAMES:
            rest = argv[1:]
            if name == "busybox" and rest and Path(rest[0]).name in _SHELL_NAMES:
                rest = rest[1:]
            script_idx = None
            for idx, arg in enumerate(rest):
                if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
                    script_idx = idx + 1
                    break
                if arg.startswith("--") and arg in ("--clash", "--posix", "--restricted", "--stdin"):
                    continue
                if arg.startswith("--") and arg.split("=", 1)[0] in _SHELL_LONG_VALUE:
                    if "=" not in arg:
                        idx += 1
                    continue
                if not arg.startswith("-") and not arg.startswith("+"):
                    break  # a script file: its contents are not visible
            if script_idx is None:
                return None, None
            script = rest[script_idx] if script_idx < len(rest) else ""
            return script, rest[script_idx + 1 :]
        if name == "eval":
            return None, None
        value_opts = _WRAPPER_VALUE_OPTS.get(name)
        if value_opts is None:
            return None, None
        rest = argv[1:]
        idx = 0
        while idx < len(rest):
            arg = rest[idx]
            if name == "env" and arg in ("-S", "--split-string") and idx + 1 < len(rest):
                return _split_string_script(rest[idx + 1 :])
            if arg.startswith("--split-string="):
                return _split_string_script([arg.split("=", 1)[1], *rest[idx + 1 :]])
            if arg in value_opts or (arg.startswith("-") and arg not in value_opts):
                if arg in value_opts:
                    idx += 2
                else:
                    idx += 1
                continue
            if name == "env" and "=" in arg and arg.split("=", 1)[0].isidentifier():
                idx += 1
                continue
            break
        inner = rest[idx:]
        if name == "timeout" and inner:
            inner = inner[1:]  # the duration
        if not inner:
            return None, None
        argv = inner
    return None, None


def _split_string_script(words: list[str]) -> tuple[str | None, list[str] | None]:
    """`env -S` runs the joined words as a shell command line; read its `-c` script the same way."""
    line = " ".join(words)
    return positional_c_script(_tokens(line))


# A `for` loop whose word list is the positionals: `for f; do ...` (no `in`), `for f in "$@"`.
_FOR_POSITIONALS_RE = re.compile(
    r"\bfor\s+\w+(\s*;|\s+in\s+(?:\"\$@\"|\$@|\"\$\*\"|\$\*|\$\{\d+\}))", re.DOTALL
)


def script_has_positionals(script: str) -> bool:
    """The script text contains positional syntax anywhere (quoting context ignored): `$N`/`$@`/
    `$*`/`$#`/`${N}`, fish's `$argv`, or a `for` loop whose word list is the positionals
    (`for f; do rm "$f"`, `for f in "$@"`) — the loop variable then holds them."""
    return bool(_POS_ANYWHERE_RE.search(script) or _FOR_POSITIONALS_RE.search(script))


def script_has_write(script: str) -> bool:
    """The script contains a write: main's own write-target extraction finds a target or reports a
    mutating command, a removal/copy verb appears anywhere in it, or it redirects to a file."""
    from .shell_guard import _extract_shell_write_targets  # local: shell_guard imports this module

    targets, is_mutating = _extract_shell_write_targets(script)
    if targets or is_mutating:
        return True
    for part in _SCRIPT_PARTS_RE.split(script):
        part = _LEADING_WORDS_RE.sub("", part.strip())
        if not part:
            continue
        if _WRITE_VERB_RE.search(part) or _REDIRECT_RE.search(part):
            return True
    return False


def _word_is_dynamic(word: str) -> bool:
    """A word the guard cannot check as one literal path: shell syntax that expands at run time
    (`$`, backtick, `~`), or whitespace/quote characters (the shell may split the word, or it may
    break the script's own quoting, as `rm \"$1\"` with a spaced argument shows)."""
    if _DYNAMIC_WORD_RE.search(word):
        return True
    return any(ch in word for ch in " \t\n'\"")


def _ancestor_denial(root: Path, seg_cwd: Path, word: str, protected: list[str]) -> str | None:
    """Deny when `word` is an ancestor directory of a protected pattern or of `.lcb`, or escapes
    the repository root (`rm "$1"/001.sql` x `migrations` writes below the word)."""
    cleaned = word.strip("\"'")
    if not cleaned or cleaned.startswith("-"):
        return None
    cand = Path(cleaned)
    if not cand.is_absolute():
        cand = seg_cwd / cand
    try:
        resolved = cand.resolve(strict=False)
    except OSError:
        return _with_next_pos(
            f"Blocked '{word}' (a positional argument of a -c script): the guard cannot resolve it", root
        )
    if not resolved.is_relative_to(root.resolve()):
        return _with_next_pos(
            f"Blocked '{word}' (a positional argument of a -c script): it escapes the repository root", root
        )
    rel = resolved.relative_to(root.resolve())
    rel_pos = rel.as_posix() if str(rel) != "." else ""
    for pattern in protected:
        pat = pattern.rstrip("*").rstrip("/")
        if not pat:
            continue
        if pat == rel_pos or rel_pos.startswith(pat + "/") or pat.startswith(rel_pos + "/") or (
            rel_pos == "" and pat.startswith(".")
        ):
            return _with_next_pos(
                f"Blocked '{word}' (a positional argument of a -c script): it is an ancestor of the "
                f"protected path '{pattern}'",
                root,
            )
    return None


def _with_next_pos(reason: str, root: Path) -> str:
    from .shell_guard import _with_next  # local: shell_guard imports this module

    return _with_next(reason, "substitute the argument literally in the script, or run it on a literal path below the repository root.")


def positional_script_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
) -> str | None:
    """Deny-only addition (debt-w18): check a `-c` script's trailing words as write targets.

    Runs wherever main recognises a shell `-c` invocation, with that segment's own cwd, so
    wrappers (`env bash -c`, `nice bash -c`), `X=1` prefixes and `&&` chains are covered exactly
    as main covers the script itself. Returns a denial or None; a script with no positional
    syntax, or with no write, keeps today's answer."""
    if scope is None and policy is None:
        return None
    script, words = positional_c_script(tokens)
    if script is None or words is None:
        return None
    if not script_has_positionals(script) or not script_has_write(script):
        return None
    protected = _protected_patterns(policy)
    for word in words:
        if _word_is_dynamic(word):
            return _with_next_pos(
                f"Blocked the arguments of a `-c` script ('{script[:60]}'): '{word}' cannot be "
                "evaluated statically, and the script writes through a positional parameter",
                root,
            )
        denial = check_write(
            root, seg_cwd, scope, word, existing_nontest, allow_outside_tmp=True, policy=policy,
            content_write=True,
        )
        if denial is not None:
            # Main's own refusal already names the argument (the path); say it came from a -c
            # script's positional words, so the two causes stay distinguishable.
            return f"Blocked '{word}', a positional argument of a `-c` script: {denial}"
        anc = _ancestor_denial(root, seg_cwd, word, protected)
        if anc is not None:
            return anc
    return None


def _protected_patterns(policy: dict[str, Any] | None) -> list[str]:
    if not policy:
        return []
    return [str(p) for p in policy.get("protected_paths", [])]


def positional_xargs_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
) -> str | None:
    """Deny-only addition (debt-w18) for `xargs`/`parallel` running a shell `-c` script (through
    wrappers too): the script's positional arguments come from stdin, so a script with positional
    syntax and a write is denied — the arguments cannot be evaluated."""
    if scope is None and policy is None:
        return None
    if not tokens:
        return None
    name = Path(tokens[0]).name
    if name not in ("xargs", "parallel"):
        return None
    rest = tokens[1:]
    idx = 0
    skip = False
    for i, arg in enumerate(rest):
        if skip:
            skip = False
            continue
        if arg.startswith("-") and not _xargs_value_opt(arg):
            continue
        if _xargs_value_opt(arg) and "=" not in arg:
            skip = True
            continue
        idx = i
        break
    else:
        return None
    argv = rest[idx:]
    script, _words = positional_c_script(argv)
    if script is None or not script_has_positionals(script) or not script_has_write(script):
        return None
    return _with_next_pos(
        f"Blocked the arguments of a `-c` script ('{script[:60]}') run under '{name}': they come "
        "from stdin and cannot be evaluated, and the script writes through a positional parameter",
        root,
    )


def _xargs_value_opt(arg: str) -> bool:
    return arg in ("-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a", "--max-args", "--max-procs",
                   "--arg-file", "--delimiter", "--max-chars", "--replace", "-J", "-j", "-S", "-t")


def positional_find_exec_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
) -> str | None:
    """Deny-only addition (debt-w18) for `find -exec/-execdir/-ok <shell> -c '<script>'`: the
    script's positional arguments are the found paths, so a script with positional syntax and a
    write is denied — the arguments cannot be evaluated."""
    if scope is None and policy is None:
        return None
    if not tokens or Path(tokens[0]).name != "find":
        return None
    rest = tokens[1:]
    for idx, arg in enumerate(rest):
        if arg in ("-exec", "-execdir", "-ok"):
            end = rest.index(";", idx + 1) if ";" in rest[idx + 1 :] else (
                rest.index("+", idx + 1) if "+" in rest[idx + 1 :] else len(rest)
            )
            payload = rest[idx + 1 : end]
            # The segment split can mangle the payload's quoting (`\;` ends the segment with a
            # lone backslash, so the token list loses the quotes); re-join and re-split.
            script, _words = positional_c_script(payload)
            if script is None or not script_has_positionals(script):
                joined = " ".join(payload)
                try:
                    re_tokens = shlex.split(joined.rstrip("\\"))
                except ValueError:
                    re_tokens = None
                if re_tokens is not None:
                    script, _words = positional_c_script(re_tokens)
            if script is None or not script_has_positionals(script) or not script_has_write(script):
                continue
            return _with_next_pos(
                f"Blocked the arguments of a `-c` script ('{script[:60]}') run by find: they are "
                "the found paths and cannot be evaluated, and the script writes through a "
                "positional parameter",
                root,
            )
    return None
