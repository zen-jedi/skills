"""Markdown link extraction, line-list citations and one-hop TS barrels for `ground` (P11.U2).

Flat helper module next to `ground.py`, stdlib only. `ground._extract_markdown_links` stays the name the
rest of `ground` calls.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable

_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_INLINE_OPEN_RE = re.compile(r"(?<!!)\[[^\]\n]*\]\(")
# `[label]: target`; a GFM footnote `[^1]: text` is prose, not a link definition.
_REF_DEF_RE = re.compile(r"^ {0,3}\[(?!\^)([^\]\n]+)\]:\s*(<[^>\n]*>|\S+)")
_BACKSLASH_ESCAPE_RE = re.compile(r"\\([!-/:-@\[-`{-~])")
# `N`, `N-M`, `LN-LM` items joined by commas: `path:10,20` and `path:10,20-24` (FOLLOWUPS line 204).
_LINE_ITEM = r"L?\d+(?:-L?\d+)?"
LINE_LIST_RE = re.compile(rf"^{_LINE_ITEM}(?:,{_LINE_ITEM})+$")
_TS_RESOLVE_SUFFIXES = ("", ".ts", ".tsx", ".d.ts", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_TS_SOURCE_SUFFIXES = _TS_RESOLVE_SUFFIXES[1:]


def _inline_destination(line: str, start: int) -> str | None:
    """Destination of an inline link whose `(` ends at `start`, with balanced parentheses."""
    i = start
    n = len(line)
    while i < n and line[i] in " \t":
        i += 1
    if i < n and line[i] == "<":
        close = line.find(">", i + 1)
        return line[i + 1 : close].strip() if close != -1 else None
    depth = 0
    begin = i
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch in " \t":
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        i += 1
    if i >= n or depth:
        # No closing `)` on the line: not a link (or an unbalanced one, read up to the first `)`).
        close = line.find(")", begin)
        return line[begin:close].split()[0] if close > begin else None
    return _BACKSLASH_ESCAPE_RE.sub(r"\1", line[begin:i])


def extract_markdown_links(doc_text: str) -> list[tuple[int, str]]:
    """Inline `[label](target)` destinations (balanced parentheses) and reference definitions
    `[label]: target`, outside fenced code blocks and inline code; URLs are skipped."""
    links: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for line_no, raw_line in enumerate(doc_text.splitlines(), start=1):
        if fm := _FENCE_RE.match(raw_line):
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker[0] * len(marker)
            elif raw_line.lstrip().startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue
        scrubbed = _INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), raw_line)
        found: list[str] = []
        if dm := _REF_DEF_RE.match(scrubbed):
            dest = dm.group(2)
            found.append(dest[1:-1].strip() if dest.startswith("<") else dest)
        else:
            for m in _INLINE_OPEN_RE.finditer(scrubbed):
                dest = _inline_destination(scrubbed, m.end())
                if dest:
                    found.append(dest)
        for dest in found:
            if dest and not _URL_SCHEME_RE.match(dest):
                links.append((line_no, dest))
    return links


def parse_line_list(spec: str) -> list[tuple[int, int]] | None:
    """`(start, end)` pairs for a comma list of lines or ranges, or None when `spec` is not one."""
    if not LINE_LIST_RE.match(spec):
        return None
    items: list[tuple[int, int]] = []
    for item in spec.split(","):
        first, _, last = item.partition("-")
        start = int(first.lstrip("L"))
        items.append((start, int(last.lstrip("L")) if last else start))
    return items


def _ts_star_specs(rel_path: str, text: str) -> list[tuple[int, str]]:
    """`(line, specifier)` for every `export * from '<spec>'` statement in `text`, in source order, with the
    specifier's string escapes decoded (Node resolves `'./a\\u002Ejs'` to `./a.js`).

    Scans the `ground` TS lexer's tokens, not lines: several statements on one line, statements after
    `;` or other code, and none inside a comment, string, template or regex literal.
    """
    from .ground import _TsLexer  # deferred: `ground` imports this module at load time

    tokens = _TsLexer(text, is_tsx=rel_path.lower().endswith((".tsx", ".jsx"))).tokenize()
    specs: list[tuple[int, str]] = []
    for i in range(len(tokens) - 3):
        export, star, from_, target = tokens[i : i + 4]
        if (
            (export.kind, export.value) == ("ident", "export")
            and (star.kind, star.value) == ("punct", "*")
            and (from_.kind, from_.value) == ("ident", "from")
            and target.kind == "string"
            and _closed_string_literal(target.value)
        ):
            specs.append((export.line, _decode_js_string(target.value[1:-1])))
    return specs


# The single-character escapes of an ECMAScript string literal; `\\<other>` is that character itself.
_JS_SIMPLE_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0",
    "\\": "\\", "'": "'", '"': '"', "`": "`", "/": "/",
}


def _decode_js_string(body: str) -> str:
    """Value of the body of a one-line `'...'`/`"..."` literal: the single-character escapes, `\\xHH`,
    `\\uHHHH`, `\\u{H...}` and `\\<other>` as that character itself (NonEscapeCharacter), as ECMAScript
    defines them for the literal grammar `_closed_string_literal` accepts. A malformed or out-of-range
    escape (a syntax error in real code) keeps its characters."""
    out: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        esc = body[i + 1]
        i += 2
        if esc in _JS_SIMPLE_ESCAPES:
            out.append(_JS_SIMPLE_ESCAPES[esc])
            continue
        digits, after = "", i
        if esc == "x":
            digits, after = body[i : i + 2], i + 2
        elif esc == "u":
            if body[i : i + 1] == "{":
                close = body.find("}", i + 1)
                if close != -1:
                    digits, after = body[i + 1 : close], close + 1
            else:
                digits, after = body[i : i + 4], i + 4
        if digits and all(c in "0123456789abcdefABCDEF" for c in digits) and int(digits, 16) <= 0x10FFFF:
            out.append(chr(int(digits, 16)))
            i = after
        else:
            out.append(esc)  # malformed or out of range: an identity escape, the digits stay as text
    return "".join(out)


def _closed_string_literal(value: str) -> bool:
    """True when `value` is a whole one-line `'...'` or `"..."` literal.

    The lexer hands back an unclosed string that runs to a newline (or a carriage return) or to end of
    file; cutting its last character off as a quote would turn `'./ab` into `./a`. A final quote preceded
    by an odd run of backslashes is escaped, so it does not close the literal either. U+2028/U+2029 may
    sit inside the literal (legal since ES2019) and do not make it unclosed.
    """
    if len(value) < 2 or value[0] not in ("'", '"') or value[-1] != value[0] or "\n" in value or "\r" in value:
        return False
    body = value[1:-1]
    return (len(body) - len(body.rstrip("\\"))) % 2 == 0


def ts_star_targets(rel_path: str, text: str, read: Callable[[str], str | None]) -> list[tuple[int, str, str]]:
    """`(line, resolved_rel, text)` for each relative `export * from './x'` in `text` that resolves.

    One hop only: the caller indexes the resolved files without following their own `export *`, so a
    cycle (`a` -> `b` -> `a`) cannot recurse. `export * as ns from` is left to the TS parser.
    Only a TS/JS source path counts as a hit: `git show <sha>:src/dir` succeeds on a tree, so a bare
    `./dir` or `./store` (next to `store.ts`) must not stop the search before `store.ts` or `dir/index.ts`.
    """
    found: list[tuple[int, str, str]] = []
    base_dir = posixpath.dirname(rel_path)
    for line, spec in _ts_star_specs(rel_path, text):
        if not spec.startswith("."):
            continue
        joined = posixpath.normpath(posixpath.join(base_dir, spec))
        stem = joined[: -len(posixpath.splitext(joined)[1])] if joined.endswith((".js", ".mjs", ".cjs")) else joined
        candidates = [stem + sfx for sfx in _TS_RESOLVE_SUFFIXES]
        candidates += [posixpath.join(stem, "index" + sfx) for sfx in _TS_RESOLVE_SUFFIXES[1:]]
        for cand in candidates:
            if cand == rel_path or cand.startswith("../") or not cand.endswith(_TS_SOURCE_SUFFIXES):
                continue
            target_text = read(cand)
            if target_text is not None:
                found.append((line, cand, target_text))
                break
    return found
