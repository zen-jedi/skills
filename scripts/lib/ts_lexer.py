"""Shared TypeScript, JavaScript and JSX tokens for declaration parsing and barrel resolution."""

from __future__ import annotations

from dataclasses import dataclass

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


@dataclass(frozen=True)
class TsToken:
    """Lexical token emitted by the stdlib TS/JS/TSX lexer."""

    kind: str  # ident, number, string, template, regex, jsx, punct
    value: str
    line: int
    end_line: int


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
