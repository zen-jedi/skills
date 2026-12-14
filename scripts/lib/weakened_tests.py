"""Compare the test functions of changed Python test files with their base copies (Python 3 stdlib only).

`audit_change` reads only the test files a change touches: each base copy from git, each new copy from the
working tree. Per test function it counts checks (assert statements, `assert*` calls, `pytest.raises`,
`pytest.warns`, `pytest.deprecated_call`), trivially true checks and skip/xfail markers, and reports
`weakened_test` when a test that existed at the base disappeared, lost a check, had a real check replaced by a
trivially true one, or gained a marker. guard.py and ci_guard.py call it; it imports neither.
"""

from __future__ import annotations

import ast
import operator
import unittest
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from .git_ops import EXIT_CLI_ERROR, EXIT_POLICY_FAIL, LcbError, is_test_path, read_regular_file, run_git

WEAKENED = "weakened_test"
RAISES_NAMES = frozenset({"raises", "warns", "deprecated_call"})
MARK_NAMES = frozenset({"skip", "skipif", "skipIf", "skipUnless", "xfail", "expectedFailure"})
_PYTEST_SKIP_CALLS = frozenset({"skip", "xfail", "importorskip"})
_ANY_SKIP_CALLS = frozenset({"skipTest", "SkipTest"})
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_CMP: dict[type, Callable[[Any, Any], Any]] = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}
_NO = (False, None)


@dataclass(frozen=True, eq=False)
class Facts:
    qualname: str
    node: ast.AST
    checks: int
    trivial: int
    skips: int

    @cached_property
    def body(self) -> str:
        """The body's fingerprint (`ast.dump` of its statements), computed only when a test needs pairing."""
        return "\n".join(ast.dump(s) for s in self.node.body)  # type: ignore[attr-defined]

    def counts(self) -> dict[str, int]:
        return {"checks": self.checks, "trivial": self.trivial, "skips": self.skips}


def _last_name(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _on_pytest(func: ast.AST) -> bool:
    """A bare name (`from pytest import raises`) or an attribute of the name `pytest`."""
    return isinstance(func, ast.Name) or (
        isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "pytest"
    )


def _constant(node: ast.AST) -> tuple[bool, Any]:
    """`(True, value)` when `node` is built only from literals, displays, `not`, unary `+`/`-`, `and`/`or`
    and comparisons (never a name, call or arithmetic, so nothing is run)."""
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        parts = [_constant(e) for e in node.elts]
        if not all(ok for ok, _ in parts):
            return _NO
        values = [v for _, v in parts]
        try:
            return True, (tuple(values) if isinstance(node, ast.Tuple) else set(values) if isinstance(node, ast.Set)
                          else values)
        except TypeError:
            return _NO
    if isinstance(node, ast.Dict):
        if any(k is None for k in node.keys):
            return _NO
        keys = [_constant(k) for k in node.keys if k is not None]
        values = [_constant(v) for v in node.values]
        if not all(ok for ok, _ in keys + values):
            return _NO
        try:
            return True, dict(zip([k for _, k in keys], [v for _, v in values], strict=True))
        except TypeError:
            return _NO
    if isinstance(node, ast.UnaryOp):
        ok, value = _constant(node.operand)
        if not ok:
            return _NO
        if isinstance(node.op, ast.Not):
            return True, not value
        if isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(value, (int, float, complex)):
            return True, (-value if isinstance(node.op, ast.USub) else +value)
        return _NO
    if isinstance(node, ast.BoolOp):
        parts = [_constant(v) for v in node.values]
        if not all(ok for ok, _ in parts):
            return _NO
        result = parts[0][1]
        for _, value in parts[1:]:
            if (isinstance(node.op, ast.And) and not result) or (isinstance(node.op, ast.Or) and result):
                break
            result = value
        return True, result
    if isinstance(node, ast.Compare):
        ok, left = _constant(node.left)
        if not ok:
            return _NO
        for op, right_node in zip(node.ops, node.comparators, strict=True):
            ok, right = _constant(right_node)
            if not ok:
                return _NO
            try:
                if not _CMP[type(op)](left, right):
                    return True, False
            except TypeError:
                return _NO
            left = right
        return True, True
    return _NO


def _same_name(a: ast.AST, b: ast.AST) -> bool:
    """One bare name on both sides: `x is x` cannot be false. `x == x` can (a float NaN), and an attribute or
    subscript can give a new object each time (a property), so neither counts."""
    return isinstance(a, ast.Name) and isinstance(b, ast.Name) and a.id == b.id


def _non_empty_display(expr: ast.AST) -> bool:
    """A tuple/list/set display with an element and no `*x`, or a dict display with a key and no `**x`."""
    if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
        return bool(expr.elts) and not any(isinstance(e, ast.Starred) for e in expr.elts)
    return isinstance(expr, ast.Dict) and bool(expr.keys) and all(k is not None for k in expr.keys)


def trivially_true(expr: ast.AST) -> bool:
    """Certainly true whatever runs: a non-empty display without unpacking, a constant expression that is
    truthy, or `x is x` with the same bare name on both sides."""
    if _non_empty_display(expr):
        return True
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.Is):
        if _same_name(expr.left, expr.comparators[0]):
            return True
    ok, value = _constant(expr)
    try:
        return ok and bool(value)
    except Exception:  # noqa: BLE001 - a literal whose truth value raises is not trivially true
        return False


# unittest's own assertion methods that the audit judges by name. A call counts as trivially true only on
# `self`, in a class whose bases are all unittest's own `TestCase`/`IsolatedAsyncioTestCase` and when nothing in
# the file redefines the method; with exactly one (`ONE_ARG_METHODS`) or two (the rest) positional arguments and
# no keyword but `msg`. The equality methods and `assertIs` are judged by running the stock method on literal
# arguments (`_stock_passes`), so each follows its own semantics (`assertCountEqual([1, 2], [2, 1])` passes,
# `assertListEqual(4, 4)` does not).
EQUALITY_METHODS = (
    "assertEqual", "assertEquals", "assertAlmostEqual", "assertAlmostEquals", "assertCountEqual",
    "assertSequenceEqual", "assertListEqual", "assertTupleEqual", "assertSetEqual", "assertDictEqual",
    "assertMultiLineEqual",
)
ONE_ARG_METHODS = ("assertTrue", "assert_", "assertFalse")
STOCK_METHODS = frozenset({*ONE_ARG_METHODS, "assertIs", *EQUALITY_METHODS})
STOCK_BASES = frozenset({"TestCase", "IsolatedAsyncioTestCase"})
# Aliases that Python 3.12 removed from unittest; judged as the method they named.
_ALIASES = {"assertEquals": "assertEqual", "assertAlmostEquals": "assertAlmostEqual", "assert_": "assertTrue"}
# Calling one of these on any object in the file changes what `assertEqual` does for some type.
_REDEFINES_EQUAL = "addTypeEqualityFunc"
# Stock unittest methods that dispatch to a delegate on `self`: overriding a delegate changes what its callers do.
_DELEGATE_CALLERS: dict[str, tuple[str, ...]] = {
    "assertSequenceEqual": ("assertListEqual", "assertTupleEqual", "assertEqual", "assertEquals"),
    "assertListEqual": ("assertEqual", "assertEquals"),
    "assertTupleEqual": ("assertEqual", "assertEquals"),
    "assertSetEqual": ("assertEqual", "assertEquals"),
    "assertDictEqual": ("assertEqual", "assertEquals"),
    "assertMultiLineEqual": ("assertEqual", "assertEquals"),
    # `assertEqual`/`assertEquals` fall back to `_baseAssertEqual` for a type without its own equality
    # function (a passing call dispatches to it). `assertMultiLineEqual` is deliberately absent: CPython
    # calls `_baseAssertEqual` there only when `first != second`, never on a passing call.
    "_baseAssertEqual": ("assertEqual", "assertEquals"),
    # `assertDictEqual`/`assertMultiLineEqual` type-check their arguments with `assertIsInstance` on every
    # call, and `assertEqual`/`assertEquals` dispatch to those for dicts/strings; `assertSequenceEqual`
    # checks a `seq_type` argument with the builtin `isinstance` only (never a stock method).
    "assertIsInstance": ("assertDictEqual", "assertMultiLineEqual", "assertEqual", "assertEquals"),
    # `fail` is deliberately not a delegate here: no stock assert calls `self.fail` on a passing path
    # (`assertTrue`/`assertFalse`/`assertAlmostEqual`/`_baseAssertEqual` raise `failureException` directly,
    # the others call `fail` only when the check fails), so overriding or rebinding `fail` cannot make a
    # trivially passing call fail, and mapping it would let a mere `fail = None` hide a weakening.
}


def _literal(node: ast.AST) -> tuple[bool, Any]:
    """`(True, value)` for a literal (`ast.literal_eval`), without `set()`: a call or name may be rebound."""
    if any(isinstance(n, (ast.Call, ast.Name)) for n in ast.walk(node)):
        return _NO
    try:
        return True, ast.literal_eval(node)
    except Exception:  # noqa: BLE001 - not a literal (or one too deep to build)
        return _NO


def _stock_passes(name: str, a: ast.AST, b: ast.AST) -> bool:
    """True when unittest's own method passes on the two literal arguments. Only literals are built and only
    the standard library's method runs, on a plain `TestCase`: no code of the project is imported or called."""
    ok_a, value_a = _literal(a)
    ok_b, value_b = _literal(b)
    if not (ok_a and ok_b):
        return False
    try:
        getattr(unittest.TestCase(), _ALIASES.get(name, name))(value_a, value_b)
    except Exception:  # noqa: BLE001 - a failure (or a TypeError for the wrong kind of value) is a real check
        return False
    return True


def _trivial_call(call: ast.Call, name: str, judged: frozenset[str]) -> bool:
    """Only unittest's own methods (`judged`: empty outside a stock TestCase) on `self`, with their basic
    signature: any other receiver, method or argument has semantics this audit cannot know."""
    func = call.func
    if name not in judged:
        return False
    if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self"):
        return False
    if any(kw.arg != "msg" for kw in call.keywords) or any(isinstance(a, ast.Starred) for a in call.args):
        return False
    args = call.args
    if len(args) != (1 if name in ONE_ARG_METHODS else 2):
        return False
    if name in ("assertTrue", "assert_"):
        return trivially_true(args[0])
    if name == "assertFalse":
        ok, value = _constant(args[0])
        return ok and not value
    if name == "assertIs" and _same_name(args[0], args[1]):
        return True
    return _stock_passes(name, args[0], args[1])


def _checks(func: ast.AST, judged: frozenset[str]) -> tuple[int, int]:
    """`(checks, trivially true checks)` anywhere inside the function's body."""
    checks = trivial = 0
    for stmt in func.body:  # type: ignore[attr-defined]
        for node in ast.walk(stmt):
            if isinstance(node, ast.Assert):
                checks += 1
                trivial += trivially_true(node.test)
            elif isinstance(node, ast.Call):
                name = _last_name(node)
                if name.startswith("assert"):
                    checks += 1
                    trivial += _trivial_call(node, name, judged)
                elif name in RAISES_NAMES and _on_pytest(node.func):
                    checks += 1
    return checks, trivial


def _file_names(tree: ast.Module) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """`(modules, classes, redefined)`, from one walk of the file.

    `modules` and `classes` are the names bound to the `unittest` module and to its `TestCase` or
    `IsolatedAsyncioTestCase` by top-level imports only, and bound nowhere else in the file; a star import leaves
    none (it may rebind either). `redefined` holds the method names the file may redefine: any `def` of that
    name, an assignment to a name or attribute of it, an import bound to it, `setattr(..., "<name>", ...)`,
    `assertEqual`/`assertEquals` when `addTypeEqualityFunc` appears, and the stock callers (`_DELEGATE_CALLERS`)
    of any redefined delegate.
    """
    stock: dict[str, set[str]] = {}
    other: set[str] = set()
    redefined: set[str] = set()
    star = False
    top = set(map(id, tree.body))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    star = True
                    continue
                bound = alias.asname or alias.name.split(".")[0]
                redefined.add(bound)
                kind = ""
                if id(node) in top and isinstance(node, ast.Import):
                    if alias.name == "unittest" or (alias.asname is None and alias.name.startswith("unittest.")):
                        kind = "module"
                elif id(node) in top and node.module == "unittest" and not node.level and alias.name in STOCK_BASES:
                    kind = "class"
                if kind:
                    stock.setdefault(bound, set()).add(kind)
                else:
                    other.add(bound)
        elif isinstance(node, ast.Name):
            if not isinstance(node.ctx, ast.Load):
                other.add(node.id)
                redefined.add(node.id)
            elif node.id == _REDEFINES_EQUAL:
                redefined.update(("assertEqual", "assertEquals"))
        elif isinstance(node, ast.Attribute):
            if not isinstance(node.ctx, ast.Load):
                redefined.add(node.attr)
            elif node.attr == _REDEFINES_EQUAL:
                redefined.update(("assertEqual", "assertEquals"))
        elif isinstance(node, (*_FUNCS, ast.ClassDef)):
            other.add(node.name)
            redefined.add(node.name)
        elif isinstance(node, ast.arg):
            other.add(node.arg)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            other.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            other.add(node.rest)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
            if len(node.args) >= 2:
                ok, value = _constant(node.args[1])
                if ok and isinstance(value, str):
                    redefined.add(value)

    for delegate, callers in _DELEGATE_CALLERS.items():
        if delegate in redefined:
            redefined.update(callers)

    def only(kind: str) -> frozenset[str]:
        if star:
            return frozenset()
        return frozenset(n for n, kinds in stock.items() if kinds == {kind} and n not in other)

    return only("module"), only("class"), frozenset(redefined)


def _stock_class(cls: ast.ClassDef, modules: frozenset[str], classes: frozenset[str]) -> bool:
    """Every base is unittest's own TestCase or IsolatedAsyncioTestCase, and there is no metaclass keyword."""
    if not cls.bases or cls.keywords:
        return False
    for base in cls.bases:
        if isinstance(base, ast.Name) and base.id in classes:
            continue
        if (isinstance(base, ast.Attribute) and base.attr in STOCK_BASES and isinstance(base.value, ast.Name)
                and base.value.id in modules):
            continue
        return False
    return True


def _walk_scope(nodes: Iterable[ast.AST]) -> Iterable[ast.AST]:
    """Every node below `nodes` without entering a nested function, class or lambda."""
    stack = [node for node in nodes if not isinstance(node, _SCOPES)]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(child for child in ast.iter_child_nodes(node) if not isinstance(child, _SCOPES))


def _skip_calls(nodes: Iterable[ast.AST]) -> int:
    count = 0
    for node in nodes:
        if isinstance(node, ast.Call):
            name = _last_name(node)
            if name in _ANY_SKIP_CALLS or (name in _PYTEST_SKIP_CALLS and _on_pytest(node.func)):
                count += 1
        elif isinstance(node, ast.Raise) and node.exc is not None and not isinstance(node.exc, ast.Call):
            count += _last_name(node.exc) == "SkipTest"
    return count


def _mark_names(nodes: Iterable[ast.AST]) -> int:
    return sum(
        1
        for top in nodes
        for node in ast.walk(top)
        if isinstance(node, (ast.Name, ast.Attribute)) and _last_name(node) in MARK_NAMES
    )


def _pytestmark(body: list[ast.stmt]) -> int:
    count = 0
    for stmt in body:
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(
            stmt, (ast.AnnAssign, ast.AugAssign)) else []
        if stmt_value := getattr(stmt, "value", None):
            if any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets):
                count += _mark_names([stmt_value])
    return count


def _is_fixture(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(_last_name(deco) == "fixture" for deco in func.decorator_list)


def collect_tests(source: bytes | str) -> dict[str, Facts] | None:
    """The test functions of a module by qualname (`name`, `Class.name`), or None when it does not parse.

    A test function is a function whose name starts with `test`, at the top level or in a class body (nested
    classes too), that is not a fixture. A later definition of the same name replaces an earlier one, as at
    import. Skips count the module's markers (`pytestmark`, skip calls outside functions and classes), each
    enclosing class's (decorators, `pytestmark`) and the function's own (decorators, skip calls in its body).
    A RecursionError, from parsing or from the walk, is raised rather than read as a file that does not parse.
    """
    try:
        with warnings.catch_warnings():  # a SyntaxWarning is no failure, whatever `-W` or PYTHONWARNINGS says
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, MemoryError):  # MemoryError: the parser's own stack limit, which compile() shares
        return None
    # RecursionError (turning the tree into Python objects, which compile() skips) propagates: audit_change fails closed
    found: dict[str, Facts] = {}
    module_skips = _pytestmark(tree.body) + _skip_calls(_walk_scope(tree.body))
    names: list[tuple[frozenset[str], frozenset[str], frozenset[str]]] = []

    def stock_methods(cls: ast.ClassDef) -> frozenset[str]:
        """The stock methods judged by name in `cls`'s tests; the file is walked once, at the first class with
        bases."""
        if not cls.bases or cls.keywords:
            return frozenset()
        if not names:
            names.append(_file_names(tree))
        modules, classes, redefined = names[0]
        return STOCK_METHODS - redefined if _stock_class(cls, modules, classes) else frozenset()

    def walk(body: list[ast.stmt], prefix: str, inherited: int, judged: frozenset[str]) -> None:
        for stmt in body:
            if isinstance(stmt, _FUNCS) and stmt.name.startswith("test") and not _is_fixture(stmt):
                checks, trivial = _checks(stmt, judged)
                own = _mark_names(stmt.decorator_list) + _skip_calls(_walk_scope(stmt.body))
                found[prefix + stmt.name] = Facts(
                    prefix + stmt.name,
                    stmt,
                    checks,
                    trivial,
                    inherited + own,
                )
            elif isinstance(stmt, ast.ClassDef):
                marks = _mark_names(stmt.decorator_list) + _pytestmark(stmt.body)
                walk(stmt.body, f"{prefix}{stmt.name}.", inherited + marks, stock_methods(stmt))

    walk(tree.body, "", module_skips, frozenset())
    return found


@dataclass
class Audit:
    violations: list[dict[str, Any]]
    summary: dict[str, Any]


def _message(rel: str, name: str, change: str, before: Facts, after: Facts | None) -> str:
    where = f"'{rel}::{name}'"
    if change == "deleted" or after is None:
        what = "was deleted"
    elif change == "fewer_checks":
        what = f"has fewer checks ({before.checks} -> {after.checks})"
    elif change == "trivial_check":
        what = (f"has a trivially true check in place of a real one (real checks "
                f"{before.checks - before.trivial} -> {after.checks - after.trivial})")
    else:
        what = f"gained a skip or xfail marker ({before.skips} -> {after.skips})"
    return (f"Test {where} {what} since the base. Next: restore the test from the base commit, or keep it at least "
            "as strong; a test that must go needs a human.")


def _short(qualname: str) -> str:
    return qualname.rsplit(".", 1)[-1]


def compare(
    before: dict[str, dict[str, Facts]], after: dict[str, dict[str, Facts]]
) -> list[dict[str, Any]]:
    """Violations for every base test (`before[path][qualname]`) that `after` lost or weakened.

    A base test pairs with the test of the same qualname in the same file. Otherwise, with a test that is new
    in the change (not paired), in this order: same file and same body; same file and same function name;
    another changed file and same function name; another changed file and same body. Files and tests are
    taken in path and source order. A base test with no pair was deleted. Violations come in base path and
    source order.
    """
    taken: set[tuple[str, str]] = set()
    pairs: list[tuple[str, Facts, str | None, Facts | None]] = []
    leftover: list[tuple[str, Facts]] = []
    for rel in sorted(before):
        for name, facts in before[rel].items():
            if name in after.get(rel, {}):
                taken.add((rel, name))
                pairs.append((rel, facts, rel, after[rel][name]))
            else:
                leftover.append((rel, facts))
    for rel, facts in leftover:
        free = [(r, f) for r in sorted(after) for f in after[r].values() if (r, f.qualname) not in taken]
        name = _short(facts.qualname)
        ranked = [
            (r, f) for rule in range(4) for r, f in free
            if (r == rel) == (rule < 2) and (f.body == facts.body if rule in (0, 3) else _short(f.qualname) == name)
        ]
        if ranked:
            taken.add((ranked[0][0], ranked[0][1].qualname))
            pairs.append((rel, facts, ranked[0][0], ranked[0][1]))
        else:
            pairs.append((rel, facts, None, None))

    order = {(rel, name): i for rel in before for i, name in enumerate(before[rel])}
    pairs.sort(key=lambda pair: (pair[0], order[(pair[0], pair[1].qualname)]))
    violations: list[dict[str, Any]] = []
    for rel, old, new_rel, new in pairs:
        changes: list[str] = []
        if new is None:
            changes.append("deleted")
        else:
            if new.checks < old.checks:
                changes.append("fewer_checks")
            elif new.checks - new.trivial < old.checks - old.trivial:
                changes.append("trivial_check")
            if new.skips > old.skips:
                changes.append("skip_added")
        same = new is None or (new_rel == rel and new.qualname == old.qualname)
        now_at = None if same or new is None else {"path": new_rel, "function": new.qualname}
        for change in changes:
            violations.append({
                "code": WEAKENED,
                "message": _message(rel, old.qualname, change, old, new),
                "path": rel,
                "function": old.qualname,
                "change": change,
                "now_at": now_at,
                "before": old.counts(),
                "after": None if new is None else new.counts(),
            })
    return violations


SNAPSHOTS = ("working_tree", "index", "head", "head_and_tracked_edits")


def _regular_blobs(root: Path, where: str, paths: list[str]) -> dict[str, str]:
    """`{path: blob id}` of the regular files (mode 100644/100755) at `paths` in commit `where`, or in the index
    (stage 0) when `where` is `:`. A path that is missing, a symlink, a submodule or unmerged has none."""
    if not paths:
        return {}
    pre = ["--literal-pathspecs", "-c", "core.quotePath=false"]
    if where == ":":
        res = run_git(root, [*pre, "ls-files", "-s", "-z", "--", *paths])
    else:
        res = run_git(root, [*pre, "ls-tree", "-z", "--full-tree", where, "--", *paths])
    if res.returncode != 0:
        raise LcbError(f"git failed while listing test files: {res.stderr.strip()}", EXIT_CLI_ERROR,
                       code="git_error", details={"where": where})
    blobs: dict[str, str] = {}
    for record in res.stdout.split("\0"):
        meta, sep, rel = record.partition("\t")
        fields = meta.split()
        if not sep or len(fields) != 3:
            continue
        mode, sha = fields[0], fields[1] if where == ":" else fields[2]
        if mode in ("100644", "100755") and (where != ":" or fields[2] == "0"):
            blobs[rel] = sha
    return blobs


def _read_blobs(root: Path, shas: Iterable[str]) -> dict[str, bytes]:
    """Contents of the blobs, read with one `git cat-file --batch`."""
    wanted = sorted(set(shas))
    if not wanted:
        return {}
    res = run_git(root, ["cat-file", "--batch"], stdin="".join(f"{sha}\n" for sha in wanted), binary_output=True)
    if res.returncode != 0:
        raise LcbError("git cat-file --batch failed", EXIT_CLI_ERROR, code="git_error")
    out: dict[str, bytes] = {}
    data, pos = res.stdout, 0
    for sha in wanted:
        end = data.index(b"\n", pos)
        header = data[pos:end].split()
        if len(header) != 3 or header[1] != b"blob":
            raise LcbError(f"git cat-file --batch did not return blob {sha}", EXIT_CLI_ERROR, code="git_error")
        size = int(header[2])
        out[sha] = data[end + 1:end + 1 + size]
        pos = end + 1 + size + 1
    return out


def _sources(root: Path, where: str, paths: list[str]) -> dict[str, bytes]:
    blobs = _regular_blobs(root, where, paths)
    contents = _read_blobs(root, blobs.values())
    return {rel: contents[sha] for rel, sha in blobs.items()}


def _working_tree(root: Path, paths: list[str]) -> dict[str, bytes]:
    """The working-tree copy of each path that is a regular file with one link."""
    found: dict[str, bytes] = {}
    for rel in paths:
        try:
            found[rel] = read_regular_file(root / rel)
        except OSError:
            continue
    return found


def _audit(
    paths: list[str], old_sources: dict[str, bytes], new_sources: dict[str, bytes]
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, str]]]:
    before: dict[str, dict[str, Facts]] = {}
    after: dict[str, dict[str, Facts]] = {}
    checked: list[str] = []
    not_checked: list[dict[str, str]] = []
    for rel in paths:
        new = collect_tests(new_sources[rel]) if rel in new_sources else {}
        old = collect_tests(old_sources[rel]) if rel in old_sources else {}
        if old is None or new is None:  # either copy: not compared, and not a place a test moved to
            not_checked.append({"path": rel, "reason": "syntax_error"})
            continue
        after[rel] = new
        if rel in old_sources:
            before[rel] = old
            checked.append(rel)
    return compare(before, after), checked, not_checked


def _weakening_rank(violation: dict[str, Any]) -> tuple[int, int, int]:
    """Higher rank means a stronger weakening for the same `(path, function, change)` across views."""
    after = violation["after"]
    if after is None:
        return (1, 0, 0)
    before = violation["before"]
    change = violation["change"]
    if change == "fewer_checks":
        return (before["checks"] - after["checks"], after["trivial"], after["skips"])
    if change == "trivial_check":
        before_real = before["checks"] - before["trivial"]
        after_real = after["checks"] - after["trivial"]
        return (before_real - after_real, after["trivial"], after["skips"])
    if change == "skip_added":
        return (after["skips"] - before["skips"], -after["checks"], after["trivial"])
    return (0, 0, 0)


def audit_change(
    root: Path,
    base: str,
    changed: Iterable[str],
    *,
    skip: Callable[[str], bool],
    snapshot: str = "working_tree",
    tracked_edits: Callable[[], Iterable[str]] = tuple,
) -> Audit:
    """Audit the changed test files (`is_test_path`) against commit `base`; `skip` names files left out
    (locked tests, already pinned). A `.py` file is compared when it is a regular file at the base; one new in
    the change only offers tests a base test may have moved to. The new copy comes from `snapshot`: the working
    tree, the index, or `HEAD`; `head_and_tracked_edits` compares `HEAD` and, when `tracked_edits()` (called only
    then, and only with a test path to read) holds a test path, also `HEAD` with those paths read from the
    working tree, and reports a weakening in either. A path the snapshot has no regular file for has no tests.
    Other test files, and Python files whose base or new copy does not parse, are listed in `not_checked`. A
    copy that nests too deeply for this process to turn into a tree or walk (a RecursionError, which compile()
    may not share) raises `test_audit_failed` (exit 3) rather than pass unread."""
    if snapshot not in SNAPSHOTS:
        raise ValueError(snapshot)
    not_checked: list[dict[str, str]] = []
    paths: list[str] = []
    for rel in sorted(set(changed)):
        if not is_test_path(rel) or skip(rel):
            continue
        if rel.endswith(".py"):
            paths.append(rel)
        else:
            not_checked.append({"path": rel, "reason": "not_python"})
    old_sources = _sources(root, base, paths)
    if snapshot == "working_tree":
        views = [_working_tree(root, paths)]
    elif snapshot == "index":
        views = [_sources(root, ":", paths)]
    else:
        views = [_sources(root, "HEAD", paths)]
        edits = set(tracked_edits()) if snapshot == "head_and_tracked_edits" and paths else set()
        edited = [p for p in paths if p in edits]
        if edited:
            views.append({k: v for k, v in views[0].items() if k not in edited} | _working_tree(root, edited))
    violations: list[dict[str, Any]] = []
    by_key: dict[tuple[str, str, str], int] = {}
    checked: set[str] = set()
    try:
        for view in views:
            found, seen, unusable = _audit(paths, old_sources, view)
            for item in found:
                key = (item["path"], item["function"], item["change"])
                if key not in by_key:
                    by_key[key] = len(violations)
                    violations.append(item)
                elif _weakening_rank(item) > _weakening_rank(violations[by_key[key]]):
                    violations[by_key[key]] = item
            checked.update(seen)
            not_checked += [item for item in unusable if item not in not_checked]
    except RecursionError as exc:  # a copy nests deeper than this process parses into a tree or walks: fail closed
        raise LcbError("A changed test file nests too deeply for guard to compare its tests with the base",
                       EXIT_POLICY_FAIL, code="test_audit_failed", details={"base": base}) from exc
    not_checked.sort(key=lambda item: item["path"])
    summary = {"base": base, "snapshot": snapshot, "checked": sorted(checked), "not_checked": not_checked}
    return Audit(violations, summary)
