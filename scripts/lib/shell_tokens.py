"""One bounded shell reader for the pretool guard. Never evaluate a word.

A Token and its Parts belong to one source. Grammar roles are assigned before
projecting commands, so every consumer sees the same argv and redirects. A
Word carries the occurrence through wrapper option readers, even when two
arguments have the same value. Only actual child sources need another scan.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

_MAX_DEPTH = 64
_REDIR = re.compile(r"(?:[0-9]*(?:<<<|<<-|<<|>>|>\||<>|<&|>&|[<>])|&>>?)")
_OPERATOR = re.compile(r";;&|;;|;&|&&|\|\||\|&|[\n;&|()]")
_PARAM = re.compile(r"\$(?:[a-zA-Z_]\w*|[@*#?$!0-9-])")
_META = frozenset(" \t\n;<>&|()")
_DOUBLE_ESCAPES = frozenset('$`"\\\n')
_ANSI_SIMPLE = dict(zip("abefnrtvE\\'\"?", "\a\b\x1b\f\n\r\t\v\x1b\\'\"?", strict=True))


class ShellSyntaxError(ValueError):
    """An input boundary or effect cannot be accounted for safely."""


@dataclass(frozen=True, slots=True)
class Part:
    kind: str
    start: int
    end: int
    value: str
    quoted: bool = False
    unresolved: bool = False
    # $(...) belongs to this lexical source. Descendants keep absolute
    # offsets here, even if this part is inside a double-quoted word.
    nested: tuple[Token, ...] | None = None
    # The $(...) parts inside $((...)).
    inner: tuple[Part, ...] = ()


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    start: int
    end: int
    value: str
    quoted: bool = False
    parts: tuple[Part, ...] = ()
    incomplete: bool = False
    role: str = ""
    function: str = ""


def _close(source: str, pos: int, end: str, depth: int = 0) -> int:
    """Locate the matching delimiter, respecting each local quoting context."""
    if depth >= _MAX_DEPTH:
        raise ShellSyntaxError("expansion nesting limit")
    while pos < len(source):
        c = source[pos]
        if c == end:
            return pos
        if c == "\\":
            pos += 2
            continue
        if end != "`":
            if source.startswith("$(", pos):
                pos = _close(source, pos + 2, ")", depth + 1)
            elif source.startswith("${", pos):
                pos = _close(source, pos + 2, "}", depth + 1)
            elif c == "`" or (end != '"' and c == '"'):
                pos = _close(source, pos + 1, c, depth + 1)
            elif end != '"' and c == "'":
                pos = source.find("'", pos + 1)
                if pos < 0:
                    break
            elif end == ")" and c == "(":
                pos = _close(source, pos + 1, ")", depth + 1)
        pos += 1
    raise ShellSyntaxError("unterminated expansion")


def _ansi(source: str, start: int) -> Part:
    pos = start + 2
    while pos < len(source) and source[pos] != "'":
        pos += 2 if source[pos] == "\\" else 1
    if pos >= len(source):
        raise ShellSyntaxError("unterminated ANSI-C quote")
    text, unresolved = _decode_ansi(source[start + 2 : pos])
    return Part("ansi", start, pos + 1, text, True, unresolved)


def _decode_ansi(body: str) -> tuple[str, bool]:
    """Decode ``$'...'`` escapes; returns ``(text, unresolved)``."""
    out = []
    unresolved = False
    i = 0
    n = len(body)
    while i < n:
        c = body[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        if i + 1 >= n:
            out.append("\\")
            unresolved = True
            break
        nxt = body[i + 1]
        if nxt in _ANSI_SIMPLE:
            out.append(_ANSI_SIMPLE[nxt])
            i += 2
        elif nxt == "c" and i + 2 < n:
            out.append(chr(ord(body[i + 2]) & 0x1F))
            i += 3
        elif nxt == "x":
            j = i + 2
            digits = ""
            while j < n and len(digits) < 2 and body[j] in "0123456789abcdefABCDEF":
                digits += body[j]
                j += 1
            if digits:
                out.append(chr(int(digits, 16)))
                i = j
            else:
                out.append(body[i:j])
                unresolved = True
                i = j
        elif nxt in "01234567":
            j = i + 1
            digits = ""
            while j < n and len(digits) < 3 and body[j] in "01234567":
                digits += body[j]
                j += 1
            out.append(chr(int(digits, 8) % 256))
            i = j
        else:
            out.append(body[i : i + 2])
            unresolved = True
            i += 2
    text = "".join(out)
    if "\x00" in text:
        unresolved = True
    return text, unresolved


def _substitution(source: str, start: int, quoted: bool, depth: int) -> Part:
    """Scan once up to the matching ), using the same quotes, comments and here-doc queue."""
    if depth >= 4:
        raise ShellSyntaxError("command substitution nesting limit")
    nested: list[Token] = []
    parens = 0
    for token in _scan(source, start + 2, depth + 1):
        if token.kind == "OP" and token.value == ")":
            if not parens:
                _grammar(nested)
                return Part("command", start, token.end, source[start : token.end], quoted, nested=tuple(nested))
            parens -= 1
        elif token.kind == "OP" and token.value == "(":
            parens += 1
        nested.append(token)
    raise ShellSyntaxError("unterminated command substitution")


def _expansion(source: str, i: int, quoted: bool, depth: int) -> Part | None:
    if source[i] == "`":
        end = _close(source, i + 1, "`")
        return Part("command", i, end + 1, source[i : end + 1], quoted)
    if source[i] != "$":
        return None
    if source.startswith("$(", i):
        if not source.startswith("$((", i):
            return _substitution(source, i, quoted, depth)
        end = _close(source, i + 2, ")")
        kind = "arithmetic"
    elif source.startswith("${", i):
        end = _close(source, i + 2, "}")
        kind = "parameter"
    elif match := _PARAM.match(source, i):
        return Part("parameter", i, match.end(), match[0], quoted)
    else:
        return None
    value = source[i : end + 1]
    if "`" in value or (kind == "parameter" and "$(" in value[2:]):
        raise ShellSyntaxError("nested expansion with unknown effects")
    inner: list[Part] = []
    at = source.find("$(", i + 3, end)
    if at >= 0 and _close(source, i + 3, ")") != end - 1:  # $((a); b) runs a and b
        raise ShellSyntaxError("nested expansion with unknown effects")
    while at >= 0:
        part = _expansion(source, at, True, depth + 1)
        if part is None or part.end > end:
            raise ShellSyntaxError("nested expansion with unknown effects")
        inner.extend(part.inner if part.kind == "arithmetic" else (part,))
        at = source.find("$(", part.end, end)
    return Part(kind, i, end + 1, value, quoted, inner=tuple(inner))


def _word(source: str, start: int, depth: int) -> Token:
    parts: list[Part] = []
    i = start
    double = incomplete = False
    while i < len(source):
        c = source[i]
        if not double and c in _META:
            break
        if c == '"':
            double = not double
            if double:
                parts.append(Part("double", i, i + 1, "", True))
            i += 1
            continue
        if c == "\\" and (not double or source[i + 1 : i + 2] in _DOUBLE_ESCAPES):
            if i + 1 == len(source):
                incomplete = True
                i += 1
                break
            if source[i + 1] != "\n":
                parts.append(Part("escaped", i, i + 2, source[i + 1], True))
            i += 2
            continue
        if not double and c == "'":
            end = source.find("'", i + 1)
            incomplete = end < 0
            if incomplete:
                end = len(source)
            part = Part("single", i, min(end + 1, len(source)), source[i + 1 : end], True)
        elif not double and source.startswith("$'", i):
            part = _ansi(source, i)
        elif not double and source.startswith('$"', i):
            end = _close(source, i + 2, '"')
            text = source[i + 2 : end]
            if "$(" in text or "`" in text:
                raise ShellSyntaxError("executable locale translation")
            part = Part("locale", i, end + 1, text, True, True)
        else:
            part = _expansion(source, i, double, depth)
            if part is None:
                end = i + 1
                while end < len(source) and source[end] not in '\\$`"':
                    if not double and (source[end] in _META or source[end] == "'"):
                        break
                    end += 1
                part = Part("double" if double else "literal", i, end, source[i:end], double)
        parts.append(part)
        i = part.end
    if i == start:
        raise ShellSyntaxError("expected a shell word")
    return Token(
        "WORD",
        start,
        i,
        "".join(p.value for p in parts),
        any(p.quoted for p in parts),
        tuple(parts),
        incomplete or double,
    )


def _heredoc(source: str, start: int, delimiter: Token, tabs: bool, depth: int) -> Token:
    pos = start
    while pos < len(source):
        nl = source.find("\n", pos)
        end = len(source) if nl < 0 else nl
        line = source[pos:end]
        if (line.lstrip("\t") if tabs else line) == delimiter.value:
            break
        if not delimiter.quoted and line.endswith("\\"):
            raise ShellSyntaxError("ambiguous here-document continuation")
        pos = end + 1
    else:
        raise ShellSyntaxError("missing here-document terminator")
    parts = []
    if not delimiter.quoted:
        i = start
        while i < pos:
            if source[i] == "\\":
                i += 2
            elif part := _expansion(source, i, True, depth):
                if part.end > pos:
                    raise ShellSyntaxError("expansion crosses here-document boundary")
                parts.append(part)
                i = part.end
            else:
                i += 1
    return Token("HEREDOC", start, min(end + 1, len(source)), source[start:pos], delimiter.quoted, tuple(parts))


def redirect_prefix(word: str) -> str:
    """Redirect prefix of an isolated legacy argv slot, using the live operator table."""
    match = _REDIR.match(word)
    return match[0] if match else ""


def _scan(source: str, i: int = 0, depth: int = 0, *, header_only: bool = False) -> Iterator[Token]:
    pending: deque[tuple[Token, bool]] = deque()
    redirect = ""
    while i < len(source):
        if source[i] in " \t":
            i += 1
            continue
        if source[i] == "#":
            end = source.find("\n", i)
            if end < 0:
                end = len(source)
            token = Token("COMMENT", i, end, source[i:end])
        elif source.startswith("((", i):
            # A bounded arithmetic header is data, not a sequence of shell
            # commands. Unknown expansions in this grammar fail closed.
            end = _close(source, i + 1, ")") + 1
            value = source[i:end]
            if not re.fullmatch(
                r"\(\([a-zA-Z_0-9 \t=<>+*/%!-]+;[a-zA-Z_0-9 \t=<>+*/%!-]+;[a-zA-Z_0-9 \t=<>+*/%!-]+\)\)", value
            ):
                raise ShellSyntaxError("unsupported arithmetic command")
            token = Token("WORD", i, end, value, parts=(Part("arithmetic", i, end, value),))
        elif match := _REDIR.match(source, i):
            token = Token("REDIR", i, match.end(), match[0])
        elif match := _OPERATOR.match(source, i):
            token = Token("OP", i, match.end(), match[0])
        else:
            token = _word(source, i, depth)
        i = token.end
        if redirect:
            if token.kind != "WORD" or not token.parts:
                raise ShellSyntaxError("missing redirect argument")
            if redirect in ("<<", "<<-"):
                pending.append((token, redirect == "<<-"))
            token = replace(token, role="target")
            redirect = ""
        elif token.kind == "REDIR":
            redirect = token.value.lstrip("0123456789")
        yield token
        if token.kind == "OP" and token.value == "\n":
            while pending:
                body = _heredoc(source, i, *pending.popleft(), depth)
                yield body
                i = body.end
    if (pending and not header_only) or redirect:
        raise ShellSyntaxError("missing redirect argument or here-document")


def header_has_unknown_effects(source: str, null_outputs: frozenset[str]) -> bool:
    """Inspect a header alone, before the caller has supplied its here-document."""
    tokens = list(_scan(source, header_only=True))
    if any(part.kind == "command" for token in tokens for part in token.parts):
        return True
    redirects = [
        Redirect(t.value.lstrip("0123456789"), Word(tokens[i + 1].value, tokens[i + 1]))
        for i, t in enumerate(tokens)
        if t.kind == "REDIR"
    ]
    return any(r.operator in {"<<", "<<-"} for r in redirects) and any(
        r.writes and r.target not in null_outputs for r in redirects
    )


def _grammar(tokens: list[Token]) -> None:
    """Mark contextual keywords, function headers and case patterns in place.

    Each stack entry is the next required terminator. Only grammar positions
    can open/close frames. Ordinary argv, redirect targets and data never do.
    """
    stack: list[str] = []
    first = True
    header = ""
    function = ""
    for i, t in enumerate(tokens):
        if len(stack) > _MAX_DEPTH:
            raise ShellSyntaxError("compound nesting limit")
        if t.role or t.kind in {"COMMENT", "HEREDOC", "REDIR"}:
            continue
        val = t.value
        if t.parts and t.parts[0].kind == "arithmetic" and val.startswith("((") and header != "for":
            raise ShellSyntaxError("arithmetic header outside for")
        if header in ("for", "select", "case", "function"):
            if t.kind != "WORD":
                raise ShellSyntaxError("missing compound name")
            if header == "function":
                function = val
            tokens[i] = replace(t, role="header")
            header = {"case": "case-in", "function": "body"}.get(header, "loop-in")
            first = True
            continue
        if header == "pattern" and not (t.kind == "WORD" and not t.quoted and val == "esac"):
            tokens[i] = replace(t, role="header")
            if t.kind == "OP" and val == ")":
                header = ""
                first = True
            continue
        if t.kind == "OP":
            if val in (";;", ";&", ";;&"):
                if not stack or stack[-1] != "esac":
                    raise ShellSyntaxError("case terminator outside case")
                header = "pattern"
            elif val == "(":
                if i + 1 < len(tokens) and tokens[i + 1].kind == "OP" and tokens[i + 1].value == ")":
                    if i == 0 or tokens[i - 1].kind != "WORD":
                        raise ShellSyntaxError("invalid function header")
                    function = tokens[i - 1].value
                    tokens[i - 1] = replace(tokens[i - 1], role="header")
                    tokens[i] = replace(t, role="header")
                    tokens[i + 1] = replace(tokens[i + 1], role="header")
                    header = "body"
                else:
                    stack.append(")")
                    tokens[i] = replace(
                        t,
                        role="function" if header == "body" else "subshell",
                        function=function if header == "body" else "",
                    )
                    header = ""
            elif val == ")":
                if not stack or stack.pop() != ")":
                    raise ShellSyntaxError("unexpected closing parenthesis")
            elif header in ("loop-in", "list"):
                header = ""
            first = True
            continue
        if not t.parts:
            tokens[i] = replace(t, role="continuation")
            continue
        if header == "list":
            tokens[i] = replace(t, role="header")
            continue
        if header in ("loop-in", "case-in") and not t.quoted and val == "in":
            tokens[i] = replace(t, kind="RESERVED")
            header = "pattern" if header == "case-in" else "list"
            continue
        if not first or t.quoted:
            first = False
            continue
        role = ""
        if val in ("for", "select", "while", "until", "case", "if", "{"):
            stack.append({"if": "then", "case": "esac", "{": "}"}.get(val, "do"))
            role = "function" if header == "body" else val
            header = val if val in ("for", "select", "case") else ""
        elif val == "function":
            header = val
        elif val in ("do", "then", "done", "fi", "esac", "}", "elif", "else"):
            expected = "fi" if val in ("elif", "else") else val
            if not stack or stack.pop() != expected:
                raise ShellSyntaxError(f"unexpected {val}")
            if val in ("do", "then", "elif", "else"):
                stack.append({"do": "done", "elif": "then"}.get(val, "fi"))
            header = ""
        elif val != "!":
            first = False
            continue
        tokens[i] = replace(t, kind="RESERVED", role=role, function=function if role == "function" else "")
    last = next(
        (
            t
            for t in reversed(tokens)
            if t.kind not in {"COMMENT", "HEREDOC"} and not (t.kind == "OP" and t.value == "\n")
        ),
        None,
    )
    if last and last.kind == "OP" and last.value in {"&&", "||", "|", "|&"}:
        raise ShellSyntaxError("incomplete pipeline or conditional list")
    if stack or header:
        raise ShellSyntaxError("incomplete compound command")


def tokenize(source: str) -> tuple[Token, ...]:
    if "\x00" in source:
        raise ShellSyntaxError("NUL in shell source")
    tokens = list(_scan(source))
    _grammar(tokens)
    return tuple(tokens)


class Word(str):
    """A projected argv slot. Memoize syntax per occurrence, never a decision."""

    token: Token | None
    child: Program | None
    evaluated: Word | None

    def __new__(cls, text: str, token: Token | None = None) -> Word:
        word = super().__new__(cls, text)
        word.token = token
        word.child = None
        word.evaluated = None
        return word

    @property
    def unresolved(self) -> bool:
        return bool(self.token and any(p.unresolved for p in self.token.parts))

    @property
    def dynamic(self) -> bool:
        return bool(self.token and any(p.kind in {"parameter", "arithmetic", "command"} for p in self.token.parts))


@dataclass(frozen=True, slots=True)
class Redirect:
    operator: str
    target: Word
    body: Word | None = None
    fd: str = ""
    named_fd: Token | None = None

    @property
    def writes(self) -> bool:
        if self.operator in {"<&", ">&"} and re.fullmatch(r"(?:[0-9]+-?|-)", self.target):
            return False
        return self.operator not in {"<", "<<", "<<-", "<<<", "<&"}


@dataclass(frozen=True, slots=True)
class Command:
    argv: tuple[Word, ...]
    redirects: tuple[Redirect, ...] = ()
    substitutions: tuple[Word, ...] = ()
    frames: tuple[Token, ...] = ()
    separator: str = ""
    pipeline: bool = False

    @property
    def guarded(self) -> bool:
        return any(t.role in {"for", "select", "while", "until", "function"} for t in self.frames)

    @property
    def stdin_source(self) -> Redirect | None:
        """Only the last input for descriptor zero can supply an inline script."""
        for redir in reversed(self.redirects):
            if redir.operator.startswith("<") and redir.named_fd is None and not redir.fd.strip("0"):
                return redir if redir.operator in {"<<<", "<<", "<<-"} else None
        return None

    @property
    def outputs(self) -> tuple[Word, ...]:
        return tuple(r.target for r in self.redirects if r.writes)


@dataclass(frozen=True, slots=True)
class Program:
    source: str
    tokens: tuple[Token, ...]
    commands: tuple[Command, ...]
    size: int

    def __len__(self) -> int:
        return self.size


def _commands(tokens: tuple[Token, ...]) -> Iterator[Command]:
    bodies = iter(t for t in tokens if t.kind == "HEREDOC")
    argv: list[Word] = []
    redirects: list[Redirect] = []
    substitutions: list[Word] = []
    frames: list[Token] = []
    pipeline = False

    def expansions(t: Token) -> None:
        for part in (p for outer in t.parts for p in (outer, *outer.inner)):
            if part.kind == "command":
                start = 2 if part.value.startswith("$(") else 1
                child = Word(part.value[start:-1])
                if part.nested is not None:
                    child.child = Program(str(child), part.nested, tuple(_commands(part.nested)), len(child))
                substitutions.append(child)

    for i, t in enumerate(tokens):
        if t.kind in ("COMMENT", "HEREDOC") or t.role in {"continuation", "target"}:
            continue
        if t.kind == "REDIR":
            target = tokens[i + 1]
            op = t.value.lstrip("0123456789")
            body = None
            if op in ("<<", "<<-"):
                doc = next(bodies, None)
                if doc is None:
                    raise ShellSyntaxError("missing here-document body in substitution")
                expansions(doc)
                body = Word(doc.value, doc)
            else:
                expansions(target)
            # Preserve the original argv view, but record the adjacent Bash
            # descriptor once for both stdin selection and the projected argv.
            fd = t.value.removesuffix(op)
            previous = argv[-1].token if argv else None
            named = None
            if (not fd and op.startswith(("<", ">")) and previous and not previous.quoted
                    and previous.end == t.start and re.fullmatch(r"\{[a-zA-Z_][a-zA-Z_0-9]*\}", previous.value)):
                named = previous
            redirects.append(Redirect(op, Word(target.value, target), body, fd, named))
            continue
        if t.role == "header" or t.kind == "WORD":
            expansions(t)
            if t.role != "header":
                argv.append(Word(t.value, t))
            continue
        pipe = t.value in ("|", "|&")
        if argv or redirects or substitutions:
            yield Command(tuple(argv), tuple(redirects), tuple(substitutions), tuple(frames), t.value, pipeline or pipe)
            argv.clear()
            redirects.clear()
            substitutions.clear()
            pipeline = pipe
        if t.role:
            frames.append(t)
        elif t.value in ("done", "fi", "esac", "}", ")"):
            frames.pop()
        elif t.value in ("elif", "else", ";;", ";&", ";;&") and frames:
            # Arms have distinct occurrences even if their text is identical.
            frames[-1] = replace(frames[-1], start=t.start, end=t.end)
    if argv or redirects or substitutions:
        yield Command(tuple(argv), tuple(redirects), tuple(substitutions), tuple(frames), pipeline=pipeline)


def program(source: str | Program | Command) -> Program:
    if isinstance(source, Program):
        return source
    if isinstance(source, Command):
        return Program("", (), (source,), sum(map(len, source.argv)))
    if isinstance(source, Word) and source.child is not None:
        return source.child
    tokens = tokenize(source)
    result = Program(str(source), tokens, tuple(_commands(tokens)), len(source))
    if isinstance(source, Word):
        source.child = result
    return result


def eval_source(argv: Sequence[str]) -> Word:
    """Only eval explicitly turns its arguments back into source code."""
    command = argv[0]
    if isinstance(command, Word) and command.evaluated is not None:
        return command.evaluated
    source = Word(" ".join(argv[1:]))
    if isinstance(command, Word):
        command.evaluated = source
    return source


def from_argv(words: Sequence[str], *, stdin: Redirect | None = None) -> Program:
    """Already separated arguments have no shell operators, including a literal '>'."""
    argv = tuple(w if isinstance(w, Word) else Word(w) for w in words)
    commands = (Command(argv, (stdin,) if stdin is not None else ()),) if argv else ()
    return Program("", (), commands, sum(map(len, argv)) + max(0, len(argv) - 1))


def segments(line: str, *, amp: bool = True) -> Iterator[tuple[str, bool]]:
    """Compatibility view for callers requesting raw spans instead of argv."""
    start = 0
    for t in tokenize(line):
        if t.kind != "OP" or t.value in ("(", ")") or (not amp and t.value == "&"):
            continue
        if piece := line[start : t.start].strip():
            yield piece, t.value == "&"
        start = t.end - int(not amp and t.value == "|&")
    if piece := line[start:].strip():
        yield piece, False
