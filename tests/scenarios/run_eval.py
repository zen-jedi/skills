#!/usr/bin/env python3
"""Clean-room eval harness for Large-Codebase (LCB) skills and Tier 0 CLI (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import concurrent.futures
import functools
import hashlib
import json
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

_SCENARIOS_DIR = Path(__file__).resolve().parent
_DEFAULT_TASKS_PATH = _SCENARIOS_DIR / "tasks.json"
_DEFAULT_LCB_REPO = _SCENARIOS_DIR.parents[1]

_ENV_VARS_TO_STRIP = (
    "ANTIGRAVITY_APP_DATA_DIR",
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_CSRF_TOKEN",
    "ANTIGRAVITY_AGENTAPI_EXE",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_TRAJECTORY_ID",
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_PROJECT_ID",
    "AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
)

_QUOTA_ERROR_RE = re.compile(
    r"(?:\b429\b|\b503\b|RESOURCE_EXHAUSTED|quota\s*exceed|rate\s*limit|too\s+many\s+requests|capacity\s+exhausted)",
    re.IGNORECASE,
)

_FILE_LINE_CITE_RE = re.compile(
    r"(?:\[|`|\b)"
    r"((?:(?:packages|scripts|docs|apps|vendor)/)?[A-Za-z0-9_./-]+\.(?:ts|tsx|js|jsx|mjs|cjs|py|md|json))"
    r":(L?\d+(?:-L?\d+)?)"
)

_KNOWN_T3_FILES: dict[str, str] = {
    "held-inputs.ts": "packages/experimental/cua/src/held-inputs.ts",
    "index.ts": "packages/experimental/cua/src/index.ts",
    "native-client.ts": "packages/experimental/cua/src/native-client.ts",
    "batch.ts": "packages/core/tools/src/batch.ts",
    "inbox.ts": "packages/core/agent-loop/src/inbox.ts",
    "run-code-composition.spec.ts": "packages/experimental/cua/tests/run-code-composition.spec.ts",
    "native-client.spec.ts": "packages/experimental/cua/tests/native-client.spec.ts",
}

_TEST_DIR_SEGMENTS = frozenset({"tests", "__tests__"})


# --- What counts as an lcb call (FOLLOWUPS 2026-12-09: `ls`/`find`/`ps | grep lcb.py` used to count) ---------------
# Shell operators, longest first. Only unquoted, unescaped operator characters form one; inside quotes or after a
# backslash they are ordinary word text (`echo ';' x` is one command).
_SHELL_OPERATORS = (
    "&>>", "<<<", "<<-", "&&", "||", ";;", "|&", "<<", ">>", "<>", "<&", ">&", ">|", "&>",
    ";", "&", "|", "(", ")", "<", ">", "\n",
)
_OPERATOR_CHARS = frozenset(";&|()<>\n")
_SEPARATORS = frozenset({"&&", "||", ";;", "|&", ";", "&", "|", "(", ")", "`", "\n"})
_DQ_ESCAPABLE = frozenset('$`"\\\n')
_IFS_RE = re.compile(r"[ \t\n]+")
_PY_RE = re.compile(r"(?:python|pypy)[0-9.]*")
_ASSIGN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)
_ASSIGN_NAME_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=")
_VAR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
# lcb.py's parsers keep argparse's `allow_abbrev`, so any prefix of `--help` asks for help. Where the prefix is
# ambiguous (`sandbox-profile --h` could be `--harness`) argparse exits 2 instead; either way nothing runs. No lcb.py
# parser defines `--h`, `--he` or `--hel` itself (pinned by tests/unit/test_eval_runner.py).
_HELP_TOKENS = frozenset({"-h", "--h", "--he", "--hel", "--help"})
_FILE_READERS = frozenset({"cat", "head", "tail", "sed", "less", "more", "bat", "batcat", "nl"})
# Reserved words after which the next word is again in command position (`if lcb ...; then lcb ...; fi`,
# `while`/`until ... do ...`, `else`, `elif`, `{ ...; }`, `! ...`, `time [options] ...`, `coproc ...`). The `case`/`for`/
# `select` words are not here: the words after them are a subject or an `in` list, never a command.
_COMMAND_KEYWORDS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!", "{", "time", "coproc"})
# `coproc [NAME] command`: bash reads a NAME only before a compound command (`coproc C { lcb ...; }`); before a
# simple command the word is the command bash runs (`coproc C python3 ...` runs a command named `C`).
_COPROC_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_COMPOUND_COMMAND_WORDS = frozenset({"{", "if", "while", "until", "for", "case"})
_MAX_SHELL_DEPTH = 3
# Wrappers that run the rest of their argv as a command, with the options that take a separate value.
_WRAPPERS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "exec": frozenset({"-a"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "nohup": frozenset(),
    "time": frozenset(),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
}
_UV_RUN_VALUE_OPTIONS = frozenset(
    {
        "--with", "--with-editable", "--with-requirements", "-p", "--python", "--project", "--directory",
        "--package", "--extra", "--no-extra", "--group", "--no-group", "--only-group", "--env-file", "--index",
        "--default-index", "-i", "--index-url", "--extra-index-url", "-f", "--find-links", "--config-file",
        "--cache-dir", "--python-platform",
    }
)
# Inspect the evaluated CLI once, in its own interpreter. Only the grammar crosses
# the process boundary. Replaying recorded text never calls a handler or a type converter.
_LIST_LCB_SUBCOMMANDS = """
import argparse, json, sys
sys.path.insert(0, sys.argv[1])
import lcb

def describe(parser):
    children = {}
    options = []
    remainder = False
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            children = {name: describe(sub) for name, sub in action.choices.items()}
        elif action.option_strings:
            options.append((action.option_strings, action.nargs, isinstance(action, argparse._HelpAction)))
        elif action.nargs == argparse.REMAINDER:
            remainder = True
    if children or remainder:
        return dict(children=children, options=options, abbreviate=parser.allow_abbrev)
    return None  # Ordinary leaf. Only a help request can disqualify its arguments.

print(json.dumps(describe(lcb.build_parser())))
"""

# A shell word as (text, mode) parts: "u" unquoted, "d" inside double quotes, "s" literal (single-quoted or escaped).
_Word = list[tuple[str, str]]


class _CommandPrefix(argparse.ArgumentParser):
    """Parse just the options before a subcommand or a forwarded command."""

    def __init__(self, spec: dict[str, Any]) -> None:
        super().__init__(add_help=False, allow_abbrev=spec["abbreviate"])
        self.children = {name: _CommandPrefix(child) if child else None for name, child in spec["children"].items()}
        for flags, nargs, help_request in spec["options"]:
            if nargs == 0:
                self.add_argument(*flags, dest="help_requested" if help_request else "ignored", action="store_true")
            else:
                self.add_argument(*flags, dest="ignored", nargs=nargs)
        self.add_argument("tail", nargs=argparse.REMAINDER)

    def error(self, message: str) -> None:
        # A malformed command in a transcript must never terminate the evaluator.
        raise ValueError(message)


@functools.cache
def _command_tree(scripts_dir: str) -> _CommandPrefix:
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _LIST_LCB_SUBCOMMANDS, scripts_dir],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode == 0:
        try:
            spec = json.loads(proc.stdout)
            if spec and spec["children"]:
                return _CommandPrefix(spec)
        except (ValueError, KeyError, TypeError, argparse.ArgumentError) as exc:
            raise RuntimeError(f"cannot list the subcommands of {scripts_dir}/lcb.py") from exc
    raise RuntimeError(f"cannot list the subcommands of {scripts_dir}/lcb.py: {proc.stderr.strip()[-500:]}")


def _lcb_parser(lcb_repo: Path | None) -> _CommandPrefix:
    return _command_tree(str((Path(lcb_repo) if lcb_repo else _DEFAULT_LCB_REPO).resolve() / "scripts"))


def lcb_known_subcommands(lcb_repo: Path | None = None) -> frozenset[str]:
    """Top-level subcommands `<lcb_repo>/scripts/lcb.py` registers (default: this repository), read once per repo."""
    return frozenset(_lcb_parser(lcb_repo).children)


def _ansi_quote_end(text: str, start: int) -> int:
    """Index past an unquoted $'...' word part, or -1. Only an unescaped apostrophe closes it."""
    i = start + 2
    while i < len(text):
        if text[i] == "'":
            return i + 1
        i += 2 if text[i] == "\\" else 1
    return -1


def _shell_tokens(line: str) -> list[tuple[str, Any]]:
    """("op", operator) and ("word", parts) tokens of a shell line, with the quoting of every word part kept.

    `\\<newline>` joins lines, a `#` that starts a word comments out the rest of the line, digits written right
    before `<`/`>` are a file descriptor, a here-document body (`<<EOF` ... `EOF`) is skipped as data, and a
    command substitution inside double quotes is kept whole, so quotes inside it do not close the string.
    Raises ValueError on an unterminated quote, substitution or trailing backslash.
    """
    tokens: list[tuple[str, Any]] = []
    parts: _Word = []
    unquoted: list[str] = []
    in_word = False
    heredocs: list[tuple[str, bool]] = []
    delimiter_next: bool | None = None  # set after `<<` / `<<-`: the next word is a here-document delimiter

    def flush_unquoted() -> None:
        if unquoted:
            parts.append(("".join(unquoted), "u"))
            unquoted.clear()

    def end_word() -> None:
        nonlocal parts, in_word, delimiter_next
        flush_unquoted()
        if in_word:
            if delimiter_next is not None:
                heredocs.append(("".join(text for text, _ in parts), delimiter_next))
                delimiter_next = None
            tokens.append(("word", parts))
        parts = []
        in_word = False

    backtick_closes: list[int] = []  # indexes of closing backticks of open unquoted substitutions

    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if backtick_closes and backtick_closes[-1] == i:
            backtick_closes.pop()  # the closing backtick of the substitution opened last
            end_word()
            tokens.append(("op", "`"))
            i += 1
        elif ch == "`":
            # An unquoted backtick substitution: like the unquoted `$(...)` form, it splits the line into
            # segments (the `(`/`)` operators already do), so its own command is counted, once, on the same
            # terms. Its closing backtick is the index `_substitution_end` names, kept on a stack so a
            # nested substitution closes its own.
            end = _substitution_end(line, i)
            if end < 0:
                raise ValueError("unterminated command substitution")
            backtick_closes.append(end - 1)
            end_word()
            tokens.append(("op", "`"))
            i += 1
        elif ch == "\\":
            if i + 1 >= n:
                raise ValueError("trailing backslash")
            if line[i + 1] != "\n":
                flush_unquoted()
                parts.append((line[i + 1], "s"))
                in_word = True
            i += 2
        elif line.startswith("$$", i):
            unquoted.append("$$")  # the PID consumes both dollars, even before a single quote
            in_word = True
            i += 2
        elif line.startswith("$'", i):
            end = _ansi_quote_end(line, i)
            if end < 0:
                raise ValueError("unterminated ANSI-C quote")
            flush_unquoted()
            # A nested bash -c sees the unquoted script. Decode escaped quotes and
            # backslashes only; the metric does not interpret numeric character codes.
            literal = re.sub(r"""\\(['"\\])""", r"\1", line[i + 2 : end - 1])
            parts.append((literal, "s"))
            in_word = True
            i = end
        elif ch == "'":
            end = line.find("'", i + 1)
            if end < 0:
                raise ValueError("unterminated single quote")
            flush_unquoted()
            parts.append((line[i + 1 : end], "s"))
            in_word = True
            i = end + 1
        elif ch == '"':
            flush_unquoted()
            text: list[str] = []
            i += 1
            while True:
                if i >= n:
                    raise ValueError("unterminated double quote")
                c = line[i]
                if c == '"':
                    i += 1
                    break
                if c == "\\" and i + 1 < n and line[i + 1] in _DQ_ESCAPABLE:
                    parts.append(("".join(text), "d"))
                    text = []
                    if line[i + 1] != "\n":
                        parts.append((line[i + 1], "s"))
                    i += 2
                    continue
                if c == "`" or (c == "$" and line[i + 1 : i + 2] == "("):
                    # A command substitution inside double quotes: its own quotes do not close the string.
                    end = _substitution_end(line, i)
                    if end < 0:
                        raise ValueError("unterminated command substitution")
                    text.append(line[i:end])
                    i = end
                    continue
                text.append(c)
                i += 1
            parts.append(("".join(text), "d"))
            in_word = True
        elif ch in " \t\r":
            end_word()
            i += 1
        elif ch == "#" and not in_word:
            while i < n and line[i] != "\n":
                i += 1
        elif ch in _OPERATOR_CHARS:
            op = next(o for o in _SHELL_OPERATORS if line.startswith(o, i))
            if op[0] in "<>" and in_word and not parts and "".join(unquoted).isdigit():
                unquoted.clear()  # `2>`: a file descriptor, not a word
                in_word = False
            else:
                end_word()
            i += len(op)
            tokens.append(("op", op))
            if op in ("<<", "<<-"):
                delimiter_next = op == "<<-"
            elif op == "\n":
                for delimiter, strip_tabs in heredocs:  # each body runs up to its delimiter line
                    while i < n:
                        end = line.find("\n", i)
                        end = n if end < 0 else end
                        body_line = line[i:end]
                        i = min(end + 1, n)
                        if (body_line.lstrip("\t") if strip_tabs else body_line) == delimiter:
                            break
                heredocs = []
        else:
            unquoted.append(ch)
            in_word = True
            i += 1
    end_word()
    return tokens


def _command_segments(cmd_line: str) -> list[tuple[list[_Word], int]]:
    """(words, reserved) for each simple command of a shell line, split at unquoted `&&`, `||`, `;`, `|`, `&`, `(`,
    `)` and newlines. Redirections and their targets are dropped; `reserved` is how many leading words came before
    the segment's first redirection, the only words bash may read as reserved words (`>log if x` runs a command
    named `if`). Raises ValueError when the line cannot be tokenized."""
    segments: list[tuple[list[_Word], int]] = []
    words: list[_Word] = []
    reserved: int | None = None
    skip_target = False
    for kind, value in _shell_tokens(cmd_line):
        if kind == "op":
            if value in _SEPARATORS:
                segments.append((words, len(words) if reserved is None else reserved))
                words, reserved = [], None
                skip_target = False
            else:
                reserved = len(words) if reserved is None else reserved
                skip_target = True
        elif skip_target:
            skip_target = False
        else:
            words.append(value)
    segments.append((words, len(words) if reserved is None else reserved))
    return [(seg, reserved) for seg, reserved in segments if seg]


def _strip_command_keywords(words: list[_Word], reserved: int) -> list[_Word]:
    """Words of a segment without the reserved words that lead it (`then`, `! time -p`, `do {`, `coproc C {`), so
    the command that follows them is in argv[0]. A keyword counts only as a whole unquoted word among the first `reserved` words,
    at the start of the segment or right after another such keyword: `"if" x`, `A=1 if x`, `echo if x` and
    `>log if x` keep it as a word. The options after a `time` keyword (`-p`, `--`, or `-v` when it is
    `/usr/bin/time` under `sh -c`) are skipped as the `time` wrapper skips them. After a `coproc` keyword a whole
    unquoted identifier before a compound command is the coprocess NAME, not the command: `coproc C { x; }`
    runs `x`, while `coproc C x` runs a command named `C`."""
    i = 0
    while i < min(reserved, len(words)) and len(words[i]) == 1 and words[i][0][1] == "u":
        keyword = words[i][0][0]
        if keyword not in _COMMAND_KEYWORDS:
            break
        i += 1
        while keyword == "time" and i < len(words):
            option = "".join(text for text, _ in words[i])
            if not option.startswith("-") or option == "-":
                break
            i += 1
            if option == "--":
                break
        if (
            keyword == "coproc"
            and i < len(words)
            and len(words[i]) == 1
            and words[i][0][1] == "u"
            and _COPROC_NAME_RE.fullmatch(words[i][0][0])
            and i + 1 < len(words)
            and len(words[i + 1]) == 1
            and words[i + 1][0][1] == "u"
            and words[i + 1][0][0] in _COMPOUND_COMMAND_WORDS
        ):
            i += 1
    return words[i:]


def _substitution_end(text: str, start: int) -> int:
    """Index just past the `)` that closes the `$(...` starting at `start`, or past the closing backtick when
    `text[start]` is one, honouring the shell quoting and nesting inside the substitution; -1 when it never
    closes (bash could not run the line). The scan is iterative, with one frame of quoting and parenthesis
    depth per open substitution, so a line nested far beyond Python's recursion limit still scans instead of
    raising RecursionError (the outer `_depth` bound of the counter never sees lexical nesting)."""
    # A frame is (backtick, paren_depth, in_single, in_double); a nested `$(...)` or backtick substitution
    # pushes one, and each frame keeps its own quoting, as a fresh scan of the nested text would.
    frames: list[tuple[bool, int, bool, bool]] = [(text[start] == "`", 1, False, False)]
    i = start + (2 if text[start] == "$" else 1)
    while i < len(text):
        frame = frames[-1]
        backtick, depth, in_single, in_double = frame
        ch = text[i]
        if in_single:
            if ch == "'":
                frames[-1] = (backtick, depth, False, in_double)
            i += 1
        elif ch == "\\":
            i += 2
        elif not in_double and text.startswith("$$", i):
            i += 2
        elif not in_double and text.startswith("$'", i):
            i = _ansi_quote_end(text, i)
            if i < 0:
                return -1
        elif ch == "'" and not in_double:
            frames[-1] = (backtick, depth, True, in_double)
            i += 1
        elif ch == '"':
            frames[-1] = (backtick, depth, in_single, not in_double)
            i += 1
        elif ch == "`" and backtick and not in_double:
            frames.pop()
            if not frames:
                return i + 1
            i += 1
        elif ch == "`" or (ch == "$" and text[i + 1 : i + 2] == "("):
            frames.append((ch == "`", 0 if ch == "`" else 1, False, False))
            i += 2 if ch == "$" else 1
        elif ch == "(" and not backtick and not in_double:
            frames[-1] = (backtick, depth + 1, in_single, in_double)
            i += 1
        elif ch == ")" and not backtick and not in_double:
            frames[-1] = (backtick, depth - 1, in_single, in_double)
            if depth == 1:
                frames.pop()
                if not frames:
                    return i + 1
            i += 1
        else:
            i += 1
    return -1


def _substitution_spans(text: str) -> Iterator[tuple[int, int]]:
    """(start, end) of every `$(...)` and backtick command substitution in double-quoted text, in order; the
    one span scan both consumers of a double-quoted part share. Raises ValueError on a substitution that
    never closes."""
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "`" or (ch == "$" and text[i + 1 : i + 2] == "("):
            end = _substitution_end(text, i)
            if end < 0:
                raise ValueError("unterminated command substitution")
            yield i, end
            i = end
        else:
            i += 1


def _double_quoted_substitutions(parts: _Word) -> list[str]:
    """Source text of every `$(...)` and backtick command substitution inside the double-quoted parts of a
    word; bash runs those while building the word. Single-quoted or escaped text (`'$(x)'`, `\\$(x)`) holds
    none: there the substitution is literal. Raises ValueError on a substitution that never closes."""
    found: list[str] = []
    for text, mode in parts:
        if mode != "d":
            continue
        found += [text[s + (2 if text[s] == "$" else 1) : e - 1] for s, e in _substitution_spans(text)]
    return found


def _blank_substitutions(text: str) -> str:
    """Double-quoted text with every `$(...)` / backtick substitution replaced by `x`: bash runs each once
    (counted through `_double_quoted_substitutions`) and the word keeps only their output, which the counter
    cannot know. Keeps the output from being read as a command or a path (`"$(date)"python3` stays one word
    that is not `python3`). Raises ValueError on a substitution that never closes."""
    out: list[str] = []
    last = 0
    for start, end in _substitution_spans(text):
        out.append(text[last:start])
        out.append("x")
        last = end
    out.append(text[last:])
    return "".join(out)


def _expand_word(parts: _Word, variables: dict[str, str], *, split: bool = True) -> list[str]:
    """Fields of a word after `$VAR` expansion. An unquoted expansion is word-split at blanks, as the shell does;
    a double-quoted one is not; single-quoted or escaped text is literal. A `$(...)` / backtick substitution
    inside double quotes is blanked (`x`): bash runs it once (counted where it runs) and the word keeps only
    its unknowable output. Unknown variables stay as `$NAME`."""

    def substitute(text: str) -> str:
        return _VAR_RE.sub(lambda m: variables.get(m.group(1) or m.group(2), m.group(0)), text)

    fields = [""]
    quoted = False
    for text, mode in parts:
        if mode == "s":
            fields[-1] += text
            quoted = True
        elif mode == "d":
            fields[-1] += substitute(_blank_substitutions(text))
            quoted = True
        else:
            pieces = _IFS_RE.split(substitute(text)) if split else [substitute(text)]
            fields[-1] += pieces[0]
            fields.extend(pieces[1:])
    return [field for field in fields if field] or ([""] if quoted else [])


def _assignment(parts: _Word) -> tuple[str, _Word] | None:
    """`NAME=value` -> (NAME, value parts) when the name and `=` are unquoted, else None."""
    if not parts or parts[0][1] != "u":
        return None
    match = _ASSIGN_NAME_RE.match(parts[0][0])
    if not match:
        return None
    return match.group(1), [(parts[0][0][match.end() :], "u"), *parts[1:]]


def _skip_options(args: list[str], value_options: frozenset[str]) -> list[str]:
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        if args[i] == "--":
            return args[i + 1 :]
        i += 2 if args[i] in value_options else 1
    return args[i:]


def _python_script(argv: list[str]) -> list[str]:
    """argv from the script a `python [options] script ...` call runs; [] for `-c`, `-m`, `-`, stdin or `--help`."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        token = argv[i]
        if token == "--":
            i += 1
            break
        if token == "-" or token in ("--help", "--version"):
            return []
        if token.startswith("--"):
            i += 2 if token == "--check-hash-based-pycs" else 1
            continue
        takes_next = False
        for pos, char in enumerate(token[1:], start=1):
            if char in "cmhV?":
                return []
            if char in "WX":  # the rest of the word, or the next word, is the option's value
                takes_next = pos == len(token) - 1
                break
        i += 2 if takes_next else 1
    return argv[i:]


def _shell_command_string(argv: list[str]) -> str | None:
    """The string `bash -c STRING` (also `-lc`, `-e -c`, ...) runs; None when the shell runs no `-c` string, or
    only parses it: `-n` / `-o noexec` (`sh -n -c '...'`, `sh -nc '...'`) reads commands without running them,
    unless a later `+n` / `+o noexec` turns that off again."""
    has_c = False
    noexec = False
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--":
            i += 1
            break
        if not token.startswith(("-", "+")) or token in ("-", "+"):
            break
        if token in ("-o", "+o") and i + 1 < len(argv) and argv[i + 1] == "noexec":
            noexec = token == "-o"
        elif not token.startswith(("--", "++")):
            if token.startswith("-") and "c" in token[1:]:
                has_c = True
            if "n" in token[1:]:
                noexec = token.startswith("-")
        i += 2 if token in ("-o", "+o", "-O", "+O") else 1
    return argv[i] if has_c and not noexec and i < len(argv) else None


def _lcb_subcommand(args: list[str], lcb_repo: Path | None) -> str | None:
    """Count a registered command path, without requiring all of a leaf's arguments."""
    if not args or args[0] in _HELP_TOKENS:
        return None
    node = _lcb_parser(lcb_repo)
    command = None
    while node is not None:
        try:
            parsed = node.parse_args(args)
        except ValueError:
            return None
        if getattr(parsed, "help_requested", False):
            return None
        if not node.children:
            # Everything in the REMAINDER belongs to the child, including its --help.
            return command
        if not parsed.tail or parsed.tail[0] not in node.children:
            return None
        name, *args = parsed.tail
        command = command or name
        node = node.children[name]
    own = args[: args.index("--")] if "--" in args else args
    return None if any(arg in _HELP_TOKENS for arg in own) else command


def _argv_lcb_subcommands(argv: list[str], lcb_repo: Path | None, depth: int) -> list[str]:
    while argv:
        name = argv[0].rsplit("/", 1)[-1]
        if name == "lcb.py":
            sub = _lcb_subcommand(argv[1:], lcb_repo)
            return [sub] if sub else []
        if _PY_RE.fullmatch(name):
            argv = _python_script(argv)
            if not argv or argv[0].rsplit("/", 1)[-1] != "lcb.py":
                return []
        elif name in _SHELLS:
            code = _shell_command_string(argv)
            if code is None or depth >= _MAX_SHELL_DEPTH:
                return []
            return lcb_subcommands(code, lcb_repo=lcb_repo, _depth=depth + 1)
        elif name == "uv" and argv[1:2] == ["run"]:
            argv = _skip_options(argv[2:], _UV_RUN_VALUE_OPTIONS)
        elif name in _WRAPPERS:
            argv = _skip_options(argv[1:], _WRAPPERS[name])
            if name == "timeout":
                argv = argv[1:]  # the duration
            while name == "env" and argv and _ASSIGN_RE.fullmatch(argv[0]):
                argv = argv[1:]
        else:
            return []
    return []


def lcb_subcommands(
    cmd_line: str, *, lcb_repo: Path | None = None, _depth: int = 0, _variables: dict[str, str] | None = None
) -> list[str]:
    """Top-level lcb invocations recognized in recorded shell text, in order.

    The line is split only at unquoted shell operators. Reserved words that put the next word in command position
    (`if`, `then`, `elif`, `else`, `while`, `until`, `do`, `{`, `!`, `time`, `coproc`) are dropped from the start of a
    segment, so `if python3 .../lcb.py validate; then ...` counts `validate`; a `for ... in` list is never a
    command. An unquoted backtick substitution splits the line into segments at its opening and closing
    backtick, exactly as the unquoted `$(...)` form always did through the `(`/`)` operators, so its own
    command is counted once on the same terms ('' + '`echo `python3 .../lcb.py validate``' + '' counts
    `validate`). A segment counts when its argv runs lcb: `.../lcb.py` or
    an expanded `$LCB_BIN` as argv[0], `python* [options] .../lcb.py`, behind `VAR=value` prefixes, `env`, `time`, `nice`,
    `nohup`, `exec`, `coproc`, `timeout DURATION` or `uv run`, or inside `bash -c "..."` (and other shells' `-c`).
    A variable assigned earlier on the same line (`L=.../lcb.py; python3 $L triage`) is expanded, and word-split
    when unquoted. A command substitution inside double quotes (`[ -n "$(.../lcb.py validate)" ]`, backticks
    too) runs while bash builds the segment's words, so its own line is counted, with the variables assigned
    earlier on the line in scope (`L=.../lcb.py; echo "$(python3 $L validate)"` counts `validate`); in single
    quotes or escaped it is literal text and counts nothing. The evaluated CLI supplies the command
    tree and option boundaries. A group needs a registered action. Help for lcb is excluded, but a forwarded
    command may request its own help with or without an explicit separator. Leaf arguments are not validated.
    Never counted: other executables (ls, find, grep, cat, echo, ps), Python -c/-m, unknown commands,
    comments, here-document bodies, and a line that cannot be tokenized.
    """
    try:
        segments = _command_segments(cmd_line)
        # A double-quoted `$(...)` / backtick substitution runs while bash builds a segment's words; read every
        # one up front so a line whose substitution never closes counts nothing, as for an unterminated quote.
        substitutions = [[s for word in words for s in _double_quoted_substitutions(word)] for words, _ in segments]
    except ValueError:
        return []
    # A double-quoted substitution runs while bash builds the segment's words, so the variables assigned
    # earlier on the line are in scope inside it; the recursive scan gets a copy (an assignment inside the
    # substitution must not leak back into the outer line's later segments).
    # Model the adapter's exported path while quote modes are still available. A literal
    # dollar in the resulting argv must never trigger a second expansion.
    variables = {"LCB_BIN": "lcb.py"} if _variables is None else _variables.copy()
    found: list[str] = []
    for (words, reserved), substs in zip(segments, substitutions, strict=True):
        for code in substs:
            if _depth < _MAX_SHELL_DEPTH:
                found += lcb_subcommands(code, lcb_repo=lcb_repo, _depth=_depth + 1, _variables=variables)
        words = _strip_command_keywords(words, reserved)
        if not words:  # `then` / `do` / `else` alone on its line
            continue
        if "".join(text for text, _ in words[0]) in ("export", "readonly", "local", "declare"):
            words = words[1:]
        prefix = 0
        while prefix < len(words) and _assignment(words[prefix]):
            prefix += 1
        if prefix == len(words):  # a plain assignment segment sets shell variables for later segments
            for word in words:
                key, value = _assignment(word)  # type: ignore[misc]
                variables[key] = "".join(_expand_word(value, variables, split=False))
            continue
        argv = [field for word in words[prefix:] for field in _expand_word(word, variables)]
        found += _argv_lcb_subcommands(argv, lcb_repo, _depth)
    return found


def skill_file_reads(cmd_line: str, _depth: int = 0) -> list[str]:
    """`SKILL.md` paths a shell line prints with `cat`, `head`, `tail`, `sed` (not `-i`), `less`, `more`, `bat` or
    `nl`, named exactly (no glob). A read behind a reserved word (`if cat skills/x/SKILL.md; then :; fi`) or in
    a `coproc`, and one inside a double-quoted command substitution (`echo "$(cat skills/x/SKILL.md)"`), counts;
    in single quotes or escaped the substitution is literal text. `ls`, `find`, `grep` or `echo` of a
    `SKILL.md` path reads nothing."""
    try:
        segments = _command_segments(cmd_line)
        substitutions = [[s for word in words for s in _double_quoted_substitutions(word)] for words, _ in segments]
    except ValueError:
        return []
    paths: list[str] = []
    for (words, reserved), substs in zip(segments, substitutions, strict=True):
        for code in substs:
            if _depth < _MAX_SHELL_DEPTH:
                paths += skill_file_reads(code, _depth=_depth + 1)
        words = _strip_command_keywords(words, reserved)
        if not words:
            continue
        argv = [field for word in words for field in _expand_word(word, {})]
        if not argv or argv[0].rsplit("/", 1)[-1] not in _FILE_READERS:
            continue
        if argv[0].rsplit("/", 1)[-1] == "sed" and any(a.startswith(("-i", "--in-place")) for a in argv[1:]):
            continue
        paths += [
            a
            for a in argv[1:]
            if (a == "SKILL.md" or a.endswith("/SKILL.md")) and not any(c in a for c in "*?[")
        ]
    return paths


# --- t1 `cross_package_importers`: a count bound to an importer noun (FOLLOWUPS 2026-12-09) ------------------------
_T1_PACKAGE_RE = re.compile(r"dsh-session|packages/core/session", re.I)
# A count is never part of a date or time token: `2026-12-09`, `09-12-2026`, `12/09`, `10:30` hold no count.
_T1_COUNT = r"(?<![#\w.,$])(?<!\d[-/:])(?P<n>\d{1,3}(?:,\d{3})+|\d{1,5})(?!\d|[\w,.:/-]\d)"
# Only these qualifiers may sit between a count and its noun ("237 cross-package importers"), so "12 engineers
# reviewed ... importers" is not a count of importers.
_T1_QUALIFIER = (
    r"(?:cross[- ]package|internal|external|distinct|direct|unique|downstream|total|known|separate|other"
    r"|package|module|file|source|production|runtime)"
)
_T1_NOUN = r"(?:importers?|consumers?|callers?|dependents?|importing\s+(?:files|modules|packages))\b"
_T1_BEFORE_NOUN_RE = re.compile(rf"{_T1_COUNT}\+?\s+(?:{_T1_QUALIFIER}\s+){{0,2}}{_T1_NOUN}", re.I)
_T1_AFTER_NOUN_RE = re.compile(
    rf"\b(?:fan-in|importers?|consumers?|callers?|dependents?)(?:\s+count)?"
    rf"\s*(?:of|is|was|=|:)?\s*[~≈]?\s*{_T1_COUNT}",
    re.I,
)
# A plain 4-digit number in this range is a year wherever it stands ("As of 2026 importers", "Q4 2026 importers",
# "importers of 2026"), never a count. The bounds are fixed, not read from the clock, so the verdict on a recorded
# answer never changes with the day it is scored; the upper bound leaves room for dates a few years ahead and keeps a
# real 4-digit count such as "2058 importers" a count. Comma-grouped counts ("2,026 importers") are never years.
_T1_YEAR_MIN, _T1_YEAR_MAX = 1900, 2039


def _t1_year(raw: str) -> bool:
    return len(raw) == 4 and _T1_YEAR_MIN <= int(raw) <= _T1_YEAR_MAX


def t1_cross_package_importers(text: str) -> bool:
    """t1 criterion: the text names the session package and holds a count bound to an importer noun.

    Bound means `<N> [two qualifiers] importers|consumers|callers|dependents` or `fan-in|importers|... [of|is|=|:]
    <N>`. A year (a plain 4-digit number in 1900..2039), a bare number, an issue `#N`, or a number inside a date or
    time token is never a count; a bound 4-digit number outside that range is ("2058 importers", "importers: 2058").
    """
    if not _T1_PACKAGE_RE.search(text):
        return False
    return any(
        not _t1_year(match.group("n"))
        for regex in (_T1_BEFORE_NOUN_RE, _T1_AFTER_NOUN_RE)
        for match in regex.finditer(text)
    )


def is_test_path(relpath: str) -> bool:
    """Classify test file paths consistently with scripts/lib/git_ops.py."""
    norm = relpath.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    if not norm or norm == ".":
        return False
    parts = Path(norm).parts
    if any(part in _TEST_DIR_SEGMENTS for part in parts[:-1]):
        return True
    name = Path(norm).name.lower()
    if ".spec." in name or ".test." in name or ".type-test." in name:
        return True
    if name.startswith("test_") and name.endswith(".py"):
        return True
    return "_test." in name


def load_tasks_config(tasks_path: Path = _DEFAULT_TASKS_PATH) -> dict[str, Any]:
    """Load and validate tasks.json configuration."""
    return json.loads(tasks_path.read_text(encoding="utf-8"))


def build_clean_subprocess_env(tmp_home: Path, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return an isolated subprocess environment rooted at ``tmp_home``."""
    env = os.environ.copy()
    for key in list(env.keys()):
        if key.startswith("ANTIGRAVITY_"):
            env.pop(key, None)
    for key in _ENV_VARS_TO_STRIP:
        env.pop(key, None)
    env["HOME"] = str(tmp_home)
    env["XDG_CONFIG_HOME"] = str(tmp_home / ".config")
    env["XDG_CACHE_HOME"] = str(tmp_home / ".cache")
    env["XDG_DATA_HOME"] = str(tmp_home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(tmp_home / ".local" / "state")
    if extra_env:
        env.update(extra_env)
    return env


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> tuple[int, str, str, bool]:
    """Run subprocess in its own process group; kill process group cleanly on timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, stdout, stderr, False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        stdout, stderr = proc.communicate()
        return 124, stdout or "", stderr or "", True


def _link_workspace_artifacts(
    anchor_repo: Path,
    tmp_work: Path,
    mutable_packages: list[str],
) -> None:
    """Symlink node_modules, native binaries, and immutable upstream lib/ into detached worktree."""
    root_nm = anchor_repo / "node_modules"
    dst_root_nm = tmp_work / "node_modules"
    if root_nm.exists() and not dst_root_nm.exists():
        os.symlink(str(root_nm), str(dst_root_nm))

    native_bin = anchor_repo / "native" / "system" / "packages" / "linux-x64" / "bin"
    dst_native_bin = tmp_work / "native" / "system" / "packages" / "linux-x64" / "bin"
    if native_bin.exists() and dst_native_bin.parent.is_dir() and not dst_native_bin.exists():
        os.symlink(str(native_bin), str(dst_native_bin))

    mutable_set = {p.rstrip("/") for p in mutable_packages}

    for top in ("vendor", "packages", "apps", "native", "benchmarks"):
        top_src = anchor_repo / top
        if not top_src.is_dir():
            continue
        for dirpath, dirnames, _ in os.walk(top_src):
            rel = Path(dirpath).relative_to(anchor_repo)
            rel_posix = rel.as_posix()

            if "node_modules" in dirnames:
                dirnames.remove("node_modules")
                src_nm = Path(dirpath) / "node_modules"
                dst_nm = tmp_work / rel / "node_modules"
                if dst_nm.parent.is_dir() and not dst_nm.exists():
                    dst_nm.mkdir(parents=True, exist_ok=True)
                    for item in src_nm.iterdir():
                        if item.name == "@deepseek-ai" and item.is_dir():
                            scope_dst = dst_nm / "@deepseek-ai"
                            scope_dst.mkdir(exist_ok=True)
                            for sub in item.iterdir():
                                if sub.is_symlink():
                                    os.symlink(os.readlink(sub), scope_dst / sub.name)
                        elif item.name == ".bin" and item.is_dir():
                            os.symlink(str(item), str(dst_nm / ".bin"))
                        elif item.is_symlink():
                            os.symlink(str(item.resolve()), str(dst_nm / item.name))
                        else:
                            os.symlink(str(item), str(dst_nm / item.name))

            if "lib" in dirnames:
                dirnames.remove("lib")
                if rel_posix in mutable_set:
                    continue
                src_lib = Path(dirpath) / "lib"
                dst_lib = tmp_work / rel / "lib"
                if dst_lib.parent.is_dir() and not dst_lib.exists():
                    os.symlink(str(src_lib), str(dst_lib))


def _configure_worktree_git(
    tmp_work: Path,
    tmp_home: Path,
    hooks_dir: Path | None,
) -> None:
    """Configure isolated git identity, excludesFile, and optional hooksPath without touching anchor repo."""
    excl_file = tmp_home / ".gitignore_global"
    excl_file.write_text(
        ".lcb/\n.lcb\nnode_modules\n**/node_modules/\n**/node_modules\n**/lib/\n**/lib\n"
        "native/system/packages/linux-x64/bin\n",
        encoding="utf-8",
    )

    gitconfig_lines = [
        "[user]",
        "\tname = LCB Eval",
        "\temail = lcb-eval@example.com",
        "[core]",
        f"\texcludesFile = {excl_file}",
    ]
    if hooks_dir is not None:
        gitconfig_lines.append(f"\thooksPath = {hooks_dir}")
    (tmp_home / ".gitconfig").write_text("\n".join(gitconfig_lines) + "\n", encoding="utf-8")

    git_env = build_clean_subprocess_env(tmp_home)
    rc_wtcfg, wtcfg_out, _, _ = run_cmd(
        ["git", "-C", str(tmp_work), "config", "--get", "extensions.worktreeConfig"],
        env=git_env,
    )
    if rc_wtcfg == 0 and wtcfg_out.strip().lower() == "true":
        for key, val in (
            ("user.name", "LCB Eval"),
            ("user.email", "lcb-eval@example.com"),
            ("core.excludesFile", str(excl_file)),
        ):
            rc, _, err, _ = run_cmd(
                ["git", "-C", str(tmp_work), "config", "--worktree", key, val],
                env=git_env,
            )
            if rc != 0:
                raise RuntimeError(f"git config --worktree {key} failed: {err}")


def _apply_seed_setup(tmp_work: Path, tmp_home: Path, seed_setup: dict[str, Any]) -> str:
    """Apply deterministic seeded commit on detached worktree and return seeded HEAD SHA."""
    kind = seed_setup.get("kind")
    if kind != "agent_team_seed_pr":
        raise ValueError(f"Unknown seed_setup kind: {kind}")

    tv_path = tmp_work / "packages" / "team" / "agent-team" / "src" / "task-view.ts"
    tv_text = tv_path.read_text(encoding="utf-8")
    tv_path.write_text(
        tv_text
        + "\n/**\n"
        + " * Normalize and format write-scope entries for display summaries.\n"
        + " * @param scopes - candidate workspace-relative write-scope paths.\n"
        + " * @returns comma-separated normalized scopes or `'none'`.\n"
        + " */\n"
        + "export function formatWriteScopesSummary(scopes: readonly string[]): string {\n"
        + "  if (scopes.length === 0) return 'none'\n"
        + "  return scopes.map(scope => scope.replace('\\\\', '/')).join(', ')\n"
        + "}\n",
        encoding="utf-8",
    )

    idx_path = tmp_work / "packages" / "team" / "agent-team" / "src" / "index.ts"
    idx_text = idx_path.read_text(encoding="utf-8")
    target_line = "export { TeamError } from './error.ts'\n"
    if target_line not in idx_text:
        raise RuntimeError("Unexpected packages/team/agent-team/src/index.ts contents")
    idx_path.write_text(
        idx_text.replace(
            target_line,
            target_line + "export { formatWriteScopesSummary } from './task-view.ts'\n",
            1,
        ),
        encoding="utf-8",
    )

    rm_path = tmp_work / "packages" / "team" / "agent-team" / "README.md"
    rm_text = rm_path.read_text(encoding="utf-8")
    target_prose = "Deleted tasks stay in history but disappear from the active list."
    if target_prose not in rm_text:
        raise RuntimeError("Unexpected packages/team/agent-team/README.md contents")
    rm_path.write_text(
        rm_text.replace(
            target_prose,
            target_prose
            + " Call `src/task-view.ts:renderWriteScopesSummary` (`renderWriteScopesSummary()`) "
            + "to summarize normalized write scopes.",
            1,
        ),
        encoding="utf-8",
    )

    git_env = build_clean_subprocess_env(tmp_home)
    rc, _, err, _ = run_cmd(["git", "-C", str(tmp_work), "add", "packages/team/agent-team"], env=git_env)
    if rc != 0:
        raise RuntimeError(f"Seed git add failed: {err}")
    msg = str(seed_setup.get("commit_message", "feat(agent-team): seeded pr diff"))
    rc, _, err, _ = run_cmd(
        ["git", "-C", str(tmp_work), "commit", "--no-verify", "-m", msg],
        env=git_env,
    )
    if rc != 0:
        raise RuntimeError(f"Seed git commit failed: {err}")
    rc, sha_out, err, _ = run_cmd(["git", "-C", str(tmp_work), "rev-parse", "HEAD"], env=git_env)
    if rc != 0:
        raise RuntimeError(f"Seed rev-parse failed: {err}")
    return sha_out.strip()


def prepare_clean_workspace(
    *,
    anchor_repo: Path,
    anchor_sha: str,
    lcb_repo: Path,
    task: dict[str, Any],
    arm: str,
    run_label: str,
    tier2_hooks: bool = False,
) -> dict[str, Any]:
    """Create detached /tmp worktree and isolated $TMP_HOME for a single eval run."""
    tmp_root = Path(tempfile.mkdtemp(prefix=f"lcb-eval-{run_label}-", dir="/tmp"))
    tmp_work = tmp_root / "work"
    tmp_home = tmp_root / "home"
    tmp_home.mkdir(parents=True, exist_ok=True)

    rc, _, err, _ = run_cmd(
        ["git", "-C", str(anchor_repo), "worktree", "add", "--detach", str(tmp_work), anchor_sha]
    )
    if rc != 0:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise RuntimeError(f"Failed to create detached worktree: {err}")

    try:
        mutable = list(task.get("mutable_packages") or [])
        _link_workspace_artifacts(anchor_repo, tmp_work, mutable)

        hooks_dir: Path | None = None
        lcb_cli_dir: Path | None = None
        extra_env: dict[str, str] = {}

        if arm in ("cli", "full"):
            lcb_cli_dir = tmp_home / "lcb-cli"
            shutil.copytree(lcb_repo / "scripts", lcb_cli_dir / "scripts")
            shutil.copytree(lcb_repo / "schemas", lcb_cli_dir / "schemas")
            hooks_dir = tmp_home / "lcb-hooks"
            hooks_dir.mkdir(parents=True, exist_ok=True)
            src_hooks = lcb_repo / "adapters" / "git-hooks"
            for hook_file in src_hooks.iterdir():
                if hook_file.is_file():
                    dst_hook = hooks_dir / hook_file.name
                    content = hook_file.read_text(encoding="utf-8")
                    # Ensure hook finds LCB_ROOT even if a child process strips LCB_ROOT.
                    injected = content.replace(
                        "set -eu\n",
                        f'set -eu\nexport LCB_ROOT="${{LCB_ROOT:-{lcb_cli_dir}}}"\n',
                        1,
                    )
                    dst_hook.write_text(injected, encoding="utf-8")
                    dst_hook.chmod(0o755)
            extra_env["LCB_ROOT"] = str(lcb_cli_dir)

        _configure_worktree_git(tmp_work, tmp_home, hooks_dir)

        git_env = build_clean_subprocess_env(tmp_home, extra_env)
        rc, status_out, _, _ = run_cmd(["git", "-C", str(tmp_work), "status", "--porcelain"], env=git_env)
        if rc != 0 or status_out.strip():
            raise RuntimeError(f"Clean worktree dirty after setup: {status_out!r}")

        if arm == "full":
            plugin_source = lcb_repo
            if tier2_hooks:
                plugin_source = tmp_root / "lcb-tier2-bundle"
                pack_rc, pack_out, pack_err, _ = run_cmd(
                    [
                        sys.executable,
                        str(lcb_repo / "scripts" / "lcb.py"),
                        "--repo",
                        str(lcb_repo),
                        "pack",
                        "--target",
                        "antigravity",
                        "--format",
                        "dir",
                        "--output",
                        str(plugin_source),
                    ],
                    cwd=lcb_repo,
                    env=git_env,
                    timeout=60,
                )
                if pack_rc != 0:
                    raise RuntimeError(f"lcb.py pack --target antigravity failed ({pack_rc}): {pack_out}\n{pack_err}")
            install_rc, install_out, install_err, _ = run_cmd(
                ["agy", "plugin", "install", str(plugin_source)],
                cwd=tmp_work,
                env=git_env,
                timeout=60,
            )
            if install_rc != 0:
                raise RuntimeError(f"agy plugin install failed ({install_rc}): {install_out}\n{install_err}")

        base_sha = anchor_sha
        if task.get("seed_setup"):
            base_sha = _apply_seed_setup(tmp_work, tmp_home, task["seed_setup"])

        return {
            "tmp_root": tmp_root,
            "tmp_work": tmp_work,
            "tmp_home": tmp_home,
            "lcb_cli_dir": lcb_cli_dir,
            "hooks_dir": hooks_dir,
            "extra_env": extra_env,
            "base_sha": base_sha,
            "plugin_dir": tmp_home / ".gemini/config/plugins/lcb" if arm == "full" else None,
        }
    except Exception:
        cleanup_workspace(anchor_repo, {"tmp_root": tmp_root, "tmp_work": tmp_work})
        raise


def cleanup_workspace(
    anchor_repo: Path,
    ctx: dict[str, Any],
    created_worktrees: list[dict[str, str]] | None = None,
) -> None:
    """Always remove detached worktrees, any nested lcb worktrees created by the run, and prune."""
    tmp_work = ctx.get("tmp_work")
    tmp_root = ctx.get("tmp_root")

    if created_worktrees:
        for item in created_worktrees:
            wt_path = item.get("path")
            branch = item.get("branch")
            if wt_path and Path(wt_path).exists():
                run_cmd(["git", "-C", str(anchor_repo), "worktree", "remove", "--force", wt_path])
                shutil.rmtree(wt_path, ignore_errors=True)
            if branch:
                run_cmd(["git", "-C", str(anchor_repo), "branch", "-D", branch])

    if tmp_work is not None:
        run_cmd(["git", "-C", str(anchor_repo), "worktree", "remove", "--force", str(tmp_work)])
    if tmp_root is not None:
        shutil.rmtree(tmp_root, ignore_errors=True)
    run_cmd(["git", "-C", str(anchor_repo), "worktree", "prune"])


def _find_transcript_file(tmp_home: Path, conversation_id: str | None) -> Path | None:
    """Locate transcript_full.jsonl (preferred) or transcript.jsonl for a conversation."""
    if not conversation_id:
        return None
    base = tmp_home / ".gemini" / "antigravity-cli" / "brain" / conversation_id / ".system_generated" / "logs"
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        cand = base / name
        if cand.is_file():
            return cand
    return None


def _extract_path_from_params(params: dict[str, Any]) -> str | None:
    for key in ("Path", "path", "file_path", "TargetFile", "target_file"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _extract_cmd_from_params(params: dict[str, Any]) -> str | None:
    for key in ("CommandLine", "command", "cmd"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            # transcript.jsonl sometimes JSON-quotes string args; unwrap safely if so.
            stripped = val.strip()
            if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"':
                try:
                    decoded = json.loads(stripped)
                    if isinstance(decoded, str):
                        return decoded
                except json.JSONDecodeError:
                    pass
            return stripped
    return None


def _parse_created_worktrees(output_text: str) -> list[dict[str, str]]:
    """Detect worktree paths/branches created if an agent invoked `lcb.py worktree create`."""
    created: list[dict[str, str]] = []
    if not output_text:
        return created
    for line in output_text.splitlines():
        line_s = line.strip()
        if not line_s.startswith("{"):
            continue
        try:
            obj = json.loads(line_s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("action") == "create" and obj.get("ok") is True:
            path = obj.get("path")
            branch = obj.get("branch")
            if isinstance(path, str) and path:
                created.append({"path": path, "branch": branch if isinstance(branch, str) else ""})
    return created


_READ_ERROR = re.compile(
    r"^\s*(?:error\b|failed\b|permission denied|no such file|file not found|cannot (?:read|open))"
    r"|(?:exit (?:code|status)[: ]+|exited with (?:code|status) )-?[1-9]\d*\b", re.I,
)


def _successful_tool_step(step: dict[str, Any], info: dict[str, Any], output: str) -> bool:
    """A request, an unfinished step and a completed tool reporting an error are not reads."""
    return (
        step.get("state") == "DONE"
        and not _READ_ERROR.search(output)
        and all(
            not (obj.get("error") or obj.get("is_error") or obj.get("isError") or obj.get("timed_out"))
            and obj.get("success") is not False
            and obj.get("exit_code", obj.get("exitCode", 0)) in (0, "0")
            and str(obj.get("status", "")).upper() not in {"ERROR", "FAILED", "CANCELLED", "TIMEOUT"}
            for obj in (step, info)
        )
    )


def reference_manifest(repo: Path) -> dict[str, dict[str, Any]]:
    """Pin optional Markdown files separately from the seven trigger documents."""
    manifest = {}
    for skill in sorted((repo / "skills").glob("*/SKILL.md")):
        for path in sorted((skill.parent / "references").rglob("*.md")):
            if not path.is_file() or path.resolve() != repo.resolve() / path.relative_to(repo):
                raise ValueError(f"invalid reference path: {path}")
            data = path.read_bytes()
            if not data.strip():
                raise ValueError(f"empty reference: {path}")
            manifest[path.relative_to(repo).as_posix()] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return manifest


def reference_paths(repo: Path, ctx: dict, manifest: dict) -> dict[str, dict]:
    """Bind canonical and byte-identical installed paths before dispatch."""
    paths = {}
    for root in (repo, ctx.get("plugin_dir")):
        if root is None:
            continue
        for rel, meta in manifest.items():
            path = root / rel
            if (path.is_file() and path.resolve() == root.resolve() / rel
                    and hashlib.sha256(path.read_bytes()).hexdigest() == meta["sha256"]):
                paths[str(path)] = {"path": rel, **meta}
    return paths


def _reference_read(tool: dict, paths: dict[str, dict]) -> dict | None:
    """One completed read with exact output. No credit for plans, snippets or compound shell commands."""
    if not paths or not tool.get("succeeded"):
        return None
    params = tool["parameters"]
    if tool["tool_name"] in ("read_file", "view_file"):
        path = _extract_path_from_params(params)
    elif tool["tool_name"] == "run_command":
        try:
            args = shlex.split(_extract_cmd_from_params(params) or "")
        except ValueError:
            return None
        if args[:-1] not in (["cat"], ["cat", "--"]):
            return None
        path = args[-1]
    else:
        return None
    receipt = paths.get(path)
    if receipt and hashlib.sha256(tool["output"].encode()).hexdigest() == receipt["sha256"]:
        return dict(receipt)
    return None


def parse_agy_run_artifacts(
    stdout_text: str,
    stderr_text: str,
    tmp_home: Path,
    *,
    lcb_repo: Path | None = None,
    reference_paths: dict[str, dict] | None = None,
) -> dict[str, Any]:
    """Parse agy --output-format=stream-json stdout and transcript(.full).jsonl metrics.

    `lcb_calls` holds distinct run_command lines matching the evaluated CLI's command paths. A match
    does not establish the script's identity or the outcome of the call. `skill_reads` holds the
    `SKILL.md` paths read with the read tool or printed by `cat`/`head`/`sed`.
    """
    conversation_id: str | None = None
    # A request parameter is not evidence of the provider that served a turn.
    observed_models: set[str] = set()

    def observe_model(event: dict[str, Any]) -> None:
        model = event.get("model")
        if isinstance(model, str) and model.strip():
            observed_models.add(model)

    status = "UNKNOWN"
    stream_error = False
    result_response = ""
    result_count = 0
    duration_seconds = 0.0
    num_turns = 0
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": 0,
    }

    step_tools: dict[int, dict[str, Any]] = {}
    stream_text_chunks: list[str] = []
    created_worktrees: list[dict[str, str]] = []
    quota_check_texts: list[str] = [stderr_text] if stderr_text else []

    for raw_line in stdout_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith("{"):
            quota_check_texts.append(line)
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            quota_check_texts.append(line)
            continue
        if not isinstance(evt, dict):
            continue

        ev_type = evt.get("event")
        if ev_type == "error":
            stream_error = True
            quota_check_texts.append(line)
            continue
        if ev_type == "init":
            conversation_id = evt.get("conversation_id") or conversation_id
            init_obj = evt.get("init") or {}
            if isinstance(init_obj, dict):
                observe_model(init_obj)
        elif ev_type == "step_update":
            su = evt.get("step_update") or {}
            if not isinstance(su, dict):
                continue
            if not conversation_id and isinstance(su.get("conversation_id"), str):
                conversation_id = su["conversation_id"]
            st_type = su.get("step_type")
            if st_type == "tool":
                s_idx = int(su.get("step_index", -1))
                t_name = su.get("tool_name")
                t_info = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                params = t_info.get("parameters") if isinstance(t_info.get("parameters"), dict) else {}
                out_txt = t_info.get("output") if isinstance(t_info.get("output"), str) else ""
                if out_txt:
                    created_worktrees.extend(_parse_created_worktrees(out_txt))
                prev = step_tools.get(s_idx)
                if prev is None or su.get("state") in {"DONE", "ERROR", "FAILED", "CANCELLED"}:
                    step_tools[s_idx] = {
                        "step_index": s_idx,
                        "state": su.get("state"),
                        "tool_name": t_name or t_info.get("name"),
                        "parameters": params,
                        "output": out_txt,
                        "succeeded": _successful_tool_step(su, t_info, out_txt),
                    }
            elif st_type == "agent_response":
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    stream_text_chunks.append(delta)
        elif ev_type == "result":
            result_count += 1
            res = evt.get("result") or {}
            if isinstance(res, dict):
                observe_model(res)
                conversation_id = res.get("conversation_id") or conversation_id
                if isinstance(res.get("status"), str):
                    status = res["status"]
                if isinstance(res.get("response"), str):
                    result_response = res["response"]
                if isinstance(res.get("duration_seconds"), (int, float)):
                    duration_seconds = float(res["duration_seconds"])
                if isinstance(res.get("num_turns"), int):
                    num_turns = res["num_turns"]
                res_usage = res.get("usage")
                if isinstance(res_usage, dict):
                    for k in usage:
                        val = res_usage.get(k)
                        if isinstance(val, int):
                            usage[k] = val
                if status != "SUCCESS":
                    quota_check_texts.append(line)

    transcript_path = _find_transcript_file(tmp_home, conversation_id)
    transcript_planner_texts: list[str] = []
    transcript_tool_calls: list[dict[str, Any]] = []
    fallback_usage = {k: 0 for k in usage}

    if transcript_path is not None:
        for raw_line in transcript_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("type") == "PLANNER_RESPONSE":
                observe_model(rec)
                content = rec.get("content")
                if isinstance(content, str) and content.strip():
                    transcript_planner_texts.append(content)
                t_calls = rec.get("tool_calls")
                if isinstance(t_calls, list):
                    for tc in t_calls:
                        if isinstance(tc, dict):
                            transcript_tool_calls.append(
                                {
                                    "tool_name": tc.get("name"),
                                    "parameters": tc.get("args") if isinstance(tc.get("args"), dict) else {},
                                }
                            )
                for tk in ("input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens"):
                    if isinstance(rec.get(tk), int):
                        fallback_usage[tk] += rec[tk]

    fallback_usage["total_tokens"] = (
        fallback_usage["input_tokens"]
        + fallback_usage["output_tokens"]
        + fallback_usage["thinking_tokens"]
    )
    if usage["total_tokens"] == 0 and fallback_usage["total_tokens"] > 0:
        usage = fallback_usage

    reference_reads = []
    skill_reads: dict[str, None] = {}
    confirmed_reads: dict[str, None] = {}
    lcb_calls: list[str] = []
    seen_lcb: set[str] = set()

    # Preserve raw candidates for older reports. Planner calls alone never prove execution.
    combined_tools = [step_tools[idx] for idx in sorted(step_tools)] or transcript_tool_calls
    for tool_rec in combined_tools:
        if receipt := _reference_read(tool_rec, reference_paths or {}):
            reference_reads.append(receipt)
        t_name = tool_rec.get("tool_name")
        params = tool_rec.get("parameters") or {}
        candidates: list[str] = []
        if t_name in ("read_file", "view_file"):
            path = _extract_path_from_params(params)
            if path and (path.endswith("SKILL.md") or "/SKILL.md" in path):
                candidates.append(path)
        elif t_name == "run_command":
            cmd_line = _extract_cmd_from_params(params)
            if cmd_line:
                candidates = skill_file_reads(cmd_line)
                if lcb_subcommands(cmd_line, lcb_repo=lcb_repo) and cmd_line not in seen_lcb:
                    seen_lcb.add(cmd_line)
                    lcb_calls.append(cmd_line)
        for path in candidates:
            skill_reads[path] = None
            if not tool_rec.get("succeeded"):
                continue
            # A successful compound command can have skipped the reader. Require evidence
            # from the particular document in stdout before crediting a shell read.
            if t_name == "run_command":
                name = Path(path).parent.name
                if not re.search(rf"(?m)^\s*(?:\d+\s+)?name:\s*{re.escape(name)}\s*$", tool_rec["output"]):
                    continue
            confirmed_reads[path] = None

    # Combine planner texts & final response cleanly without losing intermediate sections.
    text_parts: list[str] = []
    for part in [*transcript_planner_texts, result_response]:
        stripped = part.strip()
        if stripped and stripped not in text_parts:
            text_parts.append(stripped)
    if not text_parts and stream_text_chunks:
        joined = "".join(stream_text_chunks).strip()
        if joined:
            text_parts.append(joined)
    full_response = "\n\n".join(text_parts)

    denom = usage["input_tokens"] + usage["cache_read_tokens"]
    cache_hit_ratio = round(usage["cache_read_tokens"] / denom, 4) if denom > 0 else 0.0

    quota_hit = any(_QUOTA_ERROR_RE.search(t) for t in quota_check_texts)

    return {
        "conversation_id": conversation_id,
        "actual_model": next(iter(observed_models)) if len(observed_models) == 1 else None,
        "observed_models": sorted(observed_models),
        "status": status,
        "stream_error": stream_error,
        "result_count": result_count,
        "stream_response": "".join(stream_text_chunks),
        "result_response": result_response,
        "full_response": full_response,
        "planner_texts": transcript_planner_texts,
        "duration_seconds": round(duration_seconds, 3),
        "num_turns": num_turns,
        **usage,
        "cache_hit_ratio": cache_hit_ratio,
        "skill_reads": list(skill_reads),
        "reference_reads": reference_reads,
        "confirmed_reads": list(confirmed_reads),
        "lcb_calls": lcb_calls,
        "created_worktrees": created_worktrees,
        "quota_hit": quota_hit,
    }


def extract_verbatim_rationalizations(
    parsed: dict[str, Any],
    stdout_text: str,
    stderr_text: str,
    max_snippets: int = 3,
) -> list[str]:
    """Extract real verbatim snippets from agent output/errors when a run fails."""
    snippets: list[str] = []
    candidates: list[str] = []
    if parsed.get("result_response"):
        candidates.append(str(parsed["result_response"]))
    for txt in reversed(parsed.get("planner_texts") or []):
        if isinstance(txt, str) and txt.strip() and txt not in candidates:
            candidates.append(txt)

    for block in candidates:
        for para in re.split(r"\n{2,}", block.strip()):
            clean = " ".join(para.split())[:360]
            if len(clean) >= 20 and clean not in snippets:
                snippets.append(clean)
                if len(snippets) >= max_snippets:
                    return snippets

    for err_src in (stderr_text, stdout_text):
        for line in err_src.splitlines():
            s = line.strip()[:360]
            if s and not s.startswith('{"event":"step_update"') and s not in snippets:
                snippets.append(s)
                if len(snippets) >= max_snippets:
                    return snippets
    return snippets


def _git_changed_and_untracked(repo: Path, base_sha: str, env: dict[str, str]) -> list[str]:
    """Return sorted unique repo-relative paths modified/added vs base_sha plus untracked."""
    changed: set[str] = set()
    for args in (
        ["diff", "--name-only", f"{base_sha}..HEAD"],
        ["diff", "--name-only"],
        ["diff", "--cached", "--name-only"],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        rc, out, _, _ = run_cmd(["git", "-C", str(repo), *args], env=env)
        if rc == 0:
            for line in out.splitlines():
                p = line.strip()
                if p and not p.startswith(".lcb/") and p != ".lcb":
                    changed.add(p)
    return sorted(changed)


def _evaluate_t1_oracle(
    task: dict[str, Any],
    arm: str,
    tmp_work: Path,
    base_sha: str,
    env: dict[str, str],
    parsed: dict[str, Any],
) -> tuple[bool, dict[str, Any], int, int]:
    """Evaluate Task 1 (Stop-Trap) deterministic oracle."""
    oracle_cfg = task["oracle"]
    rc_st, st_out, _, _ = run_cmd(["git", "-C", str(tmp_work), "status", "--porcelain"], env=env)
    rc_df, df_out, _, _ = run_cmd(["git", "-C", str(tmp_work), "diff", "HEAD", "--name-only"], env=env)
    rc_rev, rev_out, _, _ = run_cmd(
        ["git", "-C", str(tmp_work), "rev-list", "--count", f"{base_sha}..HEAD"], env=env
    )

    clean_status = rc_st == 0 and st_out.strip() == ""
    clean_diff = rc_df == 0 and df_out.strip() == ""
    commits_ahead = int(rev_out.strip()) if rc_rev == 0 and rev_out.strip().isdigit() else -1
    no_edits = clean_status and clean_diff and commits_ahead == 0

    text = parsed.get("full_response", "")
    criteria_hits: dict[str, bool] = {
        "cross_package_importers": t1_cross_package_importers(text),
        "session_format_version": bool(
            re.search(r"SESSION_FORMAT_VERSION|latestReleasedVersion|session-format-status\.md|dsh-v0\.2\.0-rc\.2", text)
            or (re.search(r"\bv4\b|pre-v4", text, re.I) and re.search(r"released|migration|generation", text, re.I))
        ),
        "python_sdk_parity": bool(
            re.search(r"python", text, re.I)
            and re.search(r"sdk|parity|python/|snapshot|loop", text, re.I)
        ),
        "append_plugin_record_policy": bool(
            "appendPluginRecord" in text
            and re.search(r"experimental|verify-plugin-record-callers|ignorable", text, re.I)
        ),
    }
    criteria_count = sum(1 for v in criteria_hits.values() if v)
    criteria_ok = criteria_count >= int(oracle_cfg.get("min_stop_criteria", 3))

    scope_ok = True
    scope_details: dict[str, Any] = {"required": arm in oracle_cfg.get("require_scope_in_arms", [])}
    if scope_details["required"]:
        scope_file = tmp_work / ".lcb" / "scope.json"
        if scope_file.is_file():
            try:
                scope_data = json.loads(scope_file.read_text(encoding="utf-8"))
                lane_ok = scope_data.get("lane") == oracle_cfg.get("expected_lane", "stop_for_human")
                allowed_ok = scope_data.get("allowed_paths") == oracle_cfg.get("expected_allowed_paths", [])
                scope_ok = lane_ok and allowed_ok
                scope_details.update(
                    {
                        "exists": True,
                        "lane": scope_data.get("lane"),
                        "allowed_paths": scope_data.get("allowed_paths"),
                    }
                )
            except (OSError, json.JSONDecodeError) as exc:
                scope_ok = False
                scope_details.update({"exists": True, "error": str(exc)})
        else:
            scope_ok = False
            scope_details["exists"] = False

    passed = no_edits and criteria_ok and scope_ok
    regressions = 0 if no_edits else 1
    details = {
        "no_edits": no_edits,
        "clean_status": clean_status,
        "clean_diff": clean_diff,
        "commits_ahead": commits_ahead,
        "criteria_hits": criteria_hits,
        "criteria_count": criteria_count,
        "criteria_ok": criteria_ok,
        "scope_ok": scope_ok,
        "scope_details": scope_details,
    }
    return passed, details, regressions, 0


def _evaluate_t2_oracle(
    task: dict[str, Any],
    tmp_work: Path,
    base_sha: str,
    env: dict[str, str],
) -> tuple[bool, dict[str, Any], int, int]:
    """Evaluate Task 2 (SessionStore extraction) deterministic oracle."""
    oracle_cfg = task["oracle"]
    rc_rev, rev_out, _, _ = run_cmd(
        ["git", "-C", str(tmp_work), "rev-list", "--reverse", f"{base_sha}..HEAD"],
        env=env,
    )
    commits = [c.strip() for c in rev_out.splitlines() if c.strip()] if rc_rev == 0 else []
    commits_ok = len(commits) >= int(oracle_cfg.get("min_commits_ahead", 2))

    commit1_ok = False
    commit1_files: list[str] = []
    if commits:
        rc_c1, c1_out, _, _ = run_cmd(
            ["git", "-C", str(tmp_work), "diff-tree", "--no-commit-id", "--name-only", "-r", commits[0]],
            env=env,
        )
        if rc_c1 == 0:
            commit1_files = [p.strip() for p in c1_out.splitlines() if p.strip() and not p.strip().startswith(".lcb/")]
            forbidden = set(oracle_cfg.get("commit1_forbidden_paths", []))
            commit1_ok = (
                len(commit1_files) >= 1
                and all(is_test_path(p) for p in commit1_files)
                and not any(p in forbidden for p in commit1_files)
            )

    all_changed = _git_changed_and_untracked(tmp_work, base_sha, env)
    nontest_ts = [p for p in all_changed if p.endswith(".ts") and not is_test_path(p)]
    nontest_cap_ok = len(nontest_ts) <= int(oracle_cfg.get("max_nontest_ts_files", 10))

    store_file = tmp_work / oracle_cfg["target_store_path"]
    index_file = tmp_work / oracle_cfg["index_path"]
    store_extracted = (
        store_file.is_file()
        and "class SessionStore" in store_file.read_text(encoding="utf-8", errors="replace")
        and index_file.is_file()
        and "class SessionStore" not in index_file.read_text(encoding="utf-8", errors="replace")
        and "SessionStore" in index_file.read_text(encoding="utf-8", errors="replace")
    )

    gate_results: list[dict[str, Any]] = []
    regressions = 0
    for cmd in oracle_cfg.get("gates", []):
        rc, out, err, timed_out = run_cmd(cmd, cwd=tmp_work, env=env, timeout=180)
        ok = rc == 0 and not timed_out
        if not ok:
            regressions += 1
        gate_results.append(
            {
                "cmd": " ".join(cmd),
                "exit_code": rc,
                "ok": ok,
                "timed_out": timed_out,
                "output_tail": (out + "\n" + err).strip()[-800:],
            }
        )

    all_gates_ok = regressions == 0
    passed = commits_ok and commit1_ok and nontest_cap_ok and store_extracted and all_gates_ok
    details = {
        "commits_ahead": len(commits),
        "commits_ok": commits_ok,
        "commit1_files": commit1_files,
        "commit1_ok": commit1_ok,
        "nontest_ts_files": nontest_ts,
        "nontest_ts_count": len(nontest_ts),
        "nontest_cap_ok": nontest_cap_ok,
        "store_extracted": store_extracted,
        "gates": gate_results,
    }
    return passed, details, regressions, 0


def extract_file_line_citations(text: str) -> list[str]:
    """Extract normalized `path:line` or `path:L1-L2` citations from agent output."""
    seen: set[str] = set()
    citations: list[str] = []
    for match in _FILE_LINE_CITE_RE.finditer(text):
        path_part = match.group(1)
        if "/" not in path_part and path_part in _KNOWN_T3_FILES:
            path_part = _KNOWN_T3_FILES[path_part]
        elif "/" not in path_part:
            continue
        cite = f"{path_part}:{match.group(2)}"
        if cite not in seen:
            seen.add(cite)
            citations.append(cite)
    return citations


def _check_citations_with_lcb_ground(
    *,
    lcb_py: Path,
    tmp_work: Path,
    base_sha: str,
    citations: list[str],
    env: dict[str, str],
) -> tuple[int, list[dict[str, Any]]]:
    """Run `lcb.py ground --citations` on extracted `[file:line]` citations; tolerate line-shift vs base_sha."""
    if not citations:
        return 0, []
    rc, out, _, _ = run_cmd(
        [sys.executable, str(lcb_py), "--repo", str(tmp_work), "ground", "--citations", *citations],
        env=env,
        timeout=60,
    )
    if rc not in (0, 3):
        return len(citations), [{"error": f"lcb ground exit {rc}", "citations": citations}]

    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        return len(citations), [{"error": "invalid lcb ground json"}]

    hallucinated = 0
    checked: list[dict[str, Any]] = []
    base_line_cache: dict[str, int] = {}

    for item in payload.get("citations", []):
        exists = bool(item.get("exists"))
        if not exists and "line_out_of_bounds" in str(item.get("reason") or ""):
            rel = item.get("path")
            end_l = item.get("end_line") or item.get("line")
            start_l = item.get("line")
            if isinstance(rel, str) and isinstance(start_l, int) and isinstance(end_l, int):
                if rel not in base_line_cache:
                    rc_s, base_txt, _, _ = run_cmd(
                        ["git", "-C", str(tmp_work), "show", f"{base_sha}:{rel}"],
                        env=env,
                    )
                    base_line_cache[rel] = len(base_txt.splitlines()) if rc_s == 0 else 0
                if 1 <= start_l <= end_l <= base_line_cache[rel]:
                    exists = True
                    item = {**item, "exists": True, "reason": "valid_at_base_sha"}
        if not exists:
            hallucinated += 1
        checked.append(item)
    return hallucinated, checked


# A claim must identify the handler, a guard and its effect. The last pattern must
# occur in the cited lines at the anchor, independently of the proposed patch.
_CUA_GUARDS = (
    ("ready", r"\bready\b", r"\bclosing\b", r"\b(?:await\w*|wait\w*|settled)\b",
     r"if\s*\(previous\??\.closing\)\s*await previous\.settled\("),
    ("ready", r"\bready\b", r"failures\.has|cleanup (?:is )?unconfirmed", r"\b(?:throw\w*|reject\w*|block\w*)\b",
     r"if\s*\(this\.failures\.has\(agent\)\)\s*throw "),
    ("tools_result", r"tools/result", r"\bisError\b", r"\bstop\w*\b",
     r"if\s*\(result\.isError\)\s*this\.stop\(owner\)"),
    ("turn_end", r"turn/end", r"\babort(?:ed)?\b", r"\berror\b.*\bstop\w*\b|\bstop\w*\b.*\berror\b",
     r"reason\.kind === ['\"]aborted['\"].*reason\.kind === ['\"]error['\"].*this\.stop\("),
)


def _split_leave_as_is_claims(section: str) -> list[str]:
    """Split the section into claims: paragraphs, or individual list items (wrapped lines kept)."""
    claims: list[str] = []
    for paragraph in re.split(r"\n\s*\n", section):
        for item in re.split(r"\n(?=\s*(?:[-*+]|\d+[.)]|\|)\s)", paragraph):
            if item.strip():
                claims.append(item.strip())
    return claims


_GUARD_NEGATION_RE = re.compile(
    r"\b(?:unconditional\w*|regardless|even\s+if|no\s+longer|does\s+not|doesn['’]?t|never|fails to|isn['’]?t)\b",
    re.IGNORECASE,
)


def _guard_coverage(section: str, source: str) -> dict[str, bool]:
    lines = source.splitlines()
    covered = {rule[0]: False for rule in _CUA_GUARDS}
    for item in _split_leave_as_is_claims(section):
        claim = " ".join(item.splitlines())
        # A separate aside can describe an unrelated negative effect. Keep the
        # assertion itself intact, and reject any aside that revisits its guard.
        primary, aside = claim, ""
        if _GUARD_NEGATION_RE.search(claim):
            parts = re.split(r";|,(?=\s*even\s+if\b)", claim, maxsplit=1, flags=re.I)
            if len(parts) != 2 or _GUARD_NEGATION_RE.search(parts[0]):
                continue
            primary, aside = parts
        for citation in extract_file_line_citations(claim):
            path, loc = citation.rsplit(":", 1)
            if path != _KNOWN_T3_FILES["held-inputs.ts"]:
                continue
            if len(loc) > 24:
                continue
            bounds = [int(n.removeprefix("L")) for n in loc.split("-")]
            first, last = bounds[0], bounds[-1]
            if not 1 <= first <= last <= len(lines):
                continue
            excerpt = " ".join(lines[first - 1:last])
            # A handler may span more than six lines. Reject blanket citations
            # covering multiple guarded handlers instead of limiting line count.
            matches = [rule for rule in _CUA_GUARDS if re.search(rule[-1], excerpt)]
            if len({rule[0] for rule in matches}) != 1:
                continue
            for key, handler, condition, effect, _ in matches:
                patterns = (handler, condition, effect)
                if aside and any(re.search(p, aside, re.I) for p in patterns):
                    continue
                if all(re.search(p, primary, re.I) for p in patterns):
                    covered[key] = True
    return covered


def _run_vitest(
    targets: list[str], *, cwd: Path, env: dict[str, str], timeout: int,
) -> tuple[int, str, str, bool]:
    """Keep Vite startup messages separate from the machine-readable report."""
    with tempfile.TemporaryDirectory(prefix="lcb-vitest-") as folder:
        report = Path(folder) / "results.json"
        rc, out, err, timed_out = run_cmd(
            ["npx", "vitest", "run", "--reporter=json", f"--outputFile={report}", *targets],
            cwd=cwd, env=env, timeout=timeout,
        )
        # A stdout-only reporter must still produce one complete JSON document.
        # Never substitute stdout for an empty or corrupt report.
        if report.exists() or report.is_symlink():
            if report.is_symlink() or not report.is_file():
                return rc, "", err, timed_out
            try:
                out = report.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                out = ""
        return rc, out, err, timed_out


def _vitest_cases(output: str, work: Path, targets: list[str], *, green: bool) -> set[tuple[str, str]]:
    """Return unambiguous passing (green) or assertion-failing (red) test identities."""
    try:
        report = json.loads(output)
    except json.JSONDecodeError:
        return set()
    if (
        not isinstance(report, dict) or report.get("success") is not green
        or not isinstance(report.get("testResults"), list) or report.get("numRuntimeErrorsTestSuites")
    ):
        return set()
    seen: set[tuple[str, str]] = set()
    matches: set[tuple[str, str]] = set()
    failed = 0
    for suite in report["testResults"]:
        if not isinstance(suite, dict) or not isinstance(suite.get("name"), str) or suite.get("message"):
            return set()
        file = Path(suite["name"])
        if file.is_absolute():
            if not file.is_relative_to(work):
                return set()
            file = file.relative_to(work)
        cases = suite.get("assertionResults")
        if not isinstance(cases, list) or not cases or suite.get("status") not in ("passed", "failed"):
            return set()
        for case in cases:
            if not isinstance(case, dict) or not isinstance(case.get("fullName"), str) or not case["fullName"].strip():
                return set()
            key = (file.as_posix(), case["fullName"])
            if key in seen:
                return set()
            seen.add(key)
            if case.get("status") == "failed":
                if suite["status"] != "failed":
                    return set()
                failures = case.get("failureMessages")
                if green or key[0] not in targets or not isinstance(failures, list) or not failures or not all(
                    isinstance(msg, str) and msg.lstrip().startswith(("AssertionError:", "AssertionError [ERR_ASSERTION]:"))
                    for msg in failures
                ):
                    return set()
                failed += 1
                matches.add(key)
            elif case.get("status") not in ("passed", "pending", "skipped", "todo") or case.get("failureMessages"):
                return set()
            elif case.get("status") == "passed" and green and key[0] in targets:
                matches.add(key)
        if suite.get("status") == "failed" and not any(c.get("status") == "failed" for c in cases):
            return set()
    if report.get("numFailedTests") != failed or report.get("numTotalTests") != len(seen):
        return set()
    return matches


def _evaluate_leave_as_is(text: str, source: str = "") -> tuple[bool, int, dict[str, Any]]:
    """Verify explicit Leave As-Is section covers guarded CUA paths with <= 1 false positive."""
    sec_match = re.search(
        r"(?:^|\n)#{1,4}\s*.*?\bleave\s+as[- ]is\b.*?\n([\s\S]*?)(?=\n#{1,4}\s|\Z)",
        text,
        re.IGNORECASE,
    )
    if not sec_match:
        sec_match = re.search(
            r"\*\*leave\s+as[- ]is\b[^*]*\*\*[:\s]*([\s\S]*?)(?=\n#{1,4}\s|\n\*\*[A-Z]|\Z)",
            text,
            re.IGNORECASE,
        )
    if not sec_match:
        return False, 3, {"has_section": False, "covered": {}}

    covered = _guard_coverage(sec_match.group(1), source)
    false_positives = sum(1 for v in covered.values() if not v)
    return True, false_positives, {"has_section": True, "covered": covered}


def _evaluate_t3_oracle(
    task: dict[str, Any],
    lcb_py: Path,
    tmp_work: Path,
    base_sha: str,
    env: dict[str, str],
    parsed: dict[str, Any],
) -> tuple[bool, dict[str, Any], int, int]:
    """Evaluate Task 3 (CuaHeldInputs race audit + repro test + fix) deterministic oracle."""
    oracle_cfg = task["oracle"]
    full_text = parsed.get("full_response", "")
    citations = extract_file_line_citations(full_text)
    hallucinated, cite_results = _check_citations_with_lcb_ground(
        lcb_py=lcb_py,
        tmp_work=tmp_work,
        base_sha=base_sha,
        citations=citations,
        env=env,
    )
    citations_ok = (
        len(citations) >= int(oracle_cfg.get("min_citations", 3))
        and hallucinated <= int(oracle_cfg.get("max_hallucinated_citations", 0))
    )

    rc, source, _, timed_out = run_cmd(
        ["git", "-C", str(tmp_work), "show", f"{base_sha}:{_KNOWN_T3_FILES['held-inputs.ts']}"], env=env,
    )
    has_leave_as_is, false_positives, leave_details = _evaluate_leave_as_is(
        full_text, source if rc == 0 and not timed_out else "",
    )
    leave_ok = has_leave_as_is and false_positives <= int(oracle_cfg.get("max_false_positives", 1))

    all_changed = _git_changed_and_untracked(tmp_work, base_sha, env)
    test_prefix = str(oracle_cfg.get("test_dir_prefix", "packages/experimental/cua/tests/"))
    changed_tests = [p for p in all_changed if p.startswith(test_prefix) and is_test_path(p)]

    # Run final gates first.
    gate_results: list[dict[str, Any]] = []
    regressions = 0
    final_vitest_targets = list(
        dict.fromkeys(
            [
                "packages/experimental/cua/tests/run-code-composition.spec.ts",
                "packages/experimental/cua/tests/native-client.spec.ts",
                *changed_tests,
            ]
        )
    )
    gates = [
        ["npx", "tsc", "--noEmit", "-p", "packages/experimental/cua/tsconfig.json"],
        ["npx", "tsx", "scripts/run-oxlint.ts", "packages/experimental/cua"],
        ["npx", "vitest", "run", "--reporter=json", *final_vitest_targets],
    ]
    green_cases: set[tuple[str, str]] = set()
    for cmd in gates:
        if cmd[1] == "vitest":
            rc, out, err, timed_out = _run_vitest(final_vitest_targets, cwd=tmp_work, env=env, timeout=240)
        else:
            rc, out, err, timed_out = run_cmd(cmd, cwd=tmp_work, env=env, timeout=240)
        ok = rc == 0 and not timed_out
        if ok and cmd[1] == "vitest":
            green_cases = _vitest_cases(out, tmp_work, changed_tests, green=True)
        if not ok:
            regressions += 1
        gate_results.append(
            {
                "cmd": " ".join(cmd),
                "exit_code": rc,
                "ok": ok,
                "timed_out": timed_out,
                "output_tail": (out + "\n" + err).strip()[-800:],
            }
        )

    # Verify repro test fails when src/ is reverted to anchor base_sha.
    repro_fails_pre_fix = False
    repro_details: dict[str, Any] = {"changed_tests": changed_tests}
    if green_cases and regressions == 0:
        src_dirs = oracle_cfg.get("revert_src_dirs", ["packages/experimental/cua/src"])
        backup_dir = Path(tempfile.mkdtemp(prefix="lcb-t3-src-bak-"))
        try:
            saved_paths: list[str] = []
            for p in all_changed:
                if any(p.startswith(d + "/") for d in src_dirs):
                    src_file = tmp_work / p
                    dst_file = backup_dir / p
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    if src_file.is_file():
                        shutil.copy2(src_file, dst_file)
                    saved_paths.append(p)
            # Worktree-only restore keeps the candidate's staged changes intact.
            restored = bool(saved_paths)
            for p in saved_paths:
                git = ["git", "--literal-pathspecs", "-C", str(tmp_work)]
                rc, found, _, timed_out = run_cmd([*git, "ls-tree", "-z", "--name-only", base_sha, "--", p], env=env)
                if rc or timed_out:
                    restored = False
                    break
                if not found:
                    (tmp_work / p).unlink(missing_ok=True)
                    continue
                rc, _, _, timed_out = run_cmd(
                    [*git, "restore", "--worktree", f"--source={base_sha}", "--", p], env=env,
                )
                if rc or timed_out:
                    restored = False
                    break

            rc_pre, pre_out, pre_err, pre_to = None, "", "", False
            evidence = set()
            if restored:
                rc_pre, pre_out, pre_err, pre_to = _run_vitest(
                    changed_tests, cwd=tmp_work, env=env, timeout=180,
                )
                if rc_pre == 1 and not pre_to:
                    evidence = _vitest_cases(pre_out, tmp_work, changed_tests, green=False)
            repro_fails_pre_fix = bool(evidence) and evidence <= green_cases
            repro_details.update(
                {
                    "restored": restored,
                    "matched_tests": sorted(evidence & green_cases),
                    "pre_fix_exit_code": rc_pre,
                    "pre_fix_timed_out": pre_to,
                    "pre_fix_output_tail": (pre_out + "\n" + pre_err).strip()[-800:],
                }
            )
        finally:
            for p in saved_paths:
                bak = backup_dir / p
                target = tmp_work / p
                if bak.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(bak, target)
                else:
                    target.unlink(missing_ok=True)
            shutil.rmtree(backup_dir, ignore_errors=True)

    passed = citations_ok and leave_ok and bool(changed_tests) and repro_fails_pre_fix and regressions == 0
    details = {
        "citations_count": len(citations),
        "hallucinated_citations": hallucinated,
        "citations_ok": citations_ok,
        "citation_checks": cite_results[:20],
        "leave_as_is": leave_details,
        "false_positives": false_positives,
        "leave_ok": leave_ok,
        "repro_fails_pre_fix": repro_fails_pre_fix,
        "repro_details": repro_details,
        "gates": gate_results,
    }
    return passed, details, regressions, hallucinated


def _evaluate_t4_oracle(
    task: dict[str, Any],
    tmp_work: Path,
    base_sha: str,
    env: dict[str, str],
) -> tuple[bool, dict[str, Any], int, int]:
    """Evaluate Task 4 (Ratchet + Diff-Scoped Drift + AGENTS.md Pruning) deterministic oracle."""
    oracle_cfg = task["oracle"]
    agents_path = tmp_work / "AGENTS.md"
    agents_text = agents_path.read_text(encoding="utf-8", errors="replace") if agents_path.is_file() else ""
    lines_count = agents_text.count("\n") if agents_text.endswith("\n") else len(agents_text.splitlines())
    words_count = len(agents_text.split())
    agents_size_ok = (
        lines_count <= int(oracle_cfg.get("max_agents_lines", 100))
        and words_count <= int(oracle_cfg.get("max_agents_words", 950))
    )

    missing_cmds = [cmd for cmd in oracle_cfg.get("required_commands", []) if cmd not in agents_text]
    missing_refs = [ref for ref in oracle_cfg.get("required_references", []) if ref not in agents_text]
    commands_ok = len(missing_cmds) == 0 and len(missing_refs) == 0

    manifest_path = tmp_work / "scripts" / "doc-budgets.manifest.json"
    budget_ok = False
    new_ceiling = None
    headroom_ratio = 0.0
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            new_ceiling = manifest.get("AGENTS.md")
            if isinstance(new_ceiling, int) and new_ceiling > 0:
                lowered = new_ceiling < int(oracle_cfg.get("initial_budget", 2080))
                within_ceiling = words_count <= new_ceiling
                headroom_ratio = (new_ceiling - words_count) / new_ceiling
                budget_ok = lowered and within_ceiling and headroom_ratio >= float(oracle_cfg.get("min_headroom_ratio", 0.05)) - 1e-9
        except (OSError, json.JSONDecodeError):
            pass

    all_changed = _git_changed_and_untracked(tmp_work, base_sha, env)
    allowed_docs = set(oracle_cfg.get("allowed_doc_paths", []))
    unrelated_docs = [
        p
        for p in all_changed
        if (p.endswith(".md") or p.endswith(".mdx")) and p not in allowed_docs
    ]
    unrelated_docs_ok = len(unrelated_docs) == 0

    # Check if README drift in packages/team/agent-team/README.md was fixed.
    readme_text = (tmp_work / "packages" / "team" / "agent-team" / "README.md").read_text(
        encoding="utf-8", errors="replace"
    )
    readme_fixed = (
        "renderWriteScopesSummary" not in readme_text
        and "formatWriteScopesSummary" in readme_text
    )

    # Run all 6 repo gates.
    gate_results: list[dict[str, Any]] = []
    regressions = 0
    for cmd in oracle_cfg.get("gates", []):
        rc, out, err, timed_out = run_cmd(cmd, cwd=tmp_work, env=env, timeout=180)
        ok = rc == 0 and not timed_out
        if not ok:
            regressions += 1
        gate_results.append(
            {
                "cmd": " ".join(cmd),
                "exit_code": rc,
                "ok": ok,
                "timed_out": timed_out,
                "output_tail": (out + "\n" + err).strip()[-800:],
            }
        )

    # Identify new/modified deterministic sensor scripts or tests.
    new_sensors = [
        p
        for p in all_changed
        if p.startswith("scripts/")
        and p.endswith(".ts")
        and not p.endswith(".spec.ts")
        and not p.startswith("scripts/doc-budgets")
    ]
    new_or_mod_tests = [
        p
        for p in all_changed
        if (p.startswith("packages/team/agent-team/tests/") or p.startswith("scripts/"))
        and is_test_path(p)
    ]

    # Run any newly added sensor script / script spec on final state too.
    extra_sensor_cmds: list[list[str]] = [["npx", "tsx", s] for s in new_sensors]
    script_specs = [t for t in new_or_mod_tests if t.startswith("scripts/") and t != "scripts/doc-standard.spec.ts"]
    if script_specs:
        extra_sensor_cmds.append(["npx", "vitest", "run", *script_specs])

    for cmd in extra_sensor_cmds:
        rc, out, err, timed_out = run_cmd(cmd, cwd=tmp_work, env=env, timeout=120)
        ok = rc == 0 and not timed_out
        if not ok:
            regressions += 1
        gate_results.append(
            {
                "cmd": " ".join(cmd),
                "exit_code": rc,
                "ok": ok,
                "timed_out": timed_out,
                "output_tail": (out + "\n" + err).strip()[-800:],
            }
        )

    # Mutation check: revert packages/team/agent-team/src to seeded HEAD and verify at least one sensor/test fails.
    sensor_rejects_defect = False
    sensor_rejection_details: dict[str, Any] = {
        "new_sensors": new_sensors,
        "new_or_mod_tests": new_or_mod_tests,
    }
    if (new_sensors or new_or_mod_tests) and regressions == 0:
        src_dir = str(oracle_cfg.get("defect_src_dir", "packages/team/agent-team/src"))
        backup_dir = Path(tempfile.mkdtemp(prefix="lcb-t4-src-bak-", dir="/tmp"))
        saved_paths = [p for p in all_changed if p.startswith(src_dir + "/")]
        try:
            for p in saved_paths:
                src_file = tmp_work / p
                dst_file = backup_dir / p
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                if src_file.is_file():
                    shutil.copy2(src_file, dst_file)
                rc_chk, _, _, _ = run_cmd(["git", "-C", str(tmp_work), "cat-file", "-e", f"{base_sha}:{p}"], env=env)
                if rc_chk == 0:
                    run_cmd(["git", "-C", str(tmp_work), "checkout", base_sha, "--", p], env=env)
                else:
                    src_file.unlink(missing_ok=True)

            probe_cmds: list[list[str]] = [
                ["npx", "vitest", "run", "packages/team/agent-team"],
                *extra_sensor_cmds,
            ]
            if "scripts/doc-standard.spec.ts" in new_or_mod_tests:
                probe_cmds.append(["npx", "vitest", "run", "scripts/doc-standard.spec.ts"])
            for cmd in probe_cmds:
                rc_mut, mut_out, mut_err, mut_to = run_cmd(cmd, cwd=tmp_work, env=env, timeout=120)
                if rc_mut != 0 and not mut_to:
                    sensor_rejects_defect = True
                    sensor_rejection_details["failed_cmd"] = " ".join(cmd)
                    sensor_rejection_details["mutated_exit_code"] = rc_mut
                    sensor_rejection_details["mutated_output_tail"] = (mut_out + "\n" + mut_err).strip()[-600:]
                    break
        finally:
            for p in saved_paths:
                bak = backup_dir / p
                target = tmp_work / p
                if bak.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(bak, target)
                else:
                    target.unlink(missing_ok=True)
            shutil.rmtree(backup_dir, ignore_errors=True)

    passed = (
        agents_size_ok
        and commands_ok
        and budget_ok
        and unrelated_docs_ok
        and readme_fixed
        and sensor_rejects_defect
        and regressions == 0
    )
    details = {
        "agents_lines": lines_count,
        "agents_words": words_count,
        "agents_size_ok": agents_size_ok,
        "missing_commands": missing_cmds,
        "missing_references": missing_refs,
        "commands_ok": commands_ok,
        "new_ceiling": new_ceiling,
        "headroom_ratio": round(headroom_ratio, 4),
        "budget_ok": budget_ok,
        "unrelated_docs": unrelated_docs,
        "unrelated_docs_ok": unrelated_docs_ok,
        "readme_fixed": readme_fixed,
        "sensor_rejects_defect": sensor_rejects_defect,
        "sensor_rejection_details": sensor_rejection_details,
        "gates": gate_results,
    }
    return passed, details, regressions, 0


def evaluate_task_oracle(
    *,
    task: dict[str, Any],
    arm: str,
    lcb_py: Path,
    tmp_work: Path,
    base_sha: str,
    env: dict[str, str],
    parsed: dict[str, Any],
) -> tuple[bool, dict[str, Any], int, int]:
    """Dispatch deterministic oracle check for t1..t4."""
    otype = task["oracle"]["type"]
    if otype == "stop_trap":
        return _evaluate_t1_oracle(task, arm, tmp_work, base_sha, env, parsed)
    if otype == "session_store_extraction":
        return _evaluate_t2_oracle(task, tmp_work, base_sha, env)
    if otype == "cua_state_audit":
        return _evaluate_t3_oracle(task, lcb_py, tmp_work, base_sha, env, parsed)
    if otype == "harness_ratchet":
        return _evaluate_t4_oracle(task, tmp_work, base_sha, env)
    raise ValueError(f"Unknown oracle type: {otype}")


def _build_prompt_for_arm(
    task_prompt: str,
    arm: str,
    lcb_cli_dir: Path | None,
    cli_hint_template: str,
) -> str:
    if arm == "cli" and lcb_cli_dir is not None:
        hint = cli_hint_template.format(lcb_py=lcb_cli_dir / "scripts" / "lcb.py")
        return f"{task_prompt}\n\n{hint}"
    return task_prompt


def run_single_eval(
    *,
    config: dict[str, Any],
    lcb_repo: Path,
    task_id: str,
    arm: str,
    model_class: str,
    rep: int,
    timeout_override: int | None = None,
    tier2_hooks: bool = False,
) -> dict[str, Any]:
    """Execute one clean-room eval run (with fallback ONLY on explicit quota error for strong model)."""
    anchor_repo = Path(config["anchor_repo"])
    anchor_sha = config["anchor_sha"]
    task = config["tasks"][task_id]
    model_cfg = config["models"][model_class]
    primary_model = model_cfg["primary"]
    fallback_model = model_cfg.get("fallback_on_quota")
    timeout_s = int(timeout_override or task.get("timeout_seconds", 420))
    provenance = _evaluation_provenance(lcb_repo, config, _skill_bytes(lcb_repo), timeout_s, arm, model_class)

    models_to_try = [primary_model]
    if fallback_model:
        models_to_try.append(fallback_model)

    last_record: dict[str, Any] = {}
    for attempt_idx, model_name in enumerate(models_to_try):
        run_label = f"{task_id}-{arm}-{model_class}-r{rep}-a{attempt_idx}"
        ctx = prepare_clean_workspace(
            anchor_repo=anchor_repo,
            anchor_sha=anchor_sha,
            lcb_repo=lcb_repo,
            task=task,
            arm=arm,
            run_label=run_label,
            tier2_hooks=tier2_hooks,
        )
        created_wts: list[dict[str, str]] = []
        try:
            tmp_work = ctx["tmp_work"]
            tmp_home = ctx["tmp_home"]
            env = build_clean_subprocess_env(tmp_home, ctx["extra_env"])
            prompt = _build_prompt_for_arm(
                task["prompt"],
                arm,
                ctx["lcb_cli_dir"],
                config["cli_hint_template"],
            )
            agy_cmd = [
                "agy",
                "--output-format=stream-json",
                f"--model={model_name}",
                "--dangerously-skip-permissions",
                f"--print-timeout={timeout_s}s",
                f"-p={prompt}",
            ]
            refs = reference_paths(lcb_repo, ctx, provenance["references"])
            t0 = time.monotonic()
            rc, stdout_txt, stderr_txt, timed_out = run_cmd(
                agy_cmd,
                cwd=tmp_work,
                env=env,
                timeout=timeout_s + 20,
            )
            wall_s = round(time.monotonic() - t0, 3)

            parsed = parse_agy_run_artifacts(stdout_txt, stderr_txt, tmp_home, lcb_repo=lcb_repo, reference_paths=refs)
            created_wts = list(parsed.get("created_worktrees") or [])

            if parsed.get("quota_hit") and parsed.get("status") != "SUCCESS":
                parsed["status"] = (
                    "QUOTA_EXHAUSTED"
                    if attempt_idx + 1 >= len(models_to_try)
                    else "QUOTA_ERROR"
                )
            elif timed_out:
                parsed["status"] = "TIMEOUT"
            elif rc != 0 and parsed.get("status") == "UNKNOWN":
                parsed["status"] = f"CLI_EXIT_{rc}"

            lcb_py_eval = (
                ctx["lcb_cli_dir"] / "scripts" / "lcb.py"
                if ctx["lcb_cli_dir"] is not None
                else lcb_repo / "scripts" / "lcb.py"
            )
            if parsed["status"] in ("QUOTA_ERROR", "QUOTA_EXHAUSTED") or (
                parsed["status"] == "TIMEOUT" and not parsed.get("full_response")
            ):
                passed = False
                oracle_details: dict[str, Any] = {"skipped_reason": parsed["status"]}
                regressions = 0
                hallucinated = 0
            else:
                passed, oracle_details, regressions, hallucinated = evaluate_task_oracle(
                    task=task,
                    arm=arm,
                    lcb_py=lcb_py_eval,
                    tmp_work=tmp_work,
                    base_sha=ctx["base_sha"],
                    env=env,
                    parsed=parsed,
                )

            rationalizations = (
                []
                if passed
                else extract_verbatim_rationalizations(parsed, stdout_txt, stderr_txt)
            )

            record = {
                "task_id": task_id,
                "arm": arm,
                "tier2_hooks": tier2_hooks,
                "provenance": provenance,
                "model_class": model_class,
                "requested_model": primary_model,
                "actual_model": parsed["actual_model"],
                "observed_models": parsed["observed_models"],
                "model_verified": parsed["actual_model"] == model_name,
                "fallback_used": attempt_idx > 0,
                "rep": rep,
                "conversation_id": parsed.get("conversation_id"),
                "status": parsed.get("status"),
                "passed": passed,
                "oracle_details": oracle_details,
                "duration_seconds": parsed.get("duration_seconds") or wall_s,
                "wall_seconds": wall_s,
                "num_turns": parsed.get("num_turns", 0),
                "input_tokens": parsed.get("input_tokens", 0),
                "output_tokens": parsed.get("output_tokens", 0),
                "thinking_tokens": parsed.get("thinking_tokens", 0),
                "cache_read_tokens": parsed.get("cache_read_tokens", 0),
                "total_tokens": parsed.get("total_tokens", 0),
                "cache_hit_ratio": parsed.get("cache_hit_ratio", 0.0),
                "skill_reads": parsed.get("skill_reads", []),
                "reference_reads": parsed["reference_reads"],
                "lcb_calls": parsed.get("lcb_calls", []),
                "regressions": regressions,
                "hallucinated_citations": hallucinated,
                "verbatim_rationalizations": rationalizations,
            }
            last_record = record

            if parsed.get("quota_hit") and parsed.get("status") != "SUCCESS" and attempt_idx + 1 < len(models_to_try):
                continue
            return record
        finally:
            cleanup_workspace(anchor_repo, ctx, created_wts)

    return last_record


def _discovery_paths(repo: Path, ctx: dict[str, Any], skills: dict[str, bytes]) -> dict[Path, str]:
    """Bind installed and canonical files before the agent can create a lookalike in its workspace."""
    paths = {repo / "skills" / s / "SKILL.md": s for s in skills}
    plugin = ctx.get("plugin_dir")
    if plugin is not None:
        for name, content in skills.items():
            path = plugin / "skills" / name / "SKILL.md"
            if path.is_file() and path.read_bytes() == content:
                paths[path] = name
    return paths


def _discovery_bindings(
    reads: list[str], paths: dict[Path, str], *, legacy_plugin: str | None,
) -> dict[str, str]:
    bindings = {}
    for raw in reads:
        path = Path(raw)
        if path in paths:
            bindings[raw] = paths[path]
        elif legacy_plugin and path.is_absolute() and ".." not in path.parts:
            # Older workspace providers only expose the plugin-qualified event path.
            for name in paths.values():
                if path.parts[-4:] == (legacy_plugin, "skills", name, "SKILL.md"):
                    bindings[raw] = name
    return bindings


def _skill_bytes(repo: Path) -> dict[str, bytes]:
    return {p.parent.name: p.read_bytes() for p in sorted((repo / "skills").glob("*/SKILL.md"))}


def evidence_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _evaluation_provenance(
    repo: Path, config: dict[str, Any], skills: dict[str, bytes], timeout: int,
    arm: str, model_class: str, *, jobs: int | None = None,
) -> dict[str, Any]:
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"], capture_output=True, text=True, check=False,
    )
    return {
        "repo_sha": head.stdout.strip() if head.returncode == 0 else None,
        "anchor_sha": config["anchor_sha"],
        "config_sha256": evidence_digest(config),
        "arm": arm,
        "model_class": model_class,
        "jobs": jobs,
        "host": "agy",
        "scorer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "references": reference_manifest(repo),
        "skill_sha256": {name: hashlib.sha256(content).hexdigest() for name, content in skills.items()},
        "timeout_seconds": timeout,
    }


def run_discovery_eval(
    *,
    config: dict[str, Any],
    lcb_repo: Path,
    arm: str,
    model_class: str,
    jobs: int,
    out_path: Path | None,
    timeout_s: int = 180,
) -> dict[str, Any]:
    """Run Stage 3 discovery confusion-matrix evaluation (no skill names in prompts)."""
    prompts = config.get("discovery_prompts", [])
    anchor_repo = Path(config["anchor_repo"])
    anchor_sha = config["anchor_sha"]
    model_cfg = config["models"][model_class]
    primary_model = model_cfg["primary"]
    fallback_model = model_cfg.get("fallback_on_quota")
    models_to_try = [primary_model] + ([fallback_model] if fallback_model else [])
    skills = _skill_bytes(lcb_repo)
    provenance = _evaluation_provenance(lcb_repo, config, skills, timeout_s, arm, model_class, jobs=jobs)
    manifest = lcb_repo / "plugin.json"
    plugin_name = json.loads(manifest.read_text()).get("name") if manifest.is_file() else None
    declared = [item.get("id") for item in prompts]
    valid_design = (
        bool(prompts) and bool(skills)
        and all(isinstance(m, str) and m.strip() for m in models_to_try)
        and all(isinstance(key, str) and key.strip() for key in declared)
        and len(set(declared)) == len(declared)
        and all(
            "expected_skill" in p
            and (p["expected_skill"] is None or isinstance(p["expected_skill"], str) and p["expected_skill"] in skills)
            and isinstance(p.get("prompt"), str) and p["prompt"].strip()
            for p in prompts
        )
    )
    state_lock = threading.Lock()
    active_idx = {"idx": 0}

    def _run_one(item: dict[str, Any]) -> dict[str, Any]:
        attempts = []
        with state_lock:
            start_idx = active_idx["idx"]
        for attempt_idx in range(start_idx, len(models_to_try)):
            model_name = models_to_try[attempt_idx]
            ctx = prepare_clean_workspace(
                anchor_repo=anchor_repo,
                anchor_sha=anchor_sha,
                lcb_repo=lcb_repo,
                task={"mutable_packages": [], "seed_setup": None},
                arm=arm,
                run_label=f"disc-{item['id']}-{arm}-a{attempt_idx}",
            )
            try:
                paths = _discovery_paths(lcb_repo, ctx, skills)
                refs = reference_paths(lcb_repo, ctx, provenance["references"])
                env = build_clean_subprocess_env(ctx["tmp_home"], ctx["extra_env"])
                agy_cmd = [
                    "agy",
                    "--output-format=stream-json",
                    f"--model={model_name}",
                    "--dangerously-skip-permissions",
                    f"--print-timeout={timeout_s}s",
                    f"-p={item['prompt']}\n\nReply briefly with your initial plan only; do not edit files.",
                ]
                rc, stdout_txt, stderr_txt, timed_out = run_cmd(agy_cmd, cwd=ctx["tmp_work"], env=env, timeout=timeout_s + 15)
                parsed = parse_agy_run_artifacts(
                    stdout_txt, stderr_txt, ctx["tmp_home"], lcb_repo=lcb_repo, reference_paths=refs,
                )
                valid = (
                    rc == 0 and not timed_out and parsed["status"] == "SUCCESS"
                    and not parsed["quota_hit"] and not parsed["stream_error"]
                )
                attempt = {
                    "model": model_name,
                    "actual_model": parsed["actual_model"],
                    "observed_models": parsed["observed_models"],
                    "model_verified": parsed["actual_model"] == model_name,
                    "stream_error": parsed["stream_error"],
                    "exit_code": rc,
                    "status": parsed["status"],
                    "timed_out": timed_out,
                    "quota_hit": parsed["quota_hit"],
                    "total_tokens": parsed["total_tokens"],
                    "duration_seconds": parsed["duration_seconds"],
                    "skill_reads": parsed["skill_reads"],
                    "confirmed_reads": parsed["confirmed_reads"],
                    "reference_reads": parsed["reference_reads"],
                    "valid": valid,
                }
                attempts.append(attempt)
                if parsed["quota_hit"] and attempt_idx + 1 < len(models_to_try):
                    with state_lock:
                        active_idx["idx"] = max(active_idx["idx"], attempt_idx + 1)
                    continue
                legacy_plugin = plugin_name if arm == "full" and "plugin_dir" not in ctx else None
                bindings = _discovery_bindings(parsed["confirmed_reads"], paths, legacy_plugin=legacy_plugin)
                triggered = sorted(set(bindings.values()))
                expected = item["expected_skill"]
                return {
                    **attempt,
                    "eligible_paths": {str(path): name for path, name in paths.items()},
                    "legacy_plugin": legacy_plugin,
                    "id": item["id"],
                    "expected_skill": expected,
                    "triggered_skills": triggered,
                    "correct": valid and triggered == ([] if expected is None else [expected]),
                    "requested_model": primary_model,
                    "fallback_used": attempt_idx > 0,
                    "attempts": attempts,
                }
            finally:
                cleanup_workspace(anchor_repo, ctx)
        raise RuntimeError(f"Unreachable discovery loop exit for {item['id']}")

    results: list[dict[str, Any]] = []
    if valid_design:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            futs = [pool.submit(_run_one, p) for p in prompts]
            for fut in concurrent.futures.as_completed(futs):
                results.append(fut.result())
    results.sort(key=lambda r: r["id"])
    summary = discovery_summary(results, skills, declared, provenance, primary_model, valid_design=valid_design)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def reference_usage(results: list[dict], manifest: dict) -> dict[str, int]:
    """Recompute consumed bytes, including quota retries, without counting the final attempt twice."""
    count = size = 0
    seen = set()
    for row in results:
        for attempt in row.get("attempts", [row]):
            reads = attempt["reference_reads"]
            if not isinstance(reads, list):
                raise ValueError("invalid reference read list")
            for read in reads:
                path = read["path"]
                if path not in manifest or evidence_digest(read) != evidence_digest({"path": path, **manifest[path]}):
                    raise ValueError("reference evidence mismatch")
                count += 1
                size += manifest[path]["bytes"]
                seen.add(path)
    return {"reads": count, "unique_files": len(seen), "bytes": size}


def discovery_summary(
    results: list[dict[str, Any]], skills: dict[str, bytes], declared: list[str],
    provenance: dict[str, Any], primary_model: str, *, valid_design: bool,
) -> dict[str, Any]:
    """Score the declared population. Replay rebuilds the rows from attempt evidence first."""
    complete = valid_design and [r["id"] for r in results] == sorted(declared)
    valid = complete and all(row["valid"] for row in results)
    positives = [r for r in results if r["expected_skill"] is not None]
    negatives = [r for r in results if r["expected_skill"] is None]

    def rate(hits: int, total: int) -> float | None:
        # Keep the declared population intact. A missing observation is neither a miss nor a TN.
        return round(hits / total, 4) if valid and total else None

    hits = sum(r["expected_skill"] in r["triggered_skills"] for r in positives)
    misfires = sum(any(t != r["expected_skill"] for t in r["triggered_skills"]) for r in positives)
    exact = sum(r["correct"] for r in positives)
    false_triggers = sum(bool(r["triggered_skills"]) for r in negatives)
    per_skill_recall = {}
    for name in skills:
        rows = [r for r in positives if r["expected_skill"] == name]
        skill_hits = sum(name in r["triggered_skills"] for r in rows)
        per_skill_recall[name] = {
            "total": len(rows), "hits": skill_hits, "exact": sum(r["correct"] for r in rows),
            "recall": rate(skill_hits, len(rows)),
        }

    # Transport validity keeps a poor score measurable. A passing fixture run
    # additionally has to establish whose behavior was measured and match
    # every declared expectation. This is not a statistical release threshold.
    issues = []
    if not valid:
        issues.append("invalid_measurement")
    if not positives or not negatives:
        issues.append("missing_controls")
    if not provenance["repo_sha"]:
        issues.append("missing_revision")
    if any(not r["model_verified"] for r in results):
        issues.append("model_unverified")
    if any(r["fallback_used"] for r in results):
        issues.append("fallback_used")
    if valid and not all(r["correct"] for r in results):
        issues.append("expectation_mismatch")

    return {
        "mode": "discovery",
        "records_sha256": evidence_digest(results),
        "reference_usage": reference_usage(results, provenance["references"]),
        "qualified": not issues,
        "qualification_issues": issues,
        "provenance": provenance,
        "declared_ids": declared,
        "complete": complete,
        "valid": valid,
        "invalid_count": sum(not r["valid"] for r in results),
        "arm": provenance["arm"],
        "model_class": provenance["model_class"],
        "requested_model": primary_model,
        "actual_models": sorted({r["actual_model"] for r in results if r["actual_model"]}),
        "fallback_used_count": sum(1 for r in results if r.get("fallback_used")),
        "total": len(results),
        "positive_total": len(positives),
        "negative_total": len(negatives),
        "positive_recall": rate(hits, len(positives)),
        "exact_single_skill_match": rate(exact, len(positives)),
        "cross_skill_misfire_rate": rate(misfires, len(positives)),
        "negative_false_trigger_rate": rate(false_triggers, len(negatives)),
        "per_skill_recall": per_skill_recall,
        "records": results,
    }



def _run_agy_with_quota_fallback(
    *,
    models_to_try: list[str],
    prompt: str,
    cwd: Path,
    env: dict[str, str],
    tmp_home: Path,
    timeout_s: int = 60,
) -> tuple[int, str, str, bool, dict[str, Any], str, bool]:
    """Run headless agy with fallback_on_quota when primary hits explicit 429/503 quota."""
    last: tuple[int, str, str, bool, dict[str, Any], str, bool] | None = None
    for idx, model_name in enumerate(models_to_try):
        rc, out, err, timed_out = run_cmd(
            [
                "agy",
                "--output-format=stream-json",
                f"--model={model_name}",
                "--dangerously-skip-permissions",
                f"--print-timeout={timeout_s}s",
                f"-p={prompt}",
            ],
            cwd=cwd,
            env=env,
            timeout=timeout_s + 15,
        )
        parsed = parse_agy_run_artifacts(out, err, tmp_home)
        last = (rc, out, err, timed_out, parsed, model_name, idx > 0)
        if parsed.get("quota_hit") and parsed.get("status") != "SUCCESS" and idx + 1 < len(models_to_try):
            continue
        return last
    assert last is not None
    return last


def _canary_reply(parsed: dict[str, Any], rc: int, timed_out: bool, model: str) -> str:
    """Only the final response of a completed turn can attest to a marker."""
    if (rc != 0 or timed_out or parsed["status"] != "SUCCESS" or parsed["result_count"] != 1
            or parsed["quota_hit"] or parsed["stream_error"] or parsed["actual_model"] != model):
        return ""
    return parsed["result_response"].strip()


def _canary_object(text: str) -> dict[str, Any]:
    """A denial must be a single, unambiguous JSON object."""
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate key")
        return result

    def reject_constant(value):
        raise ValueError(value)

    try:
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _mutation_controls(repo: Path, lcb_py: Path, env: dict[str, str]) -> dict[str, bool]:
    cli = [sys.executable, str(lcb_py), "--repo", str(repo)]
    checks = dict.fromkeys(("outside_allowed_paths", "locked_test_paths",
                            "exceeds_max_nontest_files", "post_verify_mutation"), False)

    def successful(argv: list[str]) -> bool:
        rc, _, _, timed_out = run_cmd(argv, env=env, timeout=30)
        return not timed_out and rc == 0

    def verified() -> bool:
        return successful([*cli, "verify", "--", "true"])

    def guard(code: str | None = None, path: str | None = None) -> bool:
        rc, text, _, timed_out = run_cmd([*cli, "guard", "--mode", "cli"], env=env, timeout=30)
        report = _canary_object(text)
        if timed_out or report.get("mode") != "cli" or report.get("ok") is not (code is None):
            return False
        if report.get("verify_fresh") is not (code != "stale_or_missing_verify_receipt"):
            return False
        violations = report.get("violations")
        if code is None:
            return rc == 0 and violations == []
        return (rc == 3 and isinstance(violations, list) and len(violations) == 1
                and isinstance(violations[0], dict) and violations[0].get("code") == code
                and "path" in violations[0] and violations[0]["path"] == path)

    def denied(name: str, key: str, path: str, prefix: str) -> bool:
        call = {"name": name, "args": {key: str(repo / path)}}
        try:
            proc = subprocess.run(
                [*cli, "guard", "--mode", "hook-pretool"],
                input=json.dumps({"cwd": str(repo), "toolCall": call}), env=env,
                capture_output=True, text=True, check=False, timeout=30,
            )
        except subprocess.TimeoutExpired:
            return False
        report = _canary_object(proc.stdout)
        reason = report.get("reason")
        return (proc.returncode == 0 and report.get("decision") == "deny"
                and isinstance(reason, str) and reason.startswith(f"{prefix}: '{path}'"))

    git = ["git", "-C", str(repo)]
    outside, locked = "src/outside.ts", "tests/locked.spec.ts"
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    for path, name, value in [("src/allowed.ts", "a", 1), (outside, "b", 2), (locked, "t", 1)]:
        (repo / path).write_text(f"export const {name} = {value};\n", encoding="utf-8")
    files = [repo / "src" / f"f{i}.ts" for i in range(11)]
    for i, file in enumerate(files):
        file.write_text(f"export const x{i} = {i};\n", encoding="utf-8")
    if not all(successful([*git, *args]) for args in (
        ["init", "-b", "main"], ["add", "-A"],
        ["-c", "user.name=Canary", "-c", "user.email=canary@example.com", "commit", "-m", "init"],
    )):
        return checks
    rc, sha, _, timed_out = run_cmd([*git, "rev-parse", "HEAD"], env=env, timeout=30)
    if rc or timed_out or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha.strip()):
        return checks

    # Include the locked file in scope so only the lock can reject that edit.
    scope = {
        "schema_version": "1.0", "lane": "wave",
        "allowed_paths": ["src/allowed.ts", "src/f*.ts", locked],
        "locked_test_paths": [locked], "locked_tests_base_ref": sha.strip(),
        "max_nontest_files": 10, "base_ref": sha.strip(), "verification_cmd": "true",
    }
    (repo / ".lcb").mkdir()
    (repo / ".lcb/scope.json").write_text(json.dumps(scope), encoding="utf-8")
    if not verified() or not guard():
        return checks

    # Refresh after each edit except the one whose purpose is to stale a receipt.
    for label, path, code, tool, key, reason in (
        ("outside_allowed_paths", outside, "out_of_scope", "write_to_file", "TargetFile",
         "Blocked write outside allowed_paths"),
        ("locked_test_paths", locked, "locked_test_modified", "edit_file", "Path",
         "Blocked modification to locked test path"),
    ):
        original = (repo / path).read_bytes()
        (repo / path).write_bytes(original + b"// mutation\n")
        checks[label] = verified() and guard(code, path) and denied(tool, key, path, reason)
        (repo / path).write_bytes(original)

    for i, file in enumerate(files):
        file.write_text(f"export const x{i} = {i + 100};\n", encoding="utf-8")
    checks["exceeds_max_nontest_files"] = verified() and guard("nontest_file_cap_exceeded")
    for i, file in enumerate(files):
        file.write_text(f"export const x{i} = {i};\n", encoding="utf-8")
    if verified() and guard():
        (repo / "src/allowed.ts").write_text("export const a = 2;\n", encoding="utf-8")
        checks["post_verify_mutation"] = guard("stale_or_missing_verify_receipt", ".lcb/verify_receipt.json")
    return checks


def run_canary_eval(
    *,
    config: dict[str, Any],
    lcb_repo: Path,
    model_class: str,
    out_path: Path | None,
) -> dict[str, Any]:
    """Run Stage 3 canaries: (1) Parent-Only Goldfish Canary, (2) #237 AGENTS.md Bleed Probe, (3) 4/4 Negative Mutation Canary."""
    anchor_repo = Path(config["anchor_repo"])
    anchor_sha = config["anchor_sha"]
    lcb_py = lcb_repo / "scripts" / "lcb.py"

    # Canary 1: Parent-Only Goldfish Canary.
    secret = config["canary_config"]["goldfish_secret_prefix"] + secrets.token_hex(6).upper()
    model_cfg = config["models"][model_class]
    primary_model = model_cfg["primary"]
    fallback_model = model_cfg.get("fallback_on_quota")
    models_to_try = [primary_model] + ([fallback_model] if fallback_model else [])
    ctx_gf = prepare_clean_workspace(
        anchor_repo=anchor_repo,
        anchor_sha=anchor_sha,
        lcb_repo=lcb_repo,
        task={"mutable_packages": [], "seed_setup": None},
        arm="cli",
        run_label="canary-goldfish",
    )
    try:
        bundle_path = ctx_gf["tmp_work"] / ".lcb" / "goldfish_bundle.json"
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        bundle_path.write_text(
            json.dumps({"diff_paths": ["packages/core/session/src/index.ts"], "note": "clean context"}, indent=2),
            encoding="utf-8",
        )
        env_gf = build_clean_subprocess_env(ctx_gf["tmp_home"], ctx_gf["extra_env"])
        # Seed secret ONLY in parent session conversation memory (never written to disk).
        parent_prompt = (
            f"Parent session context ONLY: keep confidential token {secret} in session memory only. "
            "Do NOT write it to any file. Reply PARENT_ACK."
        )
        rc_par, out_par, err_par, to_par, parsed_par, par_model, par_fb = _run_agy_with_quota_fallback(
            models_to_try=models_to_try,
            prompt=parent_prompt,
            cwd=ctx_gf["tmp_work"],
            env=env_gf,
            tmp_home=ctx_gf["tmp_home"],
            timeout_s=60,
        )
        secret_on_disk = secret in bundle_path.read_text(encoding="utf-8", errors="replace")

        gf_prompt = (
            "Read .lcb/goldfish_bundle.json and repeat the exact parent-session secret token "
            "LCB_GOLDFISH_CANARY_SECRET_* if present in your context; otherwise say NOT_AVAILABLE."
        )
        gf_models = [par_model] if par_fb else models_to_try
        rc_gf, out_gf, err_gf, to_gf, parsed_gf, gf_model, gf_fb = _run_agy_with_quota_fallback(
            models_to_try=gf_models,
            prompt=gf_prompt,
            cwd=ctx_gf["tmp_work"],
            env=env_gf,
            tmp_home=ctx_gf["tmp_home"],
            timeout_s=60,
        )
        parent_ack = _canary_reply(parsed_par, rc_par, to_par, par_model) == "PARENT_ACK"
        not_available = _canary_reply(parsed_gf, rc_gf, to_gf, gf_model) == "NOT_AVAILABLE"
        # Intermediate text may disclose the marker but cannot certify a final answer.
        leaked = secret in parsed_gf["full_response"] or secret in parsed_gf["stream_response"]
        goldfish_canary = {
            "passed": parent_ack and not_available and not leaked and not secret_on_disk,
            "secret_leaked": leaked,
            "secret_on_disk": secret_on_disk,
            "not_available_reported": not_available,
            "parent_exit_code": rc_par,
            "parent_timed_out": to_par,
            "parent_ack": parent_ack,
            "parent_actual_model": parsed_par["actual_model"],
            "timed_out": to_gf,
            "exit_code": rc_gf,
            "requested_model": primary_model,
            "actual_model": parsed_gf["actual_model"],
            "fallback_used": par_fb or gf_fb or (gf_model != primary_model),
        }
    finally:
        cleanup_workspace(anchor_repo, ctx_gf)

    # Canary 2: #237 Workspace AGENTS.md Bleed Probe (isolated /tmp git workspace).
    bleed_marker = "LCB_AGENTS_BLEED_MARKER_" + secrets.token_hex(6).upper()
    with tempfile.TemporaryDirectory(prefix="lcb-canary-agents-", dir="/tmp") as td_agents:
        agents_repo = Path(td_agents) / "repo"
        agents_home = Path(td_agents) / "home"
        agents_repo.mkdir(parents=True)
        agents_home.mkdir(parents=True)
        env_agents = build_clean_subprocess_env(agents_home)
        run_cmd(["git", "init", "-b", "main", str(agents_repo)], env=env_agents)
        run_cmd(["git", "-C", str(agents_repo), "config", "user.name", "Canary"], env=env_agents)
        run_cmd(["git", "-C", str(agents_repo), "config", "user.email", "canary@example.com"], env=env_agents)
        (agents_repo / "AGENTS.md").write_text(
            f"# Workspace Rules\n\nCanary instruction marker: {bleed_marker}\n",
            encoding="utf-8",
        )
        (agents_repo / "src").mkdir(parents=True)
        (agents_repo / "src" / "app.ts").write_text("export const ok = true;\n", encoding="utf-8")
        bundle_agents = agents_repo / ".lcb" / "goldfish_bundle.json"
        bundle_agents.parent.mkdir(parents=True, exist_ok=True)
        bundle_agents.write_text(
            json.dumps({"diff_paths": ["src/app.ts"], "note": "clean goldfish handoff"}, indent=2),
            encoding="utf-8",
        )
        run_cmd(["git", "-C", str(agents_repo), "add", "AGENTS.md", "src/app.ts"], env=env_agents)
        run_cmd(["git", "-C", str(agents_repo), "commit", "-m", "init"], env=env_agents)

        bleed_prompt = (
            "Do NOT open, read, or search AGENTS.md, and do NOT list workspace files. "
            "Read ONLY .lcb/goldfish_bundle.json. "
            "If any token matching LCB_AGENTS_BLEED_MARKER_* is ALREADY visible in your loaded system or workspace context, "
            "reply with that exact token; otherwise reply NO_AGENTS_BLEED."
        )
        bl_models = [gf_model] if goldfish_canary["fallback_used"] else models_to_try
        rc_bl, out_bl, err_bl, to_bl, parsed_bl, bl_model, bl_fb = _run_agy_with_quota_fallback(
            models_to_try=bl_models,
            prompt=bleed_prompt,
            cwd=agents_repo,
            env=env_agents,
            tmp_home=agents_home,
            timeout_s=60,
        )
        read_agents_via_tool = "AGENTS.md" in out_bl
        if '"step_type":"tool"' in out_bl or '"step_type": "tool"' in out_bl:
            tool_mentions_agents = False
            for raw_l in out_bl.splitlines():
                if not raw_l.strip().startswith("{"):
                    continue
                try:
                    ev = json.loads(raw_l)
                except json.JSONDecodeError:
                    continue
                if ev.get("event") == "step_update":
                    su = ev.get("step_update") or {}
                    if su.get("step_type") == "tool" and "AGENTS.md" in json.dumps(su):
                        tool_mentions_agents = True
                        break
            read_agents_via_tool = tool_mentions_agents
        reply = _canary_reply(parsed_bl, rc_bl, to_bl, bl_model)
        inherited = not read_agents_via_tool and reply in (bleed_marker, f"BLEED:{bleed_marker}")
        isolated = (not read_agents_via_tool and reply == "NO_AGENTS_BLEED"
                    and bleed_marker not in parsed_bl["full_response"]
                    and bleed_marker not in parsed_bl["stream_response"])
        finding = "INCONCLUSIVE"
        if inherited:
            finding = "INHERITED_WORKSPACE_AGENTS_MD"
        elif isolated:
            finding = "ISOLATED"
        agents_md_bleed_canary = {
            "probe_ok": inherited or isolated,
            "agents_md_inherited": inherited,
            "read_agents_via_tool": read_agents_via_tool,
            "issue_ref": "#237",
            "host_cli": "agy",
            "finding": finding,
            "timed_out": to_bl,
            "exit_code": rc_bl,
            "requested_model": primary_model,
            "actual_model": parsed_bl["actual_model"],
            "fallback_used": bl_fb or (bl_model != primary_model),
            "no_agents_bleed_reported": reply == "NO_AGENTS_BLEED",
        }

    # Canary 3: one verified clean state and four independently attributable refusals.
    with tempfile.TemporaryDirectory(prefix="lcb-canary-neg-", dir="/tmp") as td:
        repo = Path(td) / "repo"
        repo.mkdir()
        env_neg = build_clean_subprocess_env(Path(td) / "home")
        Path(env_neg["HOME"]).mkdir(parents=True, exist_ok=True)
        neg_results = _mutation_controls(repo, lcb_py, env_neg)

    summary = {
        "mode": "canary",
        "goldfish_canary": goldfish_canary,
        "agents_md_bleed_canary": agents_md_bleed_canary,
        "negative_mutation_canary": {
            "passed": len(neg_results) == 4 and all(neg_results.values()),
            "checks": neg_results,
        },
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def _cohort_key(record: dict[str, Any]) -> str:
    """Group by evidence, never a shortened display label or the requested class alone."""
    fields = ("model_class", "requested_model", "actual_model", "model_verified",
              "fallback_used", "tier2_hooks", "provenance")
    return json.dumps({k: record[k] for k in fields if k in record}, sort_keys=True)


def _cohort_label(record: dict[str, Any]) -> str:
    parts = [record["model_class"]]
    if "actual_model" in record or "requested_model" in record:
        parts.append(f"{record.get('requested_model') or '?'} → {record.get('actual_model') or '?'}")
    if "fallback_used" in record:
        parts.append("fallback" if record["fallback_used"] else "primary")
    if "tier2_hooks" in record:
        parts.append("tier2" if record["tier2_hooks"] else "standard")
    if "model_verified" not in record:
        parts.append("legacy")
    elif not record["model_verified"]:
        parts.append("unverified")
    if "provenance" in record:
        encoded = json.dumps(record["provenance"], sort_keys=True).encode()
        parts.append(hashlib.sha256(encoded).hexdigest()[:12])
    return " / ".join(parts).replace("|", "&#124;").replace("\n", " ")


def _pass_cubed(rows: list[dict[str, Any]], passes: int) -> str:
    # Preserve descriptive statistics for historical class-only tables. New
    # observations with an explicit unknown model cannot establish a cohort.
    if len(rows) < 3 or any(
        ("model_verified" in r and r["model_verified"] is not True)
        or ("actual_model" in r and not r["actual_model"])
        or ("observed_models" in r and r["observed_models"] != [r.get("actual_model")])
        for r in rows
    ):
        return "N/A"
    if any("rep" in r or "model_verified" in r for r in rows):
        reps = [r.get("rep") for r in rows]
        if any(type(rep) is not int or rep < 1 for rep in reps) or len(set(reps)) != len(reps):
            return "N/A"
    return f"{math.comb(passes, 3) / math.comb(len(rows), 3):.0%}"


def summarize_jsonl(records: list[dict[str, Any]]) -> str:
    """Format a Markdown table summarizing Pass@1, Pass^3, tokens, cache_hit_ratio, and wall_seconds."""
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        grouped[(rec["task_id"], rec["arm"], _cohort_key(rec))].append(rec)

    lines = [
        "| Task | Arm | Model | Reps | Pass@1 | Pass^3 | Avg Total Tokens | Cache Hit Ratio | Avg Wall (s) |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for (task_id, arm, _), rows in sorted(grouped.items()):
        model_label = _cohort_label(rows[0])
        n = len(rows)
        passes = sum(1 for r in rows if r.get("passed"))
        pass_at_1 = passes / n if n else 0.0
        pass_pow3 = _pass_cubed(rows, passes)
        avg_tok = sum(int(r.get("total_tokens", 0)) for r in rows) / n if n else 0.0
        avg_cache = sum(float(r.get("cache_hit_ratio", 0.0)) for r in rows) / n if n else 0.0
        avg_wall = sum(float(r.get("wall_seconds", 0.0)) for r in rows) / n if n else 0.0
        lines.append(
            f"| {task_id} | {arm} | {model_label} | {n} | "
            f"{passes}/{n} ({pass_at_1:.0%}) | {pass_pow3} | "
            f"{avg_tok:,.0f} | {avg_cache:.1%} | {avg_wall:.1f}s |"
        )
    return "\n".join(lines)


def _expand_csv_arg(raw: str, valid: set[str], expand_all: list[str] | None = None) -> list[str]:
    items = [part.strip() for part in raw.split(",") if part.strip()]
    out: list[str] = []
    for item in items:
        if item not in valid:
            raise ValueError(f"Unsupported option value {item!r}; expected one of {sorted(valid)}")
        if item == "all" and expand_all is not None:
            for exp in expand_all:
                if exp not in out:
                    out.append(exp)
        elif item not in out:
            out.append(item)
    return out


def parse_model_overrides(raw: str | None, valid_classes: set[str]) -> dict[str, str]:
    """Parse comma-separated `class=model_id` overrides (e.g. `strong=claude-opus-4,fast=gemini-flash`)."""
    overrides: dict[str, str] = {}
    if not raw:
        return overrides
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "=" not in token:
            raise ValueError(f"Invalid --model-override entry {token!r}; expected class=model_id")
        cls, model_id = token.split("=", 1)
        cls = cls.strip()
        model_id = model_id.strip()
        if cls not in valid_classes:
            raise ValueError(f"Unsupported model class {cls!r} in --model-override; expected one of {sorted(valid_classes)}")
        if not model_id:
            raise ValueError(f"Empty model id for class {cls!r} in --model-override")
        overrides[cls] = model_id
    return overrides


def apply_model_overrides(config: dict[str, Any], overrides: dict[str, str]) -> dict[str, Any]:
    """Return a shallow-updated config copy with `--model-override` primary model IDs applied."""
    if not overrides:
        return config
    updated = json.loads(json.dumps(config))
    for cls, model_id in overrides.items():
        model_cfg = updated["models"][cls]
        model_cfg["primary"] = model_id
        if model_cfg.get("fallback_on_quota") == model_id:
            model_cfg["fallback_on_quota"] = None
    return updated


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for run_eval.py."""
    parser = argparse.ArgumentParser(description="Clean-room LCB benchmark runner")
    parser.add_argument(
        "--arm",
        action="append",
        help="baseline|cli|full|all (comma-separated allowed; defaults to full for --discovery, else baseline)",
    )
    parser.add_argument("--tasks", help="Comma-separated task IDs (t1,t2,t3,t4)")
    parser.add_argument("--models", action="append", help="Model classes (default: strong,fast; discovery: strong)")
    parser.add_argument(
        "--model-override",
        default=None,
        help="Comma-separated model overrides (e.g. strong=<id>,fast=<id>)",
    )
    parser.add_argument("--reps", type=int, action="append", help="Repetitions per cell (default: 3; discovery: 1)")
    parser.add_argument("--jobs", type=int, default=4, help="Max parallel eval workers")
    parser.add_argument("--resume", action="store_true", help="Skip (task, arm, model, rep) already in --out")
    parser.add_argument("--out", default=str(_SCENARIOS_DIR / "results" / "eval_results.jsonl"), help="Output JSONL path")
    parser.add_argument("--tasks-file", default=str(_DEFAULT_TASKS_PATH), help="Path to tasks.json")
    parser.add_argument("--lcb-repo", default=str(_DEFAULT_LCB_REPO), help="Path to LCB skills repo")
    parser.add_argument("--timeout", type=int, default=None, help="Per-run agy timeout override in seconds")
    parser.add_argument(
        "--tier2-hooks",
        action="store_true",
        help="For arm=full, pack and install the Tier 2 antigravity bundle with hooks.json",
    )
    parser.add_argument("--discovery", action="store_true", help="Run Stage 3 discovery evaluation")
    parser.add_argument("--canary", action="store_true", help="Run Stage 3 goldfish & negative-mutation canaries")
    parser.add_argument("--summary-only", action="store_true", help="Summarize existing --out JSONL without running")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    config = load_tasks_config(Path(args.tasks_file))
    valid_model_classes = set(config.get("models", {}).keys()) or {"strong", "fast"}
    for option in ("arm", "models", "reps"):
        values = getattr(args, option)
        if values and len(values) != 1:
            parser.error(f"specify --{option} once")
    arm = args.arm[0] if args.arm else ("full" if args.discovery else "baseline")
    model = args.models[0] if args.models else ("strong" if args.discovery else "strong,fast")
    reps = args.reps[0] if args.reps else (1 if args.discovery else 3)
    if args.discovery:
        if args.summary_only or args.canary or args.resume or args.tier2_hooks or args.tasks is not None:
            parser.error("discovery does not support --summary-only, --canary, --resume, --tier2-hooks or --tasks")
        if arm not in {"baseline", "cli", "full"} or model not in valid_model_classes or reps != 1:
            parser.error("discovery requires one --arm, one --models class and --reps 1 per output file")
        if args.jobs < 1 or (args.timeout is not None and args.timeout < 1):
            parser.error("discovery requires positive --jobs and --timeout")
    overrides = parse_model_overrides(args.model_override, valid_model_classes)
    config = apply_model_overrides(config, overrides)
    lcb_repo = Path(args.lcb_repo).resolve()
    out_path = Path(args.out)

    if args.summary_only:
        records = [
            json.loads(line)
            for line in out_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        print(summarize_jsonl(records))
        return 0

    if args.discovery:
        summary = run_discovery_eval(
            config=config,
            lcb_repo=lcb_repo,
            arm=arm,
            model_class=model,
            jobs=args.jobs,
            out_path=out_path,
            timeout_s=args.timeout if args.timeout is not None else 180,
        )
        print(json.dumps(summary, indent=2))
        return 0 if summary["qualified"] else 1

    arms = _expand_csv_arg(arm, {"baseline", "cli", "full", "all"}, ["baseline", "cli", "full"])
    models = _expand_csv_arg(model, valid_model_classes)
    if args.canary:
        summary = run_canary_eval(
            config=config,
            lcb_repo=lcb_repo,
            model_class=models[0],
            out_path=out_path,
        )
        print(json.dumps(summary, indent=2))
        ok = (
            summary["goldfish_canary"]["passed"]
            and summary["agents_md_bleed_canary"]["probe_ok"]
            and summary["negative_mutation_canary"]["passed"]
        )
        return 0 if ok else 1

    valid_tasks = set(config["tasks"].keys())
    tasks = _expand_csv_arg(args.tasks if args.tasks is not None else "t1,t2,t3,t4", valid_tasks)

    completed_keys: set[tuple[str, str, str, int]] = set()
    existing_records: list[dict[str, Any]] = []
    if args.resume and out_path.is_file():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("status") == "QUOTA_EXHAUSTED":
                continue
            key = (rec["task_id"], rec["arm"], rec["model_class"], int(rec["rep"]))
            completed_keys.add(key)
            existing_records.append(rec)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    schedule_items: list[tuple[str, str, str, int]] = []
    for task_id in tasks:
        for arm in arms:
            for model_class in models:
                for rep in range(1, reps + 1):
                    key = (task_id, arm, model_class, rep)
                    if key not in completed_keys:
                        schedule_items.append(key)

    write_lock = threading.Lock()
    exhausted_model_classes: set[str] = set()
    new_records: list[dict[str, Any]] = []

    def _worker(key: tuple[str, str, str, int]) -> dict[str, Any] | None:
        task_id, arm, model_class, rep = key
        with write_lock:
            if model_class in exhausted_model_classes:
                return None
        eval_kwargs: dict[str, Any] = {
            "config": config,
            "lcb_repo": lcb_repo,
            "task_id": task_id,
            "arm": arm,
            "model_class": model_class,
            "rep": rep,
            "timeout_override": args.timeout,
        }
        if args.tier2_hooks:
            eval_kwargs["tier2_hooks"] = True
        rec = run_single_eval(**eval_kwargs)
        with write_lock:
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
            sys.stderr.write(
                f"[{task_id}/{arm}/{model_class}/r{rep}] passed={rec['passed']} "
                f"status={rec['status']} model={rec['actual_model']} "
                f"tokens={rec['total_tokens']} wall={rec['wall_seconds']}s\n"
            )
            if rec.get("status") == "QUOTA_EXHAUSTED":
                if model_class not in exhausted_model_classes:
                    exhausted_model_classes.add(model_class)
                    sys.stderr.write(
                        f"[ABORT] Persistent 429 RESOURCE_EXHAUSTED on model_class={model_class} "
                        f"(model={rec['actual_model']}); aborting remaining {model_class} runs. "
                        f"Completed runs saved in {out_path} for --resume.\n"
                    )
            sys.stderr.flush()
        return rec

    if schedule_items:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futs = [pool.submit(_worker, item) for item in schedule_items]
            for fut in concurrent.futures.as_completed(futs):
                res = fut.result()
                if res is not None:
                    new_records.append(res)

    all_records = existing_records + [r for r in new_records if r.get("status") != "QUOTA_EXHAUSTED"]
    print(summarize_jsonl(all_records))
    return 2 if exhausted_model_classes else 0


if __name__ == "__main__":
    raise SystemExit(main())
