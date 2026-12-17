"""debt-w18 (review round 2): a shell `-c` script's trailing words are checked as write targets.

A shell invoked as `<shell> -c '<script>' name arg1 ...` runs the script with `$0` = `name` and
`$1..$N` = the words after it, so `bash -c 'rm "$1"' x migrations/001.sql` deletes the migration
while every guard check saw only `rm "$1"` — a dynamic operand policy-only mode ignored. The
arguments are checked, never rewritten into the script (rewriting opens quotes of its own):
whenever a recognised `-c` invocation has at least one trailing word and its script is a writing
script (NOT main's `_command_is_read_only`, or the script contains a redirect anywhere), each
trailing word goes through main's own write check with the segment's own cwd — glob- and
brace-expanded with main's `_glob_expand_words` (None or oversized denies), and under an unknown
cwd or a script that changes directory, relative words go through main's `relative_target_may_hit`
exactly as main does for literal operands. Words the guard cannot evaluate (xargs- or
find-supplied arguments, or a word holding `$`, a backtick or `~`) deny. Option reading reuses
main's own readers: `_unwrap_command`/`_PREFIX_CMDS` for wrappers (busybox stripped at every
level as main does), `_xargs_deep_command`'s option walk for xargs/parallel, and main's
`_FIND_EXEC_ACTIONS` for find. A read-only script with no trailing words keeps today's answer
byte-for-byte; the check is deny-only, so no main denial is ever removed.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # shell_guard imports this module; its types are needed only for annotations
    from .shell_guard import WriteCheck

# A word the guard cannot evaluate statically: shell syntax that expands at run time, or
# whitespace/quote characters (the shell may split the word, or it may interact with the
# script's own quoting, as `rm \"$1\"` with a spaced argument shows).
_DYNAMIC_WORD_RE = r"[$`~\t\n'\" ]"

# GNU xargs/parallel long options that take a value and main's `_XARGS_VALUE_OPTS` lacks; used
# only as an ADDITIONAL reading of where the command word starts (extra readings only add checks).
_XARGS_GNU_VALUE_OPTS = frozenset({
    "--max-procs", "--max-args", "--max-chars", "--arg-file", "--delimiter", "--replace",
    "--max-load", "--jobs",
})

# Redirect spellings (main's `_REDIRECT_RE` covers `>`/`>>`/`>|`/`&>`/`N>`; the bare forms are
# re-checked here so a script whose only redirect is inside a word (`echo x>"$1"`) still counts).
_REDIRECT_CHARS = (">",)

# Redirects that write no file: a descriptor duplicated or closed (`2>&1`, `>&2`, `1>&2-`, `2>&-`,
# `<&3`) and a redirect to /dev/null (`>/dev/null`, `2>>/dev/null`, `&>/dev/null`, `>|/dev/null`).
# The target must end the word, so `>&2x`, `>&"$1"` and `>/dev/null"$1"` stay writing. Removing
# one of these can only remove its own `>`, never another redirect, so the check stays fail-closed.
_HARMLESS_REDIRECT_RE = re.compile(
    r"(?:\d+|&)?(?:>>?|>\|)\s*/dev/null(?=$|[\s;&|)])"
    r"|\d*[<>]&(?:\d+-?|-)(?=$|[\s;&|)])"
)


def _amp_is_separator(line: str, i: int) -> bool:
    """True when the `&` at `line[i]` separates two commands: a single unquoted `&` (background
    or subshell-list separator), exactly like `;`. NOT a separator: `&&`, `>&`, `<&`, `&>`,
    `&>>`, `N>&M`, `N>&-`, `>&N` (redirects), and `|&` (a pipe that also takes stderr, treated
    as one pipe separator). The caller guarantees the position is outside quotes."""
    prev = line[i - 1] if i > 0 else ""
    nxt = line[i + 1] if i + 1 < len(line) else ""
    if nxt == "&":
        return False  # `&&`
    if prev == "|" or nxt == "|":
        return False  # `|&`
    if prev in ("<", ">") or nxt == ">":
        return False  # `>&`, `<&`, `&>`, `&>>`, and so `N>&M`, `N>&-`, `>&N`
    # An `&` after digits is a separator in bash, even right after a redirect (`2>&1&`,
    # `>&2&`, `>2&`): only the character before it decides, as above.
    return True


def quote_aware_segments(line: str, *, amp: bool = True) -> list[str]:
    """Split a command line at shell separators (`;`, `&&`, `||`, `|`, `|&`, newline, and a
    single unquoted `&`) OUTSIDE quotes, unlike main's quote-blind regex split, which cuts a
    `-c` script at a `;` inside quotes. A backslash outside quotes escapes the next character
    (`find -exec ... backslash-semicolon`). Used only as the UNION with main's own segments:
    extra segments only add checks. `amp=False` keeps debt-w18's split (no single `&`)."""
    return [seg for seg, _background in _scan_segments(line, amp=amp)]


def background_segments(line: str) -> set[str]:
    """The quote-aware segments that a single `&` ends: they run in a background subshell, so a
    `cd` there does not move the parent's directory, and the guard cannot rely on either cwd."""
    return {seg for seg, background in _scan_segments(line) if background}


def _scan_segments(line: str, *, amp: bool = True) -> list[tuple[str, bool]]:
    """`quote_aware_segments` with, for each segment, whether a single `&` ended it."""
    segments: list[tuple[str, bool]] = []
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
            pairs = ("&&", "||", "|&") if amp else ("&&", "||")  # amp=False: debt-w18's split
            if ch in (";", "|", "\n") or two in pairs:
                segments.append(("".join(cur), False))
                cur = []
                i += 2 if two in pairs else 1
                continue
            if amp and ch == "&" and _amp_is_separator(line, i):
                segments.append(("".join(cur), True))
                cur = []
                i += 1
                continue
        cur.append(ch)
        i += 1
    segments.append(("".join(cur), False))
    return [(seg.strip(), background) for seg, background in segments if seg.strip()]


def _tokens(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


# The characters themselves (the regex spelling is for the pattern; iteration needs the set).
_DYNAMIC_CHARS = "$`~\t\n'\" "


def _dynamic(word: str) -> bool:
    return any(ch in word for ch in _DYNAMIC_CHARS)


def _script_is_writing(script: str) -> bool:
    """(b): a writing script is NOT main's read-only script, or one with a redirect anywhere
    other than a descriptor duplication/close or /dev/null (`_HARMLESS_REDIRECT_RE`).
    An unknown command counts as writing, exactly as in main's read-only classification.
    Each segment of the script is evaluated on its own (a single `&` separates segments exactly
    as `;` does), so `true & rm "$1"` is a writing script while main's reader reads only `true`."""
    from .shell_guard import _command_is_read_only  # local: shell_guard imports this module

    if any(ch in _HARMLESS_REDIRECT_RE.sub(" ", script) for ch in _REDIRECT_CHARS):
        return True
    if not _command_is_read_only(script):
        return True
    # Main's reader splits quote-blind and without `&`: re-read each quote-aware segment, so a
    # write hidden after a single `&` (or inside quotes main cut open) still counts.
    for seg in quote_aware_segments(script):
        if any(ch in _HARMLESS_REDIRECT_RE.sub(" ", seg) for ch in _REDIRECT_CHARS):
            return True
        if not _command_is_read_only(seg):
            return True
    return False


def _words_are_write_targets(script: str) -> bool:
    """True when the script's trailing words are write targets: a write goes through a positional
    (an extracted write target is dynamic), or the write cannot be located (no target extracted
    from a writing segment — `true; sed -i d "$1"`, `nice truncate -s0 "$1"`, `f() { rm "$1"; }`,
    `for f do rm "$f"`, a redirect glued to the word). A script whose every extracted target is
    literal (`echo "$1" > src/out`) writes only where it says, so its words stay arguments.
    Targets are the union over the script's quote-aware segments (a single `&` separates them
    exactly as `;` does); a writing segment that yields no target counts as unlocatable."""
    from .shell_guard import _extract_shell_write_targets

    # Main's whole-script reading first (deny-only: the segment pass only adds denials).
    targets, _mutating = _extract_shell_write_targets(script)
    if not targets:
        return True  # the write cannot be located: the words may be it
    if any(any(ch in t for ch in "$`~") for t, _content in targets):
        return True
    # The write is located and literal in main's reading; re-read each quote-aware segment (a
    # single `&` separates segments exactly as `;` does) so a write hidden behind one still
    # counts (`true & rm "$1"`: main's reader reads only `true`).
    for seg in quote_aware_segments(script):
        if not _script_is_writing(seg):
            continue
        seg_targets, _mutating = _extract_shell_write_targets(seg)
        if not seg_targets:
            return True  # the write cannot be located: the words may be it
        if any(any(ch in t for ch in "$`~") for t, _content in seg_targets):
            return True
    return False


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
        if name in _SHELL_NAMES:
            # Read the options exactly as main's `_shell_option_denial` walk does: `-o`/`+o`/
            # `-O`/`+O` take the next word as their value, a short cluster carrying `c` makes
            # the next word the script, and `--` options are skipped.
            rest = argv[1:]
            skip_next = False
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
                        script = rest[idx + 1] if idx + 1 < len(rest) else ""
                        return script, rest[idx + 2 :]
                    continue
                if arg.startswith("--"):
                    continue
                if not arg.startswith("+"):
                    break  # a script file: its contents are not visible
            return None, None
        inner_argv, inner_script = _unwrap_command(argv)
        if inner_script is not None:
            # A wrapper's split string (`env -S`) or `eval` words: read them as a command line.
            return _trailing_words(_tokens(inner_script))
        if inner_argv is None:
            return None, None
        argv = inner_argv
    return None, None


def _check_word(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    word: str,
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int],
    protected_files: list[str] | None,
    cwd_uncertain: bool,
) -> str | None:
    """Check one trailing word exactly as main checks a literal write operand: dynamic words
    deny, glob/brace words go through main's expansion (None or oversized denies, each expansion
    checked), and under an unknown cwd a relative word goes through `relative_target_may_hit`."""
    from .policy import relative_target_may_hit
    from .shell_guard import _budget_charge, _glob_expand_words

    if _dynamic(word):
        return _pos_reason(
            f"Blocked '{word}', a positional argument of a `-c` script: it cannot be evaluated "
            "statically, and the script writes through a positional parameter"
        )
    charge = _budget_charge(work_budget, "positional arguments of a -c script")
    if charge is not None:
        return charge
    expanded = _glob_expand_words(word, seg_cwd)
    if expanded is None:
        return _pos_reason(
            f"Blocked '{word}', a positional argument of a `-c` script: the guard cannot see all "
            "the paths it expands to"
        )
    for target in expanded:
        if cwd_uncertain and not Path(target.strip("\"'")).is_absolute():
            if protected_files and relative_target_may_hit(target, protected_files):
                return _pos_reason(
                    f"Blocked write to '{target}', a positional argument of a `-c` script, after "
                    "dynamic cd/pushd/popd: it may resolve to a protected path (LCB policy "
                    "protected_paths)"
                )
        denial = check_write(
            root, seg_cwd, scope, target, existing_nontest, allow_outside_tmp=True, policy=policy,
            content_write=True,
        )
        if denial is not None:
            return f"Blocked '{target}', a positional argument of a `-c` script: {denial}"
    return None


def _pos_reason(reason: str) -> str:
    from .shell_guard import _with_next  # local: shell_guard imports this module

    return _with_next(
        reason,
        "substitute the argument literally in the script, or run it on a literal path below the "
        "repository root.",
    )


# debt-w18's set, unchanged: a word outside it stays a checked word, as before.
_BARE_REDIRECT_WORDS = frozenset({
    ">", ">>", "<", "2>", "2>>", "&>", "&>>", "1>", "1>>", ">&",
})


def _strip_redirect_words(words: list[str]) -> list[str]:
    """(g): redirect words after the arguments (`> /dev/null`, `2> /dev/null`, `2>&1`) are shell
    redirections, not positional arguments — drop the operator. The word after a bare operator is
    KEPT as a checked word unless it is exactly `/dev/null`: tokens arrive unquoted, so a quoted
    `'<'` argument cannot be told from a real redirect target, and checking it with the same write
    check is deny-only (main checks real outer redirect targets the same way). Duplications
    (`2>&1`, `>&2`, ...) and attached targets (`>/dev/null`, `2>/dev/null`) stay dropped."""
    out: list[str] = []
    skip_target = False
    for word in words:
        if skip_target:
            skip_target = False
            if word == "/dev/null":
                continue
            out.append(word)
            continue
        if word in _BARE_REDIRECT_WORDS:
            skip_target = True  # the next word is the redirect target
            continue
        if word in ("2>&1", "1>&2", ">&1", ">&2"):
            continue  # a duplication: no target word follows
        if word.startswith((">", "<")) or word.startswith(("2>", "1>", "&>")):
            continue  # an attached redirect target (`>/dev/null`, `2>/dev/null`)
        out.append(word)
    return out


def positional_script_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int],
    protected_files: list[str] | None,
    cwd_uncertain: bool,
) -> str | None:
    """Deny-only addition (debt-w18): check a `-c` script's trailing words as write targets.

    Runs wherever main recognises a shell `-c` invocation, with that segment's own cwd and main's
    shared work budget. A script with no trailing words, or a read-only script with no redirect,
    keeps today's answer."""
    if scope is None and policy is None:
        return None
    script, words = _trailing_words(tokens)
    if script is None or words is None or not words:
        return None
    if not _script_is_writing(script):
        return None
    if not _words_are_write_targets(script):
        return None
    # (g): under a scope, `$0` (the first trailing word) is the process name unless the script
    # references it or uses `$@`/`$*`; policy-only checks it like the others (the write check is
    # the policy's own, which does not know process names). `$0` is decided on the RAW words,
    # before redirect words are stripped: a bare `'>'` at `$0` must not shift `$1` into `$0`.
    skip_zero = False
    if scope is not None and words:
        rest = words[1:]
        uses_zero = "$0" in script or "${0}" in script
        uses_all = "$@" in script or "$*" in script or "${@}" in script or "${*}" in script
        if not uses_zero and not uses_all:
            skip_zero = True
        words = rest if skip_zero else words
    words = _strip_redirect_words(words)
    if not words:
        return None
    # (d): an unknown cwd, or a script that changes directory, makes relative words uncertain.
    uncertain = cwd_uncertain or _script_changes_dir(script)
    prot = protected_files
    if uncertain and prot is None and policy is not None:
        from .policy import protected_tracked_files

        prot = protected_tracked_files(root, policy)
    seen: set[str] = set()
    for word in words:
        if word in seen:
            continue  # an identical word from the same cwd has the same answer
        seen.add(word)
        denial = _check_word(
            root, seg_cwd, scope, policy, word, existing_nontest, check_write, work_budget, prot,
            uncertain,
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
    for seg in quote_aware_segments(script):
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        if any(is_dir_change_at(toks, i) for i in range(len(toks))):
            return True
    return False


def positional_xargs_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int],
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
    work_budget: list[int],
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


# --- debt-w21: `time`'s output file and `busybox <applet>` under a scope -------------------------------
# Two deny-only additions, called from `_check_run_command`'s debt-w18 tail loop (after main's
# pinned body), once per segment with that segment's own tracked cwd. `time` is a prefix command
# main unwraps, so the command after it keeps today's check; but its output file (`-o FILE`, GNU
# time) was never a write target. `busybox <applet> ...` under a scope never had its operands
# checked against the scope (policy-only mode does). Both additions reuse main's own readers and
# main's own `check_write`.

_TIME_LONG_OPTS = ("--output",)  # the only long option of GNU time that names a file


def _time_output_files(rest: list[str]) -> list[str] | None:
    """Output files named by a `time` argv (after the `time` word itself), read the way GNU time
    reads its options: `-o FILE`/`-oFILE`, `--output FILE`/`--output=FILE`, an unambiguous
    abbreviation of `--output`, and a short bundle whose last letter is `o` (`-ao FILE`, `-vao`,
    `-aoFILE`); `-f FORMAT` (and its bundle/abbreviation spellings) stays a value to skip. None
    when an option word cannot be read exactly, so the caller refuses instead of guessing."""
    files: list[str] = []
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if arg == "--":
            break
        if arg.startswith("--"):
            head, eq, value = arg.partition("=")
            named = None
            if head == "--output":
                named = head
            else:
                matches = [opt for opt in _TIME_LONG_OPTS if opt.startswith(head)]
                named = matches[0] if len(matches) == 1 else None
            if named is None:
                return None  # an unknown or ambiguous long option: refuse instead of guessing
            if eq:
                files.append(value)
            elif idx + 1 < len(rest):
                files.append(rest[idx + 1])
                idx += 1
            else:
                return None  # the value is missing: the command itself is malformed
            idx += 1
            continue
        if arg.startswith("-") and len(arg) > 1:
            letters = arg[1:]
            skip = False
            for pos, ch in enumerate(letters):
                if ch == "f":
                    # `-f FORMAT` (or a bundle carrying f before o): the rest of the word, or the
                    # next word, is the format string, not a file.
                    if pos == len(letters) - 1:
                        idx += 1  # the format is the next word
                    skip = True
                    break
                if ch == "o":
                    value = letters[pos + 1 :]
                    if value:
                        files.append(value)
                    elif idx + 1 < len(rest):
                        files.append(rest[idx + 1])
                        idx += 1
                    else:
                        return None
                    skip = True
                    break
                if ch not in "apqv":  # GNU time's plain flags: -a -p -q -v (and -h/-O on BSD time)
                    return None  # an unknown short flag: refuse instead of guessing
            if skip:
                idx += 1
                continue
            idx += 1
            continue
        break  # the timed command: not an option
    return files


def time_output_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int],
) -> str | None:
    """Deny-only addition (debt-w21): a `time` output file is a write target.

    Wherever main unwraps `time` as a prefix (bare, a path to it, after `command`/`env`/`nice`/
    ... wrappers), every output file its options name goes through main's own write check with
    the segment's own cwd, in policy-only AND scope modes. A file the guard cannot evaluate
    statically (a `$`, backtick or `~`) denies; an option word that cannot be read exactly
    refuses the command rather than guessing. The command after `time` keeps today's check."""
    from .shell_guard import _PREFIX_CMDS, _unwrap_command, _with_next

    if scope is None and policy is None:
        return None
    if not tokens:
        return None
    files: list[str] = []
    argv = tokens
    for _ in range(4):  # main's nesting cap
        if not argv:
            break
        name = Path(argv[0]).name
        if name in _PREFIX_CMDS and name != "time":
            inner_argv, inner_script = _unwrap_command(argv)
            if inner_script is not None or inner_argv is None:
                break  # a split string or a shell script: main's own paths check it
            argv = inner_argv
            continue
        if name == "time":
            found = _time_output_files(argv[1:])
            if found is None:
                return _with_next(
                    "Blocked `time` with an option the guard does not know: it cannot see the file "
                    "the command writes",
                    "run time with -o FILE naming a literal path below the repository root.",
                )
            files.extend(found)
        break
    if not files:
        return None
    from .shell_guard import _budget_charge, _glob_expand_words, _with_next

    seen: set[str] = set()
    for word in files:
        if word in seen:
            continue  # an identical word from the same cwd has the same answer
        seen.add(word)
        if _dynamic(word):
            return _with_next(
                f"Blocked `time` output file '{word}': it cannot be evaluated statically",
                "run time with -o naming a literal path below the repository root.",
            )
        charge = _budget_charge(work_budget, "`time` output files")
        if charge is not None:
            return charge
        expanded = _glob_expand_words(word, seg_cwd)
        if expanded is None:
            return _with_next(
                f"Blocked `time` output file '{word}': the guard cannot see all the paths it "
                "expands to",
                "run time with -o naming a literal path below the repository root.",
            )
        for target in expanded:
            denial = check_write(
                root, seg_cwd, scope, target, existing_nontest, allow_outside_tmp=True,
                policy=policy, content_write=True,
            )
            if denial is not None:
                return f"Blocked `time` output file: {denial}"
    return None


def busybox_applet_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int],
) -> str | None:
    """Deny-only addition (debt-w21): under a scope, `busybox <applet> ...` is checked as the
    command line `<applet> ...` too.

    Main's scope path never looked past the `busybox` word (policy-only mode does), so a removal
    applet's operands escaped the scope's allowed_paths and protected-path rules. The whole
    applet argv is re-checked as its own command line through main's own `_check_run_command`
    scope path, in addition to today's checks; without a scope, main's answer stands."""
    from .shell_guard import _check_run_command

    if scope is None or not tokens:
        return None
    name = Path(tokens[0]).name
    if name != "busybox":
        return None
    rest = tokens[1:]
    while rest and rest[0] == "busybox":
        rest = rest[1:]
    if not rest or rest[0].startswith("-"):
        return None  # an option or nothing: main's own paths cover it
    applet_line = " ".join(rest)
    return _check_run_command(
        root, seg_cwd, scope, applet_line, existing_nontest, policy, check_write=check_write,
        _work_budget=work_budget,
    )
