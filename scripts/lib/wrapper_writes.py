"""Checks for time output files and busybox applets on projected shell argv."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import shell_tokens as shell

if TYPE_CHECKING:  # shell_guard imports this module; its types are needed only for annotations
    from .shell_guard import WriteCheck, _Budget


def _without_redirects(words: list[str]) -> list[str]:
    """Legacy helper for isolated argv tests. Live argv is already projected."""
    out = []
    args = iter(words)
    for word in args:
        op = shell.redirect_prefix(word)
        if not op:
            out.append(word)
        elif op == word:
            next(args, None)
    return out


# The debt-w21 re-checks may re-read at most this many characters in all, per hook call: twice
# the first command line they see, plus a fixed allowance for short commands. That keeps their
# extra work linear in the command's size whatever the nesting (each re-read costs what main pays
# to read that text typed directly); a command that needs more is refused, never passed.
_RECHECK_FACTOR = 2
_RECHECK_SLACK = 8192


def init_recheck_allowance(work_budget: list[int], cmd_line: str | shell.Program) -> None:
    """Give `work_budget` its debt-w21 character allowance (slot 1), once per hook call."""
    if len(work_budget) < 2:
        work_budget.append(_RECHECK_FACTOR * len(cmd_line) + _RECHECK_SLACK)


def _charge_line(work_budget: list[int], line: str | shell.Program, what: str) -> str | None:
    """Charge a re-check of `line`: one unit per quote-aware segment (at least one) to the shared
    work budget, and its length to the debt-w21 character allowance. Either running out refuses
    the command (fail closed)."""
    from .shell_guard import _with_next

    work_budget[0] -= max(1, len(shell.program(line).commands))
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
    work_budget: _Budget,
    depth: int,
    check_cwds: set[Path],
    uncertain_protected: list[str] | None,
) -> str | None:
    """Deny-only addition (debt-w21): a `time` output file is a write target.

    Wherever main unwraps `time` as a prefix (bare, a path to it, after `command`/`env`/`nice`/
    ... wrappers), every output file its options name goes through main's own write check with
    each possible cwd, in policy-only AND scope modes. A file the guard cannot evaluate
    statically (a `$`, backtick or `~`) denies; an option word that cannot be read exactly
    refuses the command rather than guessing. The command after `time` keeps today's check and,
    when options come before it, is ALSO checked as its own command line from the position GNU
    time reads (main's unwrap takes a value of `--output F`, `-ao F` or `-vf FMT` as the command).
    Projected argv already excludes shell redirects."""
    from .policy import relative_target_may_hit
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
            args = argv[1:]
            found = _time_output_files(args)
            if found is None:
                return _with_next(
                    "Blocked `time` with an option the guard does not know or a missing value: "
                    "it cannot see the file the command writes",
                    "run time with -o FILE naming a literal path below the repository root.",
                )
            files, cmd_index = found
            if cmd_index and cmd_index < len(args):
                timed_line = shell.from_argv(args[cmd_index:])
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
        # Recheck only the output, not the entire timed command, at each
        # alternative. Absolute paths have the same meaning in every cwd.
        directories = [seg_cwd]
        if not Path(word).is_absolute():
            directories.extend(sorted(check_cwds - {seg_cwd}))
        for here in directories:
            charge = _budget_charge(work_budget, "`time` output files")
            if charge is not None:
                return charge
            expanded = _glob_expand_words(word, here, write_work=work_budget)
            if expanded is None:
                return _with_next(
                    f"Blocked `time` output file '{word}': the guard cannot see all the paths it expands to",
                    "run time with -o naming a literal path below the repository root.",
                )
            for target in expanded:
                denial = check_write(
                    root, here, scope, target, existing_nontest, allow_outside_tmp=True,
                    policy=policy, content_write=True,
                )
                if denial is not None:
                    return f"Blocked `time` output file: {denial}"
        if uncertain_protected and not Path(word).is_absolute() and relative_target_may_hit(
            word, uncertain_protected, checkout=root.name,
        ):
            return _with_next(
                f"Blocked `time` output file '{word}' after a directory change: it may name a protected path",
                "run time with a literal working directory and output path.",
            )
        if scope is None and policy is not None and work_budget.dynamic:
            if denial := work_budget.creation_denial(root, policy, word):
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
    rest = tokens[1:]
    while rest and rest[0] == "busybox":
        rest = rest[1:]
    if not rest or rest[0].startswith("-"):
        return None  # an option or nothing: main's own paths cover it
    if depth >= 4:
        return _with_next(
            "Blocked `busybox` nested too deeply for the guard to read its applet",
            "run the applet's command directly.",
        )
    applet_line = shell.from_argv(rest)
    charge = _charge_line(work_budget, applet_line, "busybox applets")
    if charge is not None:
        return charge
    return _check_run_command(
        root, seg_cwd, scope, applet_line, existing_nontest, policy, check_write=check_write,
        _depth=depth + 1, _work_budget=work_budget,
    )
