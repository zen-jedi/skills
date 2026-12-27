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


class FieldTrace:
    """Join a one-string field transformation to a failing unpack in the same test."""

    def __init__(self, path, tree):
        self.path = str(path)
        self.destinations = {}
        self.calls = {}
        self.reset()
        functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and not n.decorator_list}
        for stmt in ast.walk(tree):
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.Call):
                target, call = stmt.targets[0], stmt.value
                fn = functions.get(getattr(call.func, "id", None))
                if (
                    fn
                    and len(_parameters(fn)) == 1
                    and isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and not fn.name.startswith("_")
                ):
                    self.destinations[stmt.lineno, fn.name, fn.lineno] = target.value.id, target.attr
            if (
                isinstance(stmt, ast.Call)
                and isinstance(stmt.func, ast.Name)
                and len(stmt.args) == 1
                and isinstance(stmt.args[0], ast.JoinedStr)
                and not stmt.keywords
            ):
                self.calls.setdefault(stmt.lineno, []).append(stmt)

    def reset(self):
        self.outputs = []
        self.entered = {}

    def capture(self, frame, event, result):
        # Read the argument at entry, before the callee can rebind it.
        if event == "return":
            call = self.entered.pop(id(frame), None)
            if call and type(result) is str and len(result) <= 80:
                self.outputs.append((*call, result))
            return
        if event != "call" or len(self.outputs) + len(self.entered) >= 32:
            return
        caller, code = frame.f_back, frame.f_code
        if not caller or caller.f_code.co_filename != self.path or code.co_filename != self.path:
            return
        binding = self.destinations.get((caller.f_lineno, code.co_name, code.co_firstlineno))
        if not binding or code.co_qualname != code.co_name:
            return
        value = frame.f_locals.get(code.co_varnames[0])
        obj = caller.f_locals.get(binding[0])
        if obj is not None and type(value) is str and len(value) <= 80:
            self.entered[id(frame)] = obj, binding[1], value, code.co_name, code.co_firstlineno, caller.f_lineno

    def failure(self, frames, test, root):
        if len(self.outputs) >= 32 or len(frames) < 2 or str(frames[-2].path) != self.path:
            return
        parent, failure = frames[-2:]
        line = parent.lineno + 1
        calls = self.calls.get(line, ())
        source = root / str(failure.path)
        if len(calls) != 1 or not source.resolve().is_relative_to(root) or source.stat().st_size > 512_000:
            return
        call = calls[0]
        if call.func.id != failure.name:
            return
        parts = call.args[0].values
        if not (3 <= len(parts) <= 11 and len(parts) % 2 and isinstance(parts[1], ast.Constant)):
            return
        delim = parts[1].value
        if (
            type(delim) is not str
            or len(delim) != 1
            or not all(isinstance(p, ast.Constant) and p.value == delim for p in parts[1::2])
        ):
            return
        # Only a direct, exact field list with a matching fixed-width split contract.
        unpack = [
            n
            for n in ast.walk(ast.parse(source.read_bytes()))
            if isinstance(n, ast.Assign)
            and n.lineno == failure.lineno + 1
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Tuple)
        ]
        fields = parts[::2]
        if len(unpack) != 1 or len(unpack[0].targets[0].elts) != len(fields):
            return
        split = unpack[0].value
        if not (
            isinstance(split, ast.Call)
            and isinstance(split.func, ast.Attribute)
            and isinstance(split.func.value, ast.Name)
            and split.func.attr == "split"
            and len(split.args) == 1
            and isinstance(split.args[0], ast.Constant)
            and split.args[0].value == delim
            and not split.keywords
        ):
            return
        text = failure.frame.f_locals.get(split.func.value.id)
        if type(text) is not str or len(text) > 256 or len(text.split(delim)) <= len(fields):
            return
        values = []
        matches = []
        for part in fields:
            attr = getattr(part, "value", None)
            if not (
                isinstance(part, ast.FormattedValue)
                and part.conversion == -1
                and not part.format_spec
                and isinstance(attr, ast.Attribute)
                and isinstance(attr.value, ast.Name)
            ):
                return
            obj = parent.frame.f_locals.get(attr.value.id)
            state = object.__getattribute__(obj, "__dict__") if obj is not None else None
            if type(state) is not dict or type(state.get(attr.attr)) is not str:
                return
            value = state[attr.attr]
            if len(value) > 80:
                return
            values.append(value)
            owners = [entry for entry in self.outputs if entry[0] is obj and entry[1] == attr.attr]
            if len(owners) > 1:
                return
            for _, key, arg, name, start, origin, result in owners:
                if result is value and delim in result and delim not in arg:
                    matches.append((len(values) - 1, name, start, origin, arg, result, key))
        if len(matches) != 1 or delim.join(values) != text:
            return
        index, name, start, origin, arg, result, key = matches[0]
        values[index] = arg
        control = delim.join(values)
        if len(control.split(delim)) != len(fields):
            return
        return dict(
            name=name,
            line=start,
            status="relation",
            contract_probe=True,
            relation_kind="caller",
            edges=[],
            expression=f"pytest {test[:160]} failed. At line {origin}, {name}({arg!r}) -> {result!r} introduced "
            f"the separator {delim!r} into field {key}. At line {line}, {ast.unparse(call)[:180]}",
            expected=f"{source.name}:{failure.lineno + 1} unpacks split({delim!r}) into {len(fields)} fields",
            observed=f"{failure.name}({text!r}) raised ValueError with {len(text.split(delim))} fields. "
            f"Changing only {key} back to the input gives {control!r}, {len(fields)} fields. "
            "This control checks only the split, not the rest of the test.",
        )


def probe(module, path, root, test, gaps):
    """Replay challenges and retain matching literals only as peer corroboration."""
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
                if not ok or (not inferred and actual == expected):
                    args = ", ".join(map(repr, challenge))
                    doc = " ".join((ast.get_docstring(node) or "").split())
                    quote = f" Docstring: {doc!r}" if doc and len(doc) <= 300 else ""
                    evidence = row(
                        name, f"{name}({args}) [{basis}]{quote}", expected, actual, inferred,
                        relation_kind="contract", measurement=kind,
                    )
                    if quote and not inferred:
                        signature = ast.unparse(node.args), ast.unparse(node.returns) if node.returns else ""
                        original = ast.get_docstring(node, clean=False)
                        if len(original) <= 480 and sum(map(len, signature)) <= 256:
                            evidence["declaration"] = [name, *signature, original]
                    if ok:
                        if "declaration" not in evidence:
                            continue
                        # Internal corroboration only. A passing implementation
                        # is never itself a defect or automatically voted control.
                        evidence["status"] = "sample"
                    yield evidence
            except Exception:
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
