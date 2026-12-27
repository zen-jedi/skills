"""Small public-input variations. An observation has no expected value until reviewed."""

import ast
import inspect
import itertools
import json
import keyword
import re
from collections.abc import Iterator
from types import ModuleType


def direct_assertions(tree, lines):
    """Keep static ranking based on literal equality checks only."""
    for call, expected, operator in direct_comparisons(tree, lines):
        if isinstance(operator, ast.Eq):
            yield call, expected


def direct_comparisons(tree, lines):
    """Single-call equalities and identity checks for isolated v6 replay."""
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assert, ast.Expr)) or node.lineno != node.end_lineno:
            continue
        statement = lines[node.lineno - 1].strip()
        if len(statement) >= 200 or not statement.startswith(("assert ", "self.assertEqual(")):
            continue
        # AST columns are UTF-8 byte offsets. A semicolon in a string
        # (for example an HTML entity) is part of the value.
        line = lines[node.lineno - 1].encode()
        if line[:node.col_offset].strip() or line[node.end_col_offset:].lstrip().startswith(b";"):
            continue
        if (isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare)
                and len(node.test.ops) == 1 and isinstance(node.test.ops[0], (ast.Eq, ast.Is, ast.IsNot))):
            if node.msg and any(isinstance(v, ast.Call) for v in ast.walk(node.msg)):
                continue
            sides = node.test.left, node.test.comparators[0]
            operator = node.test.ops[0]
        elif (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
              and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "assertEqual"
              and isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == "self"
              and len(node.value.args) == 2 and not node.value.keywords):
            sides = node.value.args
            operator = ast.Eq()
        else:
            continue
        for call, expected in (sides, sides[::-1]):
            if not isinstance(call, ast.Call) or not isinstance(call.func, (ast.Name, ast.Attribute)):
                continue
            if any(isinstance(v, ast.Call) and v is not call for v in ast.walk(call)):
                continue
            if not isinstance(operator, ast.Eq):
                if isinstance(expected, ast.Constant) and (expected.value is None or type(expected.value) is bool):
                    yield call, expected.value, operator
                continue
            if isinstance(expected, ast.Constant) or (
                isinstance(expected, ast.UnaryOp) and isinstance(expected.op, (ast.UAdd, ast.USub))
                and isinstance(expected.operand, ast.Constant) and type(expected.operand.value) in (int, float)
            ):
                yield call, ast.literal_eval(expected), operator


def scalar(value):
    return value is None or type(value) in (str, int, bool, float) and len(repr(value)) <= 64


def variants(value):
    if type(value) is str:
        yield value
        yield value.lower()
        yield ""
        for sep in dict.fromkeys(re.findall(r"[^\w]|_", value)):
            yield value.replace(sep, sep * 2, 1)
    elif type(value) in (float, int):
        yield value
        yield 0
        yield 1
        yield -1
    elif type(value) in (list, tuple, range):
        small = list(itertools.islice(value, 4))
        if not all(scalar(v) for v in small):
            return
        yield small
        yield []
        yield small[:1]
        yield small[:2]
    elif scalar(value):
        yield value


def graph_inputs(fn, graph, parameters):
    # Keep the public graph type and derive any attribute name from its signature.
    attr = next((p.default for p in parameters if type(p.default) is str), None)
    types = [type(graph)]
    for convert in ("to_directed", "to_undirected"):
        t = type(getattr(type(graph)(), convert)())
        if t not in types:
            types.append(t)
    for cls in types:
        for count, edges, weight in [
            (0, [], None),
            (2, [], None),
            (2, [(0, 1)], None),
            (1, [(0, 0)], None),
            (2, [(0, 1)], 1),
            (2, [(0, 1)], 0),
        ]:
            g = cls()
            g.add_nodes_from(range(count))
            props = {attr: weight} if attr and weight is not None else {}
            for a, b in edges:
                g.add_edge(a, b, **props)
            label = f"{cls.__name__}(nodes={count},edges={edges}" + (f",{props}" if props else "") + ")"
            args, labels = [g], [label]
            for p in parameters[1:]:
                if p.default is inspect.Parameter.empty:
                    args.append(0)
                    labels.append("0")
                else:
                    break
            yield args, labels
            if edges and len(parameters) > 1 and parameters[1].default is None:
                yield [g, edges[0]], [label, repr(edges[0])]


def small_inputs(fn, seed):
    params = list(inspect.signature(fn).parameters.values())
    if not params or any(p.kind not in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params):
        return
    first = seed[0]
    if all(hasattr(first, k) for k in ("add_nodes_from", "add_edge", "to_directed", "to_undirected")):
        yield from graph_inputs(fn, first, params)
        return
    base = []
    for i, p in enumerate(params):
        if p.default is not p.empty and i and (i >= len(seed) or seed[i] is p.default or callable(seed[i])):
            break
        if i >= len(seed):
            return
        vs = list(variants(seed[i]))
        if not vs:
            return
        base.append(vs[0])
    for i, initial in enumerate(base):
        for v in variants(initial):
            args = base.copy()
            args[i] = v
            yield args, list(map(repr, args))


def monomial_example(doc):
    """Check that the public example actually presents the vector as monomial coefficients."""
    prose, _, examples = doc.partition(">>>")
    variable = re.search(r"\b([a-z])\s*(?:\^|\*\*)\s*[2-9]\b", prose)
    vector = re.search(r"\b\w+\s*=\s*(\[[0-9, +\-]{3,100}\])", examples)
    if not variable or not vector:
        return False
    try:
        coefficients = ast.literal_eval(vector[1])
    except (SyntaxError, ValueError):
        return False
    if len(coefficients) < 3 or not all(type(c) is int for c in coefficients):
        return False
    prose = prose.replace("**", "^")
    for order in (coefficients, coefficients[::-1]):
        terms = []
        for power, coeff in enumerate(order):
            if not coeff:
                continue
            x = variable[1] if power == 1 else f"{variable[1]}^{power}"
            factor = str(abs(coeff)) if not power else x if abs(coeff) == 1 else f"{abs(coeff)}*{x}"
            terms.append(("-" if coeff < 0 else "+") + factor)
        expression = "".join(reversed(terms)).lstrip("+")
        pattern = r"\s*".join(map(re.escape, expression))
        if expression and re.search(r"(?<![\w^*])" + pattern + r"(?!\s*[0-9+*^/-])", prose):
            return True
    return False


def algebraic_control(doc, args, value, *, monomials=None):
    """Recognize neutral inputs whose results follow from a stated algebraic operation."""
    if not args or type(args[0]) not in (tuple, list):
        return None
    values = args[0]
    if (
        len(args) == 2
        and type(args[1]) is int
        and args[1] > 0
        and not values
        and re.search(r"returns? the sequence elements [*\w]+ times\b", doc)
    ):
        return ("repeating an empty sequence yields no elements", value == [])
    # Coefficient conventions differ. These two properties do not depend on
    # descending vs ascending powers in an ordinary monomial expansion.
    if "coefficients" not in doc or not all(type(c) in (int, float) for c in values):
        return None
    if not (monomial_example(doc) if monomials is None else monomials):
        return None
    if len(args) == 2 and type(args[1]) in (int, float) and args[1] == 1 and len(values) > 1:
        if "evaluate a polynomial" in doc:
            want = sum(values)
            return (f"all powers at unity equal one; sum of coefficients = {want!r}", value == want)
    if len(args) == 1 and len(values) == 1 and "first derivative of a polynomial" in doc:
        if type(value) in (list, tuple):
            return ("the derivative of a constant has no nonzero coefficients", all(c == 0 for c in value))
    return None


def observations(fn, seed, line):
    result, seen = [], set()
    doc = " ".join((inspect.getdoc(fn) or "").lower().split())
    monomials = "coefficients" in doc and monomial_example(doc)
    try:
        for args, labels in small_inputs(fn, seed):
            expr = fn.__name__ + "(" + ", ".join(labels) + ")"
            if expr in seen:
                continue
            seen.add(expr)
            try:
                value = fn(*args)
                if isinstance(value, Iterator):
                    value = list(itertools.islice(value, 13))
                    if len(value) == 13:
                        continue
                elif isinstance(value, (set, frozenset)):
                    value = sorted(value)
                if not isinstance(value, (list, tuple, int, bool, float, str, type(None))):
                    continue
                observed = json.dumps(value, ensure_ascii=False, allow_nan=False)
            except Exception:
                continue
            if len(observed) > 160 or len(expr) > 220:
                continue
            result.append(
                dict(
                    name=fn.__name__,
                    line=line,
                    status="sample",
                    expression=expr,
                    expected="",
                    observed=observed,
                    edges=[],
                )
            )
            control = algebraic_control(doc, args, value, monomials=monomials)
            if control:
                expected, agrees = control
                result.append(
                    dict(
                        name=fn.__name__,
                        line=line,
                        expression=expr,
                        expected=expected,
                        observed=observed,
                        status="guarded" if agrees else "defect",
                        contract_probe=True,
                        edges=[],
                    )
                )
            if isinstance(value, list) and len(value) > 1 and all(isinstance(item, (list, tuple)) for item in value):
                widths = {len(item) for item in value}
                if len(widths) > 1:
                    for size in sorted(widths)[:3]:
                        projected = [item for item in value if len(item) == size]
                        result.append(
                            dict(
                                name=fn.__name__,
                                line=line,
                                status="sample",
                                expression=f"[v for v in {expr} if len(v) == {size}]",
                                expected="",
                                observed=json.dumps(projected),
                                edges=[],
                            )
                        )
    except (AttributeError, ValueError, TypeError, OverflowError):
        pass
    return result


def generated_name_collision(fn, seed, line):
    """Check the stated use of a function-to-class naming helper in a real namespace."""
    doc = " ".join((inspect.getdoc(fn) or "").lower().split())
    if "function name" not in doc or "class name" not in doc:
        return []
    original = seed[0]
    if type(original) is not str or len(original) > 48 or not original.isidentifier() or keyword.iskeyword(original):
        return []
    for sep in dict.fromkeys(re.findall(r"[^a-zA-Z0-9]", original)):
        varied = original.replace(sep, sep * 2, 1)
        control = original + "x"
        if not varied.isidentifier() or keyword.iskeyword(varied):
            continue
        names = [original, varied, control]
        converted = [fn(n) for n in names]
        if not all(type(n) is str and n.isidentifier() and len(n) <= 80 for n in converted):
            continue
        if converted[0] != converted[1] or converted[0] == converted[2]:
            continue
        module = ModuleType("review_names")
        classes = [type(n, (), {"source_name": src}) for n, src in zip(converted, names, strict=True)]
        for cls in classes:
            setattr(module, cls.__name__, cls)
        reads = [getattr(module, n) for n in converted]
        if reads[0] is classes[1] and reads[1:] == classes[1:]:
            return [
                dict(
                    name=fn.__name__,
                    line=line,
                    status="relation",
                    edges=[],
                    relation_kind="caller",
                    expression=f"register one class per function using {fn.__name__} on {names!r}",
                    expected=f"look up each generated class by its converted function name; "
                    f"three distinct legal Python source identifiers: {names!r}",
                    observed=f"generated names {converted!r}; lookup returned source names "
                    f"{[c.source_name for c in reads]!r}. The first class is shadowed by the second; "
                    f"the ordinary control resolves to its own class. Only {fn.__name__} was called.",
                )
            ]
    return []


def converter_collision(fn, peer, seed, line):
    """Identify a lost distinction only when the reverse operation can represent it."""
    original = seed[0]
    if type(original) is not str or not original.isidentifier() or len(original) > 48:
        return []
    try:
        encoded = fn(original)
        if type(encoded) is not str or len(encoded) > 64:
            return []
        decoded = peer(encoded)
        normalize = str if decoded == original else str.casefold
        if normalize(decoded) != normalize(original):
            return []
        for sep in dict.fromkeys(re.findall(r"[^a-zA-Z0-9]", original)):
            varied = original.replace(sep, sep * 2, 1)
            if fn(varied) != encoded:
                continue
            for pos in range(len(encoded) + 1):
                alternate = encoded[:pos] + sep + encoded[pos:]
                inverse_value = peer(alternate)
                if normalize(inverse_value) == normalize(varied):
                    namespace = {fn(identifier): identifier for identifier in (original, varied)}
                    representative = peer(fn(normalize(inverse_value)))
                    if len(namespace) != 1 or normalize(representative) == normalize(inverse_value):
                        continue
                    return [
                        dict(
                            name=fn.__name__,
                            line=line,
                            status="relation",
                            edges=[],
                            expression=f"{fn.__name__}({original!r}) and {fn.__name__}({varied!r})",
                            expected=f"{peer.__name__}({alternate!r}) yields {inverse_value!r}, representing the second identifier",
                            observed=(
                                f"both encode as {encoded!r}; registering the two identifiers by converted name "
                                f"retains {len(namespace)} entry: {namespace!r}. Re-encoding the inverse's own "
                                f"output ({normalize.__name__} normalization) and decoding gives {representative!r}, "
                                f"losing the distinction. The ordinary input decodes to {decoded!r}."
                            ),
                        )
                    ]
    except (ValueError, TypeError, AttributeError):
        pass
    return []


def callback_probes(fn, seed, line):
    """Observe the documented invocation of an optional predicate, including its return channel."""
    params = list(inspect.signature(fn).parameters.values())
    doc = inspect.getdoc(fn) or ""
    result = []
    for index, param in enumerate(params):
        if param.default is not bool or param.kind == param.POSITIONAL_ONLY:
            continue
        description = re.search(rf"\b{re.escape(param.name)}\s*\(callable\)\s*:\s*([^\n]+(?:\n\s+[^\n]+)?)", doc, re.I)
        if not description or not re.search(r"\bcalled on each\b", description[1], re.I):
            continue
        args = list(seed[:index])
        if not args or not isinstance(args[0], str) or not args[0].strip() or not all(scalar(a) for a in args):
            continue
        args[0] = next(s for s in args[0].splitlines() if s.strip())
        calls = []

        def deny(value, seen=calls):
            seen.append(value)
            return False

        try:
            actual = fn(*args, **{param.name: deny})
        except (TypeError, ValueError):
            continue
        if not calls and isinstance(actual, str):
            result.append(
                dict(
                    name=fn.__name__,
                    line=line,
                    status="defect",
                    edges=[],
                    expression=f"{fn.__name__}({', '.join(map(repr, args))}, {param.name}=lambda _: False)",
                    expected=f"documented predicate invoked on {args[0]!r}: {description[1].strip()}",
                    observed=f"predicate called 0 times; returned {actual!r}",
                )
            )
    return result


def graph_contracts(fn, graph, line):
    """Check documented relationships using the public operations of the captured graph type."""
    if not all(hasattr(graph, k) for k in ("add_nodes_from", "add_edge", "to_directed", "to_undirected")):
        return []
    doc = " ".join((inspect.getdoc(fn) or "").lower().split())
    params = list(inspect.signature(fn).parameters.values())
    rows = []

    def add(status, expr, expected, observed):
        rows.append(
            dict(
                name=fn.__name__,
                line=line,
                status=status,
                expression=expr,
                expected=expected,
                observed=observed,
                edges=[],
                contract_probe=True,
            )
        )

    # Textual graph contracts may give a literal value for an explicitly named
    # topology. Read both the expected value and the topology from the public doc.
    if len(params) == 1:
        for m in re.finditer(
            r"\b(?:is|returns?|and) (-?\d+(?:\.\d+)?) for (?:an? )?(graph without edges|edgeless graph|complete graph)\b",
            doc,
        ):
            g = type(graph)().to_undirected()
            g.add_nodes_from([0, 1])
            if m[2] == "complete graph":
                g.add_edge(0, 1)
            expected, actual = json.loads(m[1]), fn(g)
            if type(actual) in (float, int):
                add(
                    "guarded" if expected == actual else "defect",
                    f"{fn.__name__}({m[2]}, two nodes)",
                    f"documentation: {m[0]}",
                    repr(actual),
                )
    # Check a documented object method independently of the wrapper, including
    # the case where its complement is provably empty over the entire universe.
    projection = re.match(r"returns? (?:all (?:of )?)?the (non-)?(\w+) of (?:a|the) node", doc)
    if projection and len(params) == 2:
        g = type(graph)().to_undirected()
        complement, method = projection.groups()
        if callable(getattr(g, method, None)):
            g.add_edge(0, 0 if complement else 1)
            positive = set(getattr(g, method)(0))
            expected = set(g) - positive if complement else positive
            if not complement or not expected:
                actual = set(fn(g, 0))
                shape = "one node with a self-loop" if complement else "one undirected edge (0, 1)"
                add(
                    "guarded" if expected == actual else "defect",
                    f"{fn.__name__}({shape}, 0)",
                    f"{projection[0]}: {sorted(expected)}",
                    repr(sorted(actual)),
                )
    # A function promising two named collection operations must include both
    # contributions even if one is empty. Prefer objects furnished by the API.
    pair = re.search(r"\b(\w+) as well as (\w+)\b", doc)
    if pair and len(params) == 2:
        g = type(graph)().to_directed()
        if all(callable(getattr(g, word, None)) for word in pair.groups()):
            g.add_edge(0, 1)
            try:
                for node in (0, 1):
                    expected = sorted(set().union(*(getattr(g, word)(node) for word in pair.groups())))
                    actual = sorted(set(fn(g, node)))
                    if actual != expected:
                        add(
                            "defect",
                            f"{fn.__name__}({type(g).__name__}([(0, 1)]), {node})",
                            f"{pair[1]} and {pair[2]} give {expected}",
                            repr(actual),
                        )
            except (TypeError, ValueError):
                pass
    # Scope equivalence follows from the documented optional single-edge query.
    if len(params) < 2 or params[1].default is not None or "only edge" not in doc or "every edge" not in doc:
        return rows
    attr = next((p.default for p in params[2:] if type(p.default) is str), None)
    if not attr:
        return rows
    for weight in (0, 1):
        g = type(graph)()
        g.add_edge(0, 1, **{attr: weight})
        broad, specific = fn(g), fn(g, (0, 1))
        if type(broad) is bool and type(specific) is bool:
            add(
                "guarded" if broad == specific else "defect",
                f"{fn.__name__}(single edge (0, 1), {attr}={weight}, checked both globally and as selected edge)",
                f"same result for both scopes; whole graph returned {broad}",
                f"selected edge returned {specific}",
            )
    return rows


class Sampler:
    def __init__(self, path):
        self.path = str(path)
        nodes = [n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef)]
        names = {n.name for n in nodes}
        self.focus = set()
        for n in nodes:
            if n.name.startswith("_") or not ast.get_docstring(n) or len(n.body) > 15:
                continue
            args = {a.arg for a in n.args.args}
            used = {v.id for v in ast.walk(n) if isinstance(v, ast.Name)}
            pair = re.fullmatch(r"(\w+?)(2|_to_)(\w+)", n.name)
            if (pair and pair[3] + pair[2] + pair[1] in names) or args - used:
                self.focus.add(n.name)
            elif any(
                isinstance(v, ast.Compare) and any(isinstance(o, (ast.GtE, ast.LtE)) for o in v.ops)
                for v in ast.walk(n)
            ):
                self.focus.add(n.name)
        self.lines = {n.name: n.lineno for n in nodes}
        self.graph_checked = set()
        self.seeds = {}
        self.public = {}
        self.done = set()

    def capture(self, frame):
        code = frame.f_code
        name = code.co_name
        if name in self.seeds or name.startswith("_") or code.co_filename != self.path or code.co_qualname != name:
            return
        fn = frame.f_globals.get(name)
        if not callable(fn) or not code.co_argcount:
            return
        seed = [frame.f_locals.get(k) for k in code.co_varnames[: code.co_argcount]]
        self.seeds[name] = (fn, seed, code.co_firstlineno)
        if not self.public:
            self.public = frame.f_globals

    def collect(self, name):
        if name not in self.seeds or name in self.done:
            return []
        self.done.add(name)
        fn, seed, line = self.seeds[name]
        result = observations(fn, seed, line)
        result.extend(callback_probes(fn, seed, line))
        if hasattr(seed[0], "to_directed") and hasattr(seed[0], "add_edge"):
            for peer, location in self.lines.items():
                if peer.startswith("_") or peer in self.graph_checked:
                    continue
                obj = self.public.get(peer)
                if not callable(obj):
                    continue
                self.graph_checked.add(peer)
                try:
                    result.extend(graph_contracts(obj, seed[0], location))
                except (AttributeError, TypeError, ValueError, KeyError):
                    continue
        caller = generated_name_collision(fn, seed, line)
        result.extend(caller)
        pair = re.fullmatch(r"(\w+?)(2|_to_)(\w+)", name)
        if pair and not caller:
            inverse = self.public.get(pair[3] + pair[2] + pair[1])
            if callable(inverse):
                result.extend(converter_collision(fn, inverse, seed, line))
        # Related operations with the same signature can reuse a witnessed input shape.
        parts = set(name.split("_"))
        for peer, obj in list(self.public.items()):
            if peer in self.done or peer.startswith("_") or not (parts & set(peer.split("_"))) or not callable(obj):
                continue
            raw = inspect.unwrap(obj)
            if not inspect.isfunction(raw) or raw.__code__.co_filename != self.path:
                continue
            if inspect.signature(obj) != inspect.signature(fn):
                continue
            self.done.add(peer)
            result.extend(observations(obj, seed, raw.__code__.co_firstlineno))
        return result
