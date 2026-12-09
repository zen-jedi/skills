"""Pure-AST static scanner for test assumptions (`#print axioms`, Python 3 stdlib only).

Scans Python files without importing or executing subject code and emits a canonical JSON
`assumption_footprint` listing occurrences of mocks, monkeypatching, skips, and xfails.
Results are strictly informational (factual inventory without blocking).
"""

from __future__ import annotations

import ast
import os
import warnings
from pathlib import Path
from typing import Any

from .git_ops import (
    EXIT_CLI_ERROR,
    LcbError,
    is_test_path,
    read_regular_file,
    realpath_in_repo,
    run_git,
    untracked_placeholder_test,
)

CATEGORIES = ("mock", "monkeypatch", "skip", "xfail")
_SKIP_DIRS = frozenset({".git", ".lcb", ".venv", "venv", "node_modules", "__pycache__", "dist"})
_BARE_MOCK_CONSTRUCTORS = frozenset({
    "MagicMock",
    "AsyncMock",
    "NonCallableMock",
    "NonCallableMagicMock",
    "PropertyMock",
})
_BARE_PATCH_ATTRS = frozenset({"object", "dict", "multiple", "stopall"})
_BARE_MOCK_MODULE_ATTRS = frozenset({
    "patch",
    "Mock",
    "MagicMock",
    "AsyncMock",
    "NonCallableMock",
    "NonCallableMagicMock",
    "PropertyMock",
    "create_autospec",
    "mock_open",
})
_UNITTEST_SKIP_NAMES = frozenset({"skip", "skipIf", "skipUnless", "SkipTest"})
_PYTEST_SKIP_NAMES = frozenset({"skip", "importorskip"})
_PYTEST_MARK_SKIP = frozenset({"skip", "skipif"})


def _attr_chain(node: ast.AST) -> tuple[str, list[str]] | None:
    """Return `(root_name, [attr, ...])` for a `Name` or nested `Attribute` chain rooted at a `Name`."""
    attrs: list[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        attrs.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        attrs.reverse()
        return cur.id, attrs
    return None


class _AssumptionScanner(ast.NodeVisitor):
    """Single-module pure-AST scanner collecting `(line, category, symbol)` assumptions."""

    def __init__(self) -> None:
        self.mock_modules: dict[str, str] = {}
        self.mock_symbols: dict[str, str] = {}
        self.unittest_modules: set[str] = set()
        self.pytest_modules: set[str] = set()
        self.pytest_mark_aliases: set[str] = set()
        self.skip_symbols: dict[str, str] = {}
        self.xfail_symbols: dict[str, str] = {}
        self.monkeypatch_symbols: dict[str, str] = {}
        self.local_defs: set[str] = set()
        self.shadowed: list[set[str]] = []
        self.found: set[tuple[int, str, str]] = set()

    def _is_shadowed(self, name: str) -> bool:
        return any(name in frame for frame in self.shadowed)

    def _record(self, line: int, category: str, symbol: str) -> None:
        self.found.add((line, category, symbol))

    def collect_bindings(self, tree: ast.Module) -> None:
        """Pass 1: record imports, aliases, and local definitions across the module."""
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.local_defs.add(node.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name
                    bound = alias.asname or name.split(".", 1)[0]
                    if name == "unittest.mock" or name.startswith("unittest.mock."):
                        self._record(node.lineno, "mock", name)
                        if alias.asname is not None:
                            if name == "unittest.mock":
                                self.mock_modules[alias.asname] = "unittest.mock"
                            else:
                                self.mock_symbols[alias.asname] = name
                        else:
                            self.unittest_modules.add("unittest")
                    elif name == "mock" or name.startswith("mock."):
                        self._record(node.lineno, "mock", name)
                        if name == "mock":
                            self.mock_modules[bound] = "mock"
                        elif alias.asname is not None:
                            self.mock_symbols[alias.asname] = name
                        else:
                            self.mock_modules["mock"] = "mock"
                    elif name == "unittest":
                        self.unittest_modules.add(bound)
                    elif name == "pytest":
                        self.pytest_modules.add(bound)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mod = node.module
                for alias in node.names:
                    name = alias.name
                    bound = alias.asname or name
                    if mod == "unittest" and name == "mock":
                        self._record(node.lineno, "mock", "unittest.mock")
                        self.mock_modules[bound] = "unittest.mock"
                    elif mod in ("unittest.mock", "mock"):
                        canonical = f"{mod}.{name}"
                        self._record(node.lineno, "mock", canonical)
                        if name != "*":
                            self.mock_symbols[bound] = canonical
                    elif mod == "unittest":
                        if name in _UNITTEST_SKIP_NAMES:
                            self.skip_symbols[bound] = f"unittest.{name}"
                        elif name == "expectedFailure":
                            self.xfail_symbols[bound] = "unittest.expectedFailure"
                    elif mod == "pytest":
                        if name == "mark":
                            self.pytest_mark_aliases.add(bound)
                        elif name in _PYTEST_SKIP_NAMES:
                            self.skip_symbols[bound] = f"pytest.{name}"
                        elif name == "xfail":
                            self.xfail_symbols[bound] = "pytest.xfail"
                        elif name == "MonkeyPatch":
                            self.monkeypatch_symbols[bound] = "pytest.MonkeyPatch"

    def _classify_chain(self, root_name: str, attrs: list[str]) -> tuple[str, str] | None:
        if root_name == "monkeypatch" and attrs:
            return "monkeypatch", "monkeypatch." + ".".join(attrs)
        if self._is_shadowed(root_name):
            return None
        if root_name in self.mock_modules and attrs:
            return "mock", f"{self.mock_modules[root_name]}." + ".".join(attrs)
        if root_name in self.unittest_modules and attrs:
            if attrs[0] == "mock":
                suffix = ".".join(attrs[1:])
                return "mock", f"unittest.mock.{suffix}" if suffix else "unittest.mock"
            if len(attrs) == 1 and attrs[0] in _UNITTEST_SKIP_NAMES:
                return "skip", f"unittest.{attrs[0]}"
            if attrs == ["expectedFailure"]:
                return "xfail", "unittest.expectedFailure"
        if root_name in self.mock_symbols:
            base = self.mock_symbols[root_name]
            return "mock", f"{base}.{'.'.join(attrs)}" if attrs else base
        if root_name in self.pytest_modules and attrs:
            if len(attrs) == 1 and attrs[0] in _PYTEST_SKIP_NAMES:
                return "skip", f"pytest.{attrs[0]}"
            if attrs == ["xfail"]:
                return "xfail", "pytest.xfail"
            if len(attrs) >= 2 and attrs[0] == "mark":
                if attrs[1] in _PYTEST_MARK_SKIP:
                    return "skip", f"pytest.mark.{attrs[1]}"
                if attrs[1] == "xfail":
                    return "xfail", "pytest.mark.xfail"
            if attrs[0] == "MonkeyPatch":
                return "monkeypatch", "pytest." + ".".join(attrs)
        if root_name in self.pytest_mark_aliases and attrs:
            if attrs[0] in _PYTEST_MARK_SKIP:
                return "skip", f"pytest.mark.{attrs[0]}"
            if attrs[0] == "xfail":
                return "xfail", "pytest.mark.xfail"
        if root_name in self.skip_symbols and not attrs:
            return "skip", self.skip_symbols[root_name]
        if root_name in self.xfail_symbols and not attrs:
            return "xfail", self.xfail_symbols[root_name]
        if root_name in self.monkeypatch_symbols:
            base = self.monkeypatch_symbols[root_name]
            return "monkeypatch", f"{base}.{'.'.join(attrs)}" if attrs else base
        if root_name not in self.local_defs:
            if not attrs and root_name in _BARE_MOCK_CONSTRUCTORS:
                return "mock", root_name
            if root_name == "patch" and attrs and attrs[0] in _BARE_PATCH_ATTRS:
                return "mock", "patch." + ".".join(attrs)
            if root_name == "mock" and attrs and attrs[0] in _BARE_MOCK_MODULE_ATTRS:
                return "mock", "mock." + ".".join(attrs)
            if root_name == "MonkeyPatch":
                return "monkeypatch", "MonkeyPatch" + (("." + ".".join(attrs)) if attrs else "")
            if not attrs and root_name == "SkipTest":
                return "skip", "SkipTest"
        return None

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for deco in node.decorator_list:
            self.visit(deco)
        all_args = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
        local_names: set[str] = set()
        for arg in all_args:
            if arg.arg == "monkeypatch":
                self._record(arg.lineno, "monkeypatch", "monkeypatch")
            else:
                local_names.add(arg.arg)
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if node.args.vararg is not None:
            local_names.add(node.args.vararg.arg)
            if node.args.vararg.annotation is not None:
                self.visit(node.args.vararg.annotation)
        if node.args.kwarg is not None:
            local_names.add(node.args.kwarg.arg)
            if node.args.kwarg.annotation is not None:
                self.visit(node.args.kwarg.annotation)
        for default in (*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)):
            self.visit(default)
        if node.returns is not None:
            self.visit(node.returns)
        self.shadowed.append(local_names)
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self.shadowed.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        all_args = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
        local_names = {a.arg for a in all_args if a.arg != "monkeypatch"}
        if node.args.vararg is not None:
            local_names.add(node.args.vararg.arg)
        if node.args.kwarg is not None:
            local_names.add(node.args.kwarg.arg)
        for default in (*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)):
            self.visit(default)
        self.shadowed.append(local_names)
        try:
            self.visit(node.body)
        finally:
            self.shadowed.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "skipTest":
            self._record(node.lineno, "skip", "skipTest")
            self.visit(node.func.value)
        else:
            self.visit(node.func)
        for arg in node.args:
            self.visit(arg)
        for kw in node.keywords:
            self.visit(kw.value)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        chain = _attr_chain(node)
        if chain is not None:
            hit = self._classify_chain(chain[0], chain[1])
            if hit is not None:
                self._record(node.lineno, hit[0], hit[1])
                return
        self.visit(node.value)

    def visit_Name(self, node: ast.Name) -> None:
        if not isinstance(node.ctx, ast.Load):
            return
        hit = self._classify_chain(node.id, [])
        if hit is not None:
            self._record(node.lineno, hit[0], hit[1])


def scan_source(source: bytes | str, rel_path: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Scan Python source text/bytes statically via AST and return `(occurrences, error_reason)`."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, MemoryError):
        return None, "syntax_error"
    except RecursionError:
        return None, "recursion_error"

    scanner = _AssumptionScanner()
    try:
        scanner.collect_bindings(tree)
        scanner.visit(tree)
    except RecursionError:
        return None, "recursion_error"

    occurrences = [
        {"path": rel_path, "line": line, "category": category, "symbol": symbol}
        for line, category, symbol in sorted(scanner.found)
    ]
    return occurrences, None


def _default_test_files(root: Path) -> list[str]:
    """Return sorted repo-relative Python test paths from tracked and non-ignored working-tree files."""
    tracked = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-z"], check=True).stdout
    untracked = run_git(
        root, ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"], check=True
    ).stdout
    is_placeholder = untracked_placeholder_test(root)
    candidates: set[str] = set()
    for rel in tracked.split("\0"):
        if rel:
            candidates.add(rel)
    for rel in untracked.split("\0"):
        if rel and not is_placeholder(rel):
            candidates.add(rel)
    out: list[str] = []
    for rel in sorted(candidates):
        parts = Path(rel).parts
        if any(part in _SKIP_DIRS for part in parts):
            continue
        if is_test_path(rel) and rel.endswith(".py"):
            out.append(rel)
    return out


def _has_symlink_component(resolved_root: Path, rel_path: str | Path) -> bool:
    """Return True if any path component beneath `resolved_root` is a symlink."""
    cur = resolved_root
    for part in Path(rel_path).parts:
        if part in ("", "."):
            continue
        cur = cur / part
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
    return False


def _resolve_targets(root: Path, paths: list[str] | None) -> tuple[list[str], list[dict[str, str]]]:
    """Resolve target files/directories inside `root`; returns `(py_rels, pre_not_scanned)`."""
    if not paths:
        return _default_test_files(root), []

    resolved_root = root.resolve()
    files: set[str] = set()
    not_scanned: list[dict[str, str]] = []
    for raw in paths:
        resolved = realpath_in_repo(resolved_root, raw)
        raw_path = Path(raw)
        rel_under_root: Path | None = None
        if raw_path.is_absolute():
            for prefix in (resolved_root, root):
                try:
                    rel_under_root = raw_path.relative_to(prefix)
                    break
                except ValueError:
                    pass
            candidate = (resolved_root / rel_under_root) if rel_under_root is not None else raw_path
        else:
            rel_under_root = raw_path
            candidate = resolved_root / raw_path

        is_symlink = candidate.is_symlink() or (
            rel_under_root is not None and _has_symlink_component(resolved_root, rel_under_root)
        )
        if not candidate.exists() and not is_symlink:
            raise LcbError(
                f"Assumption scan path does not exist: {raw}",
                EXIT_CLI_ERROR,
                code="missing_target",
                details={"target": raw},
            )
        if is_symlink:
            rel = (
                rel_under_root.as_posix()
                if rel_under_root is not None
                else resolved.relative_to(resolved_root).as_posix()
            )
            not_scanned.append({"path": rel, "reason": "symlink"})
            continue
        if resolved.is_dir():
            for dirpath, dirnames, filenames in os.walk(resolved, followlinks=False):
                cur_dir = Path(dirpath)
                kept_dirs: list[str] = []
                for d in sorted(dirnames):
                    if d in _SKIP_DIRS:
                        continue
                    sub = cur_dir / d
                    if sub.is_symlink():
                        not_scanned.append({"path": sub.relative_to(resolved_root).as_posix(), "reason": "symlink"})
                        continue
                    kept_dirs.append(d)
                dirnames[:] = kept_dirs
                for name in sorted(filenames):
                    if not name.endswith(".py"):
                        continue
                    child = cur_dir / name
                    rel = child.relative_to(resolved_root).as_posix()
                    if child.is_symlink():
                        not_scanned.append({"path": rel, "reason": "symlink"})
                    elif child.is_file():
                        files.add(rel)
                    else:
                        not_scanned.append({"path": rel, "reason": "not_regular_file"})
        elif resolved.is_file():
            rel = resolved.relative_to(resolved_root).as_posix()
            if rel.endswith(".py"):
                files.add(rel)
            else:
                not_scanned.append({"path": rel, "reason": "not_python"})
        else:
            rel = resolved.relative_to(resolved_root).as_posix()
            not_scanned.append({"path": rel, "reason": "not_regular_file"})
    return sorted(files), not_scanned


def scan_assumptions(root: Path, paths: list[str] | None = None) -> dict[str, Any]:
    """Scan Python test files (or explicit `paths`) under `root` and return canonical `assumption_footprint`."""
    resolved_root = root.resolve()
    py_rels, not_scanned = _resolve_targets(resolved_root, paths)
    scanned: list[str] = []
    occurrences: list[dict[str, Any]] = []
    counts = dict.fromkeys(CATEGORIES, 0)

    for rel in py_rels:
        if _has_symlink_component(resolved_root, rel):
            not_scanned.append({"path": rel, "reason": "symlink"})
            continue
        try:
            realpath_in_repo(resolved_root, rel)
        except LcbError:
            not_scanned.append({"path": rel, "reason": "path_escapes_repo"})
            continue
        try:
            raw = read_regular_file(resolved_root / rel)
        except OSError:
            not_scanned.append({"path": rel, "reason": "unreadable"})
            continue
        found, error = scan_source(raw, rel)
        if error is not None or found is None:
            not_scanned.append({"path": rel, "reason": error or "syntax_error"})
            continue
        scanned.append(rel)
        occurrences.extend(found)
        for item in found:
            counts[item["category"]] += 1

    occurrences.sort(key=lambda item: (item["path"], item["line"], item["category"], item["symbol"]))
    dedup_not_scanned = sorted({(item["path"], item["reason"]) for item in not_scanned})
    not_scanned = [{"path": path, "reason": reason} for path, reason in dedup_not_scanned]
    return {
        "schema_version": "1.0",
        "scanned_files": sorted(scanned),
        "not_scanned": not_scanned,
        "counts": counts,
        "total": len(occurrences),
        "occurrences": occurrences,
    }
