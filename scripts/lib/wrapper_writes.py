"""Deny-only additions (debt-w21) for wrapper commands whose own options write or run something
main's prefix unwrapping does not check: GNU `time`'s output file (`-o FILE`) and a `busybox
<applet>` under a scope. Called from `_check_run_command`'s debt-w18 tail loop, after main's
pinned body; every check is main's own (`check_write`, `_check_run_command`)."""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .positional_params import quote_aware_segments

if TYPE_CHECKING:  # shell_guard imports this module; its types are needed only for annotations
    from .shell_guard import WriteCheck

# --- debt-w21: `time`'s output file and `busybox <applet>` under a scope -------------------------------
# Two deny-only additions, called from `_check_run_command`'s debt-w18 tail loop (after main's
# pinned body), once per segment with that segment's own tracked cwd. `time` is a prefix command
# main unwraps, so the command after it keeps today's check; but its output file (`-o FILE`, GNU
# time) was never a write target. `busybox <applet> ...` under a scope never had its operands
# checked against the scope (policy-only mode does). Both additions reuse main's own readers and
# main's own `check_write`.

# GNU time's long options, each mapped to whether it takes a value; only `--output` names a file.
# A redirect word: an operator alone (its target is the next word) or with the target attached.
_REDIRECT_OP_RE = re.compile(r"^(?:\d+|&)?(?:>>?|>\||<>|<<?|>&|<&)$")
_REDIRECT_ATTACHED_RE = re.compile(r"^(?:\d+|&)?(?:>>?|>\||<>|<|>&|<&)\S")


def _without_redirects(words: list[str]) -> list[str]:
    """`words` with redirect words removed, as bash removes them from a command's argv before it
    runs (`/usr/bin/time 2>/dev/null -o F cmd` gives time `-o F cmd`). Only used to find option
    and command positions; the redirect targets themselves are main's to check."""
    out: list[str] = []
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if _REDIRECT_OP_RE.match(word):
            skip = True
            continue
        if _REDIRECT_ATTACHED_RE.match(word):
            continue
        out.append(word)
    return out


# The debt-w21 re-checks may re-read at most this many characters in all, per hook call: twice
# the first command line they see, plus a fixed allowance for short commands. That keeps their
# extra work linear in the command's size whatever the nesting (each re-read costs what main pays
# to read that text typed directly); a command that needs more is refused, never passed.
_RECHECK_FACTOR = 2
_RECHECK_SLACK = 8192


def init_recheck_allowance(work_budget: list[int], cmd_line: str) -> None:
    """Give `work_budget` its debt-w21 character allowance (slot 1), once per hook call."""
    if len(work_budget) < 2:
        work_budget.append(_RECHECK_FACTOR * len(cmd_line) + _RECHECK_SLACK)


def _charge_line(work_budget: list[int], line: str, what: str) -> str | None:
    """Charge a re-check of `line`: one unit per quote-aware segment (at least one) to the shared
    work budget, and its length to the debt-w21 character allowance. Either running out refuses
    the command (fail closed)."""
    from .shell_guard import _with_next

    work_budget[0] -= max(1, len(quote_aware_segments(line)))
    if len(work_budget) < 2:
        init_recheck_allowance(work_budget, line)
    work_budget[1] -= len(line)
    if work_budget[0] < 0 or work_budget[1] < 0:
        return _with_next(
            f"Blocked {what}: the guard cannot check that many commands in one command line",
            "run fewer commands per line, with literal paths below the repository root.",
        )
    return None


def _is_dynamic(word: str) -> bool:
    """A word whose value the guard cannot know: a parameter, a command substitution, a tilde."""
    return any(ch in word for ch in "$`~")


_TIME_LONG_OPTS = {
    "--output": True,
    "--format": True,
    "--append": False,
    "--portability": False,
    "--quiet": False,
    "--verbose": False,
    "--help": False,
    "--version": False,
}


def _time_output_files(rest: list[str]) -> tuple[list[str], int] | None:
    """Output files named by a `time` argv (after the `time` word itself), read the way GNU time
    reads its options: `-o FILE`/`-oFILE`, `--output FILE`/`--output=FILE`, an unambiguous
    abbreviation of `--output`, and a short bundle whose last letter is `o` (`-ao FILE`, `-vao`,
    `-aoFILE`); `-f FORMAT` (and its bundle/abbreviation spellings) stays a value to skip. None
    when an option word cannot be read exactly, so the caller refuses instead of guessing. The
    second item is the index of the timed command's first word (`len(rest)` when there is none)."""
    files: list[str] = []
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if arg == "--":
            idx += 1
            break
        if arg.startswith("--"):
            head, eq, value = arg.partition("=")
            if head in _TIME_LONG_OPTS:
                named: str | None = head
            else:
                matches = [opt for opt in _TIME_LONG_OPTS if opt.startswith(head)]
                named = matches[0] if len(matches) == 1 else None
            if named is None:
                return None  # an unknown or ambiguous long option: refuse instead of guessing
            if not _TIME_LONG_OPTS[named]:
                if eq:
                    return None  # a flag given a value: not a spelling GNU time accepts
                idx += 1
                continue
            if eq:
                option_value = value
            elif idx + 1 < len(rest):
                option_value = rest[idx + 1]
                idx += 1
            else:
                return None  # the value is missing: the command itself is malformed
            if named == "--output":
                files.append(option_value)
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
                if ch not in "apqvVhl":  # flags: GNU -a -p -q -v -V, BSD -h -l
                    return None  # an unknown short flag: refuse instead of guessing
            if skip:
                idx += 1
                continue
            idx += 1
            continue
        break  # the timed command: not an option
    return files, idx


def time_output_denial(
    root: Path,
    seg_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tokens: list[str],
    existing_nontest: set[str],
    check_write: WriteCheck,
    work_budget: list[int],
    depth: int,
) -> str | None:
    """Deny-only addition (debt-w21): a `time` output file is a write target.

    Wherever main unwraps `time` as a prefix (bare, a path to it, after `command`/`env`/`nice`/
    ... wrappers), every output file its options name goes through main's own write check with
    the segment's own cwd, in policy-only AND scope modes. A file the guard cannot evaluate
    statically (a `$`, backtick or `~`) denies; an option word that cannot be read exactly
    refuses the command rather than guessing. The command after `time` keeps today's check and,
    when options come before it, is ALSO checked as its own command line from the position GNU
    time reads (main's unwrap takes a value of `--output F`, `-ao F` or `-vf FMT` as the command).
    The options are read both with redirect words removed (as bash runs it) and on the raw words
    (a quoted format can look like a redirect once unquoted), and both readings are checked."""
    from .shell_guard import (
        _PREFIX_CMDS,
        _budget_charge,
        _check_run_command,
        _glob_expand_words,
        _unwrap_command,
        _with_next,
    )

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
            # Read the options twice and use both readings (deny-only): on the words with redirect
            # words removed, as bash runs it, and on the raw words, because the tokens arrive
            # unquoted and a quoted format such as `-f '>%e'` looks like a redirect.
            raw_args = argv[1:]
            stripped_args = _without_redirects(raw_args)
            timed_lines: list[str] = []
            for time_args in ([stripped_args, raw_args] if stripped_args != raw_args else [raw_args]):
                found = _time_output_files(time_args)
                if found is None:
                    return _with_next(
                        "Blocked `time` with an option the guard does not know or a missing value: "
                        "it cannot see the file the command writes",
                        "run time with -o FILE naming a literal path below the repository root.",
                    )
                found_files, cmd_index = found
                files.extend(found_files)
                timed = time_args[cmd_index:]
                # Main's unwrap reads only an exact `-f`/`-o` value and no redirect word: re-check
                # the timed command when options or redirect words came before it.
                if timed and (cmd_index > 0 or stripped_args != raw_args):
                    line = shlex.join(timed)
                    if line not in timed_lines:
                        timed_lines.append(line)
            for timed_line in timed_lines:
                if depth >= 4:
                    return _with_next(
                        "Blocked `time` nested too deeply for the guard to read its command",
                        "run the timed command directly.",
                    )
                charge = _charge_line(work_budget, timed_line, "`time` commands")
                if charge is not None:
                    return charge
                denial = _check_run_command(
                    root, seg_cwd, scope, timed_line, existing_nontest, policy,
                    check_write=check_write, _depth=depth + 1, _work_budget=work_budget,
                )
                if denial is not None:
                    return denial
        break
    if not files:
        return None

    seen: set[str] = set()
    for word in files:
        if word in seen:
            continue  # an identical word from the same cwd has the same answer
        seen.add(word)
        if _is_dynamic(word):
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
    depth: int,
) -> str | None:
    """Deny-only addition (debt-w21): under a scope or a policy, `busybox <applet> ...` is checked
    as the command line `<applet> ...` too.

    Main's scope path never looked past the `busybox` word (policy-only mode does), so a removal
    applet's operands escaped the scope's allowed_paths and protected-path rules. The whole
    applet argv is re-checked as its own command line through main's own `_check_run_command`
    scope path, in addition to today's checks. Policy-only mode checked only removal applets
    (`busybox cp src/a.py migrations/x.sql` and `busybox sed -i … migrations/001.sql` passed);
    it gets the same re-check through main's policy path."""
    from .shell_guard import _check_run_command, _with_next

    if (scope is None and policy is None) or not tokens:
        return None
    name = Path(tokens[0]).name
    if name != "busybox":
        return None
    rest = _without_redirects(tokens[1:])
    while rest and rest[0] == "busybox":
        rest = rest[1:]
    if not rest or rest[0].startswith("-"):
        return None  # an option or nothing: main's own paths cover it
    if depth >= 4:
        return _with_next(
            "Blocked `busybox` nested too deeply for the guard to read its applet",
            "run the applet's command directly.",
        )
    applet_line = shlex.join(rest)  # keep each argument one word for main's reader
    charge = _charge_line(work_budget, applet_line, "busybox applets")
    if charge is not None:
        return charge
    return _check_run_command(
        root, seg_cwd, scope, applet_line, existing_nontest, policy, check_write=check_write,
        _depth=depth + 1, _work_budget=work_budget,
    )
