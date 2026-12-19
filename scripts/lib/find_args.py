"""Read find arguments after shell tokenization. No filesystem inspection or shell re-parsing."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase

from .shell_tokens import Word

OUTPUT_ACTIONS = ("-fprint", "-fprint0", "-fprintf", "-fls")
EXEC_ACTIONS = ("-exec", "-execdir", "-ok", "-okdir")
# `find` primaries that take one argument (skipped as a value, never read as an operator).
_ARG_PRIMARIES = frozenset({
    "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex", "-lname", "-ilname",
    "-type", "-xtype", "-size", "-perm", "-user", "-group", "-uid", "-gid", "-newer", "-anewer",
    "-cnewer", "-mtime", "-mmin", "-atime", "-amin", "-ctime", "-cmin", "-used", "-links",
    "-inum", "-samefile", "-maxdepth", "-mindepth", "-fstype", "-printf", "-fprint", "-fprint0",
    "-fls", "-regextype", "-context",
})


_ZERO_ARG = frozenset({
    "-print", "-print0", "-ls", "-prune", "-quit", "-true", "-false", "-depth", "-d", "-empty",
    "-readable", "-writable", "-executable", "-nouser", "-nogroup", "-xdev", "-mount", "-noleaf",
    "-follow", "-ignore_readdir_race", "-noignore_readdir_race", "-daystart", "-warn", "-nowarn",
    "-a", "-and",
})
_NEWER_XY_RE = re.compile(r"^-newer[aBcm][aBcmt]$")


def delete_filter(args: list[str]) -> Callable[[str], bool] | None:
    """Narrow only the file count for DIR -[i]name PATTERN -delete.

    No options, glob roots, shell-expanded patterns, classes, escapes or
    additional predicates. Non-ASCII names retain the full charge because
    locale-dependent matching need not agree with Python.
    """
    if len(args) != 4:
        return None
    start, op, pattern, action = args
    if (op not in ("-name", "-iname") or action != "-delete" or start.startswith("-")
            or not re.fullmatch(r"[A-Za-z0-9_./+-]+", start)
            or not re.fullmatch(r"[A-Za-z0-9_.*?+-]{1,255}", pattern)):
        return None
    if not isinstance(pattern, Word) or not pattern.token or pattern.token.value != pattern:
        return None
    if any(not part.quoted and ("*" in part.value or "?" in part.value) for part in pattern.token.parts):
        return None
    pattern = str(pattern)  # Do not retain the source token in the fnmatch cache.
    if op == "-iname":
        folded = pattern.lower()
        return lambda name: not name.isascii() or fnmatchcase(name.lower(), folded)
    return lambda name: not name.isascii() or fnmatchcase(name, pattern)


def arity(tok: str) -> int | None:
    """How many argument words a `find` primary takes, or None for a word the debt-w24 rule does
    not know (the caller then fails closed)."""
    if tok in _ZERO_ARG or tok == "-delete":
        return 0
    if tok in _ARG_PRIMARIES or tok in ("-name", "-iname", "-files0-from") or _NEWER_XY_RE.match(tok):
        return 1
    if tok == "-fprintf":
        return 2
    return None


@dataclass
class Traversal:
    starts: list[str]
    expression: list[str]
    logical: bool

    def actions(self) -> Iterator[tuple[str, list[str]]]:
        """Skip primary values and keep all exec arguments separate from find syntax."""
        words = self.expression
        i = 0
        while i < len(words):
            tok = words[i]
            i += 1
            if tok in EXEC_ACTIONS:
                start = i
                while i < len(words) and words[i] != ";":
                    if words[i] == "+" and i > start and words[i - 1] == "{}":
                        break
                    i += 1
                yield tok, words[start:i]
                i += 1
            else:
                if tok in OUTPUT_ACTIONS and i < len(words):
                    yield tok, words[i:i + 1]
                elif tok in ("-follow", "-files0-from", "-delete"):
                    yield tok, []
                i += arity(tok) or 0


def traversal(args: list[str]) -> Traversal:
    """Read leading GNU options or BSD short clusters, including repeated -f roots.

    A recognized GNU primary such as -files0-from must not be split as -f plus a path.
    Once path collection begins, a lone dash, comma or closing parenthesis is a path.
    """
    starts: list[str] = []
    logical = False
    i = 0
    while i < len(args):
        word = args[i]
        if word == "--":
            i += 1
            break
        if word == "-D":
            i += 2
            continue
        if word.startswith("-O") and word[2:].isdigit():
            i += 1
            continue
        if arity(word) is not None and word != "-d":
            break
        option = re.fullmatch(r"-([EHLPXdsx]*)(f(.*))?", word, re.DOTALL)
        if not option or word == "-":
            break
        for flag in option[1]:
            if flag in "HLP":
                logical = flag == "L"
        i += 1
        if option[2]:
            if option[3]:
                starts.append(option[3])
            elif i < len(args):
                starts.append(args[i])
                i += 1
    while i < len(args) and args[i] not in ("(", "!") and (args[i] == "-" or not args[i].startswith("-")):
        starts.append(args[i])
        i += 1
    return Traversal(starts, args[i:], logical)
