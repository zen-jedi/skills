"""Markdown link extraction, line-list citations and one-hop TS barrels for `ground` (P11.U2).

`ground._extract_markdown_links` remains the entry point for Markdown links.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable

from .ts_lexer import _TsLexer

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


def _path_bindings(doc_text: str, links: list[tuple[int, str]], prefix: str) -> dict[str, str]:
    """Accept unique, local definitions outside code fences for exact relative paths."""
    lines = doc_text.splitlines()
    bindings: dict[str, str] = {}
    seen: set[str] = set()
    for number, dest in links:
        definition = _REF_DEF_RE.match(lines[number - 1])
        if not definition or not definition[1].startswith(prefix):
            continue
        path = definition[1].removeprefix(prefix)
        if path in seen:
            bindings.pop(path, None)
            continue
        seen.add(path)
        if (path and not path.startswith(("/", "../")) and posixpath.normpath(path) == path
                and not dest.startswith("/")):
            bindings[path] = dest
    return bindings


def output_schemas(doc_text: str, links: list[tuple[int, str]]) -> dict[str, str]:
    """Bind a generated path to a matching local schema via [output:path/file.json]."""
    return {
        path: dest for path, dest in _path_bindings(doc_text, links, "output:").items()
        if path.endswith(".json") and posixpath.basename(dest) == posixpath.basename(path)[:-5] + ".schema.json"
    }


def archive_records(
    doc_text: str, links: list[tuple[int, str]], read: Callable[[str], str | None],
) -> set[str]:
    """Require one SHA-256 record for each [archive:path] in a revision's local SHA256SUMS.

    The referenced bytes may only exist in a separate archive. Ground checks the
    record in the selected snapshot, without fetching or claiming to replay it.
    """
    records: set[str] = set()
    for path, dest in _path_bindings(doc_text, links, "archive:").items():
        if not re.search(r"(?:^|/)[0-9a-f]{40}/SHA256SUMS$", dest):
            continue
        entries = (read(dest) or "").splitlines()
        matches = [line for line in entries if line.partition("  ")[2] == path]
        if len(matches) == 1 and re.fullmatch(r"[0-9a-f]{64}  .+", matches[0]):
            records.add(path)
    return records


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
    """`(line, specifier)` for every top-level `export * from '<spec>'` statement in `text`, in source order, with the
    specifier's string escapes decoded (Node resolves `'./a\\u002Ejs'` to `./a.js`). A literal that is
    not a legal module string (a malformed or legacy-octal escape) or whose value cannot be a path (a NUL,
    a lone surrogate) yields no specifier, so the statement stays unresolved.

    The shared TS lexer handles multiple statements per line and ignores apparent exports inside
    comments, strings, templates and regex literals. An `export * from`
    is a module item only at the file's top level: below it TypeScript allows one solely inside an
    ambient module block and only with a non-relative specifier (TS2439; a namespace or function body
    is refused outright, TS1194/TS1233), and a non-relative specifier is never followed anyway — so a
    star at any punct-brace depth but 0 is skipped. That also keeps an ambient block's re-exports out
    of the file's own exports, exactly as `_TsParser._record` refuses exports inside an ambient module
    (`in_ambient_module`, FOLLOWUPS 284). Template `${...}` and JSX `{...}` braces are consumed inside
    their literal, never emitted as puncts, so the depth counts only real blocks.
    """
    tokens = _TsLexer(text, is_tsx=rel_path.lower().endswith((".tsx", ".jsx"))).tokenize()
    specs: list[tuple[int, str]] = []
    depth = 0  # punct `{`/`}` nesting; 0 is the file's top level
    for i in range(len(tokens) - 3):
        tok = tokens[i]
        if tok.kind == "punct" and tok.value == "{":
            depth += 1
            continue
        if tok.kind == "punct" and tok.value == "}":
            depth = max(0, depth - 1)  # a stray `}` cannot hide the rest of the file
            continue
        if depth:
            continue
        export, star, from_, target = tokens[i : i + 4]
        if (
            (export.kind, export.value) == ("ident", "export")
            and (star.kind, star.value) == ("punct", "*")
            and (from_.kind, from_.value) == ("ident", "from")
            and target.kind == "string"
            and _closed_string_literal(target.value)
        ):
            if (decoded := _decode_js_string(target.value[1:-1])) is not None:
                specs.append((export.line, decoded))
    return specs

# The single-character escapes of an ECMAScript string literal; `\\<other>` is that character itself.
_JS_SIMPLE_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0",
    "\\": "\\", "'": "'", '"': '"', "`": "`", "/": "/",
}
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_DECIMAL_DIGITS = frozenset("0123456789")


def _decode_js_string(body: str) -> str | None:
    """Value of the body of a one-line `'...'`/`"..."` literal as a module reads it, or None when the body
    is not a legal string or its value cannot be a filesystem path. Legal escapes are exactly as ECMAScript
    defines them: the single-character escapes, `\\xHH` (exactly two hex digits), `\\uHHHH` (exactly four),
    `\\u{1..6 hex digits}` up to U+10FFFF, `\\` before U+2028/U+2029 (a line continuation: nothing) and
    `\\<other>` as that character itself (NonEscapeCharacter). A legacy octal escape (`\\0` before a digit,
    `\\1`..`\\9`) is a syntax error in module code. A UTF-16 surrogate pair in the value becomes its single
    code point, so a non-BMP filename written `'./a\\uD83D\\uDE00b'` resolves; a NUL or a lone surrogate,
    which no path can encode, makes the whole literal None."""
    out: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            return None  # a lone trailing backslash cannot close the literal
        esc = body[i + 1]
        i += 2
        if esc in _JS_SIMPLE_ESCAPES and not (esc == "0" and body[i : i + 1] in _DECIMAL_DIGITS):
            out.append(_JS_SIMPLE_ESCAPES[esc])
            continue
        if esc in ("\u2028", "\u2029"):
            continue  # a line continuation contributes nothing
        digits, after, need, braced = "", i, 2, False
        if esc == "x":
            digits, after = body[i : i + 2], i + 2
        elif esc == "u":
            if body[i : i + 1] == "{":
                braced = True
                close = body.find("}", i + 1)
                digits, after = (body[i + 1 : close], close + 1) if close != -1 else ("", i)
                need = 6
            else:
                digits, after = body[i : i + 4], i + 4
                need = 4
        elif esc in _DECIMAL_DIGITS:
            return None  # a legacy octal escape: a syntax error in a module
        else:
            out.append(esc)  # NonEscapeCharacter: `\\<other>` is that character itself
            continue
        # `\\xHH` and `\\uHHHH` need their exact digit count; `\\u{...}` holds one to six hex digits.
        legal_len = 1 <= len(digits) <= need if braced else len(digits) == need
        if not legal_len or any(c not in _HEX_DIGITS for c in digits) or int(digits, 16) > 0x10FFFF:
            return None  # a truncated, non-hex, too long or out-of-range escape is a syntax error
        out.append(chr(int(digits, 16)))
        i = after
    return _path_text("".join(out))


def _path_text(text: str) -> str | None:
    """`text` as a filesystem path, or None when it holds a NUL or a lone UTF-16 surrogate, neither of which
    any path can encode. A high surrogate followed by a low surrogate becomes its single code point, as the
    pair is one character in every encoding a filename can use."""
    out: list[str] = []
    i = 0
    while i < len(text):
        code = ord(text[i])
        if code == 0:
            return None
        if 0xD800 <= code <= 0xDBFF:
            low = text[i + 1 : i + 2]
            if not low or not 0xDC00 <= ord(low) <= 0xDFFF:
                return None
            out.append(chr(0x10000 + (code - 0xD800) * 0x400 + ord(low) - 0xDC00))
            i += 2
            continue
        if 0xDC00 <= code <= 0xDFFF:
            return None
        out.append(text[i])
        i += 1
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
