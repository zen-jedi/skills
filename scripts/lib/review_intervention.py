"""Counterfactual check for direct Python delegations. Run only inside the snapshot namespace."""

import ast
import contextlib
import doctest
import importlib
import inspect
import io
import itertools
import json
import math
import resource
import sys
from pathlib import Path
from types import FunctionType

ROOT = Path("/snapshot")


def _scalar(value):
    if type(value) not in (bool, int, str, float, type(None)) or len(repr(value)) > 128:
        raise ValueError("unsupported witness")
    if type(value) is float and not math.isfinite(value):
        raise ValueError("non-finite witness")
    return value


def _contract(row):
    """Require an executable literal oracle. No parsing the model's text or pytest diagnostics."""
    constructor = None
    if row.get("test"):
        (statement,) = ast.parse(row["expected"]).body
        if not isinstance(statement, ast.Assert):
            raise ValueError
        test = statement.test
        if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
            raise ValueError
        call, result = test.left, test.comparators[0]
        if not isinstance(call, ast.Call):
            call, result = result, call
        if (isinstance(result, ast.Call) and isinstance(result.func, ast.Name) and not result.keywords
                and len(result.args) == 1 and row["status"] == "defect"):
            constructor = result.func.id
            result = result.args[0]
        expected = ast.literal_eval(result)
        if row["status"] == "defect":
            # Only the traced return from this assertion can establish the
            # baseline. Pytest may have abbreviated either side for display.
            literal = row.get("return_literal")
            if not row.get("witness") or not isinstance(literal, str) or len(literal) > 128:
                raise ValueError
            observed = _scalar(ast.literal_eval(literal))
        else:
            observed = expected
    else:
        call = ast.parse(row["expression"], mode="eval").body
        expected = ast.literal_eval(row["expected"])
        observed = _scalar(ast.literal_eval(row["observed"]))
    name = row["name"].rsplit(".", 1)[-1]
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != name or call.keywords:
        raise ValueError
    args = tuple(_scalar(ast.literal_eval(arg)) for arg in call.args)
    return name, args, _scalar(expected), observed, constructor


def _load(path):
    file = ROOT / path
    if not file.resolve().is_relative_to(ROOT):
        raise ValueError("outside snapshot")
    parent = file.parent
    while parent != ROOT and (parent / "__init__.py").is_file():
        parent = parent.parent
    parts = list(file.relative_to(parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    sys.path.insert(0, str(parent))
    module = importlib.import_module(".".join(parts))
    if Path(module.__file__).resolve() != file:
        raise ValueError("module origin mismatch")
    return module, ast.parse(file.read_text())


def _delegation(node):
    """Do not attribute branches, multiple dependencies or effects to one failing call."""
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    if not body or not isinstance(body[-1], ast.Return) or node.decorator_list:
        return None
    nodes = list(ast.walk(body[-1]))
    if len(body) == 2 and isinstance(body[0], ast.Assign):
        assignment = body[0]
        if len(assignment.targets) != 1 or not isinstance(assignment.targets[0], ast.Name):
            return None
        local = assignment.targets[0].id
        if (
            not isinstance(assignment.value, ast.Call)
            or sum(isinstance(n, ast.Name) and n.id == local for n in nodes) != 1
        ):
            return None
        nodes.extend(ast.walk(assignment.value))
    elif len(body) != 1:
        return None
    allowed = (
        ast.Return,
        ast.Call,
        ast.Name,
        ast.Load,
        ast.Constant,
        ast.BinOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.UnaryOp,
        ast.USub,
        ast.UAdd,
    )
    calls = [n for n in nodes if isinstance(n, ast.Call)]
    if len(calls) != 1 or not isinstance(calls[0].func, ast.Name) or not all(isinstance(n, allowed) for n in nodes):
        return None
    return calls[0].func.id


def _check(fn, args, expected, baseline, binding, contracts):
    dependency = fn.__globals__[binding]
    if type(dependency) is not FunctionType or dependency is fn:
        return None
    actual = _scalar(fn(*args))
    if actual == expected or repr(actual) != repr(baseline):
        return None
    hits = []

    def substitute(*values):
        observed = _scalar(dependency(*values))
        key = dependency, tuple(repr(_scalar(value)) for value in values)
        matches = contracts.get(key, [])
        if len(matches) != 1:
            raise ValueError
        index, wanted, original, failing = matches[0]
        if not failing or observed == wanted or repr(observed) != repr(original):
            raise ValueError
        hits.append((index, {"call": _format_call(dependency, values), "observed": observed, "substitute": wanted}))
        return wanted

    # A private globals dictionary changes one binding for one call. Never
    # modify a module or the checkout, even when the function raises.
    patched = FunctionType(fn.__code__, {**fn.__globals__, binding: substitute}, fn.__name__, fn.__defaults__)
    corrected = _scalar(patched(*args))
    if len(hits) != 1 or repr(corrected) != repr(expected) or repr(_scalar(fn(*args))) != repr(actual):
        return None
    index, proof = hits[0]
    return index, dict(proof, caller_before=actual, caller_after=corrected)


def _format_call(fn, values):
    return fn.__name__ + "(" + ", ".join(map(repr, values)) + ")"


class _PlainText(str):
    """Change only the concrete input type, preserving its text."""


def _forwarded_text(node):
    """One unmodified argument and result, optionally behind a None guard."""
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    (param,) = node.args.posonlyargs + node.args.args
    if len(body) == 2 and isinstance(body[0], ast.If) and not body[0].orelse:
        guard = body[0].test
        if not (isinstance(guard, ast.Compare) and isinstance(guard.left, ast.Name)
                and guard.left.id == param.arg and len(guard.ops) == 1 and isinstance(guard.ops[0], ast.Is)
                and isinstance(guard.comparators[0], ast.Constant) and guard.comparators[0].value is None):
            raise ValueError
        body = body[1:]
    (ret,) = body
    if (not isinstance(ret, ast.Return) or not isinstance(ret.value, ast.Call)
            or not isinstance(ret.value.func, ast.Name) or ret.value.keywords
            or node.args.vararg or node.args.kwarg or node.args.kwonlyargs):
        raise ValueError
    (arg,) = ret.value.args
    if not isinstance(arg, ast.Name) or arg.id != param.arg:
        raise ValueError
    return ret.value.func.id


def _text_check(fn, node, args, expected, baseline, constructor, contracts):
    """Require one independent failing oracle and a shared, executable repair.

    Never infer the dependency's result from the wrapper's expectation.
    Run the dependency on both actual inputs with the same inert str subtype.
    A change confined to that binding must repair both assertions.
    """
    binding = _forwarded_text(node)
    dep = fn.__globals__[binding]
    cls = fn.__globals__[constructor]
    (arg,) = args
    if (type(arg) is not str or type(expected) is not str or type(baseline) is not str or expected == baseline
            or type(dep) is not FunctionType or dep is fn or type(cls) is not type or not issubclass(cls, str)
            or cls is str or any("__eq__" in vars(c) for c in cls.__mro__ if c is not str and c is not object)):
        return None

    def text(value):
        if type(value) is not cls or str.__len__(value) > 128:
            raise ValueError
        return str.__str__(value)

    if text(cls(expected)) != expected or text(fn(arg)) != baseline or text(dep(arg)) != baseline:
        return None
    # A competing check on either input must not be ignored.
    (key, entries), = [(key, entries) for (func, key), entries in contracts.items() if func is dep]
    (parent, wanted, observed, failing), = entries
    (literal,) = key
    original = ast.literal_eval(literal)
    if (not failing or type(original) is not str or original == arg or type(wanted) is not str
            or type(observed) is not str or wanted == observed or text(dep(original)) != observed
            or text(dep(_PlainText(original))) != wanted):
        return None
    hits = []

    def substitute(value):
        if value is not arg:
            raise ValueError
        result = dep(_PlainText(value))
        hits.append(text(result))
        return result

    patched = FunctionType(fn.__code__, {**fn.__globals__, binding: substitute})
    if (text(patched(arg)) != expected or hits != [expected] or text(fn(arg)) != baseline
            or text(dep(original)) != observed):
        return None
    return parent, dict(call=_format_call(dep, args), observed=baseline, substitute=expected,
                        caller_before=baseline, caller_after=expected, method="text-subclass",
                        control_call=_format_call(dep, (original,)), control_before=observed, control_after=wanted)


def _case_trials(rows):
    """Test a common transformation supported independently on each dependency.

    Replay the composite call with only the exercised module bindings changed.
    Withhold attribution, never infer a new finding or select a unique cause.
    """
    candidates = {}
    for i, row in enumerate(rows):
        transfer = row.get("case_transfer")
        if not transfer or row["status"] != "defect":
            continue
        original, wanted, *fields = transfer
        if (type(original) is not str or type(wanted) is not str or not 1 <= len(original) <= 128
                or not original.isascii() or original == wanted or original.lower() != wanted):
            continue
        module, _ = _load(row["path"])
        name = row["name"].split(".")[-1]
        if fields:
            cls, field = fields
            constructor = vars(module)[cls]
            method = vars(constructor)[name]

            documented = ast.parse(row["expected"], mode="eval").body
            other = {k.arg: ast.literal_eval(k.value) for k in documented.keywords if k.arg != field}

            def fn(arg, cls=constructor, method=method, field=field, other=other):
                obj = method(cls(), arg)
                if type(obj) is not cls:
                    raise ValueError
                values = object.__getattribute__(obj, "__dict__")
                if (values.keys() != other.keys() | {field}
                        or any(type(values[k]) is not type(v) or values[k] != v for k, v in other.items())):
                    raise ValueError
                return values[field]
        else:
            fn = vars(module)[name]
            if type(fn) is not FunctionType or fn.__code__.co_filename != str(ROOT / row["path"]):
                continue
        candidates[i] = module, name, fn, original, wanted, bool(fields)

    def matches(fn, arg, expected):
        result = fn(arg)
        return type(result) is str and result == expected

    links = []
    for i, (_, _, fn, arg, expected, method) in candidates.items():
        actual = rows[i].get("case_actual", arg)
        peers = {j: row for j, row in candidates.items() if j != i and not row[-1] and "case_actual" not in rows[j]}
        if not peers or len(peers) > 8 or not matches(fn, arg, actual):
            continue
        used = {}

        def replace(j, dep, used=used, arg=arg):
            def transform(value):
                if (j in used or type(value) is not str or not value or arg.count(value) != 1
                        or value.lower() == value or not matches(dep, value, value)):
                    raise ValueError
                used[j] = value
                return value.lower()
            return transform

        # Check all independent oracles before any substitution. One of
        # the prospective peers may itself be a caller of another peer.
        if not all(vars(m)[n] is dep and matches(dep, sample, sample) and sample.lower() == want
                   for m, n, dep, sample, want, _ in peers.values()):
            continue
        with contextlib.ExitStack() as stack:
            for j, (module, name, dep, *_) in peers.items():
                stack.callback(setattr, module, name, dep)
                setattr(module, name, replace(j, dep))
            restored = matches(fn, arg, expected)
        if not restored or not used or not matches(fn, arg, actual):
            continue
        if not method and actual == arg and len(used) < 2:
            continue
        # Every contributing binding must be necessary. Incidental calls
        # cannot explain a result already repaired without their help.
        parts = used.copy()
        for leave in parts:
            used.clear()
            with contextlib.ExitStack() as stack:
                for j in parts.keys() - {leave}:
                    module, name, dep, *_ = peers[j]
                    stack.callback(setattr, module, name, dep)
                    setattr(module, name, replace(j, dep))
                if matches(fn, arg, expected):
                    break
        else:
            if _reconstructs(actual, expected, parts.values()):
                links.append([i, list(parts), list(parts.values())])
    return links


def _reconstructs(arg, expected, parts):
    reconstructed = arg
    for part in parts:
        if reconstructed.count(part) != 1:
            return False
        reconstructed = reconstructed.replace(part, part.lower())
    return reconstructed == expected


def _reorder(inverse, number, text):
    """Find one independently reversible ordering, without seeing the caller's expectation."""
    if (type(text) is not str or not 2 <= len(text) <= 4 or not text.isascii()
            or type(number) is not int or number.bit_length() > 64):
        raise ValueError
    # At most 24 trials. A collision, including the observed spelling, is inconclusive.
    matches = []
    for value in sorted({"".join(chars) for chars in itertools.permutations(text)}):
        decoded = inverse(value)
        if type(decoded) is not int:
            raise ValueError
        if decoded == number:
            matches.append(value)
    if len(matches) != 1 or matches[0] == text:
        raise ValueError
    return matches[0]


def _codec_pairs(contracts, rows):
    """A failed direct example needs a reciprocal passing pair in the same module."""
    guards = {}
    for (fn, args), observations in contracts.items():
        if len(args) == len(observations) == 1 and not observations[0][3]:
            guards[fn, args[0]] = observations[0][1]
    for (fn, args), observations in contracts.items():
        if len(args) != 1 or len(observations) != 1:
            continue
        parent, expected, actual, failed = observations[0]
        if not failed or rows[parent].get("test") or type(expected) is not str or type(actual) is not str:
            continue
        try:
            index = ast.literal_eval(args[0])
            if (type(index) is not int or len(actual) != len(expected) or not 2 <= len(actual) <= 4
                    or sorted(actual) != sorted(expected) or _scalar(fn(index)) != actual):
                continue
            inverses = {}
            for (encoder, literal), control in guards.items():
                if encoder is not fn or type(control) is not str:
                    continue
                for (other, key), number in guards.items():
                    if (other is not fn and other.__globals__ is fn.__globals__ and key == repr(control)
                            and type(number) is int and repr(number) == literal and number != index):
                        inverses[other] = number, control
            (inverse, (number, control)), = inverses.items()
            if (any(f is inverse and any(x[3] for x in cases) for (f, _), cases in contracts.items())
                    or _scalar(fn(number)) != control or repr(_scalar(inverse(control))) != repr(number)
                    or _reorder(inverse, index, actual) != expected):
                continue
            yield parent, fn, inverse, dict(method="inverse-order", inverse=inverse.__name__,
                                           control_call=_format_call(fn, (index,)), control_before=actual,
                                           control_after=expected, guard_input=number, guard_output=control)
        except Exception:
            continue


def _direct_text_call(row, module):
    """Replay only a literal assertion, optionally using an explicitly imported package constant."""
    statement, = ast.parse(row["expected"]).body
    if not isinstance(statement, ast.Assert) or not isinstance(statement.test, ast.Compare):
        raise ValueError
    test = statement.test
    call, expected = test.left, test.comparators[0]
    if (len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq) or not isinstance(call, ast.Call)
            or not isinstance(call.func, ast.Name) or call.func.id != row["name"]
            or len(call.args) != 1 or len(call.keywords) > 1):
        raise ValueError
    expected = _scalar(ast.literal_eval(expected))
    if type(expected) is not str:
        raise ValueError
    options = {}
    if call.keywords:
        kw, = call.keywords
        if not kw.arg or not isinstance(kw.value, ast.Name) or not kw.value.id.isupper():
            raise ValueError
        path = (ROOT / row["test"].split("::")[0]).resolve()
        if not path.is_relative_to(ROOT) or path.stat().st_size > 512_000:
            raise ValueError
        tree = ast.parse(path.read_text())
        package = module.__package__
        names = {row["name"], kw.value.id}
        imported = [s for s in tree.body if isinstance(s, ast.ImportFrom) and not s.level and s.module == package
                    and names <= {a.name for a in s.names if not a.asname}]
        if (len(imported) != 1 or any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                                     and n.id in names for n in ast.walk(tree))):
            raise ValueError
        namespace = vars(sys.modules[package])
        if namespace[row["name"]] is not vars(module)[row["name"]]:
            raise ValueError
        options[kw.arg] = namespace[kw.value.id]
    return _scalar(ast.literal_eval(call.args[0])), options, expected


def _order_trial(row, fn, module, codec, contracts):
    _, dep, inverse, evidence = codec
    arg, options, expected = _direct_text_call(row, module)
    calls, results = [], []
    code = dep.__code__
    if code.co_argcount != 1 or code.co_flags & (inspect.CO_VARARGS | inspect.CO_VARKEYWORDS):
        raise ValueError
    name, *keys = code.co_varnames[:1 + code.co_kwonlyargcount]

    def trace(frame, event, result):
        if frame.f_code is not code:
            return
        if event == "call":
            local = frame.f_locals
            calls.append((frame.f_back.f_globals, frame.f_globals, local[name], {k: local[k] for k in keys}))
        elif event == "return":
            results.append(result)

    # Record the actual binding, including imports in intermediate helpers.
    previous = sys.getprofile()
    sys.setprofile(trace)
    try:
        original = _scalar(fn(arg, **options))
    finally:
        sys.setprofile(previous)
    (namespace, owner, number, parameters), = calls
    raw, = results
    if owner is not dep.__globals__ or type(number) is not int or type(raw) is not str:
        raise ValueError
    # Named tests carry the traced literals alongside an abbreviated pytest diff.
    # Never reconstruct a value by parsing that diff or ignore a contradictory witness.
    if "return_literal" in row or "witness" in row:
        if (row.get("witness") != _format_call(fn, (arg,)) or options
                or row.get("return_literal") != repr(original) or row.get("expected_literal") != repr(expected)):
            raise ValueError
    elif row.get("observed") != f"returned {original!r}":
        raise ValueError
    if (type(original) is not str or original == expected
            or not Path(namespace["__file__"]).resolve().is_relative_to(ROOT)):
        raise ValueError
    binding, = [k for k, v in namespace.items() if v is dep]
    hits = []

    def replace(value, **kwargs):
        hits.append(value)
        defaults = dep.__kwdefaults__ or {}
        if (len(hits) != 1 or type(value) is not int or value != number or (dep, (repr(value),)) in contracts
                or any(kwargs.get(k, defaults.get(k)) is not v for k, v in parameters.items())
                or _scalar(dep(value, **kwargs)) != raw or _scalar(dep(value)) != raw):
            raise ValueError
        return wanted

    # One namespace in this disposable worker. Always undo the substitution.
    wanted = _reorder(inverse, number, raw)
    namespace[binding] = replace
    try:
        corrected = _scalar(fn(arg, **options))
    finally:
        namespace[binding] = dep
    if (len(hits) != 1 or corrected != expected or original.count(raw) != 1
            or original.replace(raw, wanted) != corrected
            or _scalar(fn(arg, **options)) != original):
        raise ValueError
    return dict(evidence, call=_format_call(dep, (number,)), observed=raw, substitute=wanted,
                caller_before=original, caller_after=corrected)


def _order_links(rows, contracts):
    codecs = list(_codec_pairs(contracts, rows))
    if len(codecs) != 1:
        return []
    codec, = codecs
    links = []
    for i, row in enumerate(rows):
        if row.get("status") != "defect" or not row.get("test"):
            continue
        try:
            module, tree = _load(row["path"])
            fn = vars(module)[row["name"]]
            node, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == row["name"]]
            if (type(fn) is not FunctionType or fn is codec[1] or node.decorator_list
                    or fn.__code__.co_filename != str(ROOT / row["path"])
                    or fn.__code__.co_firstlineno != node.lineno or node.lineno != row["line"]):
                continue
            proof = _order_trial(row, fn, module, codec, contracts)
            links.append([i, codec[0], proof])
        except Exception:
            continue
    return links


def _sequence_function(row, modules):
    """Bind a first doctest (optionally after one import) to the original definition."""
    path = row["path"]
    if path not in modules:
        modules[path] = _load(path)
    module, tree = modules[path]
    name = row["name"].rsplit(".", 1)[-1]
    fn = vars(module)[name]
    node, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    if (type(fn) is not FunctionType or node.decorator_list or fn.__name__ != name
            or fn.__code__.co_filename != str(ROOT / path) or node.lineno != fn.__code__.co_firstlineno):
        raise ValueError
    examples = doctest.DocTestParser().get_examples(ast.get_docstring(node, clean=False))
    for index, example in enumerate(examples[:2]):
        if (node.body[0].lineno + example.lineno == row["line"]
                and example.source.strip() == row["expression"] and example.want.strip() == row["expected"]
                and not example.options):
            return module, fn, examples[0].source if index else None
    raise ValueError


def _sequence_repr(value, depth=0):
    """Reject opaque or abbreviated displays. Never evaluate a displayed object."""
    if depth > 8:
        raise ValueError
    if type(value) is tuple or type(value).__bases__ == (tuple,):
        if type(value) is not tuple and (not hasattr(type(value), "_fields")
                                         or type(value).__repr__.__module__ != "collections"):
            raise ValueError
        if len(value) > 8:
            raise ValueError
        for part in value:
            _sequence_repr(part, depth + 1)
    else:
        _scalar(value)
    text = repr(value)
    if len(text) > 320:
        raise ValueError
    return text


def _sequence_trial(producer, consumer, arg, parent, child):
    """Restore only the order specified by the independent producer example."""
    def run(reorder):
        seq = producer(arg)
        items = list(itertools.islice(seq, 9))
        if not 2 <= len(items) <= 8 or repr(items) != parent["observed"]:
            raise ValueError
        by_text = {_sequence_repr(x): x for x in items}
        if len(by_text) != len(items):
            raise ValueError
        if reorder:
            expected = parent["expected"]
            node = ast.parse(expected, mode="eval").body
            if not isinstance(node, ast.List) or len(node.elts) != len(items):
                raise ValueError
            keys = [ast.get_source_segment(expected, el) for el in node.elts]
            if set(keys) != by_text.keys():
                raise ValueError
            items = [by_text[k] for k in keys]
            if repr(items) != expected:
                raise ValueError
        # Keep the concrete sequence type even for the unchanged control.
        if type(seq) is type(iter([])):
            items = iter(items)
        elif type(seq) is type(reversed([])):
            items = reversed(items[::-1])
        elif type(seq) is not list:
            raise ValueError
        return _sequence_repr(consumer(items))

    return (_sequence_repr(consumer(producer(arg))) == child["observed"]
            and run(False) == child["observed"] and run(True) == child["expected"]
            and _sequence_repr(consumer(producer(arg))) == child["observed"])


def _sequence_links(rows, modules):
    """Resolve a direct list observation and a nested use of the exact same call."""
    def signature(expr):
        if len(expr) > 320:
            raise ValueError
        inner = ast.parse(expr.strip(), mode="eval").body
        if not isinstance(inner, ast.Call) or not isinstance(inner.func, ast.Name) or inner.keywords:
            raise ValueError
        arg, = inner.args
        return inner.func.id, _scalar(ast.literal_eval(arg))

    parents = {}
    for i, row in enumerate(rows):
        expr = row.get("expression", "")
        if not row.get("test") and expr.startswith("list(") and expr.endswith(")"):
            try:
                fn, value = signature(expr[5:-1])
                parents.setdefault((fn, repr(value)), []).append(i)
            except (ValueError, TypeError, SyntaxError, RecursionError):
                continue
    if not parents:
        return []
    links = []
    for i, child in enumerate(rows):
        if child["status"] != "defect" or child.get("test"):
            continue
        name = child["name"].rsplit(".", 1)[-1]
        expr = child.get("expression", "")
        call = expr[len(name) + 1:-1]
        if expr != f"{name}({call})":
            continue
        try:
            fn, value = signature(call)
            j, = parents.get((fn, repr(value)), ())
            parent = rows[j]
            if i == j or parent["status"] != "defect" or parent["expression"] != f"list({call})":
                continue
            origin, producer, setup = _sequence_function(parent, modules)
            scope, consumer, prefix = _sequence_function(child, modules)
            if (producer is consumer or fn != producer.__name__ or setup
                    or "list" in vars(origin) or name == fn):
                continue
            if prefix:
                statement, = ast.parse(prefix).body
                if (not isinstance(statement, ast.ImportFrom) or statement.level
                        or statement.module != origin.__name__ or len(statement.names) != 1
                        or statement.names[0].name != fn or statement.names[0].asname):
                    continue
            elif vars(scope).get(fn) is not producer:
                continue
            if _sequence_trial(producer, consumer, value, parent, child):
                links.append([i, j, dict(method="sequence-order", call=call, observed=parent["observed"],
                                         substitute=parent["expected"], caller_before=child["observed"],
                                         caller_after=child["expected"])])
        except Exception:
            continue
    return links


def intervene(rows):
    modules, contracts, candidates, text_candidates = {}, {}, [], []
    for index, row in enumerate(rows):
        try:
            name, args, expected, observed, constructor = _contract(row)
            path = row["path"]
            if path not in modules:
                modules[path] = _load(path)
            module, tree = modules[path]
            fn = vars(module)[name]
            if type(fn) is not FunctionType or fn.__name__ != name or fn.__code__.co_filename != str(ROOT / path):
                continue
            (node,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
            if node.decorator_list or node.lineno != fn.__code__.co_firstlineno:
                continue
            if constructor:
                text_candidates.append((index, fn, node, args, expected, observed, constructor))
                continue
            failing = row["status"] == "defect"
            key = fn, tuple(map(repr, args))
            contracts.setdefault(key, []).append((index, expected, observed, failing))
            binding = _delegation(node)
            if binding and failing:
                candidates.append((index, fn, args, expected, observed, binding))
        except Exception:
            continue  # Unsupported or unavailable evidence leaves the observation independent.
    links = []
    for index, fn, args, expected, observed, binding in candidates:
        try:
            result = _check(fn, args, expected, observed, binding, contracts)
            if result:
                links.append([index, *result])
        except Exception:
            continue
    for index, *candidate in text_candidates:
        try:
            result = _text_check(*candidate, contracts)
            if result:
                links.append([index, *result])
        except Exception:
            continue
    links.extend(_order_links(rows, contracts))
    links.extend(_sequence_links(rows, modules))
    return links


def _literal_result(value, depth=0):
    """Never invoke a project-defined repr or compare custom objects."""
    kind = type(value)
    if depth < 3 and (kind is list or kind is tuple) and len(value) <= 8:
        if all(_literal_result(v, depth + 1) is not None for v in value):
            text = repr(value)
            return text if len(text) <= 128 else None
    if (kind is int and value.bit_length() > 128) or ((kind is str or kind is bytes) and len(value) > 128):
        return None
    if kind is float and not math.isfinite(value):
        return None
    if kind is str or kind is bytes or kind is int or kind is float or kind is bool or value is None:
        text = repr(value)
        return text if len(text) <= 128 else None
    return None


def _preservation(request):
    path = request["path"]
    module, tree = _load(path)
    rows = []
    for name, arguments in request["calls"]:
        result = None
        fn = vars(module).get(name)
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
        if (type(fn) is FunctionType and len(nodes) == 1 and not nodes[0].decorator_list
                and fn.__code__.co_filename == str(ROOT / path) and fn.__code__.co_firstlineno == nodes[0].lineno
                and fn.__qualname__ == name):
            args = ast.literal_eval(arguments)
            try:
                value = fn(*args)
            except (MemoryError, RecursionError, OSError):
                pass
            except Exception as exc:
                result = "raises " + type(exc).__name__
            else:
                result = _literal_result(value) or "returned"
        rows.append(result)
    return rows


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        request = json.load(sys.stdin)
        if isinstance(request, dict) and "case_trials" in request:
            result = _case_trials(request["case_trials"])
        else:
            result = _preservation(request) if isinstance(request, dict) else intervene(request)
    print(json.dumps(result, allow_nan=False))
