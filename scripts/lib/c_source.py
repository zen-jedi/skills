"""Bounded C source analysis shared by review, ground and triage.

Only literal, relative includes and directly visible names participate. No
system headers, preprocessing, compiler, build metadata or filesystem reads.
Offsets in the result always refer to the original (unspliced) source.
"""

from __future__ import annotations

import posixpath
import re
from collections import defaultdict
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
_RESERVED = _KEYWORDS | _TYPES


class Symbol(NamedTuple):
    name: str
    kind: str
    start: int
    end: int
    internal: bool = False


class Call(NamedTuple):
    name: str
    pos: int
    indirect: bool
    end: int


@dataclass
class Unit:
    symbols: list[Symbol] = field(default_factory=list)
    includes: list[tuple[str, int]] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    unknown: list[tuple[str, int]] = field(default_factory=list)
    macros: set[str] = field(default_factory=set)
    types: set[str] = field(default_factory=set)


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
        directive, pos = line[1]
        if directive in ("if", "ifdef", "ifndef"):
            if not depth:
                unit.unknown.append(("conditional compilation", pos))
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
                unit.macros.add(value)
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


def _body(unit, words, positions, pairs, start, opening, close):
    # A parameter or local callable with the same spelling hides a global routine.
    # Conservatively keep it hidden throughout this function, including nested scopes.
    shadow = set()
    for i in range(start, close):
        name = words[i]
        if name.isidentifier() and name not in _RESERVED:
            if words[i - 1] == "*" and words[i - 2] == "(":
                shadow.add(name)
            elif (
                words[i - 1] in _TYPES
                or words[i - 1] in unit.types
                or (words[i - 1].isidentifier() and words[i - 1] not in _KEYWORDS)
            ):
                if words[i + 1] in {",", ")", ";", "="}:
                    shadow.add(name)
    skip_until = opening
    for i in range(opening + 1, close):
        if i <= skip_until:
            continue
        name = words[i]
        if name in {"sizeof", "_Alignof", "alignof", "_Generic", "typeof", "__typeof__"}:
            if words[i + 1] == "(":
                skip_until = pairs[i + 1]
            elif i + 2 < close and words[i + 2] == "(":
                skip_until = pairs[i + 2]
            continue
        if not name.isidentifier() or name in _RESERVED:
            continue
        if words[i + 1] == "(":
            prev = words[i - 1]
            if prev in _TYPES or prev in unit.types or (prev.isidentifier() and prev not in _KEYWORDS):
                continue  # block-scope prototype
            indirect = prev in (".", "->") or name in shadow or name in unit.types
            unit.calls.append(Call(name, positions[i], indirect, positions[pairs[i + 1]]))
        elif words[i - 1] == "*" and words[i - 2] == "(" and words[i + 1 : i + 3] == [")", "("]:
            unit.calls.append(Call(name, positions[i], True, positions[pairs[i + 2]]))


def parse(source: str, *, includes_only=False) -> Unit:
    unit = Unit()
    words, positions = [], []
    for token, pos in _tokens(source, unit):
        if not includes_only:
            words.append(token)
            positions.append(pos)
    pairs = _pairs(words)
    if pairs is None:
        unit.unknown.append(("unbalanced C source", 0))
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
            if token == "{":
                _body(unit, words, positions, pairs, paren + 1, i, end)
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
                unit.types.add(words[alias])
                unit.symbols.append(Symbol(words[alias], "typedef", positions[alias], positions[i]))
        start = i = end + 1
    return unit


class CIndex:
    """Resolve visible prototypes to a unique external definition inside the snapshot."""

    def __init__(self):
        self.units: dict[str, Unit] = {}
        self.external: dict[str, list[str]] = defaultdict(list)

    def collect(self, path, source):
        unit = self.units[path] = parse(source)
        for symbol in unit.symbols:
            if symbol.kind == "function" and not symbol.internal:
                self.external[symbol.name].append(path)

    def analyse(self, path, scan):
        unit = self.units[path]
        local = defaultdict(list)
        declarations = {}
        macros = set(unit.macros)
        headers = set()

        def expose(owner, block, at=None):
            macros.update(block.macros)
            for s in block.symbols:
                pos = s.start if at is None else at
                if s.kind == "function":
                    local[s.name].append((owner, pos))
                if s.kind in ("function", "prototype"):
                    declarations[s.name] = min(declarations.get(s.name, (pos, s.internal)), (pos, s.internal))

        expose(path, unit)
        for s in unit.symbols:
            if s.kind == "function":
                scan.definition(s.name, s.start)
                if s.name == "main" and not s.internal and path.endswith(".c"):
                    scan.area["evidence"].append(
                        dict(kind="entrypoint", owner=path, line=scan.line(s.start), detail="main")
                    )
        for spec, pos in unit.includes:
            header = local_header(path, spec)
            if header not in self.units:
                scan.unresolved_import(spec or "non-local C include", pos)
                continue
            scan.edges.append(
                dict(kind="imports", source=path, target=header, path=path, line=scan.line(pos), name=spec)
            )
            if header not in headers:
                headers.add(header)
                expose(header, self.units[header], pos)
        for detail, pos in unit.unknown:
            scan.unresolved(detail, pos)
        macro_end = -1
        for name, pos, indirect, end in unit.calls:
            if pos <= macro_end:
                continue
            if name in macros:
                macro_end = end
            target = None
            if not indirect and name not in macros:
                matches = local.get(name, ())
                declared, internal = declarations.get(name, (pos, False))
                if len(matches) == 1 and min(declared, matches[0][1]) < pos:
                    target = matches[0][0]
                elif not matches and not internal and declared < pos and len(self.external.get(name, ())) == 1:
                    target = self.external[name][0]
            if target is None:
                scan.unresolved(f"{name} (indirect or no unique visible C definition)", pos)
            else:
                scan.call(target, name, pos)
        return scan.finish()
