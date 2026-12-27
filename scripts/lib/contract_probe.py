"""Small, single-snapshot checks for the isolated v6 observer. No imports of test modules."""

import ast
import datetime
import re
from types import FunctionType


def _parameters(node):
    args = node.args
    if args.vararg or args.kwarg or args.kwonlyargs or args.posonlyargs:
        return ()
    return tuple(a.arg for a in args.args)


def _bound(module, node, path):
    fn = vars(module).get(node.name)
    return (
        type(fn) is FunctionType
        and fn.__code__.co_filename == str(path)
        and fn.__code__.co_firstlineno == node.lineno
        and not node.decorator_list
        and not node.name.startswith("_")
    )


def _contracts(node):
    """Yield (basis, passing control, challenge, measurement, inferred)."""
    doc = " ".join((ast.get_docstring(node) or "").lower().split())
    params = _parameters(node)
    if re.search(r"\b(?:unless|except|does not|do not|never|without|formerly)\b", doc):
        return
    if len(params) == 1 and "string" in doc:
        if re.search(r"\b(?:result|output) is always (?:lowercased|lowercase)\b", doc):
            yield "documented always lowercased result", ("abc",), ("MiXeD",), "lower", False
        if "non-alphanumeric/." in doc and "replaced" in doc:
            yield "documented replacement excludes dots", ("ab",), ("a.b",), "dot", False
        if "ansi" in doc and re.search(r"\b(?:display|on-screen|visible) (?:length|width)\b", doc):
            yield "ANSI SGR has zero display width", ("abc",), ("\x1b[31mabc\x1b[0m",), "width", False
    if (
        len(params) == 2
        and params[1] in {"width", "length", "limit", "max_length"}
        and re.search(r"\b(?:trim|truncate) a string\b", doc)
        and "ansi" in doc
    ):
        yield "ASCII trim length bound", ("abc", 3), ("abcd", 2), "limit", True
    if (
        len(params) == 3
        and "iso week date" in doc
        and "53 weeks" in doc
        and all(p.endswith(s) for p, s in zip(params, ("year", "week", "day"), strict=True))
    ):
        end = datetime.date(2015, 12, 31)
        yield "documented ISO 53-week year (date.isocalendar)", (2015, 1, 1), tuple(end.isocalendar()), "iso", False
    if (
        len(params) != 3
        or params[1:] != ("encoding", "errors")
        or re.search(r"\b(?:only|fixed|ignore[ds]?|unsupported|always|except)\b", doc)
    ):
        return
    # Require a declared direction and direct returns of a codec method on this input.
    for method, output, sample in (("encode", "bytes", "é"), ("decode", "str", b"\xe9")):
        annotated = isinstance(node.returns, ast.Name) and node.returns.id == output
        if not annotated and not (node.returns is None and method + "d" in doc):
            continue
        calls = [r.value for r in ast.walk(node) if isinstance(r, ast.Return) and isinstance(r.value, ast.Call)]
        if calls and all(
            isinstance(c.func, ast.Attribute)
            and isinstance(c.func.value, ast.Name)
            and c.func.value.id == params[0]
            and c.func.attr == method
            for c in calls
        ):
            plain = "a" if method == "encode" else b"a"
            yield f"explicit encoding argument vs {method} codec", (plain, "ascii"), (sample, "latin-1"), method, True


def _measure(fn, args, kind):
    if kind == "iso":
        expected = datetime.date.fromisocalendar(*args).isoformat()
    elif kind in {"encode", "decode"}:
        expected = repr(getattr(args[0], kind)(args[1]))
    elif kind == "limit":
        expected = f"length <= {args[1]}"
    elif kind == "width":
        expected = "3"
    elif kind == "dot":
        expected = repr(args[0])
    else:
        expected = "no uppercase letters"
    try:
        value = fn(*args)
    except ValueError as exc:
        if kind not in {"encode", "decode", "iso"}:
            raise
        return False, expected, "raises " + type(exc).__name__
    if kind == "iso" and type(value) in (datetime.date, datetime.datetime):
        actual = value.isoformat()[:10]
    elif kind == "width" and type(value) is int:
        actual = str(value)
    elif kind in {"dot", "encode", "decode", "limit", "lower"} and type(value) in (str, bytes) and len(value) <= 80:
        actual = repr(value)
        if kind == "limit" and type(value) is str:
            return len(value) <= args[1], expected, f"{actual} (length {len(value)})"
        if kind == "lower" and type(value) is str:
            return value.lower() == value, expected, actual
        if kind in {"lower", "limit"}:
            raise TypeError
    else:
        raise TypeError
    return actual == expected, expected, actual


def _table(test, bindings):
    """Recognize a literal two-column table and an exact, side-effect-free assertion body."""
    params = _parameters(test)
    if len(params) != 2 or test.args.defaults or len(test.decorator_list) != 1 or not test.name.startswith("test_"):
        return
    mark = test.decorator_list[0]
    if not (
        isinstance(mark, ast.Call)
        and ast.unparse(mark.func) == "pytest.mark.parametrize"
        and len(mark.args) == 2
        and not mark.keywords
    ):
        return
    fields, rows = mark.args
    if not (
        isinstance(fields, ast.Constant)
        and type(fields.value) is str
        and tuple(x.strip() for x in fields.value.split(",")) == params
        and isinstance(rows, (ast.Tuple, ast.List))
        and 1 <= len(rows.elts) <= 32
    ):
        return
    x, y = params
    first = test.body[0]
    if isinstance(first, ast.Assert) and len(test.body) == 1 and isinstance(first.test, ast.Compare):
        call = first.test.left
        if ast.unparse(first) != f"assert {ast.unparse(call)} == {y}":
            return
        unpack = False
    elif (
        isinstance(first, ast.Assign)
        and len(first.targets) == 1
        and isinstance(first.targets[0], ast.Tuple)
        and len(first.targets[0].elts) == 2
        and all(isinstance(e, ast.Name) for e in first.targets[0].elts)
    ):
        a, b = (e.id for e in first.targets[0].elts)
        checks = [ast.unparse(t) for t in test.body[1:]]
        if len({a, b, x, y}) < 4 or checks not in (
            [f"assert {a} == {y}"],
            [f"assert {a} == {y}", f"assert {b} == {x}"],
        ):
            return
        call, unpack = first.value, True
    else:
        return
    if not isinstance(call, ast.Call) or ast.unparse(call) != f"{ast.unparse(call.func)}({x})":
        return
    name = bindings.get(ast.unparse(call.func))
    if name and all(
        isinstance(row, (ast.List, ast.Tuple))
        and len(row.elts) == 2
        and all(isinstance(e, ast.Constant) and type(e.value) is str and len(e.value) <= 100 for e in row.elts)
        for row in rows.elts
    ):
        for row in rows.elts:
            yield name, unpack, row.lineno, row.elts[0].value, row.elts[1].value


def _tables(path, module, functions):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256_000:
        return
    tree = ast.parse(path.read_bytes())
    bindings = {}
    imports = set()
    for stmt in tree.body:
        if isinstance(stmt, (ast.ImportFrom, ast.Import)):
            for item in stmt.names:
                if item.name == "*" or getattr(stmt, "level", 0):
                    return
                key = item.asname or item.name
                if key in imports:
                    return
                imports.add(key)
                if item.asname:
                    continue
                if isinstance(stmt, ast.ImportFrom):
                    if stmt.module == module and item.name in functions:
                        bindings[item.name] = item.name
                    if f"{stmt.module}.{item.name}" == module:
                        bindings.update({f"{item.name}.{fn}": fn for fn in functions})
        elif isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
            if stmt.name in imports or stmt.name.startswith(("setup_", "teardown_", "pytest_")):
                return
        elif isinstance(stmt, ast.Expr) and not isinstance(stmt.value, ast.Constant):
            return
        elif not isinstance(stmt, (ast.Assign, ast.Expr)):
            return
    if not any(
        isinstance(s, ast.Import) and any(a.name == "pytest" and not a.asname for a in s.names) for s in tree.body
    ) or any(
        isinstance(v, ast.Name) and isinstance(v.ctx, ast.Store) and v.id in imports | {"pytestmark"}
        for v in ast.walk(tree)
    ):
        return
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            yield from _table(stmt, bindings)


def _fields(cls, module, functions):
    """Follow a finite, literal regex choice into a single field assignment."""
    for branch in ast.walk(cls):
        if not isinstance(branch, ast.If) or not isinstance(branch.test, ast.NamedExpr):
            continue
        capture = branch.test
        search = capture.value
        if not (
            isinstance(search, ast.Call)
            and isinstance(search.func, ast.Attribute)
            and search.func.attr in {"match", "search", "fullmatch"}
        ):
            continue
        pattern = vars(module).get(ast.unparse(search.func.value))
        if type(pattern) is not re.Pattern or type(pattern.pattern) is not str or pattern.flags & re.IGNORECASE:
            continue
        for field, choices in re.findall(r"\(\?P<(\w+)>([\w|-]{1,120})\)", pattern.pattern):
            inputs = choices.split("|")
            if len(inputs) < 2 or not all(inputs):
                continue
            for stmt in branch.body:
                if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Call):
                    continue
                owner = ast.unparse(stmt.value.func)
                match = ast.unparse(capture.target)
                if owner in functions and ast.unparse(stmt) == f"self.{field} = {owner}({match}.group('{field}'))":
                    yield field, owner, inputs, stmt.lineno


def _consumers(scope, module):
    """Recognize parse_*(f'{obj.x}-{obj.y}-...') with one delimiter and no format conversions."""
    for call in ast.walk(scope):
        if not (
            isinstance(call, ast.Call)
            and len(call.args) == 1
            and isinstance(call.args[0], ast.JoinedStr)
            and not call.keywords
        ):
            continue
        parser = vars(module).get(ast.unparse(call.func))
        parts = call.args[0].values
        if type(parser) is not FunctionType or not parser.__name__.startswith("parse"):
            continue
        if not (3 <= len(parts) <= 11 and len(parts) % 2 and isinstance(parts[1], ast.Constant)):
            continue
        delim = parts[1].value
        if delim not in ("-", "_") or not all(isinstance(p, ast.Constant) and p.value == delim for p in parts[1::2]):
            continue
        fields = parts[::2]
        if all(
            isinstance(p, ast.FormattedValue)
            and not p.format_spec
            and p.conversion == -1
            and isinstance(p.value, ast.Attribute)
            and isinstance(p.value.value, ast.Name)
            for p in fields
        ):
            objects = {p.value.value.id for p in fields}
            if len(objects) == 1:
                yield objects.pop(), parser, delim, [p.value.attr for p in fields], call.lineno


def _parsers(tree, module, functions):
    producers = {c.name: list(_fields(c, module, functions)) for c in tree.body if isinstance(c, ast.ClassDef)}
    for scope in (s for s in tree.body if isinstance(s, ast.FunctionDef)):
        for obj, parser, delim, fields, line in _consumers(scope, module):
            for bind in ast.walk(scope):
                if not (
                    isinstance(bind, ast.Assign)
                    and isinstance(bind.value, ast.Call)
                    and ast.unparse(bind.targets[0]) == obj
                    and bind.lineno < line
                ):
                    continue
                for field, owner, inputs, origin in producers.get(ast.unparse(bind.value.func), ()):
                    if fields.count(field) == 1:
                        for item in inputs:
                            if delim in item:
                                yield owner, item, parser, fields, field, delim, origin, line


def probe(module, path, root, test, gaps):
    """Emit contradictions only. Discovery replays each in a new namespace before voting."""
    if path.stat().st_size > 512_000:
        gaps.append({"reason": "contract_source_too_large"})
        return
    tree = ast.parse(path.read_bytes())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and _bound(module, n, path)}
    prefix = ".".join(path.relative_to(root).with_suffix("").parts)

    def row(name, expr, expected, observed, inferred=False, **extra):
        return dict(
            name=name if inferred else prefix + "." + name,
            line=functions[name].lineno,
            expression=expr,
            expected=expected,
            observed=observed,
            edges=[],
            contract_probe=True,
            status="relation" if inferred else "defect",
            **extra,
        )

    if test:
        try:
            for index, (name, unpack, line, arg, expected) in enumerate(
                _tables(root / test, module.__name__, functions)
            ):
                if index >= 64:
                    gaps.append({"reason": "contract_table_budget"})
                    break
                value = vars(module)[name](arg)
                if unpack:
                    if type(value) is not tuple or len(value) != 2:
                        continue
                    value = value[0]
                if type(value) is str and len(value) <= 100 and value != expected:
                    expr = f"{name}({arg!r})" + ("[0]" if unpack else "")
                    yield row(
                        name,
                        f"{expr} [literal table {test}:{line}]",
                        repr(expected),
                        repr(value),
                        test=test,
                        test_line=line,
                        table_replay=True,
                    )
        except Exception:
            gaps.append({"reason": "contract_table_unavailable"})
        return
    remaining = 32
    for name, node in functions.items():
        fn = vars(module)[name]
        for basis, control, challenge, kind, inferred in _contracts(node):
            if not remaining:
                gaps.append({"reason": "contract_measurement_budget"})
                return
            remaining -= 1
            try:
                if not _measure(fn, control, kind)[0]:
                    gaps.append({"reason": "contract_control_failed", "name": name})
                    continue
                ok, expected, actual = _measure(fn, challenge, kind)
                if not ok:
                    args = ", ".join(map(repr, challenge))
                    yield row(name, f"{name}({args}) [{basis}]", expected, actual, inferred, relation_kind="contract")
            except Exception:
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
    for index, (name, arg, parser, fields, field, delim, producer, consumer) in enumerate(
        _parsers(tree, module, functions)
    ):
        if index >= 8:
            gaps.append({"reason": "contract_parser_budget"})
            break
        try:
            result = vars(module)[name](arg)
            if type(result) is not str or len(result) > 80 or delim not in result:
                continue
            # Synthetic siblings are fixed. Change only the delimiter inside the field.
            text = delim.join(result if f == field else "a" for f in fields)
            escaped = result.replace(delim, "_" if delim == "-" else "-")
            control = delim.join(escaped if f == field else "a" for f in fields)
            if not parser(control):
                continue
            try:
                parser(text)
            except ValueError:
                expr = f"{name}({arg!r}) -> {result!r} (accepted capture line {producer})"
                expected = f"fit {field} field of {parser.__name__} at line {consumer}"
                yield row(
                    name,
                    expr,
                    expected,
                    f"{parser.__name__}({text!r}) raises ValueError, "
                    f"{control!r} parses with the same synthetic siblings",
                    True,
                    relation_kind="caller",
                )
        except Exception:
            gaps.append({"reason": "contract_parser_unavailable", "name": name})
