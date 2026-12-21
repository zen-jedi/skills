"""Opt-in C/Go/Rust/Java/SQL static call edges for `review start --polyglot` (F2 graph milestone).

Deliberate language matrix (supported constructs and limits):

- **C**: direct local calls and uniquely defined external functions visible through
  a prototype in the source or a directly included local header. The same C lexer
  supplies symbol spans for grounding and literal include names for triage.
- **Go**: top-level ``func`` declarations and methods are indexed per package directory.
  Bare in-package calls and import-qualified cross-package calls (parsed ``import``
  statements, alias or package-name qualifier, longest unambiguous directory suffix
  match) resolve. Method calls (``receiver.Name(``), chained calls and names that are
  not package-unique stay incomplete; a receiver that is not a resolved import
  qualifier always leaves ``method call .Name() receiver unknown`` evidence, whether
  or not a same-named routine exists anywhere in the snapshot.
- **Rust**: every ``fn`` item and the crate module tree (``mod x;`` declarations walked
  from each ``lib.rs``/``main.rs`` root) are indexed. Same-file and module-qualified
  calls (``crate::``/``self::``/``super::``/bare) plus single-target ``use`` imports
  (module tree, or a unique file-suffix match for a path the tree does not declare)
  resolve. A bare name is never resolved to a same-named function in an unrelated file
  without an import relationship. Trait and ``impl`` method calls, associated functions
  on unknown types and glob ``use`` stay incomplete.
- **Java**: classes and methods (including constructors) are indexed. Same-file calls,
  ``this.``-qualified calls and unique ``Class.method(`` calls resolve. Instance
  receiver calls, overloaded names and ambiguous classes stay incomplete.
- **SQL**: ``CREATE [OR REPLACE] FUNCTION|PROCEDURE`` names are indexed (schema-qualified
  and quoted names normalised to the last lower-cased segment). ``CALL proc`` and direct
  unique ``name(`` invocations resolve. Untagged ``$$ ... $$`` and tagged
  ``$tag$ ... $tag$`` dollar-quoted routine bodies are treated identically: the body
  text stays analysable so calls inside it resolve like calls anywhere else, while
  comments, string literals and nested differently-tagged dollar literals inside the
  body stay inert. Calls to routines defined outside the analysed scope stay incomplete
  only for explicit ``CALL``.

Every match runs on *masked* source: comments and string bodies are blanked (newlines
preserved) before any identifier match, so text inside a comment or literal can never
produce an edge. Only source text is read — nothing is executed, imported or fetched;
callers hand in blobs already pinned to one commit. Ambiguous, dynamic or unsupported
resolutions are recorded as bounded ``unresolved_call``/``unresolved_import`` evidence
(at most ``MAX_DIAGNOSTICS`` per file plus one count summary) and never become edges.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from pathlib import PurePosixPath

from . import c_source

POLYGLOT_SUFFIXES = frozenset({".go", ".rs", ".java", ".sql"}) | c_source.SUFFIXES
MAX_DIAGNOSTICS = 12

_GO_BUILTINS = frozenset(
    "append cap clear close complex copy delete imag len make max min new panic print println real recover".split()
)
# Keywords that can directly precede `(` and must never be treated as a call name.
_GO_KEYWORDS = frozenset(
    "break case chan const continue default defer else fallthrough for func go goto if import interface "
    "map package range return select struct switch type var".split()
)
# Masking: one alternation per language, comments and strings blanked in a single
# left-to-right pass so a quote inside a comment (or a comment marker inside a string)
# can never pair with later code.
_GO_MASK = re.compile(
    r"/\*.*?\*/|//[^\n]*|`[^`]*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.DOTALL
)
_JAVA_MASK = re.compile(
    r"/\*.*?\*/|//[^\n]*|\"\"\".*?\"\"\"|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", re.DOTALL
)
_SQL_SIMPLE_MASK = re.compile(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'|\"[^\"]*\"", re.DOTALL)
_SQL_DOLLAR_OPEN = re.compile(r"\$(?P<tag>[A-Za-z_][A-Za-z_0-9]*)\$|\$\$")

_GO_FUNC = re.compile(r"(?m)^func\s+(?P<recv>\([^)\n]*\)\s*)?(?P<name>[A-Za-z_]\w*)\s*\(")
_GO_PACKAGE = re.compile(r"(?m)^package\s+([A-Za-z_]\w*)")
_GO_IMPORT_BLOCK = re.compile(r"(?m)^import\s*\((?P<body>.*?)\)", re.DOTALL)
_GO_IMPORT_LINE = re.compile(r"(?m)^\s*(?:(?P<alias>[A-Za-z_]\w*)\s+)?\"(?P<path>[^\"]+)\"\s*$")
_GO_IMPORT_SINGLE = re.compile(r"(?m)^import\s+(?:(?P<alias>[A-Za-z_]\w*)\s+)?\"(?P<path>[^\"]+)\"")
_GO_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_GO_DOT = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*\(")

_RUST_FN = re.compile(
    r"(?m)^[^\S\n]*(?:pub(?:\([^)\n]*\))?\s+)?(?:const\s+)?(?:unsafe\s+)?(?:async\s+)?(?:extern\s+)?"
    r"fn\s+([a-z_]\w*)"
)
_RUST_MOD = re.compile(r"(?m)^[^\S\n]*(?:pub(?:\([^)\n]*\))?\s+)?mod\s+([a-z_]\w*)\s*;")
_RUST_USE = re.compile(r"(?m)^[^\S\n]*use\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)(?:\s+as\s+([A-Za-z_]\w*))?\s*;")
_RUST_BARE = re.compile(r"\b([a-z_]\w*)\s*\(")
_RUST_METHOD = re.compile(r"\.\s*([a-z_]\w*)\s*\(")
_RUST_PATH_CALL = re.compile(r"\b([A-Za-z_]\w*(?:::[A-Za-z_]\w*)+)\s*\(")

_JAVA_CLASS = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Za-z_]\w*)")
_JAVA_METHOD = re.compile(r"\b([A-Za-z_]\w*)\s*\(([^;{}\n]*)\)\s*(?:throws\s[^;{}\n]*)?\{")
_JAVA_BARE = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_JAVA_DOT = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)\s*\(")

_SQL_DEF = re.compile(r"\bcreate\s+(?:or\s+replace\s+)?(?:function|procedure)\s+([A-Za-z_][\w.]*)", re.IGNORECASE)
_SQL_CALL = re.compile(r"\bcall\s+([A-Za-z_][\w.]*)", re.IGNORECASE)
_SQL_IDENT_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")


def _blanked(match: re.Match[str]) -> str:
    """Replace every non-newline character with a space: offsets and lines survive."""
    return re.sub(r"[^\n]", " ", match.group(0))


def _mask_go(source: str) -> str:
    return _GO_MASK.sub(_blanked, source)


def _mask_java(source: str) -> str:
    return _JAVA_MASK.sub(_blanked, source)


def _mask_sql(source: str) -> str:
    """Blank comments and string literals; keep dollar-quoted routine bodies analysable.

    Untagged ``$$ ... $$`` and tagged ``$tag$ ... $tag$`` bodies are handled by the same
    rule (the delimiters are blanked, the body text survives so its calls are analysed),
    while comments, ``'...'``/``"..."`` literals and nested differently-tagged dollar
    literals inside a body are blanked like any other inert text.
    """
    return _sql_mask(source, body=False)


def _sql_mask(source: str, *, body: bool) -> str:
    out: list[str] = []
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        if c == "$":
            m = _SQL_DOLLAR_OPEN.match(source, i)
            if m is not None:
                tag = m.group("tag") or ""
                close = f"${tag}$"
                k = source.find(close, m.end())
                end = n if k < 0 else k + len(close)
                if body:
                    # A nested differently-tagged dollar literal inside a routine body
                    # is a literal, not another body: blank it whole.
                    out.append(_blanked_raw(source[i:end]))
                else:
                    out.append(" " * (len(tag) + 2))
                    out.append(_sql_mask(source[m.end() : k if k >= 0 else n], body=True))
                    out.append(" " * (len(tag) + 2))
                i = end
                continue
        if source.startswith("--", i):
            j = source.find("\n", i)
            j = n if j < 0 else j
            out.append(_blanked_raw(source[i:j]))
            i = j
        elif source.startswith("/*", i):
            j = source.find("*/", i + 2)
            end = n if j < 0 else j + 2
            out.append(_blanked_raw(source[i:end]))
            i = end
        elif c == "'" or c == '"':
            j = i + 1
            while j < n:
                if c == "'" and source[j] == "'" and j + 1 < n and source[j + 1] == "'":
                    j += 2
                    continue
                if source[j] == c:
                    j += 1
                    break
                j += 1
            out.append(_blanked_raw(source[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _mask_rust(source: str) -> str:
    """Single scanner: line comments, nested block comments, raw/normal strings and char
    literals are blanked; lifetimes (``'a`` without a closing quote) stay untouched."""
    out: list[str] = []
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        if source.startswith("//", i):
            j = source.find("\n", i)
            j = n if j < 0 else j
            out.append(_blanked_raw(source[i:j]))
            i = j
        elif source.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if source.startswith("/*", j):
                    depth += 1
                    j += 2
                elif source.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            out.append(_blanked_raw(source[i:j]))
            i = j
        elif c in ("b", "r") and _raw_string_start(source, i) is not None:
            hashes, quote = _raw_string_start(source, i)  # type: ignore[assignment]
            close = '"' + "#" * hashes
            k = source.find(close, quote + 1)
            end = n if k < 0 else k + len(close)
            out.append(_blanked_raw(source[i:end]))
            i = end
        elif c == '"':
            j = i + 1
            while j < n and source[j] != '"' and source[j] != "\n":
                if source[j] == "\\":
                    j += 1
                j += 1
            end = j + 1 if j < n and source[j] == '"' else j
            out.append(_blanked_raw(source[i:end]))
            i = end
        elif c == "'":
            j = i + 1
            if j < n and source[j] == "\\":
                j += 1
            j += 1
            if j < n and source[j] == "'":
                out.append(_blanked_raw(source[i : j + 1]))
                i = j + 1
            else:  # a lifetime, not a char literal
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _blanked_raw(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _raw_string_start(source: str, i: int) -> tuple[int, int] | None:
    """(hash count, quote index) when a raw/byte string literal starts at ``i``."""
    j = i
    if source[j] == "b":
        j += 1
    if j >= len(source) or source[j] != "r":
        return None
    j += 1
    hashes = 0
    while j < len(source) and source[j] == "#":
        hashes += 1
        j += 1
    if j < len(source) and source[j] == '"':
        return hashes, j
    return None


def _sql_name(raw: str) -> str:
    return raw.replace('"', "").split(".")[-1].lower()


def _covered(spans: list[tuple[int, int]], pos: int) -> bool:
    """True when `pos` sits inside a qualified call already handled in the first loop."""
    return any(start <= pos < end for start, end in spans)


def _prev_nonspace(masked: str, pos: int) -> str:
    j = pos - 1
    while j >= 0 and masked[j] in " \t\n":
        j -= 1
    return masked[j] if j >= 0 else ""


def _after_keyword(masked: str, pos: int, keyword: str) -> bool:
    j = pos - 1
    while j >= 0 and masked[j] in " \t\n":
        j -= 1
    end = j + 1
    start = end - len(keyword)
    if start < 0 or masked[start:end] != keyword:
        return False
    return start == 0 or not (masked[start - 1].isalnum() or masked[start - 1] == "_")


class _Scan:
    """Per-file edge and bounded-diagnostic collector with deterministic line numbers."""

    def __init__(self, path: str, source: str, area: dict):
        self.path = path
        self.area = area
        self.offsets = [m.start() for m in re.finditer("\n", source)]
        self.edges: list[dict] = []
        self._diagnostics = 0
        self._suppressed = 0

    def line(self, pos: int) -> int:
        return bisect_right(self.offsets, pos) + 1

    def definition(self, name: str, pos: int) -> None:
        self.area["evidence"].append(dict(kind="definition", owner=self.path, line=self.line(pos), detail=name))

    def call(self, target_path: str, name: str, pos: int) -> None:
        self.edges.append(
            dict(kind="calls", source=self.path, target=f"{target_path}::{name}", path=self.path, line=self.line(pos))
        )

    def unresolved(self, detail: str, pos: int) -> None:
        self._record("unresolved_call", detail, pos)

    def unresolved_import(self, detail: str, pos: int) -> None:
        self._record("unresolved_import", detail, pos)

    def _record(self, kind: str, detail: str, pos: int) -> None:
        if self._diagnostics < MAX_DIAGNOSTICS:
            self._diagnostics += 1
            self.area["evidence"].append(
                dict(kind=kind, owner=self.path, line=self.line(pos), detail=detail[:160])
            )
        else:
            self._suppressed += 1

    def finish(self) -> list[dict]:
        if self._suppressed:
            self.area["evidence"].append(
                dict(
                    kind="unresolved_call",
                    owner=self.path,
                    line=len(self.offsets) + 1,
                    detail=f"{self._suppressed} further unresolved calls not itemized",
                )
            )
        return self.edges


class PolyglotIndex:
    """Definitions collected in a first pass over the whole snapshot; calls resolved against it.

    The two-pass shape keeps the door open for a sharded dependent unit: each file's
    definitions are collected independently, so shards can merge indexes before the
    call pass.
    """

    def __init__(self, files, blobs=None):
        self.files = set(files)
        # Committed source text already read once by the caller; `analyse` reuses it so
        # the polyglot mode never reads any blob a second time.
        self.blobs = dict(blobs) if blobs else {}
        self.c = c_source.CIndex()
        # Go
        self.go_dirs: set[str] = set()
        self.go_package: dict[str, str | None] = {}
        self.go_func_dir: dict[str, dict[str, str]] = {}
        self.go_method_file: dict[str, set[str]] = {}
        self.go_imports: dict[str, list[tuple[str | None, str]]] = {}
        # Rust
        self.rust_fn: dict[str, dict[str, str]] = {}
        self.rust_mods: dict[str, list[str]] = {}
        self.rust_module: dict[tuple[str, ...], str] = {}
        self.rust_file_module: dict[str, tuple[str, ...]] = {}
        self.rust_uses: dict[str, dict[str, tuple[str, str]]] = {}
        self.rust_fn_paths: list[str] = []
        self._rust_use_raw: dict[str, list[tuple[list[str], str | None]]] = {}
        # Java
        self.java_class: dict[str, dict[str, str]] = {}
        self.java_method: dict[str, dict[str, str]] = {}
        self.java_file_methods: dict[str, dict[str, int]] = {}
        # SQL
        self.sql_def: dict[str, dict[str, str]] = {}

    # ---- pass 1: definitions -------------------------------------------------

    def collect(self, path: str, source: str) -> None:
        suffix = PurePosixPath(path).suffix
        if suffix in c_source.SUFFIXES:
            self.c.collect(path, source)
        elif suffix == ".go":
            self._collect_go(path, source)
        elif suffix == ".rs":
            self._collect_rust(path, source)
        elif suffix == ".java":
            self._collect_java(path, source)
        elif suffix == ".sql":
            self._collect_sql(path, source)

    def _collect_go(self, path: str, source: str) -> None:
        masked = _mask_go(source)
        # Import specs live inside string literals, which masking blanks; the mask keeps
        # offsets, so each spec is sliced out of the raw source at the same span.
        cur = PurePosixPath(path).parent.as_posix()
        self.go_dirs.add(cur)
        pkg = _GO_PACKAGE.search(masked)
        if pkg is not None:
            name = pkg.group(1)
            self.go_package[cur] = name if self.go_package.get(cur, name) == name else None
        # Block and single imports are located on the masked source (so a comment or
        # string elsewhere cannot fake an import), then each spec is read from the raw
        # source at the same span: masking blanks the literal that holds the path.
        specs: list[tuple[str | None, str]] = []
        block = _GO_IMPORT_BLOCK.search(masked)
        if block is not None:
            base = block.start("body")
            body = source[base : base + (block.end("body") - block.start("body"))]
            for m in _GO_IMPORT_LINE.finditer(body):
                specs.append((m.group("alias"), m.group("path")))
        # A single-line import also lives in a string literal: accept it only when the
        # `import ` keyword itself survives masking at the same offset.
        for m in _GO_IMPORT_SINGLE.finditer(source):
            if masked[m.start() : m.start() + 7] == "import ":
                specs.append((m.group("alias"), m.group("path")))
        self.go_imports[path] = specs
        for m in _GO_FUNC.finditer(masked):
            if m.group("recv") is not None:
                self.go_method_file.setdefault(path, set()).add(m.group("name"))
            else:
                self.go_func_dir.setdefault(m.group("name"), {}).setdefault(cur, path)

    def _collect_rust(self, path: str, source: str) -> None:
        masked = _mask_rust(source)
        for m in _RUST_FN.finditer(masked):
            self.rust_fn.setdefault(m.group(1), {}).setdefault(path, path)
        self.rust_mods[path] = _RUST_MOD.findall(masked)
        raw: list[tuple[list[str], str | None]] = []
        for m in _RUST_USE.finditer(masked):
            raw.append((m.group(1).split("::"), m.group(2)))
        self._rust_use_raw[path] = raw

    def _collect_java(self, path: str, source: str) -> None:
        masked = _mask_java(source)
        for m in _JAVA_CLASS.finditer(masked):
            self.java_class.setdefault(m.group(1), {}).setdefault(path, path)
        counts: dict[str, int] = {}
        for m in _JAVA_METHOD.finditer(masked):
            name = m.group(1)
            if name in _JAVA_RESERVED or _after_keyword(masked, m.start(1), "new"):
                continue
            counts[name] = counts.get(name, 0) + 1
            self.java_method.setdefault(name, {}).setdefault(path, path)
        self.java_file_methods[path] = counts

    def _collect_sql(self, path: str, source: str) -> None:
        masked = _mask_sql(source)
        for m in _SQL_DEF.finditer(masked):
            self.sql_def.setdefault(_sql_name(m.group(1)), {}).setdefault(path, path)

    def _rust_path_module(self, path: str) -> tuple[str, ...]:
        """Module path of a rust file: the declared tree entry, else its path segments
        with ``mod.rs`` collapsed (``src/inner/mod.rs`` -> ``("inner",)``)."""
        declared = self.rust_file_module.get(path)
        if declared is not None:
            return declared
        parts = PurePosixPath(path).parts
        if parts and parts[-1] == "mod.rs":
            parts = parts[:-1]
        elif parts and parts[-1].endswith(".rs"):
            parts = (*parts[:-1], parts[-1][: -len(".rs")])
        return parts

    def finalize(self) -> None:
        """Build the Rust module tree and resolve single-target `use` imports."""
        self.rust_fn_paths = sorted({file for target in self.rust_fn.values() for file in target})
        for root in sorted(f for f in self.rust_mods if PurePosixPath(f).name in ("lib.rs", "main.rs")):
            if root in self.rust_file_module:
                continue
            stack = [(root, ())]
            seen: set[str] = set()
            while stack:
                file, prefix = stack.pop()
                if file in seen:
                    continue
                seen.add(file)
                self.rust_file_module[file] = prefix
                self.rust_module.setdefault(prefix, file)
                parent = PurePosixPath(file).parent
                for name in sorted(set(self.rust_mods.get(file, []))):
                    for candidate in (parent / f"{name}.rs", parent / name / "mod.rs"):
                        if str(candidate) in self.rust_mods and str(candidate) not in seen:
                            stack.append((str(candidate), prefix + (name,)))
                            break
        for path, raw in sorted(self._rust_use_raw.items()):
            resolved: dict[str, tuple[str, str]] = {}
            current = self.rust_file_module.get(path, ())
            for segs, alias in raw:
                module_file = self._resolve_rust_module(segs[:-1], current)
                if module_file is None and len(segs) > 1:
                    # The module tree does not declare this path (an out-of-tree file).
                    # An explicit `use` is still an import relationship, so accept it
                    # when exactly one rust file's module path matches the used
                    # segments; never a bare project-unique name.
                    prefix = segs[:-1]
                    matches = [file for file in sorted(self.rust_fn_paths) if list(self._rust_path_module(file)[-len(prefix):]) == prefix]
                    if len(matches) != 1:
                        continue
                    module_file = matches[0]
                resolved[alias or segs[-1]] = (module_file, segs[-1])
            self.rust_uses[path] = resolved

    def _resolve_rust_module(self, segs: list[str], current: tuple[str, ...]) -> str | None:
        if not segs:
            return self.rust_module.get(current)
        if segs[0] == "crate":
            return self.rust_module.get(tuple(segs[1:]))
        if segs[0] == "self":
            return self.rust_module.get(current + tuple(segs[1:]))
        if segs[0] == "super" and current:
            return self.rust_module.get(current[:-1] + tuple(segs[1:]))
        return self.rust_module.get(tuple(segs)) or self.rust_module.get(current + tuple(segs))

    # ---- pass 2: calls --------------------------------------------------------

    def analyse(self, path: str, source: str, area: dict) -> list[dict]:
        suffix = PurePosixPath(path).suffix
        if suffix in c_source.SUFFIXES:
            return self.c.analyse(path, _Scan(path, source, area))
        if suffix == ".go":
            return self._analyse_go(path, source, area)
        if suffix == ".rs":
            return self._analyse_rust(path, source, area)
        if suffix == ".java":
            return self._analyse_java(path, source, area)
        if suffix == ".sql":
            return self._analyse_sql(path, source, area)
        return []

    def _analyse_go(self, path: str, source: str, area: dict) -> list[dict]:
        masked = _mask_go(source)
        scan = _Scan(path, source, area)
        cur = PurePosixPath(path).parent.as_posix()
        def_positions = set()
        for m in _GO_FUNC.finditer(masked):
            def_positions.add(m.start("name"))
            scan.definition(m.group("name"), m.start("name"))
        resolved: list[tuple[int, int]] = []
        for m in _GO_DOT.finditer(masked):
            qualifier, name, pos = m.group(1), m.group(2), m.start(2)
            if pos in def_positions:
                continue
            resolved.append((m.start(2), m.end(2) + 1))
            status, target_dir = self._go_import_dir(path, qualifier, scan, pos)
            if status == "ok":
                candidate = self.go_func_dir.get(name, {})
                if target_dir in candidate:
                    scan.call(candidate[target_dir], name, pos)
                else:
                    scan.unresolved(f"{qualifier}.{name} not defined in {target_dir}", pos)
            else:
                # Not an import qualifier, so the receiver is a value, type or method
                # value: unsupported regardless of whether a same-named routine exists.
                scan.unresolved(f"method call .{name}() receiver unknown", pos)
        for m in _GO_CALL.finditer(masked):
            name, pos = m.group(1), m.start(1)
            if pos in def_positions or name in _GO_BUILTINS or name in _GO_KEYWORDS:
                continue
            if _prev_nonspace(masked, pos) in ".)":
                # Only the tail of a call or a field/selector expression: the _GO_DOT
                # pass above owns anything with a `x.name(` shape, so nothing here may
                # duplicate or contradict it.
                continue
            candidate = self.go_func_dir.get(name, {})
            if cur in candidate:
                scan.call(candidate[cur], name, pos)
            elif not _covered(resolved, pos):
                # A bare function name used outside the current package: evidence, not
                # silence (Go requires a qualifier or a dot-import for that).
                scan.unresolved(f"call {name} not resolved in package {cur}", pos)
        return scan.finish()

    def _go_import_dir(self, path: str, qualifier: str, scan: _Scan, pos: int) -> tuple[str, str | None]:
        """("ok", dir) for a resolved import, ("ambiguous"/"missing", None) otherwise, or
        ("none", None) when the qualifier is not an import of this file (a value receiver).
        Only an import whose alias or package name matches is considered, so a receiver
        that merely shares a name with a package elsewhere in the snapshot never changes
        the outcome."""
        for alias, spec in self.go_imports.get(path, ()):
            if alias in (".", "_"):
                continue
            matches = self._go_match_dirs(spec)
            if alias == qualifier:
                if len(matches) == 1:
                    return "ok", matches[0]
                detail = (
                    f"import {spec!r} matches {len(matches)} snapshot directories"
                    if len(matches) > 1
                    else f"import {spec!r} outside the snapshot"
                )
                scan.unresolved_import(detail, pos)
                return ("ambiguous", None) if len(matches) > 1 else ("missing", None)
            if alias is None and len(matches) == 1 and self.go_package.get(matches[0]) == qualifier:
                return "ok", matches[0]
        return "none", None

    def _go_match_dirs(self, spec: str) -> list[str]:
        segs = spec.split("/")
        matches = []
        for directory in sorted(self.go_dirs):
            dsegs = [] if directory == "." else directory.split("/")
            if len(dsegs) > len(segs):
                continue
            if directory == "." and len(segs) != 1:
                continue
            if segs[len(segs) - len(dsegs):] == dsegs:
                matches.append(directory)
        return matches

    def _analyse_rust(self, path: str, source: str, area: dict) -> list[dict]:
        masked = _mask_rust(source)
        scan = _Scan(path, source, area)
        current = self.rust_file_module.get(path, ())
        def_positions = {m.start(1) for m in _RUST_FN.finditer(masked)}
        for m in _RUST_FN.finditer(masked):
            scan.definition(m.group(1), m.start(1))
        for m in _RUST_PATH_CALL.finditer(masked):
            full = m.group(1)
            segs = full.split("::")
            last = segs[-1]
            pos = m.start(1) + len(full) - len(last)
            if pos in def_positions:
                continue
            if segs[0] == "Self":
                if path in self.rust_fn.get(last, {}):
                    scan.call(path, last, pos)
                elif last in self.rust_fn:
                    scan.unresolved(f"Self::{last} not resolved", pos)
                continue
            module_file = self._resolve_rust_module(segs[:-1], current)
            if module_file is not None:
                if module_file in self.rust_fn.get(last, {}):
                    scan.call(module_file, last, pos)
                else:
                    scan.unresolved(f"fn {last} not defined in {module_file}", pos)
            elif last in self.rust_fn:
                scan.unresolved(f"associated or trait call {full} not resolved", pos)
        path_spans = [m.span(1) for m in _RUST_PATH_CALL.finditer(masked)]
        for m in _RUST_METHOD.finditer(masked):
            name, pos = m.group(1), m.start(1)
            if name in self.rust_fn:
                scan.unresolved(f"method call .{name}() receiver unknown", pos)
        for m in _RUST_BARE.finditer(masked):
            name, pos = m.group(1), m.start(1)
            if pos in def_positions or _covered(path_spans, pos):
                continue
            if _prev_nonspace(masked, pos) in ".)":
                if name in self.rust_fn:
                    scan.unresolved(f"method call .{name}() receiver unknown", pos)
                continue
            alias = self.rust_uses.get(path, {}).get(name)
            if alias is not None:
                module_file, member = alias
                if module_file in self.rust_fn.get(member, {}):
                    scan.call(module_file, member, pos)
                continue
            candidate = self.rust_fn.get(name, {})
            if path in candidate:
                scan.call(path, name, pos)
            elif candidate:
                # The name exists elsewhere in the crate but nothing imports it into
                # this scope: incomplete evidence, never an invented cross-module edge.
                scan.unresolved(f"call {name} not in scope in {path}", pos)
        return scan.finish()

    def _analyse_java(self, path: str, source: str, area: dict) -> list[dict]:
        masked = _mask_java(source)
        scan = _Scan(path, source, area)
        counts = self.java_file_methods.get(path, {})
        def_positions = set()
        for m in _JAVA_METHOD.finditer(masked):
            if m.group(1) in _JAVA_RESERVED or _after_keyword(masked, m.start(1), "new"):
                continue
            def_positions.add(m.start(1))
            scan.definition(m.group(1), m.start(1))
        resolved_spans: list[tuple[int, int]] = []
        for m in _JAVA_DOT.finditer(masked):
            receiver, name, pos = m.group(1), m.group(2), m.start(2)
            if pos in def_positions or name in _JAVA_RESERVED:
                continue
            resolved_spans.append(m.span())
            if receiver == "this" or receiver == "super":
                self._java_same_file(scan, path, counts, name, pos, qualified=receiver)
            elif receiver[0].isupper():
                classes = self.java_class.get(receiver, {})
                if len(classes) == 1:
                    class_file = next(iter(classes.values()))
                    class_counts = self.java_file_methods.get(class_file, {})
                    if class_counts.get(name):
                        if class_counts[name] == 1:
                            scan.call(class_file, name, pos)
                        else:
                            scan.unresolved(f"overloaded {receiver}.{name}", pos)
                    else:
                        scan.unresolved(f"{receiver}.{name} not defined in {class_file}", pos)
                elif len(classes) > 1:
                    scan.unresolved(f"class {receiver} defined in {len(classes)} files", pos)
            elif name in self.java_method:
                scan.unresolved(f"method call .{name}() receiver unknown", pos)
        for m in _JAVA_BARE.finditer(masked):
            name, pos = m.group(1), m.start(1)
            if pos in def_positions or name in _JAVA_RESERVED or _covered(resolved_spans, pos):
                continue
            if _after_keyword(masked, pos, "new"):
                # `new C(...)`: a constructor call resolves to the unique defining class.
                classes = self.java_class.get(name, {})
                if path in classes:
                    scan.call(path, name, pos)
                elif len(classes) == 1:
                    scan.call(next(iter(classes.values())), name, pos)
                elif len(classes) > 1:
                    scan.unresolved(f"class {name} defined in {len(classes)} files", pos)
                continue
            if _prev_nonspace(masked, pos) in ".)":
                if name in self.java_method and not _covered(resolved_spans, pos):
                    scan.unresolved(f"method call .{name}() receiver unknown", pos)
                continue
            self._java_same_file(scan, path, counts, name, pos, qualified=None)
        return scan.finish()

    def _java_same_file(self, scan, path, counts, name, pos, qualified) -> None:
        if counts.get(name) == 1:
            scan.call(path, name, pos)
        elif counts.get(name):
            scan.unresolved(f"overloaded {qualified + '.' + name if qualified else name}", pos)

    def _analyse_sql(self, path: str, source: str, area: dict) -> list[dict]:
        masked = _mask_sql(source)
        scan = _Scan(path, source, area)
        def_positions = set()
        for m in _SQL_DEF.finditer(masked):
            def_positions.add(m.start(1))
            scan.definition(_sql_name(m.group(1)), m.start(1))
        for m in _SQL_CALL.finditer(masked):
            name = _sql_name(m.group(1))
            pos = m.start(1)
            if pos in def_positions:
                continue
            candidate = self.sql_def.get(name, {})
            if len(candidate) == 1:
                scan.call(next(iter(candidate.values())), name, pos)
            else:
                scan.unresolved(f"CALL {name} not resolved in the snapshot", pos)
        call_spans = [m.span(1) for m in _SQL_CALL.finditer(masked)]
        for m in _SQL_IDENT_CALL.finditer(masked):
            name, pos = m.group(1).lower(), m.start(1)
            if pos in def_positions or _covered(call_spans, pos):
                continue
            candidate = self.sql_def.get(name, {})
            if len(candidate) == 1:
                scan.call(next(iter(candidate.values())), name, pos)
            elif len(candidate) > 1:
                scan.unresolved(f"routine {name} defined in {len(candidate)} files", pos)
        return scan.finish()


_JAVA_RESERVED = frozenset(
    "abstract assert boolean break byte case catch char class const continue default do double else "
    "enum extends final finally float for goto if implements import instanceof int interface long "
    "native new package private protected public return short static strictfp super switch "
    "synchronized this throw throws transient try void volatile while true false null var".split()
)
