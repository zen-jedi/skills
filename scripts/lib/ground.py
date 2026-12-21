"""LCB ground subsystem: symbol/line citation grounding, diff-scoped doc drift, link checking, and optional tsc."""

from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import re
import shutil
import subprocess
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from . import c_source, ground_links
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    realpath_in_repo,
    repo_root,
    run_git,
    untracked_placeholder_test,
    without_crash_hook,
)

PY_EXTENSIONS = frozenset({".py", ".pyi"})
TS_EXTENSIONS = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})
TSX_EXTENSIONS = frozenset({".tsx", ".jsx"})
MD_EXTENSIONS = frozenset({".md", ".markdown", ".mdx"})
JSON_EXTENSIONS = frozenset({".json"})
SOURCE_EXTENSIONS = PY_EXTENSIONS | TS_EXTENSIONS


def _source_path(path: Path) -> bool:
    return path.suffix.lower() in SOURCE_EXTENSIONS or path.suffix in c_source.SUFFIXES


_LINE_RANGE_RE = re.compile(r"^L?(\d+)(?:-L?(\d+))?$")
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_SETEXT_H1_RE = re.compile(r"^\s{0,3}=+\s*$")
_SETEXT_H2_RE = re.compile(r"^\s{0,3}-+\s*$")
_HTML_ANCHOR_RE = re.compile(r"""<a\b[^>]*\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_TSC_DIAG_RE = re.compile(r"^(.+?)\((\d+),(\d+)\):\s+(error|warning)\s+(TS\d+):\s*(.+)$")

_DOC_FILENAMES = ("README.md", "AGENTS.md", "CLAUDE.md")
_SKIP_SCAN_DIRS = frozenset({".git", "node_modules", ".lcb", "dist", "__pycache__", ".venv", "venv"})

_REGEX_ALLOWED_KEYWORDS = frozenset({
    "return",
    "throw",
    "case",
    "delete",
    "void",
    "typeof",
    "yield",
    "await",
    "in",
    "instanceof",
    "of",
    "new",
    "else",
    "do",
    "export",
    "default",
    "extends",
    "implements",
    "as",
    "satisfies",
})

_REGEX_ALLOWED_PUNCTS = frozenset({
    "(",
    "[",
    "{",
    "}",
    ";",
    ",",
    ":",
    "?",
    "=",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "**=",
    "&&=",
    "||=",
    "??=",
    "<<=",
    ">>=",
    ">>>=",
    "&=",
    "|=",
    "^=",
    "=>",
    "!",
    "~",
    "+",
    "-",
    "*",
    "/",
    "%",
    "**",
    "<",
    ">",
    "<=",
    ">=",
    "==",
    "!=",
    "===",
    "!==",
    "&",
    "|",
    "^",
    "&&",
    "||",
    "??",
    "...",
    "<<",
    ">>",
    ">>>",
})

_CONTINUATION_TOKENS = frozenset({
    "=",
    "|",
    "&",
    ",",
    "+",
    "-",
    "*",
    "/",
    "%",
    "**",
    "?",
    ":",
    "=>",
    ".",
    "?.",
    "<",
    "extends",
    "implements",
    "as",
    "satisfies",
    "import",
    "export",
    "from",
    "declare",
    "async",
    "abstract",
    "default",
    "const",
    "let",
    "var",
    "function",
    "class",
    "interface",
    "type",
    "enum",
    "namespace",
    "module",
})

_NEXT_CONTINUATION_TOKENS = frozenset({
    "|",
    "&",
    ".",
    "?.",
    "?",
    ":",
    "=>",
    "extends",
    "implements",
    "as",
    "satisfies",
    "=",
    ",",
    "from",
    ")",
    "]",
    "}",
    ">",
    ";",
    "{",
})


@dataclass(frozen=True)
class SymbolEntry:
    """Indexed declaration or addressable target within a source or doc file."""

    name: str
    kind: str
    line: int
    end_line: int
    exported: bool = False


@dataclass(frozen=True)
class TsToken:
    """Lexical token emitted by the stdlib TS/JS/TSX lexer."""

    kind: str  # ident, number, string, template, regex, jsx, punct
    value: str
    line: int
    end_line: int


# ---------------------------------------------------------------------------
# Python AST symbol extractor
# ---------------------------------------------------------------------------


def _ast_target_names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        out: list[str] = []
        for elt in node.elts:
            out.extend(_ast_target_names(elt))
        return out
    return []


def _extract_all_strings(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        items: list[str] = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                items.append(elt.value)
        return items
    return []


def _index_python_class(
    cls_node: ast.ClassDef,
    prefix: str,
    symbols: dict[str, SymbolEntry],
    class_exported: bool,
) -> None:
    for item in cls_node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qname = f"{prefix}.{item.name}"
            kind = "async_method" if isinstance(item, ast.AsyncFunctionDef) else "method"
            end_line = item.end_lineno or item.lineno
            is_pub = class_exported and not item.name.startswith("_")
            symbols.setdefault(qname, SymbolEntry(qname, kind, item.lineno, end_line, exported=is_pub))
        elif isinstance(item, ast.ClassDef):
            qname = f"{prefix}.{item.name}"
            end_line = item.end_lineno or item.lineno
            is_pub = class_exported and not item.name.startswith("_")
            symbols.setdefault(qname, SymbolEntry(qname, "class", item.lineno, end_line, exported=is_pub))
            _index_python_class(item, qname, symbols, is_pub)
        elif isinstance(item, ast.Assign):
            end_line = item.end_lineno or item.lineno
            for tgt in item.targets:
                for name in _ast_target_names(tgt):
                    qname = f"{prefix}.{name}"
                    symbols.setdefault(qname, SymbolEntry(qname, "attribute", item.lineno, end_line, exported=False))
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            qname = f"{prefix}.{item.target.id}"
            end_line = item.end_lineno or item.lineno
            symbols.setdefault(qname, SymbolEntry(qname, "attribute", item.lineno, end_line, exported=False))


def _extract_python_symbols(text: str, filename: str = "<string>") -> tuple[dict[str, SymbolEntry], set[str], str | None]:
    """Extract Python symbols and public exports using stdlib ast.parse."""
    try:
        tree = ast.parse(text, filename=filename)
    except SyntaxError as exc:
        return {}, set(), f"Python syntax error at line {exc.lineno}: {exc.msg}"

    symbols: dict[str, SymbolEntry] = {}
    import_lines: dict[str, int] = {}
    dunder_all: list[str] | None = None
    # A package `__init__.py` re-exports what it imports relatively (`from .store import Foo`), unless `__all__`.
    is_init = Path(filename).name == "__init__.py"
    init_reexports: list[tuple[str, int, int]] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            kind = "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function"
            end_line = node.end_lineno or node.lineno
            symbols[node.name] = SymbolEntry(
                node.name,
                kind,
                node.lineno,
                end_line,
                exported=not node.name.startswith("_"),
            )
        elif isinstance(node, ast.ClassDef):
            end_line = node.end_lineno or node.lineno
            is_pub = not node.name.startswith("_")
            symbols[node.name] = SymbolEntry(node.name, "class", node.lineno, end_line, exported=is_pub)
            _index_python_class(node, node.name, symbols, is_pub)
        elif isinstance(node, ast.Assign):
            end_line = node.end_lineno or node.lineno
            for tgt in node.targets:
                for name in _ast_target_names(tgt):
                    if name == "__all__":
                        extracted = _extract_all_strings(node.value)
                        dunder_all = extracted if dunder_all is None else [*dunder_all, *extracted]
                    symbols.setdefault(
                        name,
                        SymbolEntry(name, "variable", node.lineno, end_line, exported=not name.startswith("_")),
                    )
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "__all__":
                extracted = _extract_all_strings(node.value)
                dunder_all = extracted if dunder_all is None else [*dunder_all, *extracted]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            end_line = node.end_lineno or node.lineno
            if name == "__all__" and node.value is not None:
                dunder_all = _extract_all_strings(node.value)
            symbols.setdefault(
                name,
                SymbolEntry(name, "variable", node.lineno, end_line, exported=not name.startswith("_")),
            )
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    continue
                bound = alias.asname or alias.name
                import_lines.setdefault(bound, node.lineno)
                if is_init and node.level >= 1 and not bound.startswith("_"):
                    init_reexports.append((bound, node.lineno, node.end_lineno or node.lineno))
                if alias.asname and alias.asname == alias.name:
                    symbols.setdefault(bound, SymbolEntry(bound, "reexport", node.lineno, node.end_lineno or node.lineno, exported=False))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                import_lines.setdefault(bound, node.lineno)

    if dunder_all is None:
        for name, line, end_line in init_reexports:
            entry = symbols.setdefault(name, SymbolEntry(name, "reexport", line, end_line, exported=True))
            symbols[name] = SymbolEntry(name, entry.kind, entry.line, entry.end_line, exported=True)

    exports: set[str] = set()
    if dunder_all is not None:
        all_line = symbols["__all__"].line if "__all__" in symbols else 1
        all_set = set(dunder_all)
        for name in dunder_all:
            exports.add(name)
            if name not in symbols:
                line = import_lines.get(name, all_line)
                symbols[name] = SymbolEntry(name, "export", line, line, exported=True)
            else:
                entry = symbols[name]
                symbols[name] = SymbolEntry(entry.name, entry.kind, entry.line, entry.end_line, exported=True)
        # Include public methods on exported classes
        for qname in list(symbols):
            if "." in qname:
                owner = qname.split(".", 1)[0]
                member = qname.rsplit(".", 1)[1]
                if owner in all_set and not member.startswith("_"):
                    exports.add(qname)
    else:
        for name, entry in symbols.items():
            if entry.exported and name != "__all__":
                exports.add(name)

    return symbols, exports, None


# ---------------------------------------------------------------------------
# TypeScript / JavaScript stdlib lexical + brace-depth parser
# ---------------------------------------------------------------------------


_MULTI_CHAR_PUNCTS = (
    ">>>=",
    "===",
    "!==",
    ">>>",
    "<<=",
    ">>=",
    "&&=",
    "||=",
    "??=",
    "**=",
    "...",
    "=>",
    "?.",
    "??",
    "&&",
    "||",
    "++",
    "--",
    "**",
    "<<",
    ">>",
    "<=",
    ">=",
    "==",
    "!=",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
)


def _is_ident_start(ch: str) -> bool:
    return ch.isalpha() or ch in ("_", "$")


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in ("_", "$")


# ECMAScript line terminators: LF, CR, LS (U+2028) and PS (U+2029); CRLF is one terminator, not two.
_LINE_TERMINATORS = ("\n", "\r", "\u2028", "\u2029")


def _count_line_terminators(text: str, start: int, end: int) -> int:
    """Line terminators in `text[start:end]` the way ECMAScript counts them: CR, LF, CRLF (one), U+2028 and
    U+2029, matching the `line_bounds` method's `str.splitlines` for exactly these characters."""
    count = 0
    i = start
    while i < end:
        ch = text[i]
        if ch == "\r":
            count += 1
            i += 2 if text[i + 1 : i + 2] == "\n" else 1
        elif ch in _LINE_TERMINATORS:
            count += 1
            i += 1
        else:
            i += 1
    return count


class _TsLexer:
    """Single-pass lexical scanner for TS/JS/TSX handling regex, nested templates, and JSX."""

    def __init__(self, src: str, *, is_tsx: bool) -> None:
        self.src = src
        self.n = len(src)
        self.pos = 0
        self.line = 1
        self.is_tsx = is_tsx
        self.regex_allowed = True
        self.tokens: list[TsToken] = []

    def _advance(self, count: int = 1) -> None:
        end = min(self.pos + count, self.n)
        self.line += _count_line_terminators(self.src, self.pos, end)
        self.pos = end

    def _skip_ws_and_comments(self) -> None:
        src = self.src
        n = self.n
        while self.pos < n:
            ch = src[self.pos]
            if ch in (" ", "\t", "\v", "\f"):
                self.pos += 1
            elif ch in _LINE_TERMINATORS:
                self.line += 1
                self.pos += 2 if ch == "\r" and src[self.pos + 1 : self.pos + 2] == "\n" else 1  # CRLF is one
            elif ch == "/" and self.pos + 1 < n and src[self.pos + 1] == "/":
                i = self.pos + 2
                while i < n and src[i] not in _LINE_TERMINATORS:  # any line terminator ends the comment
                    i += 1
                if i < n:
                    self.line += 1
                    i += 2 if src[i] == "\r" and src[i + 1 : i + 2] == "\n" else 1
                self.pos = i
            elif ch == "/" and self.pos + 1 < n and src[self.pos + 1] == "*":
                close = src.find("*/", self.pos + 2)
                if close == -1:
                    self._advance(n - self.pos)
                else:
                    self._advance(close + 2 - self.pos)
            else:
                break

    def _scan_string(self, quote: str) -> TsToken:
        start = self.pos
        start_line = self.line
        self.pos += 1
        src = self.src
        n = self.n
        while self.pos < n:
            ch = src[self.pos]
            if ch == "\\":
                self._advance(2)
            elif ch == quote:
                self.pos += 1
                break
            elif ch == "\n" or ch == "\r":
                # Unterminated single-line string; stop safely.
                self.line += 1
                self.pos += 2 if ch == "\r" and src[self.pos + 1 : self.pos + 2] == "\n" else 1
                break
            elif ch == "\u2028" or ch == "\u2029":
                # Legal inside a string literal since ES2019, and still a line terminator.
                self.line += 1
                self.pos += 1
            else:
                self.pos += 1
        self.regex_allowed = False
        return TsToken("string", src[start : self.pos], start_line, self.line)

    def _scan_regex(self) -> TsToken | None:
        """Attempt to scan a /pattern/flags literal; return None if invalid."""
        save_pos = self.pos
        save_line = self.line
        src = self.src
        n = self.n
        self.pos += 1  # skip opening /
        in_class = False
        closed = False
        while self.pos < n:
            ch = src[self.pos]
            if ch == "\\":
                if self.pos + 1 >= n or src[self.pos + 1] in ("\n", "\r", "\u2028", "\u2029"):
                    break
                self.pos += 2
            elif ch == "[" and not in_class:
                in_class = True
                self.pos += 1
            elif ch == "]" and in_class:
                in_class = False
                self.pos += 1
            elif ch == "/" and not in_class:
                self.pos += 1
                closed = True
                break
            elif ch in _LINE_TERMINATORS:
                break
            else:
                self.pos += 1

        if not closed:
            self.pos = save_pos
            self.line = save_line
            return None

        while self.pos < n and src[self.pos].isalpha():
            self.pos += 1
        self.regex_allowed = False
        return TsToken("regex", src[save_pos : self.pos], save_line, self.line)

    def _scan_template(self) -> TsToken:
        """Scan a backtick template literal including arbitrarily nested ${...} expressions."""
        start = self.pos
        start_line = self.line
        self.pos += 1  # skip opening `
        src = self.src
        n = self.n
        while self.pos < n:
            ch = src[self.pos]
            if ch == "\\":
                self._advance(2)
            elif ch == "`":
                self.pos += 1
                break
            elif ch == "$" and self.pos + 1 < n and src[self.pos + 1] == "{":
                self.pos += 2
                self._consume_balanced_expr()
            elif ch in _LINE_TERMINATORS:
                self.line += 1
                self.pos += 2 if ch == "\r" and src[self.pos + 1 : self.pos + 2] == "\n" else 1
            else:
                self.pos += 1
        self.regex_allowed = False
        return TsToken("template", src[start : self.pos], start_line, self.line)

    def _consume_balanced_expr(self) -> None:
        """Consume JS/TS tokens inside ${...} or JSX {...} until matching '}'."""
        depth = 0
        self.regex_allowed = True
        while self.pos < self.n:
            self._skip_ws_and_comments()
            if self.pos >= self.n:
                break
            ch = self.src[self.pos]
            if ch == "{":
                depth += 1
                self.pos += 1
                self.regex_allowed = True
            elif ch == "}":
                if depth == 0:
                    self.pos += 1
                    break
                depth -= 1
                self.pos += 1
                self.regex_allowed = True
            else:
                # Scan single token (discards inner tokens so template/JSX braces never affect module depth).
                self._scan_next_token(emit=False)

    def _scan_jsx_angle_type_args(self) -> bool:
        """Skip TS generic type args <...> on a JSX opening tag like <Foo<number> />."""
        if self.pos >= self.n or self.src[self.pos] != "<":
            return True
        save_pos = self.pos
        save_line = self.line
        depth = 0
        while self.pos < self.n:
            ch = self.src[self.pos]
            if ch == "<":
                depth += 1
                self.pos += 1
            elif ch == ">":
                if self.pos > 0 and self.src[self.pos - 1] == "=":
                    self.pos += 1
                    continue
                depth -= 1
                self.pos += 1
                if depth == 0:
                    return True
            elif ch in ("'", '"'):
                self._scan_string(ch)
            elif ch == "{":
                self.pos += 1
                self._consume_balanced_expr()
            elif ch == ";":
                self.pos = save_pos
                self.line = save_line
                return False
            elif ch in _LINE_TERMINATORS:
                self.line += 1
                self.pos += 2 if ch == "\r" and self.src[self.pos + 1 : self.pos + 2] == "\n" else 1
            else:
                self.pos += 1
        self.pos = save_pos
        self.line = save_line
        return False

    def _scan_jsx_opening_tag(self) -> str | None:
        """Try to scan <Tag ...> or <> or <Tag .../>. Returns 'self', 'open', or None if not JSX."""
        save_pos = self.pos
        save_line = self.line
        src = self.src
        n = self.n
        self.pos += 1  # skip '<'
        if self.pos < n and src[self.pos] == ">":
            self.pos += 1
            return "open"
        if self.pos >= n or not _is_ident_start(src[self.pos]):
            self.pos = save_pos
            self.line = save_line
            return None

        ident_start = self.pos
        while self.pos < n and (_is_ident_char(src[self.pos]) or src[self.pos] in (".", "-")):
            self.pos += 1
        tag_name = src[ident_start : self.pos]

        # Check for TS generic in TSX: <T,> or <T extends ...>
        self._skip_ws_and_comments()
        if self.pos < n and src[self.pos] == ",":
            self.pos = save_pos
            self.line = save_line
            return None
        if tag_name and self.pos < n and src.startswith("extends", self.pos):
            after = self.pos + 7
            if after >= n or not _is_ident_char(src[after]):
                # Look past whitespace: if not '=', '>', '/>', it's `<T extends Type>`
                peek = after
                while peek < n and src[peek] in (" ", "\t", "\r", "\n"):
                    peek += 1
                if peek < n and src[peek] not in ("=", ">", "/"):
                    self.pos = save_pos
                    self.line = save_line
                    return None

        if self.pos < n and src[self.pos] == "<":
            if not self._scan_jsx_angle_type_args():
                self.pos = save_pos
                self.line = save_line
                return None

        while self.pos < n:
            self._skip_ws_and_comments()
            if self.pos >= n:
                break
            ch = src[self.pos]
            if ch == "/" and self.pos + 1 < n and src[self.pos + 1] == ">":
                self.pos += 2
                return "self"
            if ch == ">":
                self.pos += 1
                return "open"
            if ch in ("'", '"'):
                self._scan_string(ch)
            elif ch == "{":
                self.pos += 1
                self._consume_balanced_expr()
            elif ch in (";", ","):
                self.pos = save_pos
                self.line = save_line
                return None
            elif _is_ident_start(ch):
                while self.pos < n and (_is_ident_char(src[self.pos]) or src[self.pos] in ("-", ":")):
                    self.pos += 1
                self._skip_ws_and_comments()
                if self.pos < n and src[self.pos] == "=":
                    self.pos += 1
            else:
                self.pos = save_pos
                self.line = save_line
                return None

        self.pos = save_pos
        self.line = save_line
        return None

    def _scan_jsx(self) -> TsToken | None:
        start = self.pos
        start_line = self.line
        kind = self._scan_jsx_opening_tag()
        if kind is None:
            return None
        if kind == "self":
            self.regex_allowed = False
            return TsToken("jsx", self.src[start : self.pos], start_line, self.line)

        tag_depth = 1
        src = self.src
        n = self.n
        while self.pos < n and tag_depth > 0:
            ch = src[self.pos]
            if ch == "{":
                self.pos += 1
                self._consume_balanced_expr()
            elif ch == "<":
                if self.pos + 1 < n and src[self.pos + 1] == "/":
                    self.pos += 2
                    close_gt = src.find(">", self.pos)
                    if close_gt == -1:
                        self._advance(n - self.pos)
                        break
                    self._advance(close_gt + 1 - self.pos)
                    tag_depth -= 1
                else:
                    nested = self._scan_jsx_opening_tag()
                    if nested == "open":
                        tag_depth += 1
                    elif nested is None:
                        self.pos += 1
            elif ch in _LINE_TERMINATORS:
                self.line += 1
                self.pos += 2 if ch == "\r" and src[self.pos + 1 : self.pos + 2] == "\n" else 1
            else:
                self.pos += 1

        self.regex_allowed = False
        return TsToken("jsx", src[start : self.pos], start_line, self.line)

    def _scan_next_token(self, *, emit: bool = True) -> TsToken | None:
        self._skip_ws_and_comments()
        if self.pos >= self.n:
            return None

        src = self.src
        n = self.n
        ch = src[self.pos]
        start = self.pos
        start_line = self.line

        tok: TsToken | None = None
        if ch in ("'", '"'):
            tok = self._scan_string(ch)
        elif ch == "`":
            tok = self._scan_template()
        elif ch == "/" and self.regex_allowed:
            tok = self._scan_regex()
            if tok is None:
                # Fall back to division / '/=' operator
                if self.pos + 1 < n and src[self.pos + 1] == "=":
                    self.pos += 2
                    val = "/="
                else:
                    self.pos += 1
                    val = "/"
                self.regex_allowed = True
                tok = TsToken("punct", val, start_line, self.line)
        elif ch == "<" and self.is_tsx and self.regex_allowed:
            tok = self._scan_jsx()
            if tok is None:
                # Fall through to normal punct '<'
                val = "<=" if (self.pos + 1 < n and src[self.pos + 1] == "=") else "<"
                self.pos += len(val)
                self.regex_allowed = True
                tok = TsToken("punct", val, start_line, self.line)
        elif ch == "#" and self.pos + 1 < n and _is_ident_start(src[self.pos + 1]):
            self.pos += 2
            while self.pos < n and _is_ident_char(src[self.pos]):
                self.pos += 1
            val = src[start : self.pos]
            self.regex_allowed = False
            tok = TsToken("ident", val, start_line, self.line)
        elif _is_ident_start(ch):
            self.pos += 1
            while self.pos < n and _is_ident_char(src[self.pos]):
                self.pos += 1
            val = src[start : self.pos]
            self.regex_allowed = val in _REGEX_ALLOWED_KEYWORDS
            tok = TsToken("ident", val, start_line, self.line)
        elif ch.isdigit() or (ch == "." and self.pos + 1 < n and src[self.pos + 1].isdigit()):
            if src[self.pos : self.pos + 2].lower() in ("0x", "0b", "0o"):
                self.pos += 2
                while self.pos < n and (src[self.pos].isalnum() or src[self.pos] == "_"):
                    self.pos += 1
            else:
                while self.pos < n and (src[self.pos].isdigit() or src[self.pos] == "_"):
                    self.pos += 1
                if self.pos < n and src[self.pos] == "." and not (self.pos + 1 < n and src[self.pos + 1] == "."):
                    self.pos += 1
                    while self.pos < n and (src[self.pos].isdigit() or src[self.pos] == "_"):
                        self.pos += 1
                if self.pos < n and src[self.pos] in ("e", "E"):
                    self.pos += 1
                    if self.pos < n and src[self.pos] in ("+", "-"):
                        self.pos += 1
                    while self.pos < n and (src[self.pos].isdigit() or src[self.pos] == "_"):
                        self.pos += 1
            if self.pos < n and src[self.pos] == "n":
                self.pos += 1
            self.regex_allowed = False
            tok = TsToken("number", src[start : self.pos], start_line, self.line)
        else:
            val = ch
            for op in _MULTI_CHAR_PUNCTS:
                if src.startswith(op, self.pos):
                    val = op
                    break
            self.pos += len(val)
            self.regex_allowed = val in _REGEX_ALLOWED_PUNCTS
            tok = TsToken("punct", val, start_line, self.line)

        if emit and tok is not None:
            self.tokens.append(tok)
        return tok

    def tokenize(self) -> list[TsToken]:
        while self.pos < self.n:
            if self._scan_next_token(emit=True) is None:
                break
        return self.tokens


class _TsParser:
    """Brace-depth structural parser over TS/JS tokens."""

    def __init__(self, tokens: list[TsToken]) -> None:
        self.tokens = tokens
        self.n = len(tokens)
        self.i = 0
        self.symbols: dict[str, SymbolEntry] = {}
        self.exports: set[str] = set()

    def _record(self, name: str, kind: str, line: int, end_line: int, exported: bool, *, in_ambient_module: bool) -> None:
        is_exp = exported and not in_ambient_module
        existing = self.symbols.get(name)
        if existing is None:
            self.symbols[name] = SymbolEntry(name, kind, line, end_line, exported=is_exp)
        else:
            self.symbols[name] = SymbolEntry(
                name,
                existing.kind,
                min(existing.line, line),
                max(existing.end_line, end_line),
                exported=existing.exported or is_exp,
            )
        if is_exp:
            self.exports.add(name)

    def _peek(self, offset: int = 0) -> TsToken | None:
        idx = self.i + offset
        return self.tokens[idx] if 0 <= idx < self.n else None

    def _skip_parens(self) -> int:
        """Skip balanced (...) starting at current '('. Returns end_line."""
        end_line = self.tokens[self.i].end_line
        depth = 0
        while self.i < self.n:
            tok = self.tokens[self.i]
            end_line = tok.end_line
            if tok.value == "(":
                depth += 1
            elif tok.value == ")":
                depth -= 1
                self.i += 1
                if depth <= 0:
                    return end_line
                continue
            self.i += 1
        return end_line

    def _skip_brackets(self) -> int:
        """Skip balanced [...] starting at current '['. Returns end_line."""
        end_line = self.tokens[self.i].end_line
        depth = 0
        while self.i < self.n:
            tok = self.tokens[self.i]
            end_line = tok.end_line
            if tok.value == "[":
                depth += 1
            elif tok.value == "]":
                depth -= 1
                self.i += 1
                if depth <= 0:
                    return end_line
                continue
            self.i += 1
        return end_line

    def _skip_angles(self) -> int:
        """Skip balanced <...> type parameters starting at '<'. Returns end_line."""
        end_line = self.tokens[self.i].end_line
        depth = 0
        while self.i < self.n:
            tok = self.tokens[self.i]
            end_line = tok.end_line
            if tok.value == "<":
                depth += 1
            elif tok.value in (">", ">>", ">>>"):
                depth -= len(tok.value)
                self.i += 1
                if depth <= 0:
                    return end_line
                continue
            elif tok.value == "(":
                self._skip_parens()
                continue
            elif tok.value == "{":
                self._skip_block()
                continue
            elif tok.value == "[":
                self._skip_brackets()
                continue
            self.i += 1
        return end_line

    def _skip_block(self) -> int:
        """Skip balanced {...} starting at current '{'. Returns closing line."""
        end_line = self.tokens[self.i].end_line
        depth = 0
        while self.i < self.n:
            tok = self.tokens[self.i]
            end_line = tok.end_line
            if tok.value == "{":
                depth += 1
            elif tok.value == "}":
                depth -= 1
                self.i += 1
                if depth <= 0:
                    return end_line
                continue
            self.i += 1
        return end_line

    def _skip_statement_tail(self, *, stop_at_open_brace: bool = False) -> int:
        """Advance to the end of the current statement using ; and ASI rules."""
        last_line = self.tokens[self.i - 1].end_line if self.i > 0 else 1
        paren_depth = 0
        bracket_depth = 0
        brace_depth = 0
        prev_tok = self.tokens[self.i - 1] if self.i > 0 else None

        while self.i < self.n:
            tok = self.tokens[self.i]
            if paren_depth == 0 and bracket_depth == 0 and brace_depth == 0:
                if tok.value == ";":
                    last_line = tok.end_line
                    self.i += 1
                    return last_line
                if tok.value == "}":
                    return last_line
                if stop_at_open_brace and tok.value == "{":
                    return last_line
                if prev_tok is not None and tok.line > prev_tok.end_line:
                    if prev_tok.value not in _CONTINUATION_TOKENS and tok.value not in _NEXT_CONTINUATION_TOKENS:
                        return last_line

            if tok.value == "(":
                paren_depth += 1
            elif tok.value == ")":
                paren_depth = max(0, paren_depth - 1)
            elif tok.value == "[":
                bracket_depth += 1
            elif tok.value == "]":
                bracket_depth = max(0, bracket_depth - 1)
            elif tok.value == "{":
                brace_depth += 1
            elif tok.value == "}":
                brace_depth = max(0, brace_depth - 1)

            last_line = tok.end_line
            prev_tok = tok
            self.i += 1
        return last_line

    def _parse_export_braces(self, line: int, *, in_ambient_module: bool) -> None:
        self.i += 1  # skip '{'
        spec_tokens: list[TsToken] = []
        while self.i < self.n:
            tok = self.tokens[self.i]
            if tok.value == "}":
                self.i += 1
                break
            if tok.value == ",":
                self._commit_export_spec(spec_tokens, line, in_ambient_module=in_ambient_module)
                spec_tokens = []
            else:
                spec_tokens.append(tok)
            self.i += 1
        self._commit_export_spec(spec_tokens, line, in_ambient_module=in_ambient_module)
        self._skip_statement_tail()

    def _commit_export_spec(self, spec: list[TsToken], line: int, *, in_ambient_module: bool) -> None:
        if not spec:
            return
        if spec[0].value == "type" and len(spec) > 1 and spec[1].value != "as":
            spec = spec[1:]
        if not spec:
            return
        if len(spec) >= 3 and spec[1].value == "as":
            exported_name = spec[2].value
        else:
            exported_name = spec[0].value
        if exported_name and (exported_name[0].isalpha() or exported_name[0] in ("_", "$")):
            self._record(exported_name, "reexport", line, line, True, in_ambient_module=in_ambient_module)

    def _parse_binding_names(self) -> list[tuple[str, int]]:
        """Extract bound identifier names from `const x`, `const { a, b: c }`, `const [x, y]`."""
        names: list[tuple[str, int]] = []
        tok = self._peek()
        if tok is None:
            return names
        if tok.kind == "ident":
            names.append((tok.value, tok.line))
            self.i += 1
            return names
        if tok.value in ("{", "["):
            open_ch = tok.value
            close_ch = "}" if open_ch == "{" else "]"
            depth = 0
            while self.i < self.n:
                cur = self.tokens[self.i]
                if cur.value == open_ch:
                    depth += 1
                    self.i += 1
                elif cur.value == close_ch:
                    depth -= 1
                    self.i += 1
                    if depth <= 0:
                        break
                elif cur.kind == "ident":
                    nxt = self._peek(1)
                    if cur.value == "as" or (nxt is not None and nxt.value == ":"):
                        # Property key before `:` or `as` keyword; skip to renamed binding.
                        self.i += 1
                        continue
                    names.append((cur.value, cur.line))
                    self.i += 1
                    # Skip nested default value after `=` at this level if simple
                    nxt2 = self._peek()
                    if nxt2 is not None and nxt2.value == "=":
                        self.i += 1
                        sub_d = 0
                        while self.i < self.n:
                            t2 = self.tokens[self.i]
                            if t2.value in ("(", "[", "{"):
                                sub_d += 1
                            elif t2.value in (")", "]", "}"):
                                if sub_d == 0:
                                    break
                                sub_d -= 1
                            elif t2.value == "," and sub_d == 0:
                                break
                            self.i += 1
                else:
                    self.i += 1
        return names

    def _parse_var_decl(self, exported: bool, *, in_ambient_module: bool) -> None:
        self.i += 1  # skip const/let/var
        while self.i < self.n:
            names = self._parse_binding_names()
            # Skip optional type annotation `: Type` before `=` or `,` or `;`
            if (tok := self._peek()) is not None and tok.value == ":":
                self.i += 1
                self._skip_var_type_or_init(stop_on_eq=True)
            end_line = names[0][1] if names else self.tokens[self.i - 1].line
            if (tok := self._peek()) is not None and tok.value == "=":
                self.i += 1
                end_line = self._skip_var_type_or_init(stop_on_eq=False)
            else:
                end_line = max(end_line, self._skip_var_type_or_init(stop_on_eq=False))
            for name, nline in names:
                self._record(name, "variable", nline, end_line, exported, in_ambient_module=in_ambient_module)
            if (tok := self._peek()) is not None and tok.value == ",":
                self.i += 1
                continue
            break
        if (tok := self._peek()) is not None and tok.value == ";":
            self.i += 1

    def _skip_var_type_or_init(self, *, stop_on_eq: bool) -> int:
        last_line = self.tokens[self.i - 1].end_line if self.i > 0 else 1
        paren_d = bracket_d = brace_d = 0
        prev_tok = self.tokens[self.i - 1] if self.i > 0 else None
        while self.i < self.n:
            tok = self.tokens[self.i]
            if paren_d == 0 and bracket_d == 0 and brace_d == 0:
                if tok.value in (";", ",", "}"):
                    return last_line
                if stop_on_eq and tok.value == "=":
                    return last_line
                if prev_tok is not None and tok.line > prev_tok.end_line:
                    if prev_tok.value not in _CONTINUATION_TOKENS and tok.value not in _NEXT_CONTINUATION_TOKENS:
                        return last_line
            if tok.value == "(":
                paren_d += 1
            elif tok.value == ")":
                paren_d = max(0, paren_d - 1)
            elif tok.value == "[":
                bracket_d += 1
            elif tok.value == "]":
                bracket_d = max(0, bracket_d - 1)
            elif tok.value == "{":
                brace_d += 1
            elif tok.value == "}":
                brace_d = max(0, brace_d - 1)
            last_line = tok.end_line
            prev_tok = tok
            self.i += 1
        return last_line

    def _parse_class(
        self,
        *,
        exported: bool,
        is_default: bool,
        start_line: int,
        prefix: str = "",
        in_ambient_module: bool = False,
    ) -> None:
        self.i += 1  # skip 'class'
        name: str | None = None
        if (tok := self._peek()) is not None and tok.kind == "ident" and tok.value not in ("extends", "implements"):
            name = tok.value
            self.i += 1
        full_name = f"{prefix}.{name}" if (prefix and name) else name

        # Advance to class body '{'
        while self.i < self.n:
            tok = self.tokens[self.i]
            if tok.value == "{":
                break
            if tok.value == "<":
                self._skip_angles()
                continue
            if tok.value == "(":
                self._skip_parens()
                continue
            if tok.value == ";":
                self.i += 1
                if full_name:
                    self._record(full_name, "class", start_line, tok.end_line, exported, in_ambient_module=in_ambient_module)
                return
            self.i += 1

        if self.i >= self.n or self.tokens[self.i].value != "{":
            if full_name:
                self._record(full_name, "class", start_line, self.tokens[self.i - 1].end_line, exported, in_ambient_module=in_ambient_module)
            return

        self.i += 1  # skip '{'
        class_end_line = start_line
        class_is_exported = exported and not in_ambient_module

        while self.i < self.n:
            tok = self.tokens[self.i]
            if tok.value == "}":
                class_end_line = tok.end_line
                self.i += 1
                break
            if tok.value == ";":
                self.i += 1
                continue
            # Decorators on class members: @dec or @dec(...)
            if tok.value == "@":
                self.i += 1
                if (nt := self._peek()) is not None and nt.kind == "ident":
                    self.i += 1
                if (nt := self._peek()) is not None and nt.value == "(":
                    self._skip_parens()
                continue
            self._parse_class_member(full_name or "default", class_is_exported)

        if full_name:
            self._record(full_name, "class", start_line, class_end_line, exported, in_ambient_module=in_ambient_module)
        if is_default:
            self._record("default", "default_export", start_line, class_end_line, exported, in_ambient_module=in_ambient_module)

    def _parse_class_member(self, class_name: str, class_exported: bool) -> None:
        member_line = self.tokens[self.i].line
        is_private = False
        is_accessor = False
        modifiers = {"public", "private", "protected", "static", "readonly", "abstract", "override", "async", "declare", "accessor"}

        while self.i < self.n:
            tok = self.tokens[self.i]
            if tok.value == "static" and (nxt := self._peek(1)) is not None and nxt.value == "{":
                self.i += 1
                self._skip_block()
                return
            if tok.kind == "ident" and tok.value in modifiers:
                if tok.value in ("private", "protected"):
                    is_private = True
                self.i += 1
                continue
            break

        if self.i >= self.n:
            return
        tok = self.tokens[self.i]
        if tok.value in ("}", ";"):
            return

        if tok.value == "*":
            self.i += 1
            tok = self._peek()
            if tok is None:
                return

        if tok.kind == "ident" and tok.value in ("get", "set"):
            nxt = self._peek(1)
            if nxt is not None and nxt.kind == "ident" and nxt.value not in ("(", ":", "=", "<"):
                is_accessor = True
                self.i += 1
                tok = nxt

        member_name: str | None = None
        if tok.kind == "ident":
            member_name = tok.value
            if member_name.startswith("#"):
                is_private = True
            self.i += 1
        elif tok.value == "[":
            self._skip_brackets()
        else:
            self.i += 1
            self._skip_statement_tail()
            return

        # Optional ?, !, or generic <...>
        if (nxt := self._peek()) is not None and nxt.value in ("?", "!"):
            self.i += 1
        if (nxt := self._peek()) is not None and nxt.value == "<":
            self._skip_angles()

        nxt = self._peek()
        is_method = nxt is not None and nxt.value == "("
        if is_method:
            end_line = self._skip_parens()
            # Optional return type annotation before '{' or ';' / ASI
            if (after_p := self._peek()) is not None and after_p.value == ":":
                self.i += 1
                end_line = self._skip_statement_tail(stop_at_open_brace=True)
            if (body_tok := self._peek()) is not None and body_tok.value == "{":
                end_line = self._skip_block()
            elif (semi := self._peek()) is not None and semi.value == ";":
                end_line = semi.end_line
                self.i += 1
            kind = "accessor" if is_accessor else "method"
        else:
            end_line = self._skip_statement_tail()
            kind = "property"

        if member_name and class_name != "default":
            qname = f"{class_name}.{member_name}"
            mem_exported = class_exported and not is_private and member_name != "constructor"
            self._record(qname, kind, member_line, end_line, mem_exported, in_ambient_module=False)

    def _parse_interface_or_enum(
        self,
        kind: str,
        exported: bool,
        start_line: int,
        prefix: str = "",
        in_ambient_module: bool = False,
    ) -> None:
        self.i += 1  # skip interface / enum
        tok = self._peek()
        if tok is None or tok.kind != "ident":
            self._skip_statement_tail()
            return
        name = tok.value
        full_name = f"{prefix}.{name}" if prefix else name
        self.i += 1

        while self.i < self.n:
            cur = self.tokens[self.i]
            if cur.value == "{":
                break
            if cur.value == "<":
                self._skip_angles()
                continue
            if cur.value == ";":
                self.i += 1
                self._record(full_name, kind, start_line, cur.end_line, exported, in_ambient_module=in_ambient_module)
                return
            self.i += 1

        if self.i < self.n and self.tokens[self.i].value == "{":
            # Index enum/interface immediate member identifiers if simple
            self.i += 1  # skip '{'
            end_line = start_line
            depth = 1
            expect_member = True
            while self.i < self.n and depth > 0:
                cur = self.tokens[self.i]
                if cur.value == "{":
                    depth += 1
                    expect_member = False
                elif cur.value == "}":
                    depth -= 1
                    if depth == 0:
                        end_line = cur.end_line
                        self.i += 1
                        break
                elif depth == 1:
                    if expect_member and cur.kind in ("ident", "string"):
                        mname = cur.value.strip("'\"")
                        if mname and kind == "enum":
                            self._record(
                                f"{full_name}.{mname}",
                                "enum_member",
                                cur.line,
                                cur.end_line,
                                exported,
                                in_ambient_module=in_ambient_module,
                            )
                        elif mname and kind == "interface":
                            # Interface properties/methods are addressable as symbols without polluting exports
                            self._record(
                                f"{full_name}.{mname}",
                                "member",
                                cur.line,
                                cur.end_line,
                                False,
                                in_ambient_module=True,
                            )
                        expect_member = False
                    elif cur.value in (",", ";"):
                        expect_member = True
                    elif cur.kind != "ident" and cur.value not in ("?", "readonly"):
                        expect_member = False
                self.i += 1
            self._record(full_name, kind, start_line, end_line, exported, in_ambient_module=in_ambient_module)
        else:
            self._record(full_name, kind, start_line, start_line, exported, in_ambient_module=in_ambient_module)

    def _parse_function(
        self,
        *,
        exported: bool,
        is_default: bool,
        start_line: int,
        prefix: str = "",
        in_ambient_module: bool = False,
    ) -> None:
        self.i += 1  # skip 'function'
        if (tok := self._peek()) is not None and tok.value == "*":
            self.i += 1
        name: str | None = None
        if (tok := self._peek()) is not None and tok.kind == "ident":
            name = tok.value
            self.i += 1
        full_name = f"{prefix}.{name}" if (prefix and name) else name

        if (tok := self._peek()) is not None and tok.value == "<":
            self._skip_angles()
        end_line = start_line
        if (tok := self._peek()) is not None and tok.value == "(":
            end_line = self._skip_parens()
        if (tok := self._peek()) is not None and tok.value == ":":
            self.i += 1
            end_line = max(end_line, self._skip_statement_tail(stop_at_open_brace=True))
        if (tok := self._peek()) is not None and tok.value == "{":
            end_line = max(end_line, self._skip_block())
        elif (tok := self._peek()) is not None and tok.value == ";":
            end_line = max(end_line, tok.end_line)
            self.i += 1

        if full_name:
            self._record(full_name, "function", start_line, end_line, exported, in_ambient_module=in_ambient_module)
        if is_default:
            self._record("default", "default_export", start_line, end_line, exported, in_ambient_module=in_ambient_module)

    def _parse_type_alias(self, exported: bool, start_line: int, prefix: str = "", in_ambient_module: bool = False) -> None:
        self.i += 1  # skip 'type'
        tok = self._peek()
        if tok is None or tok.kind != "ident":
            self._skip_statement_tail()
            return
        name = tok.value
        full_name = f"{prefix}.{name}" if prefix else name
        self.i += 1
        if (nxt := self._peek()) is not None and nxt.value == "<":
            self._skip_angles()
        end_line = self._skip_statement_tail()
        self._record(full_name, "type", start_line, end_line, exported, in_ambient_module=in_ambient_module)

    def _parse_module_or_namespace(
        self,
        *,
        exported: bool,
        is_ambient: bool,
        start_line: int,
        prefix: str = "",
        in_ambient_module: bool = False,
    ) -> None:
        self.i += 1  # skip module/namespace
        tok = self._peek()
        if tok is None:
            return
        raw_name = tok.value.strip("'\"") if tok.kind == "string" else tok.value
        is_string_module = tok.kind == "string"
        self.i += 1
        while self.i < self.n and self.tokens[self.i].value == ".":
            self.i += 1
            if (nt := self._peek()) is not None and nt.kind == "ident":
                raw_name = f"{raw_name}.{nt.value}"
                self.i += 1

        mod_prefix = "" if is_string_module else (f"{prefix}.{raw_name}" if prefix else raw_name)
        ambient_flag = in_ambient_module or is_ambient or is_string_module

        if (nxt := self._peek()) is not None and nxt.value == "{":
            self.i += 1
            end_line = self._parse_scope(
                stop_on_close_brace=True,
                prefix=mod_prefix,
                in_ambient_module=ambient_flag,
            )
            self._record(
                raw_name if is_string_module else mod_prefix,
                "module" if is_string_module else "namespace",
                start_line,
                end_line,
                exported and not is_string_module,
                in_ambient_module=ambient_flag,
            )
        else:
            end_line = self._skip_statement_tail()
            self._record(
                raw_name,
                "module",
                start_line,
                end_line,
                False,
                in_ambient_module=True,
            )

    def _parse_scope(
        self,
        *,
        stop_on_close_brace: bool = False,
        prefix: str = "",
        in_ambient_module: bool = False,
    ) -> int:
        last_line = 1
        while self.i < self.n:
            tok = self.tokens[self.i]
            if stop_on_close_brace and tok.value == "}":
                last_line = tok.end_line
                self.i += 1
                return last_line
            if tok.value == ";":
                self.i += 1
                continue
            if tok.value == "{":
                last_line = self._skip_block()
                continue
            if tok.value == "@":
                self.i += 1
                if (nt := self._peek()) is not None and nt.kind == "ident":
                    self.i += 1
                if (nt := self._peek()) is not None and nt.value == "(":
                    self._skip_parens()
                continue

            stmt_line = tok.line
            exported = False
            is_default = False
            is_declare = False

            while self.i < self.n:
                cur = self.tokens[self.i]
                if cur.value == "export":
                    exported = True
                    self.i += 1
                    # `export type { ... }` or `export type Foo` or `export interface`
                    nxt = self._peek()
                    if nxt is not None and nxt.value == "type":
                        nxt2 = self._peek(1)
                        if nxt2 is not None and nxt2.value == "{":
                            self.i += 1
                            break
                    continue
                if cur.value == "default" and exported:
                    is_default = True
                    self.i += 1
                    continue
                if cur.value == "declare":
                    is_declare = True
                    self.i += 1
                    continue
                if cur.value in ("async", "abstract"):
                    nxt = self._peek(1)
                    if nxt is not None and nxt.value in ("function", "class"):
                        self.i += 1
                        continue
                break

            if self.i >= self.n:
                break
            cur = self.tokens[self.i]

            if exported and cur.value == "{":
                self._parse_export_braces(stmt_line, in_ambient_module=in_ambient_module)
            elif exported and cur.value == "*":
                # export * from '...' or export * as ns from '...'
                self.i += 1
                if (nt := self._peek()) is not None and nt.value == "as":
                    self.i += 1
                    if (ns_tok := self._peek()) is not None and ns_tok.kind == "ident":
                        self._record(
                            ns_tok.value,
                            "namespace_reexport",
                            stmt_line,
                            ns_tok.end_line,
                            True,
                            in_ambient_module=in_ambient_module,
                        )
                        self.i += 1
                self._skip_statement_tail()
            elif cur.value == "function":
                self._parse_function(
                    exported=exported,
                    is_default=is_default,
                    start_line=stmt_line,
                    prefix=prefix,
                    in_ambient_module=in_ambient_module,
                )
            elif cur.value == "class":
                self._parse_class(
                    exported=exported,
                    is_default=is_default,
                    start_line=stmt_line,
                    prefix=prefix,
                    in_ambient_module=in_ambient_module,
                )
            elif cur.value == "interface":
                self._parse_interface_or_enum(
                    "interface",
                    exported,
                    stmt_line,
                    prefix=prefix,
                    in_ambient_module=in_ambient_module,
                )
            elif cur.value == "enum" or (
                cur.value == "const" and (nt := self._peek(1)) is not None and nt.value == "enum"
            ):
                if cur.value == "const":
                    self.i += 1
                self._parse_interface_or_enum(
                    "enum",
                    exported,
                    stmt_line,
                    prefix=prefix,
                    in_ambient_module=in_ambient_module,
                )
            elif cur.value == "type" and (nt := self._peek(1)) is not None and nt.kind == "ident":
                self._parse_type_alias(exported, stmt_line, prefix=prefix, in_ambient_module=in_ambient_module)
            elif cur.value in ("const", "let", "var"):
                self._parse_var_decl(exported, in_ambient_module=in_ambient_module)
            elif cur.value in ("module", "namespace") and (
                (nt := self._peek(1)) is not None and nt.kind in ("string", "ident")
            ):
                self._parse_module_or_namespace(
                    exported=exported,
                    is_ambient=is_declare,
                    start_line=stmt_line,
                    prefix=prefix,
                    in_ambient_module=in_ambient_module,
                )
            elif is_default:
                # `export default identifier` or `export default expr`
                if cur.kind == "ident":
                    self._record("default", "default_export", stmt_line, cur.end_line, exported, in_ambient_module=in_ambient_module)
                    if cur.value not in self.symbols:
                        self._record(cur.value, "variable", stmt_line, cur.end_line, exported, in_ambient_module=in_ambient_module)
                    self.i += 1
                    self._skip_statement_tail()
                else:
                    end_l = self._skip_statement_tail()
                    self._record("default", "default_export", stmt_line, end_l, exported, in_ambient_module=in_ambient_module)
            elif cur.value == "import":
                self.i += 1
                self._skip_statement_tail()
            else:
                self.i += 1
                self._skip_statement_tail()
        return last_line


def _extract_ts_symbols(text: str, *, is_tsx: bool) -> tuple[dict[str, SymbolEntry], set[str]]:
    lexer = _TsLexer(text, is_tsx=is_tsx)
    tokens = lexer.tokenize()
    parser = _TsParser(tokens)
    parser._parse_scope(stop_on_close_brace=False)
    return parser.symbols, parser.exports


# ---------------------------------------------------------------------------
# Markdown, JSON, and fallback extractors
# ---------------------------------------------------------------------------


def _slugify_heading(heading_text: str) -> str:
    """Compute GitHub-style Markdown anchor slug."""
    # Strip markdown links `[label](url)` -> `label` and inline code backticks
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", heading_text)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = cleaned.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    return cleaned.replace(" ", "-")


def _extract_markdown_headings(text: str) -> tuple[dict[str, SymbolEntry], set[str]]:
    """Index Markdown heading slugs, HTML anchors, and raw heading titles."""
    lines = text.splitlines()
    symbols: dict[str, SymbolEntry] = {}
    anchors: set[str] = set()
    slug_counts: dict[str, int] = {}
    in_fence = False
    fence_marker = ""

    def _register_heading(title: str, line_no: int) -> None:
        base_slug = _slugify_heading(title)
        if not base_slug:
            return
        idx = slug_counts.get(base_slug, 0)
        slug_counts[base_slug] = idx + 1
        slug = base_slug if idx == 0 else f"{base_slug}-{idx}"
        anchors.add(slug)
        symbols[slug] = SymbolEntry(slug, "heading", line_no, line_no, exported=True)
        # Also allow matching compressed hyphen variant if non-colliding
        collapsed = re.sub(r"-{2,}", "-", slug)
        if collapsed != slug:
            anchors.add(collapsed)
            symbols.setdefault(collapsed, SymbolEntry(collapsed, "heading", line_no, line_no, exported=False))
        raw_title = title.strip()
        if raw_title:
            symbols.setdefault(raw_title, SymbolEntry(raw_title, "heading", line_no, line_no, exported=False))

    i = 0
    while i < len(lines):
        line = lines[i]
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker[0] * len(marker)
            elif line.lstrip().startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            i += 1
            continue
        if in_fence:
            i += 1
            continue

        for html_match in _HTML_ANCHOR_RE.finditer(line):
            aid = html_match.group(1).strip().lower()
            if aid:
                anchors.add(aid)
                symbols.setdefault(aid, SymbolEntry(aid, "anchor", i + 1, i + 1, exported=False))

        atx = _ATX_HEADING_RE.match(line)
        if atx:
            _register_heading(atx.group(2), i + 1)
            i += 1
            continue

        if i + 1 < len(lines) and line.strip() and not line.lstrip().startswith((">", "-", "*", "+")):
            nxt = lines[i + 1]
            if _SETEXT_H1_RE.match(nxt) or _SETEXT_H2_RE.match(nxt):
                _register_heading(line.strip(), i + 1)
                i += 2
                continue
        i += 1

    return symbols, anchors


def _extract_json_symbols(text: str) -> tuple[dict[str, SymbolEntry], str | None]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return {}, f"JSON parse error at line {exc.lineno}: {exc.msg}"

    lines = text.splitlines()
    symbols: dict[str, SymbolEntry] = {}

    def _find_key_line(key: str) -> int:
        pat = re.compile(rf'"{re.escape(key)}"\s*:')
        for idx, line in enumerate(lines, start=1):
            if pat.search(line):
                return idx
        return 1

    def _walk(obj: Any, prefix: str) -> None:
        if isinstance(obj, dict):
            for key, val in obj.items():
                qname = f"{prefix}.{key}" if prefix else str(key)
                line_no = _find_key_line(str(key))
                symbols.setdefault(qname, SymbolEntry(qname, "json_key", line_no, line_no, exported=(not prefix)))
                _walk(val, qname)

    _walk(data, "")
    return symbols, None


def _extract_regex_fallback_symbols(text: str) -> dict[str, SymbolEntry]:
    symbols: dict[str, SymbolEntry] = {}
    pat = re.compile(
        r"^\s*(?:export\s+)?(?:pub\s+)?(?:async\s+)?(?:def|fn|func|class|struct|enum|trait|interface|type|const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)"
    )
    kv_pat = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*[:=]")
    for idx, line in enumerate(text.splitlines(), start=1):
        if m := pat.match(line):
            name = m.group(1)
            symbols.setdefault(name, SymbolEntry(name, "symbol", idx, idx, exported=False))
        elif m := kv_pat.match(line):
            name = m.group(1)
            symbols.setdefault(name, SymbolEntry(name, "key", idx, idx, exported=False))
    return symbols


def _extract_symbols_for_text(
    path: Path, text: str, read: Callable[[str], str | None] | None = None, rel_path: str | None = None
) -> tuple[dict[str, SymbolEntry], set[str], str, str | None]:
    """Dispatch symbol extraction based on file extension.

    With `read` (repo-relative path -> text or None) and `rel_path`, a TS file's relative
    `export * from './x'` adds the exports of `./x` one hop deep (P11.U2).
    """
    ext = path.suffix.lower()
    if path.suffix in c_source.SUFFIXES:
        lines = [m.start() for m in re.finditer("\n", text)]
        syms = {}
        for s in c_source.parse(text).symbols:
            if s.name in syms and s.kind == "prototype":
                continue
            public = path.suffix == ".h" or (s.kind == "function" and not s.internal)
            syms[s.name] = SymbolEntry(s.name, s.kind, bisect_right(lines, s.start) + 1,
                                       bisect_right(lines, s.end) + 1, exported=public)
        return syms, {name for name, s in syms.items() if s.exported}, "c_lexer", None
    if ext in PY_EXTENSIONS:
        syms, exps, err = _extract_python_symbols(text, filename=str(path))
        return syms, exps, "ast", err
    if ext in TS_EXTENSIONS:
        syms, exps = _extract_ts_symbols(text, is_tsx=(ext in TSX_EXTENSIONS))
        if read is not None and rel_path is not None:
            for line, target_rel, target_text in ground_links.ts_star_targets(rel_path, text, read):
                t_ext = Path(target_rel).suffix.lower()
                if t_ext not in TS_EXTENSIONS:
                    continue
                _t_syms, t_exps = _extract_ts_symbols(target_text, is_tsx=(t_ext in TSX_EXTENSIONS))
                for name in sorted(t_exps):
                    if name not in syms and "." not in name and name != "default":
                        syms[name] = SymbolEntry(name, "star_reexport", line, line, exported=True)
                        exps.add(name)
        return syms, exps, "ts_lexer", None
    if ext in MD_EXTENSIONS:
        syms, anchors = _extract_markdown_headings(text)
        return syms, anchors, "markdown_heading", None
    if ext in JSON_EXTENSIONS:
        syms, err = _extract_json_symbols(text)
        return syms, set(syms.keys()), "json", err
    syms = _extract_regex_fallback_symbols(text)
    return syms, set(), "regex_fallback", None


# ---------------------------------------------------------------------------
# Citation parsing & grounding
# ---------------------------------------------------------------------------


def _parse_citation(raw: str) -> tuple[str, str | None, str | None]:
    """Parse `[file:symbol]`, `file:L1-L2`, `file#anchor`, or plain path -> (file_part, symbol_or_line_spec, anchor)."""
    item = raw.strip()
    if item.startswith("[") and item.endswith("]") and len(item) >= 2:
        item = item[1:-1].strip()

    # Split `:spec` from the right (avoid breaking single-char drive prefixes).
    if ":" in item:
        idx = item.rfind(":")
        if idx > 0 and not (idx == 1 and item[0].isalpha()):
            return item[:idx].strip(), item[idx + 1 :].strip(), None

    if "#" in item:
        file_part, anchor = item.split("#", 1)
        return file_part.strip(), None, anchor.strip()

    return item, None, None


@dataclass
class _CitationSource:
    """One immutable text snapshot. Line-only citations never need a symbol parse."""

    rel_path: str
    path: Path
    text: str
    read: Callable[[str], str | None]

    @cached_property
    def line_count(self) -> int:
        return len(self.text.splitlines())

    @cached_property
    def symbols(self):
        return _extract_symbols_for_text(self.path, self.text, self.read, self.rel_path)


def _ground_citation_against_text(
    *,
    raw_target: str,
    source: _CitationSource,
    spec: str | None,
    anchor: str | None,
) -> dict[str, Any]:
    rel_path = source.rel_path
    total_lines = source.line_count

    if spec is None and anchor is None:
        return {
            "target": raw_target,
            "exists": True,
            "kind": "file",
            "method": "stat",
            "path": rel_path,
            "symbol": None,
            "line": 1 if total_lines > 0 else None,
            "end_line": total_lines if total_lines > 0 else None,
            "reason": None,
        }

    if spec is not None:
        if not spec:
            return {
                "target": raw_target,
                "exists": False,
                "kind": None,
                "method": None,
                "path": rel_path,
                "symbol": None,
                "line": None,
                "end_line": None,
                "reason": "empty_symbol_spec",
            }
        if (items := ground_links.parse_line_list(spec)) is not None:
            start_l = min(min(item) for item in items)
            end_l = max(max(item) for item in items)
            bad = any(a < 1 or b < a or b > total_lines for a, b in items)
            return {
                "target": raw_target,
                "exists": not bad,
                "kind": "line_list",
                "method": "line_bounds",
                "path": rel_path,
                "symbol": None,
                "line": start_l,
                "end_line": end_l,
                "reason": f"line_out_of_bounds (1..{total_lines})" if bad else None,
            }
        if m := _LINE_RANGE_RE.match(spec):
            start_l = int(m.group(1))
            end_l = int(m.group(2)) if m.group(2) is not None else start_l
            kind = "line_range" if m.group(2) is not None else "line"
            if start_l < 1 or end_l < start_l or end_l > total_lines:
                return {
                    "target": raw_target,
                    "exists": False,
                    "kind": kind,
                    "method": "line_bounds",
                    "path": rel_path,
                    "symbol": None,
                    "line": start_l,
                    "end_line": end_l,
                    "reason": f"line_out_of_bounds (1..{total_lines})",
                }
            return {
                "target": raw_target,
                "exists": True,
                "kind": kind,
                "method": "line_bounds",
                "path": rel_path,
                "symbol": None,
                "line": start_l,
                "end_line": end_l,
                "reason": None,
            }

        symbols, _, method, parse_err = source.symbols
        if parse_err is not None:
            return {
                "target": raw_target,
                "exists": False,
                "kind": None,
                "method": method,
                "path": rel_path,
                "symbol": spec,
                "line": None,
                "end_line": None,
                "reason": parse_err,
            }
        entry = symbols.get(spec)
        if entry is None:
            return {
                "target": raw_target,
                "exists": False,
                "kind": None,
                "method": method,
                "path": rel_path,
                "symbol": spec,
                "line": None,
                "end_line": None,
                "reason": "symbol_not_found",
            }
        return {
            "target": raw_target,
            "exists": True,
            "kind": entry.kind,
            "method": method,
            "path": rel_path,
            "symbol": spec,
            "line": entry.line,
            "end_line": entry.end_line,
            "reason": None,
        }

    # Markdown #anchor citation
    assert anchor is not None
    symbols, anchors, method, _ = _extract_symbols_for_text(source.path, source.text)
    norm_anchor = unquote(anchor).lower()
    if norm_anchor not in anchors and anchor not in symbols:
        return {
            "target": raw_target,
            "exists": False,
            "kind": "anchor",
            "method": method,
            "path": rel_path,
            "symbol": anchor,
            "line": None,
            "end_line": None,
            "reason": "anchor_not_found",
        }
    entry = symbols.get(norm_anchor) or symbols.get(anchor)
    return {
        "target": raw_target,
        "exists": True,
        "kind": entry.kind if entry else "anchor",
        "method": method,
        "path": rel_path,
        "symbol": anchor,
        "line": entry.line if entry else 1,
        "end_line": entry.end_line if entry else 1,
        "reason": None,
    }


def _ground_citation(root: Path, raw_target: str) -> tuple[dict[str, Any], Path | None]:
    file_part, spec, anchor = _parse_citation(raw_target)
    if not file_part:
        return (
            {
                "target": raw_target,
                "exists": False,
                "kind": None,
                "method": None,
                "path": None,
                "symbol": spec or anchor,
                "line": None,
                "end_line": None,
                "reason": "empty_path",
            },
            None,
        )

    try:
        resolved = realpath_in_repo(root, file_part)
    except LcbError as exc:
        return (
            {
                "target": raw_target,
                "exists": False,
                "kind": None,
                "method": None,
                "path": file_part,
                "symbol": spec or anchor,
                "line": None,
                "end_line": None,
                "reason": exc.code,
            },
            None,
        )

    rel_path = resolved.relative_to(root).as_posix()
    if not resolved.exists():
        return (
            {
                "target": raw_target,
                "exists": False,
                "kind": None,
                "method": "stat",
                "path": rel_path,
                "symbol": spec or anchor,
                "line": None,
                "end_line": None,
                "reason": "file_not_found",
            },
            None,
        )
    if resolved.is_dir():
        if spec is None and anchor is None:
            return (
                {
                    "target": raw_target,
                    "exists": True,
                    "kind": "directory",
                    "method": "stat",
                    "path": rel_path,
                    "symbol": None,
                    "line": None,
                    "end_line": None,
                    "reason": None,
                },
                None,
            )
        return (
            {
                "target": raw_target,
                "exists": False,
                "kind": "directory",
                "method": "stat",
                "path": rel_path,
                "symbol": spec or anchor,
                "line": None,
                "end_line": None,
                "reason": "target_is_directory",
            },
            None,
        )

    text = resolved.read_text(encoding="utf-8", errors="replace")
    result = _ground_citation_against_text(
        raw_target=raw_target,
        source=_CitationSource(rel_path, resolved, text, lambda rel: _read_target_text(root, rel, None)),
        spec=spec,
        anchor=anchor,
    )
    return result, resolved


# ---------------------------------------------------------------------------
# Diff parsing and diff-scoped doc drift
# ---------------------------------------------------------------------------


def _resolve_git_commit(root: Path, ref: str) -> str:
    res = run_git(root, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    if res.returncode != 0 or not res.stdout.strip():
        raise LcbError(
            f"Invalid git ref in --diff: {ref}",
            EXIT_CLI_ERROR,
            code="invalid_diff_ref",
            details={"ref": ref, "stderr": res.stderr.strip()},
        )
    return res.stdout.strip()


def _parse_diff_spec(root: Path, diff_arg: str) -> tuple[str, str | None, str]:
    """Parse `<base>`, `A..B`, or `A...B` into (base_sha, head_sha_or_none, display_base_ref)."""
    if "..." in diff_arg:
        left, right = diff_arg.split("...", 1)
        left_ref = left or "HEAD"
        right_ref = right or "HEAD"
        _resolve_git_commit(root, left_ref)
        head_sha = _resolve_git_commit(root, right_ref)
        mb = run_git(root, ["merge-base", left_ref, right_ref])
        if mb.returncode != 0 or not mb.stdout.strip():
            raise LcbError(
                f"Cannot compute merge-base for {diff_arg}",
                EXIT_CLI_ERROR,
                code="invalid_diff_range",
            )
        return mb.stdout.strip(), head_sha, diff_arg
    if ".." in diff_arg:
        left, right = diff_arg.split("..", 1)
        left_ref = left or "HEAD"
        base_sha = _resolve_git_commit(root, left_ref)
        head_sha = _resolve_git_commit(root, right) if right else None
        return base_sha, head_sha, diff_arg
    base_sha = _resolve_git_commit(root, diff_arg)
    return base_sha, None, diff_arg


def _git_show_text(root: Path, ref: str, relpath: str) -> str | None:
    res = run_git(root, ["show", f"{ref}:{relpath}"])
    if res.returncode != 0:
        return None
    return res.stdout


def _parse_name_status_z(output: str) -> list[tuple[str, str, str | None]]:
    """Parse `git diff --name-status -z` into [(status, path, old_path_if_renamed)]."""
    tokens = [t for t in output.split("\0") if t != ""]
    items: list[tuple[str, str, str | None]] = []
    idx = 0
    while idx < len(tokens):
        status = tokens[idx]
        idx += 1
        if idx >= len(tokens):
            break
        if status.startswith(("R", "C")):
            old_p = tokens[idx]
            idx += 1
            if idx >= len(tokens):
                break
            new_p = tokens[idx]
            idx += 1
            items.append((status[0], new_p, old_p))
        else:
            p = tokens[idx]
            idx += 1
            items.append((status[0], p, None))
    return items


def _collect_diff_changes(
    root: Path,
    base_sha: str,
    head_sha: str | None,
) -> tuple[list[tuple[str, str, str | None]], set[str]]:
    """Collect changed paths from git diff and (for working-tree diffs) untracked files."""
    args = ["diff", "--name-status", "-z", base_sha]
    if head_sha is not None:
        args.append(head_sha)
    res = run_git(root, args, check=True)
    changes = _parse_name_status_z(res.stdout)
    seen = {p for _, p, _ in changes}
    deleted: set[str] = {p for st, p, _ in changes if st == "D"}
    for st, _, old_p in changes:
        if st == "R" and old_p is not None:
            deleted.add(old_p)

    if head_sha is None:
        untracked = run_git(root, ["ls-files", "--others", "--exclude-standard", "-z"], check=True)
        is_placeholder = untracked_placeholder_test(root)
        for rel in untracked.stdout.split("\0"):
            if not rel or rel == ".lcb" or rel.startswith(".lcb/"):
                continue
            if rel not in seen and not is_placeholder(rel):
                changes.append(("A", rel, None))
                seen.add(rel)
    return changes, deleted


def _resolve_doc_globs(root: Path, doc_patterns: list[str] | None) -> list[str]:
    if not doc_patterns:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for pat in doc_patterns:
        if any(ch in pat for ch in ("*", "?", "[")):
            for hit in sorted(glob.glob(str(root / pat), recursive=True)):
                hp = Path(hit)
                if not hp.is_file():
                    continue
                try:
                    resolved = realpath_in_repo(root, hp)
                except LcbError:
                    continue
                if resolved.exists() and resolved.is_file():
                    rel = resolved.relative_to(root).as_posix()
                    if rel not in seen:
                        seen.add(rel)
                        out.append(rel)
        else:
            try:
                resolved = realpath_in_repo(root, pat)
            except LcbError:
                continue
            if resolved.exists() and resolved.is_file():
                rel = resolved.relative_to(root).as_posix()
                if rel not in seen:
                    seen.add(rel)
                    out.append(rel)
    return out


def _find_linked_docs(
    root: Path,
    source_paths: list[str],
    changed_docs: list[str],
    explicit_docs: list[str],
    head_sha: str | None,
) -> list[str]:
    """Find docs linked to changed source files (package/ancestor README/AGENTS/CLAUDE + changed docs)."""
    docs: list[str] = []
    seen: set[str] = set()

    def _add_if_exists(rel: str) -> None:
        if rel in seen:
            return
        if head_sha is not None:
            if _git_show_text(root, head_sha, rel) is not None:
                seen.add(rel)
                docs.append(rel)
            return
        try:
            resolved = realpath_in_repo(root, rel)
        except LcbError:
            return
        if resolved.exists() and resolved.is_file():
            seen.add(rel)
            docs.append(rel)

    for rel in changed_docs:
        _add_if_exists(rel)
    for rel in explicit_docs:
        _add_if_exists(rel)

    for src_rel in source_paths:
        cur = Path(src_rel).parent
        while True:
            for doc_name in _DOC_FILENAMES:
                cand = (cur / doc_name).as_posix() if str(cur) != "." else doc_name
                _add_if_exists(cand)
            if str(cur) == ".":
                break
            cur = cur.parent

    return docs


def _read_target_text(root: Path, relpath: str, head_sha: str | None) -> str | None:
    if head_sha is not None:
        return _git_show_text(root, head_sha, relpath)
    try:
        resolved = realpath_in_repo(root, relpath)
    except LcbError:
        return None
    if not resolved.exists() or not resolved.is_file():
        return None
    return resolved.read_text(encoding="utf-8", errors="replace")


def _extract_doc_citations_and_refs(doc_text: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Extract `[file:sym]` / `` `file:sym` `` citations and backticked file paths from Markdown."""
    citations: list[tuple[int, str]] = []
    backtick_files: list[tuple[int, str]] = []
    seen_cites: set[tuple[int, str]] = set()
    seen_files: set[tuple[int, str]] = set()

    bracket_cite_re = re.compile(r"\[([A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+:(?:L?\d+(?:-L?\d+)?|[A-Za-z_#$][\w.#$-]*))\](?!\()")
    backtick_re = re.compile(r"`([^`\n]+)`")

    in_fence = False
    fence_marker = ""
    for line_no, line in enumerate(doc_text.splitlines(), start=1):
        if fm := _FENCE_RE.match(line):
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker[0] * len(marker)
            elif line.lstrip().startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue

        for m in bracket_cite_re.finditer(line):
            item = m.group(1)
            if _URL_SCHEME_RE.match(item) and Path(item.split(":", 1)[0]).suffix not in c_source.SUFFIXES:
                continue
            key = (line_no, item)
            if key not in seen_cites:
                seen_cites.add(key)
                citations.append(key)

        for m in backtick_re.finditer(line):
            inner = m.group(1).strip()
            if not inner or " " in inner or "*" in inner or "<" in inner or "{" in inner:
                continue
            if _URL_SCHEME_RE.match(inner) and not re.fullmatch(r"[\w.-]+\.[ch]:[\w.-]+", inner):
                continue
            if ":" in inner:
                file_part, _ = inner.rsplit(":", 1)
                if "/" in file_part or "." in file_part:
                    key = (line_no, inner)
                    if key not in seen_cites:
                        seen_cites.add(key)
                        citations.append(key)
            elif "/" in inner and (
                _source_path(Path(inner.split("#", 1)[0]))
                or Path(inner.split("#", 1)[0]).suffix.lower() in MD_EXTENSIONS | JSON_EXTENSIONS
            ):
                key = (line_no, inner.split("#", 1)[0])
                if key not in seen_files:
                    seen_files.add(key)
                    backtick_files.append(key)

    return citations, backtick_files


def _check_diff_drift(
    root: Path,
    base_sha: str,
    head_sha: str | None,
    display_base_ref: str,
    explicit_docs: list[str],
    *,
    index_limit: int = 32,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compare exports of changed source files and flag stale citations/mentions in linked docs."""
    changes, deleted_files = _collect_diff_changes(root, base_sha, head_sha)
    changed_sources: list[str] = []
    source_paths_for_docs: list[str] = []
    changed_docs: list[str] = []
    removed_symbols: list[dict[str, Any]] = []

    for status, relpath, old_relpath in changes:
        ext = Path(relpath).suffix.lower()
        if _source_path(Path(relpath)):
            changed_sources.append(relpath)
            source_paths_for_docs.append(relpath)
            if old_relpath is not None and old_relpath not in source_paths_for_docs:
                source_paths_for_docs.append(old_relpath)
        elif ext in MD_EXTENSIONS and status != "D":
            changed_docs.append(relpath)

        old_lookup = old_relpath if old_relpath is not None else relpath
        if not _source_path(Path(old_lookup)):
            continue

        base_text = _git_show_text(root, base_sha, old_lookup)
        if base_text is None:
            continue
        base_syms, base_exports, _, base_err = _extract_symbols_for_text(
            Path(old_lookup), base_text, lambda rel: _git_show_text(root, base_sha, rel), old_lookup
        )
        if base_err is not None:
            continue

        target_text = None if status == "D" else _read_target_text(root, relpath, head_sha)
        if target_text is None:
            target_exports: set[str] = set()
        else:
            _, target_exports, _, target_err = _extract_symbols_for_text(
                Path(relpath), target_text, lambda rel: _read_target_text(root, rel, head_sha), relpath
            )
            if target_err is not None:
                continue

        for sym in sorted(base_exports - target_exports):
            entry = base_syms.get(sym)
            removed_symbols.append({
                "file": old_lookup,
                "symbol": sym,
                "kind": entry.kind if entry else "symbol",
                "old_line": entry.line if entry else None,
            })

    linked_docs = _find_linked_docs(root, source_paths_for_docs, changed_docs, explicit_docs, head_sha)

    stale_mentions: list[dict[str, Any]] = []
    missing_files_set: set[str] = set()
    link_failures: list[dict[str, Any]] = []

    # Cache target texts for file citations during this diff pass.
    text_cache: dict[str, str | None] = {}

    def _get_target(rel: str) -> str | None:
        if index_limit == 0:
            return _read_target_text(root, rel, head_sha)
        if rel not in text_cache:
            text_cache[rel] = _read_target_text(root, rel, head_sha)
        return text_cache[rel]

    # The index and its one-hop dependency reader live only for this invocation.
    # A zero limit runs the same resolution path with a fresh index per citation.
    @lru_cache(maxsize=index_limit)
    def _source(rel: str, text: str) -> _CitationSource:
        return _CitationSource(rel, Path(rel), text, _get_target)

    for doc_rel in linked_docs:
        doc_text = _get_target(doc_rel)
        if doc_text is None:
            continue

        citations, backtick_files = _extract_doc_citations_and_refs(doc_text)
        for line_no, raw_cite in citations:
            file_part, spec, anchor = _parse_citation(raw_cite)
            if not file_part:
                continue
            # Resolve relative to repo root or doc parent
            cand_rels = [file_part]
            doc_parent = Path(doc_rel).parent
            if str(doc_parent) != ".":
                cand_rels.append((doc_parent / file_part).as_posix())
            matched_rel: str | None = None
            matched_text: str | None = None
            for cand in cand_rels:
                norm_cand = Path(cand).as_posix()
                if head_sha is None:
                    try:
                        resolved = realpath_in_repo(root, norm_cand)
                    except LcbError:
                        continue
                    norm_cand = resolved.relative_to(root).as_posix()
                txt = _get_target(norm_cand)
                if txt is not None:
                    matched_rel = norm_cand
                    matched_text = txt
                    break

            if matched_rel is None or matched_text is None:
                missing_files_set.add(file_part)
                stale_mentions.append({
                    "doc": doc_rel,
                    "line": line_no,
                    "mention": raw_cite,
                    "reason": "missing_file",
                })
                continue

            res = _ground_citation_against_text(
                raw_target=raw_cite,
                source=_source(matched_rel, matched_text),
                spec=spec,
                anchor=anchor,
            )
            if not res["exists"]:
                stale_mentions.append({
                    "doc": doc_rel,
                    "line": line_no,
                    "mention": raw_cite,
                    "file": matched_rel,
                    "symbol": spec or anchor,
                    "reason": res["reason"] or "stale_citation",
                })

        for line_no, bfile in backtick_files:
            if _get_target(bfile) is None:
                missing_files_set.add(bfile)
                stale_mentions.append({
                    "doc": doc_rel,
                    "line": line_no,
                    "mention": bfile,
                    "reason": "missing_file",
                })

        # Check relative Markdown links in linked docs for broken file refs
        for link_line, link_target in _extract_markdown_links(doc_text):
            link_res = _check_single_link(root, doc_rel, link_line, link_target, head_sha=head_sha)
            link_failures.append(link_res)
            if not link_res["ok"]:
                path_only = link_target.split("#", 1)[0].split("?", 1)[0].strip()
                if link_res["reason"] == "missing_target" and path_only:
                    missing_files_set.add(path_only)
                stale_mentions.append({
                    "doc": doc_rel,
                    "line": link_line,
                    "mention": link_target,
                    "reason": link_res["reason"] or "broken_link",
                })

        # Flag removed/renamed symbols cited in backticks or call form in linked docs
        doc_lines = doc_text.splitlines()
        for rem in removed_symbols:
            sym = rem["symbol"]
            if len(sym) < 2:
                continue
            sym_escaped = re.escape(sym)
            # Match `sym`, `sym(...)`, `Class.sym`, or plain sym(...) in non-fenced lines
            pat = re.compile(rf"(?:`{sym_escaped}(?:\([^`]*\))?`|\b{sym_escaped}\()")
            in_fence = False
            fence_marker = ""
            for lno, ltxt in enumerate(doc_lines, start=1):
                if fm := _FENCE_RE.match(ltxt):
                    marker = fm.group(1)
                    if not in_fence:
                        in_fence = True
                        fence_marker = marker[0] * len(marker)
                    elif ltxt.lstrip().startswith(fence_marker):
                        in_fence = False
                        fence_marker = ""
                    continue
                if in_fence:
                    continue
                if pat.search(ltxt):
                    # Avoid duplicating an already-flagged exact citation on same line
                    if any(s.get("doc") == doc_rel and s.get("line") == lno and s.get("symbol") == sym for s in stale_mentions):
                        continue
                    stale_mentions.append({
                        "doc": doc_rel,
                        "line": lno,
                        "mention": sym,
                        "file": rem["file"],
                        "symbol": sym,
                        "reason": "removed_or_renamed_symbol",
                    })

        # Flag deleted source files explicitly mentioned in backticks or prose path
        for del_file in sorted(deleted_files):
            del_pat = re.compile(rf"(?<![\w/.-]){re.escape(del_file)}(?![\w/.-])")
            for lno, ltxt in enumerate(doc_lines, start=1):
                if del_pat.search(ltxt):
                    missing_files_set.add(del_file)
                    if not any(s.get("doc") == doc_rel and s.get("line") == lno and del_file in str(s.get("mention")) for s in stale_mentions):
                        stale_mentions.append({
                            "doc": doc_rel,
                            "line": lno,
                            "mention": del_file,
                            "reason": "deleted_file",
                        })

    diff_drift = {
        "base_ref": display_base_ref,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "changed_source_files": sorted(set(changed_sources)),
        "linked_docs": linked_docs,
        "removed_or_renamed_symbols": removed_symbols,
        "stale_mentions": stale_mentions,
        "missing_files": sorted(missing_files_set),
    }
    return diff_drift, link_failures


# ---------------------------------------------------------------------------
# Markdown relative link & heading anchor verification
# ---------------------------------------------------------------------------


def _extract_markdown_links(doc_text: str) -> list[tuple[int, str]]:
    """Inline (balanced parentheses) and reference-style link targets; see `ground_links`."""
    return ground_links.extract_markdown_links(doc_text)


def _check_single_link(
    root: Path,
    source_rel: str,
    line_no: int,
    raw_target: str,
    *,
    head_sha: str | None = None,
) -> dict[str, Any]:
    if "#" in raw_target:
        path_part, anchor = raw_target.split("#", 1)
    else:
        path_part, anchor = raw_target, None

    path_part = unquote(path_part.split("?", 1)[0].strip())
    anchor_norm = unquote(anchor).strip().lower() if anchor is not None else None

    if not path_part:
        target_rel = source_rel
        target_text = _read_target_text(root, target_rel, head_sha)
        if target_text is None:
            return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "missing_target"}
        if anchor_norm:
            _, anchors = _extract_markdown_headings(target_text)
            if anchor_norm not in anchors:
                return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "missing_anchor"}
        return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": True, "reason": None}

    if head_sha is not None and not Path(path_part).is_absolute():
        combined = (Path(source_rel).parent / path_part)
        # Normalize without escaping repo root
        parts: list[str] = []
        escaped = False
        for part in combined.parts:
            if part in ("", "."):
                continue
            if part == "..":
                if not parts:
                    escaped = True
                    break
                parts.pop()
            else:
                parts.append(part)
        if escaped:
            return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "path_escapes_repo"}
        norm_rel = "/".join(parts) if parts else "."
        target_text = _git_show_text(root, head_sha, norm_rel)
        if target_text is None:
            # Check if directory in tree
            tree_res = run_git(root, ["ls-tree", "-d", "--name-only", head_sha, norm_rel])
            if tree_res.returncode == 0 and tree_res.stdout.strip():
                if anchor_norm:
                    return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "anchor_on_directory"}
                return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": True, "reason": None}
            return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "missing_target"}
        if anchor_norm and Path(norm_rel).suffix.lower() in MD_EXTENSIONS:
            _, anchors = _extract_markdown_headings(target_text)
            if anchor_norm not in anchors:
                return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "missing_anchor"}
        return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": True, "reason": None}

    source_dir = (root / source_rel).parent
    candidate = Path(path_part) if Path(path_part).is_absolute() else (source_dir / path_part)
    try:
        resolved = realpath_in_repo(root, candidate)
    except LcbError as exc:
        return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": exc.code}

    if not resolved.exists():
        return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "missing_target"}

    if anchor_norm:
        if resolved.is_dir():
            return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "anchor_on_directory"}
        if resolved.suffix.lower() in MD_EXTENSIONS:
            target_text = resolved.read_text(encoding="utf-8", errors="replace")
            _, anchors = _extract_markdown_headings(target_text)
            if anchor_norm not in anchors:
                return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": False, "reason": "missing_anchor"}

    return {"source_file": source_rel, "target": raw_target, "line": line_no, "ok": True, "reason": None}


def _collect_all_repo_docs(root: Path) -> list[str]:
    docs: list[str] = []
    for path in sorted(root.rglob("*")):
        if any(part in _SKIP_SCAN_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_symlink():
            try:
                resolved = realpath_in_repo(root, path)
            except LcbError:
                continue
            if not resolved.is_file():
                continue
        if path.is_file() and path.suffix.lower() in MD_EXTENSIONS:
            docs.append(path.relative_to(root).as_posix())
    return docs


def _check_markdown_links(root: Path, doc_rels: list[str]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for rel in doc_rels:
        try:
            resolved = realpath_in_repo(root, rel)
        except LcbError as exc:
            results.append({"source_file": rel, "target": rel, "line": None, "ok": False, "reason": exc.code})
            continue
        if not resolved.exists() or not resolved.is_file():
            results.append({"source_file": rel, "target": rel, "line": None, "ok": False, "reason": "missing_doc_file"})
            continue
        text = resolved.read_text(encoding="utf-8", errors="replace")
        for line_no, target in _extract_markdown_links(text):
            results.append(_check_single_link(root, rel, line_no, target))
    return results


# ---------------------------------------------------------------------------
# Optional native tsc runner
# ---------------------------------------------------------------------------


def _find_tsc_bin(root: Path) -> str | None:
    local_bin = root / "node_modules" / ".bin" / "tsc"
    if local_bin.is_file():
        return str(local_bin)
    return shutil.which("tsc")


def _strip_jsonc(text: str) -> str:
    """Strip // comments, /* */ comments, and trailing commas from tsconfig.json (JSONC)."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            close = text.find("*/", i + 2)
            i = n if close == -1 else close + 2
        else:
            out.append(ch)
            i += 1
    cleaned = "".join(out)
    # Remove trailing commas before } or ] outside strings
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def _is_solution_empty_tsconfig(tsconfig_path: Path) -> bool:
    """Return True if tsconfig.json is a solution config with `"files": []` and no `include`."""
    try:
        raw = tsconfig_path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(_strip_jsonc(raw))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    files = data.get("files")
    include = data.get("include")
    return isinstance(files, list) and len(files) == 0 and not include


def _discover_tsc_projects(root: Path, ts_files: list[Path], explicit_project: str | None) -> list[Path]:
    if explicit_project is not None:
        resolved = realpath_in_repo(root, explicit_project)
        if not resolved.is_file():
            raise LcbError(
                f"Specified --tsc-project does not exist: {explicit_project}",
                EXIT_CLI_ERROR,
                code="invalid_tsc_project",
                details={"project": explicit_project},
            )
        return [resolved]

    projects: list[Path] = []
    seen: set[Path] = set()
    for file_path in ts_files:
        if file_path.suffix.lower() not in TS_EXTENSIONS:
            continue
        cur = file_path.parent
        while True:
            cand = cur / "tsconfig.json"
            if cand.is_file():
                # Never blindly run a repo-root solution `"files": []` tsconfig repo-wide.
                if cur == root and _is_solution_empty_tsconfig(cand):
                    break
                resolved_cfg = cand.resolve()
                if resolved_cfg not in seen:
                    seen.add(resolved_cfg)
                    projects.append(resolved_cfg)
                break
            if cur == root or not cur.is_relative_to(root):
                break
            cur = cur.parent
    return projects


def _run_tsc_projects(root: Path, tsc_bin: str, projects: list[Path]) -> tuple[bool, list[dict[str, Any]]]:
    all_ok = True
    diagnostics: list[dict[str, Any]] = []
    for proj in projects:
        proj_rel = proj.relative_to(root).as_posix()
        proc = subprocess.run(
            [tsc_bin, "--noEmit", "--pretty", "false", "-p", str(proj)],
            cwd=str(root),
            env=without_crash_hook(dict(os.environ)),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            all_ok = False
            combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).splitlines()
            matched_any = False
            for line in combined:
                if m := _TSC_DIAG_RE.match(line.strip()):
                    matched_any = True
                    diagnostics.append({
                        "project": proj_rel,
                        "file": m.group(1),
                        "line": int(m.group(2)),
                        "column": int(m.group(3)),
                        "severity": m.group(4),
                        "code": m.group(5),
                        "message": m.group(6),
                    })
            if not matched_any:
                diagnostics.append({
                    "project": proj_rel,
                    "file": None,
                    "line": None,
                    "column": None,
                    "severity": "error",
                    "code": f"exit_{proc.returncode}",
                    "message": "\n".join(combined)[:1000] or f"tsc failed with exit {proc.returncode}",
                })
    return all_ok, diagnostics


# ---------------------------------------------------------------------------
# Command handler and parser registration
# ---------------------------------------------------------------------------


def handle_ground(args: argparse.Namespace) -> int:
    """Execute `lcb.py ground` and emit `ground_result.schema.json` payload."""
    from .git_ops import json_emit

    root = repo_root(getattr(args, "repo", "."))
    pretty = bool(getattr(args, "pretty", False))
    citation_inputs: list[str] = list(getattr(args, "citations", []) or [])
    diff_arg: str | None = getattr(args, "diff", None)
    doc_globs: list[str] | None = getattr(args, "docs", None)
    check_links = bool(getattr(args, "check_links", False))
    tsc_flag: bool | None = getattr(args, "tsc", None)
    require_tsc = bool(getattr(args, "require_tsc", False))
    tsc_project: str | None = getattr(args, "tsc_project", None)
    assumptions_arg: list[str] | None = getattr(args, "assumptions", None)

    citations_out: list[dict[str, Any]] = []
    resolved_ts_files: list[Path] = []
    errors: list[dict[str, Any]] = []
    ok = True

    for raw_item in citation_inputs:
        c_res, resolved_path = _ground_citation(root, raw_item)
        citations_out.append(c_res)
        if not c_res["exists"]:
            ok = False
            errors.append({"kind": "citation", "target": raw_item, "reason": c_res["reason"]})
        elif resolved_path is not None and resolved_path.suffix.lower() in TS_EXTENSIONS:
            resolved_ts_files.append(resolved_path)

    explicit_docs = _resolve_doc_globs(root, doc_globs)
    if doc_globs is not None and not explicit_docs:
        ok = False
        errors.append({"kind": "docs", "reason": "no_matching_docs", "patterns": doc_globs})

    diff_drift: dict[str, Any] | None = None
    links_out: list[dict[str, Any]] = []
    seen_link_keys: set[tuple[str, str, int | None]] = set()

    if diff_arg is not None:
        base_sha, head_sha, display_ref = _parse_diff_spec(root, diff_arg)
        diff_drift, diff_links = _check_diff_drift(root, base_sha, head_sha, display_ref, explicit_docs)
        for src_rel in diff_drift["changed_source_files"]:
            if Path(src_rel).suffix.lower() in TS_EXTENSIONS:
                cand = root / src_rel
                if cand.is_file():
                    resolved_ts_files.append(cand.resolve())
        if diff_drift["stale_mentions"] or diff_drift["missing_files"]:
            ok = False
            for stale in diff_drift["stale_mentions"]:
                errors.append({"kind": "diff_drift", **stale})
        if check_links:
            for item in diff_links:
                lkey = (item["source_file"], item["target"], item["line"])
                if lkey not in seen_link_keys:
                    seen_link_keys.add(lkey)
                    links_out.append(item)
                if not item["ok"]:
                    ok = False
                    errors.append({"kind": "link", **item})

    if check_links and diff_arg is None:
        target_docs: list[str] = list(explicit_docs)
        if not target_docs:
            cited_mds: list[str] = []
            for c_res in citations_out:
                c_path = c_res.get("path")
                if c_res.get("exists") and isinstance(c_path, str) and Path(c_path).suffix.lower() in MD_EXTENSIONS:
                    cited_mds.append(c_path)
            target_docs = cited_mds if cited_mds else _collect_all_repo_docs(root)
        for item in _check_markdown_links(root, target_docs):
            lkey = (item["source_file"], item["target"], item["line"])
            if lkey not in seen_link_keys:
                seen_link_keys.add(lkey)
                links_out.append(item)
            if not item["ok"]:
                ok = False
                errors.append({"kind": "link", **item})

    tsc_active = (tsc_flag is True) or (tsc_flag is None and (require_tsc or tsc_project is not None))
    tsc_checked = False
    tsc_ok: bool | None = None
    tsc_projects: list[str] = []
    tsc_diagnostics: list[dict[str, Any]] = []

    if tsc_active:
        tsc_bin = _find_tsc_bin(root)
        if tsc_bin is None:
            if require_tsc:
                raise LcbError(
                    "tsc executable not found in repo node_modules/.bin or PATH",
                    EXIT_MISSING_BINARY,
                    code="missing_binary",
                    details={"binary": "tsc"},
                )
        else:
            projects = _discover_tsc_projects(root, resolved_ts_files, tsc_project)
            if projects:
                tsc_checked = True
                tsc_projects = [p.relative_to(root).as_posix() for p in projects]
                tsc_ok, tsc_diagnostics = _run_tsc_projects(root, tsc_bin, projects)
                if not tsc_ok:
                    ok = False
                    errors.append({"kind": "tsc", "projects": tsc_projects, "diagnostic_count": len(tsc_diagnostics)})

    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "ok": ok,
        "citations": citations_out,
        "diff_drift": diff_drift,
        "links": links_out,
        "tsc_checked": tsc_checked,
        "tsc_ok": tsc_ok,
        "tsc_projects": tsc_projects,
        "tsc_diagnostics": tsc_diagnostics,
        "errors": errors,
    }
    if assumptions_arg is not None:
        from .assumptions import scan_assumptions

        payload["assumption_footprint"] = scan_assumptions(root, assumptions_arg or None)
    json_emit(payload, pretty=pretty)
    return EXIT_OK if ok else EXIT_POLICY_FAIL


def register_subparsers(subparsers: Any) -> None:
    """Register the `ground` subcommand parser."""
    parser = subparsers.add_parser(
        "ground",
        help="Verify file/symbol citations, diff-scoped doc/contract drift, relative links, and optional tsc checks",
    )
    parser.add_argument(
        "--citations",
        "--targets",
        nargs="*",
        default=[],
        dest="citations",
        help="File, symbol, or line citations to verify (e.g. path.py:Symbol or path.ts:L1-L20)",
    )
    parser.add_argument(
        "--diff",
        nargs="?",
        const="HEAD",
        default=None,
        help="Check doc and contract drift for diff against ref or range (default: HEAD)",
    )
    parser.add_argument("--docs", nargs="*", default=None, help="Explicit doc paths or globs to check")
    parser.add_argument("--check-links", action="store_true", help="Verify relative Markdown links and heading anchors")

    tsc_group = parser.add_mutually_exclusive_group()
    tsc_group.add_argument("--tsc", dest="tsc", action="store_true", default=None, help="Enable native tsc --noEmit check")
    tsc_group.add_argument("--no-tsc", dest="tsc", action="store_false", help="Disable native tsc --noEmit check")

    parser.add_argument("--require-tsc", action="store_true", help="Fail with exit 5 if tsc is unavailable")
    parser.add_argument("--tsc-project", default=None, help="Explicit tsconfig.json path")
    parser.add_argument(
        "--assumptions",
        nargs="*",
        default=None,
        metavar="PATH",
        help="Static pure-AST scan of Python test files (or given paths) for mock, monkeypatch, skip, and xfail assumptions",
    )
    parser.set_defaults(func=handle_ground)
