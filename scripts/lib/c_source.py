"""Bounded C source analysis shared by ground and triage.

Only literal, relative includes and directly visible names participate. No
system headers, preprocessing, compiler, build metadata or filesystem reads.
Offsets in the result always refer to the original (unspliced) source.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from itertools import chain
from pathlib import PurePosixPath
from typing import NamedTuple

SUFFIXES = frozenset({".c", ".h"})
_SPLICE = re.compile(r"\\\r?\n")
_LEX = re.compile(
    r'/\*.*?(?:\*/|\Z)|//[^\n]*|"(?:\\[^\n]|[^"\\\n])*(?:"|\\?$)|'
    r"'(?:\\[^\n]|[^'\\\n])*(?:'|\\?$)|[A-Za-z_]\w*|->|\n|[^\s]",
    re.MULTILINE | re.ASCII,
)
_KEYWORDS = frozenset(
    "if else switch while for do return case break goto sizeof _Alignof alignof typeof __typeof__ "
    "_Generic _Static_assert static_assert __attribute__ __declspec".split()
)
_TYPES = frozenset(
    "static extern inline auto register const volatile restrict signed unsigned short long void char "
    "int float double _Bool bool _Atomic struct union enum typedef".split()
)
_TAGS = {"struct", "union", "enum"}


class Symbol(NamedTuple):
    name: str
    kind: str
    start: int
    end: int
    internal: bool = False


@dataclass
class Unit:
    symbols: list[Symbol] = field(default_factory=list)
    includes: list[tuple[str, int]] = field(default_factory=list)


def local_header(path: str, spec: str) -> str | None:
    """Resolve relative to the including file, without guessing -I search roots."""
    if not spec or spec.startswith("/") or "\\" in spec or PurePosixPath(spec).suffix != ".h":
        return None
    name = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    return None if name.startswith("../") else name


def _lines(source):
    # Translation phase 2 precedes // handling, even for a continued comment.
    splices = iter(_SPLICE.finditer(source))
    splice = next(splices, None)
    shift = 0
    line = []
    for match in _LEX.finditer(_SPLICE.sub("", source)):
        while splice and splice.start() <= match.start() + shift:
            shift += len(splice[0])
            splice = next(splices, None)
        word = match[0]
        if word == "\n":
            if line:
                yield line
            line = []
        elif not word.startswith(("/*", "//")):
            line.append((word, match.start() + shift))
    if line:
        yield line


def _tokens(source: str, unit: Unit):
    """Skip directives and unknown conditional regions, except simple header guards."""
    lines = iter(_lines(source))
    first = next(lines, [])
    if len(first) == 3 and first[0][0] == "#" and first[1][0] == "ifndef":
        second = next(lines, [])
        if [t for t, _ in second] == ["#", "define", first[2][0]]:
            first = second
        else:
            lines = chain([second], lines)
    depth = 0
    for line in chain([first], lines):
        if not line:
            continue
        if line[0][0] != "#":
            if not depth:
                yield from line
            continue
        if len(line) < 2:
            continue
        directive = line[1][0]
        if directive in ("if", "ifdef", "ifndef"):
            depth += 1
        elif directive == "endif":
            depth = max(0, depth - 1)
        elif directive in ("else", "elif") and not depth:
            # Alternative body of an outer header guard.
            depth = 1
        elif not depth and len(line) >= 3:
            value, start = line[2]
            if directive == "include":
                spec = value[1:-1] if len(line) == 3 and value.startswith('"') and value.endswith('"') else ""
                unit.includes.append((spec, start))
            elif directive == "define" and value.isidentifier():
                unit.symbols.append(Symbol(value, "macro", start, line[-1][1]))


def _pairs(words):
    pairs = {}
    stack = []
    for i, word in enumerate(words):
        if word in ("(", "{", "["):
            stack.append(i)
        elif word in (")", "}", "]"):
            if not stack or words[stack[-1]] != {")": "(", "}": "{", "]": "["}[word]:
                return None
            start = stack.pop()
            pairs[start] = i
            pairs[i] = start
    return None if stack else pairs


def parse(source: str, *, includes_only=False) -> Unit:
    unit = Unit()
    words, positions = [], []
    for token, pos in _tokens(source, unit):
        if not includes_only:
            words.append(token)
            positions.append(pos)
    pairs = _pairs(words)
    if pairs is None:
        return unit
    start = i = 0
    while i < len(words):
        token = words[i]
        if token in ("(", "["):
            i = pairs[i] + 1
            continue
        if token in _TAGS and i + 2 < len(words) and words[i + 1].isidentifier() and words[i + 2] in ("{", ";"):
            end = pairs[i + 2] if words[i + 2] == "{" else i + 2
            unit.symbols.append(Symbol(words[i + 1], token, positions[i + 1], positions[end]))
        if token not in (";", "{"):
            i += 1
            continue
        # Only ordinary file-scope declarators. A call in an initializer, an
        # attribute, or a function pointer declarator isn't a function definition.
        paren = pairs[i - 1] if i > start and words[i - 1] == ")" else start
        name = words[paren - 1] if paren >= start + 2 else ""
        end = pairs[i] if token == "{" else i
        if (
            name.isidentifier()
            and name not in _KEYWORDS
            and name not in _TYPES
            and all(w.isidentifier() or w == "*" for w in words[start : paren - 1])
            and "typedef" not in words[start:paren]
        ):
            kind = "function" if token == "{" else "prototype"
            unit.symbols.append(
                Symbol(name, kind, positions[paren - 1], positions[end], "static" in words[start:paren])
            )
        elif token == "{":
            i = end + 1
            continue
        elif i > start and words[start] == "typedef":
            alias = i - 1
            for j in range(start + 2, i - 1):
                if words[j - 2 : j] == ["(", "*"] and words[j + 1] == ")":
                    alias = j
                    break
            if words[alias].isidentifier():
                unit.symbols.append(Symbol(words[alias], "typedef", positions[alias], positions[i]))
        start = i = end + 1
    return unit
