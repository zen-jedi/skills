"""Skill frontmatter rules shared by `validate` and `pack` (Python 3 stdlib only).

Agent Skills names (`KEBAB_RE`), the strict description window (`DESC_STRICT_LEN`), the description phrasing
rules, the hidden-text scan and the minimal YAML frontmatter parser live here so `pack.py` keeps only repository and bundle checks.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from typing import Any

KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_KEBAB_RE = KEBAB_RE
_MAX_SKILL_NAME_LEN = 64
DESC_STRICT_LEN = 245  # the ZCode skill-listing window
_DESC_STRICT_LEN = DESC_STRICT_LEN
_DESC_HARD_LEN = 1024
_BODY_MAX_BYTES = 24_000
_WORD_TARGET = 400
_WORD_STRICT_MAX = 450

_FIRST_PERSON_RE = re.compile(
    r"\b(?:i|i'm|i've|i'll|i'd|me|my|mine|myself|we|we're|we've|we'll|we'd|us|our|ours|ourselves)\b",
    re.IGNORECASE,
)
_WORKFLOW_LEAK_RE = re.compile(
    r"(?:"
    r"\bstep\s+\d+\b"
    r"|\bphase\s+\d+\b"
    r"|\bworkflow\s*:"
    r"|(?:^|\s)1\.\s+.*\b2\.\s+"
    r"|\bthen\s+(?:run|execute|call|edit|commit|write|create|delete|dispatch|invoke|check|verify|apply|output)\b"
    r"|\bfirst\b[^.]{0,60}\bthen\b"
    r"|\bfollowed\s+by\b"
    # "after running X, <verb> ..." is an instruction; "shows up after running benchmarks" is a trigger.
    # The gap is one sentence, unbounded in length: it stops only at `.`, `!` or `?` followed by whitespace
    # or the end, except the `.` closing `e.g.` / `i.e.`; `;`, `lcb.py` and `2.4.3` stay inside the sentence.
    # The three branches never match the same character, and the gap never crosses a later "after running"
    # (which would match on its own), so the scan stays linear even on a long unpunctuated description.
    r"|\bafter\s+(?:running|executing|completing)\b"
    r"(?:(?!\bafter\s+(?:running|executing|completing)\b)(?:[^.!?]|[.!?](?=\S)|\.(?=\s)(?<=\be\.g\.|\bi\.e\.)))*?"
    r",\s*(?:then\s+)?"
    r"(?:run|execute|call|edit|commit|write|create|delete|dispatch|invoke|check|verify|apply|output)\b"
    r")",
    re.IGNORECASE,
)


def _quoted_scalar_text(value: str) -> str | None:
    """The quoted-scalar part of a value line (quotes kept), or `None` when it is not one.

    The scalar runs from `value[0]` to its closing quote (a `\\`-escaped character in a
    double-quoted scalar, `''` in a single-quoted one, is not a closing quote); only
    whitespace and a `#` comment may follow, so a trailing comment never cuts the scalar
    at an internal `" #"`.
    """
    raw = value.strip()
    if not raw or raw[0] not in ('"', "'"):
        return None
    quote = raw[0]
    i = 1
    while i < len(raw):
        ch = raw[i]
        if quote == '"' and ch == "\\" and i + 1 < len(raw):
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(raw) and raw[i + 1] == "'":
                i += 2
                continue
            rest = raw[i + 1 :]
            return raw[: i + 1] if (not rest or re.match(r"\s+#", rest)) else None
        i += 1
    return None


# YAML double-quoted escape vocabulary (spec 8.1.2); anything else in a supported
# double-quoted scalar is malformed and raises ValueError (rejected as invalid
# frontmatter, never silently kept as literal backslash text).
_DQ_ESCAPES = {
    "0": "\x00",
    "a": "\x07",
    "b": "\x08",
    "t": "\t",
    "\t": "\t",
    "n": "\n",
    "v": "\x0b",
    "f": "\x0c",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "\\": "\\",
    "/": "/",
    "N": "\u0085",
    "_": "\u00a0",
    "L": "\u2028",
    "P": "\u2029",
}
_DQ_HEX_WIDTHS = {"x": 2, "u": 4, "U": 8}


def _decode_dq_escapes(inner: str) -> str:
    """Decode a double-quoted scalar's escapes in one left-to-right pass.

    Sequential ``str.replace`` calls reorder escapes (``"\\n"`` read its ``\\n``
    as a newline instead of an escaped backslash before ``n``); a single scan
    cannot.
    """
    if "\\" not in inner:
        return inner
    out: list[str] = []
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= len(inner):
            raise ValueError("double-quoted scalar ends with a lone backslash")
        esc = inner[i + 1]
        if esc in _DQ_ESCAPES:
            out.append(_DQ_ESCAPES[esc])
            i += 2
            continue
        width = _DQ_HEX_WIDTHS.get(esc)
        if width is None:
            raise ValueError(f"unsupported double-quoted escape \\{esc}")
        digits = inner[i + 2 : i + 2 + width]
        if len(digits) != width or any(c not in "0123456789abcdefABCDEF" for c in digits):
            raise ValueError(f"malformed \\{esc} escape")
        out.append(chr(int(digits, 16)))  # chr() rejects scalar values above U+10FFFF
        i += 2 + width
    return "".join(out)


def _unquote_yaml_scalar(value: str) -> Any:
    raw = value.strip()
    if raw == "":
        return ""
    if raw.startswith("#"):
        # The whole value is a comment; YAML reads the key as null.
        return None
    quoted = _quoted_scalar_text(raw)
    if quoted is not None:
        inner = quoted[1:-1]
        if quoted[0] == '"':
            return _decode_dq_escapes(inner)
        return inner.replace("''", "'")
    # Strip trailing unquoted YAML comment.
    no_comment = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
    low = no_comment.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    if no_comment.startswith("[") and no_comment.endswith("]"):
        inner = no_comment[1:-1].strip()
        if not inner:
            return []
        return [_unquote_yaml_scalar(part) for part in inner.split(",")]
    if re.fullmatch(r"-?\d+", no_comment):
        return int(no_comment)
    return no_comment


def _fold_block_lines(block: list[str]) -> str:
    """Fold already base-indent-stripped block lines the way YAML `>` does.

    A single break between two plain lines folds to a space; ``k`` blank lines
    between them fold to ``k`` newlines; a break next to a more-indented line
    (kept with its extra indentation) is never folded. Leading blank lines stay.
    """
    out: list[str] = []
    seen_content = False
    prev_more_indented = False
    pending_breaks = 0
    for line in block:
        if line == "":
            pending_breaks += 1
            continue
        more_indented = line[0] in " \t"
        if not seen_content:
            out.append("\n" * pending_breaks)
            seen_content = True
        elif prev_more_indented or more_indented:
            out.append("\n" * (pending_breaks + 1))
        elif pending_breaks:
            out.append("\n" * pending_breaks)
        else:
            out.append(" ")
        out.append(line)
        prev_more_indented = more_indented
        pending_breaks = 0
    return "".join(out)


def _parse_fm_entries(fm_lines: list[str]) -> dict[str, Any]:
    """Parse frontmatter entries; raises ValueError on shapes YAML rejects."""
    data: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if line.startswith((" ", "\t")):
            # Unexpected top-level indentation without parent key
            raise ValueError("unexpected top-level indentation")
        if ":" not in line:
            raise ValueError("frontmatter line without a key")

        key, rest = line.split(":", 1)
        key = key.strip()
        if not key:
            raise ValueError("empty frontmatter key")
        val_raw = rest.strip()

        # A block header may carry an ordinary trailing '#' comment ("| # note");
        # YAML drops it and the block still starts (checked against PyYAML 6.0.3).
        indicator = re.split(r"\s+#", val_raw, maxsplit=1)[0].strip()
        if indicator in (">", ">-", ">+", "|", "|-", "|+"):
            is_folded = indicator.startswith(">")
            chomp = indicator[1:] if len(indicator) > 1 else ""
            block: list[str] = []
            i += 1
            base_indent: int | None = None
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.strip() == "":
                    block.append("")
                    i += 1
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent == 0:
                    break
                if base_indent is None:
                    base_indent = indent
                block.append(nxt[min(indent, base_indent) :])
                i += 1
            trailing_blanks = 0
            while block and block[-1] == "":
                block.pop()
                trailing_blanks += 1
            joined = _fold_block_lines(block) if is_folded else "\n".join(block)
            has_content = any(block)
            if chomp == "+":  # keep: every trailing line break stays
                joined += "\n" * (trailing_blanks + 1) if has_content else "\n" * trailing_blanks
            elif chomp != "-" and has_content:  # clip: exactly one trailing newline
                joined += "\n"
            data[key] = joined
            continue

        if val_raw == "":
            # Nested mapping, block list, or multi-line plain scalar.
            i += 1
            items: list[Any] = []
            mapping: dict[str, Any] = {}
            plain_parts: list[str] = []
            kind: str | None = None
            while i < len(fm_lines):
                nxt = fm_lines[i]
                nxt_s = nxt.strip()
                if nxt_s == "" or nxt_s.startswith("#"):
                    i += 1
                    continue
                if not nxt.startswith((" ", "\t")):
                    break
                if nxt_s.startswith("- "):
                    if kind is None:
                        kind = "list"
                    items.append(_unquote_yaml_scalar(nxt_s[2:]))
                elif ":" in nxt_s and kind in (None, "dict"):
                    kind = "dict"
                    sub_k, sub_v = nxt_s.split(":", 1)
                    mapping[sub_k.strip()] = _unquote_yaml_scalar(sub_v)
                else:
                    kind = "scalar"
                    plain_parts.append(nxt_s)
                i += 1
            if kind == "list":
                data[key] = items
            elif kind == "dict":
                data[key] = mapping
            elif kind == "scalar":
                data[key] = " ".join(plain_parts)
            else:
                data[key] = ""
            continue

        # Single-line scalar possibly followed by indented plain continuation lines.
        parts = [val_raw]
        is_quoted = _quoted_scalar_text(val_raw) is not None
        i += 1
        if not is_quoted and not (val_raw.startswith("[") and val_raw.endswith("]")):
            while i < len(fm_lines):
                nxt = fm_lines[i]
                nxt_s = nxt.strip()
                if not nxt.startswith((" ", "\t")):
                    break
                if nxt_s == "" or nxt_s.startswith("#") or nxt_s.startswith("- "):
                    break
                parts.append(nxt_s)
                i += 1
        value = " ".join(parts)
        if key == "compatibility" and _quoted_scalar_text(value) is None and not value.startswith(("[", "{")):
            # Raw text kept (leading zeros and bool/int spellings stay text), with a
            # trailing comment dropped; a comment-only value is null, as YAML reads it.
            stripped = value.strip()
            data[key] = None if stripped.startswith("#") else re.split(r"\s+#", stripped, maxsplit=1)[0].strip()
        else:
            data[key] = _unquote_yaml_scalar(value)

    return data


def _parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, int]:
    """Parse minimal YAML frontmatter from Markdown using stdlib only."""
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, normalized, 1

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        # Only a column-0 marker closes the frontmatter: an indented '---'/'...'
        # inside a block scalar is content (PyYAML 6.0.3), not a document end.
        if not lines[idx].startswith((" ", "\t")) and lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx is None:
        return None, normalized, 1

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    body_start_line = end_idx + 2

    try:
        return _parse_fm_entries(fm_lines), body, body_start_line
    except ValueError:
        # A malformed quoted scalar (unsupported escape, bad \x/\u/\U digits) or
        # broken structure is invalid frontmatter, never literal backslash text.
        return None, body, body_start_line


def description_issues(desc: str, *, strict: bool) -> list[tuple[str, str, bool]]:
    """`(code, message, is_error)` for one non-empty, stripped skill description."""
    out: list[tuple[str, str, bool]] = []
    if len(desc) > _DESC_HARD_LEN:
        out.append(("description_too_long", f"Description length {len(desc)} exceeds hard limit {_DESC_HARD_LEN}", True))
    elif len(desc) > DESC_STRICT_LEN:
        out.append(("description_exceeds_strict_limit",
                    f"Description length {len(desc)} exceeds strict limit {DESC_STRICT_LEN}", strict))
    if not desc.startswith("Use when"):
        out.append(("description_must_start_use_when",
                    "Skill description must be third-person and start with 'Use when...'", True))
    if _FIRST_PERSON_RE.search(desc):
        out.append(("description_first_person",
                    "Skill description must use third-person phrasing (no first-person pronouns)", True))
    if _WORKFLOW_LEAK_RE.search(desc):
        out.append(("description_workflow_leak",
                    "Skill description must describe trigger conditions only, not workflow steps", True))
    return out


_HTML_COMMENT_RE = re.compile(r"<!--.*?-->|<!--", re.DOTALL)
# A renderer drops a definition line, whether or not something links to it: `[//]: # (text)`.
_LINK_DEFINITION_RE = re.compile(r"^(?:[ \t>*+-]|\d{1,9}[.)])*\[(?!\s*\])(?:\\.|[^\[\]\\]){1,999}\]:", re.MULTILINE)
# An attribute can hide its element in too many ways to list, so a tag with any value or `hidden` is refused.
_TAG_START_RE = re.compile(r"</?[A-Za-z](?:[^\s/<>]*\s|[A-Za-z0-9-]*/)")
_ATTRIBUTE_RE = re.compile(r"=|(?<=[\s/])hidden(?=[\s/>])", re.IGNORECASE)
_UNRENDERED_RE = re.compile(
    r"<(?:script|style|template|noscript|title|head|datalist|dialog|iframe|object|audio|video|canvas)\s*/?>|<![A-Za-z\[]|<\?",
    re.IGNORECASE,
)


_BLANK_LETTERS = frozenset("\u115f\u1160\u2800\u3164\uffa0")


def _hidden_char_kind(ch: str, before: str) -> tuple[str, str] | None:
    cp = ord(ch)
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        # U+FE0E and U+FE0F choose text or emoji style for the symbol or digit they follow.
        styled = cp in (0xFE0E, 0xFE0F) and (before == "\u2139" or unicodedata.category(before or " ") in {"So", "Sm", "Po", "Pd", "Nd"})
        return None if styled else ("variation_selector", "invisible Unicode variation selector")
    if ch in _BLANK_LETTERS:
        return "blank_char", "blank Unicode character"
    if 0xE0000 <= cp <= 0xE007F:
        return "tag_char", "Unicode tag character"
    if 0x2066 <= cp <= 0x2069:
        return "bidi_isolate", "Unicode bidi isolate"
    if unicodedata.category(ch) == "Cf":
        return "format_char", "invisible Unicode format character"
    if unicodedata.category(ch) == "Cc" and ch not in "\n\r\t":
        return "control_char", "control character"
    return None


def scan_stealth_injection(text: str, *, comments: bool = True) -> list[dict[str, Any]]:
    """Find text an agent reads but a person reviewing the rendered Markdown does not see.

    Reports invisible and control characters (each code point once, at its first line) and, in Markdown
    (`comments`), every HTML comment, link definition, tag with an attribute and element that is not rendered.
    Code blocks are not exempt: an exemption would be a place to hide.
    Not covered: titles and alt texts of inline links and images, a closed `<details>`, and words inside
    a made-up tag, because skills write placeholders like `<path to the file>`.
    """
    findings: list[dict[str, Any]] = []
    seen: set[str] = set()
    line = 1
    before = ""
    for ch in text:
        if ch == "\n":
            line += 1
        elif ch not in seen and (hit := _hidden_char_kind(ch, before)) is not None:
            seen.add(ch)
            subcode, label = hit
            findings.append({"subcode": subcode, "line": line,
                             "message": f"Disallowed {label} U+{ord(ch):04X} at line {line}"})
        before = ch
    for match in _HTML_COMMENT_RE.finditer(text) if comments else ():
        line = text.count("\n", 0, match.start()) + 1
        findings.append({"subcode": "html_comment", "line": line,
                         "message": f"Disallowed HTML comment at line {line}"})
    if comments:
        hits = [(m.start(), "link_definition", "link definition (write the link inline)") for m in _LINK_DEFINITION_RE.finditer(text)]
        hits += [(m.start(), "html_markup", "HTML element that is not rendered") for m in _UNRENDERED_RE.finditer(text)]
        ends = [m.start() for m in re.finditer(">", text)]
        attributes = [m.start() for m in _ATTRIBUTE_RE.finditer(text)]
        for m in _TAG_START_RE.finditer(text):
            end, attribute = bisect_left(ends, m.end()), bisect_left(attributes, m.end())
            if end < len(ends) and attribute < len(attributes) and attributes[attribute] < ends[end]:
                hits.append((m.start(), "html_markup", "HTML tag with attributes"))
        for start, subcode, label in sorted(hits):
            line = text.count("\n", 0, start) + 1
            findings.append({"subcode": subcode, "line": line, "message": f"Disallowed {label} at line {line}"})
    return findings
