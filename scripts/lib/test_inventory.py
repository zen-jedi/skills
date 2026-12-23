"""Static pytest and unittest collection rules shared by scope checks and CI."""

from __future__ import annotations

import ast

from .junit import PYTEST_COLLECT_DEFAULTS, pytest_name_matches


def _is_fixture_def(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for deco in node.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
        if name == "fixture":
            return True
    return False


# Base classes pytest collects through `_pytest/unittest.py`, whatever `python_classes` says: the
# exact stdlib dotted paths only, so a module whose name merely starts with `unittest` never counts.
_UNITTEST_TESTCASE_PATHS = frozenset(
    {
        ("unittest", "TestCase"),
        ("unittest", "IsolatedAsyncioTestCase"),
        ("unittest", "case", "TestCase"),
        ("unittest", "async_case", "IsolatedAsyncioTestCase"),
    }
)


def _dotted_name(node: ast.expr) -> tuple[str, ...] | None:
    """Dotted name of an `ast.Attribute`/`ast.Name` chain (`unittest.TestCase`), else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return tuple(reversed(parts))
    return None


def _collection_disabled(body: list[ast.stmt]) -> bool:
    """True when the last `__test__` binding in a module or class body provably leaves it falsy.

    pytest reads the attribute after the body ran, so the last binding wins: a plain or annotated
    assignment of a falsy constant disables collection (a bare `__test__: bool` annotation sets no
    attribute), a later truthy constant or `del __test__` re-enables it, and a binding whose final
    value cannot be read statically (a non-constant assignment, or a star import / `from m import
    __test__` that may rebind it later) keeps the file checked instead of exempting it.
    """
    disabled = False
    for stmt in body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__test__" for t in stmt.targets
        ):
            value: ast.expr | None = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "__test__":
            value = stmt.value
        else:
            if isinstance(stmt, ast.Delete) and any(
                isinstance(t, ast.Name) and t.id == "__test__" for t in stmt.targets
            ):
                disabled = False  # the attribute is gone, so pytest's default (collect) applies
            elif isinstance(stmt, ast.ImportFrom) and any(
                a.name in ("*", "__test__") for a in stmt.names
            ):
                disabled = False  # may rebind `__test__`; whether it does cannot be read statically
            continue
        if value is not None:
            disabled = isinstance(value, ast.Constant) and not value.value
    return disabled


def _module_disables_collection(source: str) -> bool:
    """True when the module provably leaves `__test__` falsy (pytest then collects nothing from it)."""
    try:
        return _collection_disabled(ast.parse(source).body)
    except (SyntaxError, ValueError):
        return False


def _static_tests(
    source: str,
    classes: tuple[str, ...] = PYTEST_COLLECT_DEFAULTS["python_classes"],
    functions: tuple[str, ...] = PYTEST_COLLECT_DEFAULTS["python_functions"],
) -> set[tuple[tuple[str, ...], str]]:
    """`(classes, function)` of the tests pytest collects from a module, read without running it.

    Top-level functions matching `functions` (`python_functions`, default `test`) and such methods defined
    in classes matching `classes` (`python_classes`, default `Test`; nested too); fixtures are skipped.
    A class pytest provably does not collect is skipped like pytest skips it: one whose module or class
    body leaves `__test__` falsy (the last binding wins, plain or annotated), and one that defines
    `__init__`/`__new__` or inherits it from a same-module base (pytest's `hasinit`/`hasnew` find it).
    A class provably subclassing the stdlib `unittest.TestCase`/`IsolatedAsyncioTestCase` — an exact
    absolute import read in definition order (`unittest.TestCase`, `import unittest as u` + `u.TestCase`,
    `from unittest.case import TestCase [as T]`, or a same-module base so proven; never a module whose
    name merely starts with `unittest`, a relative import, an alias defined after the class or one
    rebound later, and a module alias is not the class) — is listed by unittest's `test` prefix,
    whatever `functions` says, whatever `python_classes` matches (pytest collects a unittest class
    under any name) and whatever its constructor, with nothing nested inside it collected (pytest's
    `UnitTestCase.collect` yields test functions only); a falsy `__test__` still disables it. Every
    other class keeps the listing it
    always had: its locally defined matching methods stay listed, because an imported or otherwise
    unreadable base is no proof that pytest skips the class. Tests pytest finds another way are not
    listed; a locked file with none listed still needs one executed test (`_locked_test_violations`):
    a `TestCase` not matching `classes`, inherited or assigned tests, `if`/`try` blocks, a
    `runTest`-only TestCase, and `__test__ = True` (nose) on a name `classes` does not match.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    if _collection_disabled(tree.body):
        return set()
    found: set[tuple[tuple[str, ...], str]] = set()
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    # What each local name holds, in definition order: a class's bases are read against the bindings
    # made before it, a later binding of a name replaces an earlier one, and a lookup takes the last
    # one. `("module", ("unittest",))` is an `import unittest [as u]`, `("attr", path)` a
    # `from a.b import c [as x]`, `("class", stmt)` a class defined in this module, and
    # `("unknown", None)` anything whose value cannot be read (an assignment, a function, a relative
    # or star import). Bindings made inside a body are dropped when it ends, so they never leak out.
    bindings: list[tuple[str, tuple]] = []
    # Each class's kind, by `id` of its `ast.ClassDef`, read once where the class is defined so a
    # subclass always sees the verdict its base's own definition point gives it.
    kinds: dict[int, str] = {}

    def bound(name: str) -> tuple | None:
        """The last binding made for `name`, innermost body first."""
        return next((value for bound_name, value in reversed(bindings) if bound_name == name), None)

    def class_kind(stmt: ast.ClassDef) -> str:
        """`testcase` (a provable stdlib `TestCase` subclass), `constructor` (provably skipped by
        pytest's `hasinit`/`hasnew`) or `plain` (no proof either way, so the class keeps its usual
        listing)."""
        kind = "plain"
        for base in stmt.bases:
            if isinstance(base, ast.Attribute):
                dotted = _dotted_name(base)
                holder = bound(dotted[0]) if dotted is not None else None
                if holder is not None and holder[0] == "module" and (*holder[1], *dotted[1:]) in _UNITTEST_TESTCASE_PATHS:
                    kind = "testcase"
            elif isinstance(base, ast.Name):
                holder = bound(base.id)
                if holder is not None:
                    if holder[0] == "attr" and holder[1] in _UNITTEST_TESTCASE_PATHS:
                        kind = "testcase"
                    elif holder[0] == "class":
                        sub = kinds.get(id(holder[1]))
                        if sub == "testcase" or (sub == "constructor" and kind == "plain"):
                            kind = sub
            # a subscripted base (`Base[int]`) or an unreadable name: no proof either way
        if kind == "plain" and any(
            isinstance(m, funcs) and m.name in ("__init__", "__new__") for m in stmt.body
        ):
            kind = "constructor"
        kinds[id(stmt)] = kind
        return kind

    def walk(body: list[ast.stmt], outer: tuple[str, ...]) -> None:
        floor = len(bindings)
        for stmt in body:
            if isinstance(stmt, funcs):
                bindings.append((stmt.name, ("unknown", None)))  # a def can shadow a TestCase alias
                if pytest_name_matches(stmt.name, functions) and not _is_fixture_def(stmt):
                    found.add((outer, stmt.name))
            elif isinstance(stmt, ast.ClassDef):
                kind = class_kind(stmt)
                disabled = _collection_disabled(stmt.body)
                # A provable stdlib TestCase is collected whatever `python_classes` says (pytest's
                # UnitTestCase collect ignores the pattern); only a disabled module/class stops it.
                if not disabled and kind == "testcase":
                    for m in stmt.body:
                        if isinstance(m, funcs) and m.name.startswith("test"):
                            found.add(((*outer, stmt.name), m.name))
                else:
                    skipped = disabled or not pytest_name_matches(stmt.name, classes)
                    if not skipped and kind != "constructor":
                        walk(stmt.body, (*outer, stmt.name))
                # The class name is bound only after its body ran, so a base of the same name (a
                # redefinition) still resolves to the older class, never to the class itself.
                bindings.append((stmt.name, ("class", stmt)))
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.asname:
                        bindings.append((alias.asname, ("module", tuple(alias.name.split(".")))))
                    else:
                        root = alias.name.split(".")[0]
                        bindings.append((root, ("module", (root,))))
            elif isinstance(stmt, ast.ImportFrom):
                # A relative import is not an absolute stdlib path and a star import binds nothing
                # readable, so whatever they bind stays unknown.
                mod = tuple(stmt.module.split(".")) if stmt.module and stmt.level == 0 else ()
                for alias in stmt.names:
                    if alias.name != "*":
                        value = ("attr", (*mod, alias.name)) if mod else ("unknown", None)
                        bindings.append((alias.asname or alias.name, value))
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        bindings.append((target.id, ("unknown", None)))
            elif isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None and isinstance(stmt.target, ast.Name):
                    bindings.append((stmt.target.id, ("unknown", None)))
            elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                bindings.append((stmt.target.id, ("unknown", None)))
            elif isinstance(stmt, ast.Delete):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        bindings.append((target.id, ("unknown", None)))
        del bindings[floor:]

    walk(tree.body, ())
    return found
