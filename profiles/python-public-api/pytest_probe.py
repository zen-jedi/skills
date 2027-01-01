"""Optional pytest observer, executed only in the isolated snapshot."""

import codecs
import contextlib
import dis
import hashlib
import inspect
import io
import json
import runpy
import sys
from pathlib import Path
from types import BuiltinMethodType, FunctionType, ModuleType

ROOT = Path("/snapshot")
_OPEN = open
_DECODE = codecs.BufferedIncrementalDecoder.decode.__code__


_LIST = list


class GeneratorComparison:
    """Observe a single list construction. A yield is not a completed return."""

    def __init__(self, spec, item, path, definition, comparators):
        self.spec = spec
        self.method = item.obj.__code__
        self.path = str(path)
        self.definition = definition
        self.comparators = comparators
        self.generator = self.equal = self.list_equal = None
        self.exhausted = self.compared = False
        self.values = None

    def capture(self, frame, event, arg):
        if event not in ("call", "return"):
            return
        code, caller = frame.f_code, frame.f_back
        if frame is self.generator and event == "return":
            # A generator raises or suspends at other opcodes. In particular,
            # a yielded None and a final return can have identical event data.
            self.exhausted = dis.opname[code.co_code[frame.f_lasti]] in ("RETURN_VALUE", "RETURN_CONST")
            return
        if event != "call" or caller is None:
            return
        equal, list_equal, sequence = self.comparators
        if self.equal is not None and caller is self.equal and code is list_equal:
            self.list_equal = frame
        if self.list_equal is not None and caller is self.list_equal and code is sequence:
            self.compared = True
        if caller.f_code is not self.method or caller.f_lineno != self.spec.line:
            return
        if code is equal and self.exhausted:
            expected, actual = frame.f_locals["first"], frame.f_locals["second"]
            if (type(expected) is _LIST and not expected and type(actual) is _LIST and len(actual) <= 8
                    and all((type(v) is str and len(v) <= 96) or (type(v) is int and v.bit_length() <= 64)
                            for v in actual) and len(repr(actual)) <= 128):
                self.equal = frame
                self.values = repr(actual)
            return
        if self.generator is not None or caller.f_globals.get("list", caller.f_builtins.get("list")) is not _LIST:
            return
        fn = caller.f_globals.get(self.spec.name)
        if (type(fn) is not FunctionType or fn.__code__ is not code or fn.__globals__ is not frame.f_globals
                or frame.f_globals.get(self.spec.name) is not fn or code.co_filename != self.path
                or code.co_qualname != self.spec.name or code.co_firstlineno != self.definition.lineno
                or not code.co_flags & inspect.CO_GENERATOR or not code.co_argcount):
            return
        value = frame.f_locals.get(code.co_varnames[0])
        if type(value) is type(self.spec.argument) and value == self.spec.argument:
            self.generator = frame

    def evidence(self, item, report, error, statement):
        if not self.compared or self.values is None or hasattr(report, "wasxfail"):
            return
        if report.failed:
            if (self.values == "[]" or not error or error.type is not AssertionError
                    or not any(entry.frame.raw is self.equal for entry in error.traceback)):
                return
        elif not report.passed or self.values != "[]" or error:
            return
        row = dict(name=self.spec.name, line=self.definition.lineno, test=item.nodeid, test_line=self.spec.line,
                   expression=statement, expected=statement, source="test", edges=[], generator_check=True,
                   observed="assertion passed" if report.passed else "collected " + self.values,
                   status="guarded" if report.passed else "defect")
        if report.failed:
            row.update(unittest_failure=True, expected_literal="[]", return_literal=self.values)
        return row


class TextComparison:
    """Bind both rstrip receivers to exact returns. Never re-read a file or call the API."""

    def __init__(self, spec, item, path, definition):
        self.spec = spec
        self.fn = item.obj
        self.path = str(path)
        self.definition = definition
        self.params = getattr(getattr(item, "callspec", None), "params", {})
        self.caller = self.api = self.helper = None
        self.actual = self.expected = None
        self.state = "start"
        self.strips = 0

    def _enter(self, frame):
        s = self.spec
        if (self.caller is not None or frame.f_globals is not self.fn.__globals__
                or frame.f_globals.get(frame.f_code.co_name) is not self.fn
                or frame.f_globals.get("open", _OPEN) is not _OPEN
                or frame.f_builtins.get("open") is not _OPEN
                or set(self.params) != {s.path, s.keywords} or type(self.params[s.path]) is not str
                or type(self.params[s.keywords]) is not dict
                or any(frame.f_locals.get(k) is not v for k, v in self.params.items())):
            return "invalid"
        self.caller = frame
        self.kwargs = self.params[s.keywords].copy()
        return "entered"

    def _builtin(self, event, arg):
        s, frame = self.spec, self.caller
        if frame.f_lineno == s.call and arg.__name__ == "read":
            file = arg.__self__
            if (type(file) is not io.TextIOWrapper or file is not frame.f_locals.get(s.stream)
                    or type(file.name) is not str or file.name != self.params[s.path]):
                return "invalid"
            if event == "c_call" and self.state == "entered":
                self.file = file
                return "reading"
            if event == "c_return" and self.state == "reading" and file is self.file:
                return "read"
            return "invalid"
        if frame.f_lineno == s.assertion and arg.__name__ == "rstrip":
            if (self.state != "assigned" or self.strips >= 4 or frame.f_locals.get(s.actual) is not self.actual
                    or frame.f_locals.get(s.expected) is not self.expected
                    or event != ("c_call", "c_return")[self.strips % 2]
                    or arg.__self__ is not (self.actual, self.expected)[self.strips // 2]):
                return "invalid"
            self.strips += 1
        return self.state

    def _call(self, frame):
        s, parent, code = self.spec, self.caller, frame.f_code
        if parent.f_lineno == s.call:
            # The C read invokes this decoder before returning to the caller.
            if self.state == "reading" and code is _DECODE:
                return self.state
            mod = parent.f_globals.get(s.package)
            fn = vars(mod).get(s.name) if type(mod) is ModuleType else None
            if (self.state != "read" or type(fn) is not FunctionType or fn.__code__ is not code
                    or fn.__globals__ is not frame.f_globals or frame.f_globals is not vars(mod)
                    or code.co_filename != self.path or code.co_qualname != s.name
                    or code.co_firstlineno != self.definition.lineno or not code.co_argcount
                    or type(frame.f_locals.get(code.co_varnames[0])) is not str
                    or any(parent.f_locals.get(k) is not v for k, v in self.params.items())
                    or any(k not in frame.f_locals or frame.f_locals[k] is not v for k, v in self.kwargs.items())):
                return "invalid"
            self.api = frame
            return "calling"
        if parent.f_lineno == s.expected_call:
            fn = parent.f_globals.get(s.helper)
            if (self.state != "returned" or parent.f_locals.get(s.actual) is not self.actual
                    or type(fn) is not FunctionType or fn.__code__ is not code
                    or frame.f_globals is not parent.f_globals or code.co_filename != parent.f_code.co_filename
                    or code.co_firstlineno != s.helper_line or code.co_argcount != 1
                    or frame.f_locals.get(code.co_varnames[0]) is not self.params[s.path]):
                return "invalid"
            self.helper = frame
            return "helper"
        return self.state

    def capture(self, frame, event, arg):
        if self.state == "invalid":
            return
        if frame.f_code is self.fn.__code__ and event == "call":
            self.state = self._enter(frame)
        elif frame is self.caller and type(arg) is BuiltinMethodType and event.startswith("c_"):
            self.state = self._builtin(event, arg)
        elif event == "call" and self.caller is not None and frame.f_back is self.caller:
            self.state = self._call(frame)
        elif event == "return" and (frame is self.api or frame is self.helper):
            if type(arg) is not str or len(arg) > 262144:
                self.state = "invalid"
            elif frame is self.api and self.state == "calling":
                self.actual, self.state = arg, "returned"
            elif frame is self.helper and self.state == "helper":
                self.expected, self.state = arg, "assigned"
            else:
                self.state = "invalid"

    def evidence(self, item, report, error):
        if self.state != "assigned" or self.strips != 4 or hasattr(report, "wasxfail") or report.skipped:
            return
        s = self.spec
        left, right = self.actual.rstrip(), self.expected.rstrip()
        if report.failed:
            if left == right or not error or error.type is not AssertionError or not error.traceback:
                return
            last = error.traceback[-1]
            if last.frame.raw is not self.caller or last.lineno + 1 != s.assertion:
                return
            offset = next((i for i, (x, y) in enumerate(zip(left, right, strict=False)) if x != y), min(len(left), len(right)))
            detail = f"mismatch at index {offset}, lengths {len(left)} and {len(right)}. Cause unresolved"
        elif report.passed and left == right:
            detail = "equal after rstrip()"
        else:
            return
        # Match the complete strings across replays, not only the preview or the first difference.
        return dict(name=s.name, line=self.definition.lineno, test=item.nodeid, test_line=s.assertion,
                    expression=f"pytest {item.nodeid[:180]} line {s.assertion}, API return at {s.call}",
                    expected=f"return.rstrip() == {s.helper} result.rstrip() from line {s.expected_call}",
                    observed=detail, status="guarded" if report.passed else "defect", source="test", edges=[],
                    rstrip_check=True, operand_hashes=[hashlib.sha256(x.encode("utf8", "surrogatepass")).hexdigest()
                                                       for x in (self.actual, self.expected)])


def _test_rows(path, target, boundary=False, witness=False, saved_lines=()):
    """Observe the paired test module with the distribution's optional pytest, in the snapshot namespace."""
    import ast
    import math
    import os
    import re

    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    import pytest

    source_lines = target.read_text().splitlines()
    tree = ast.parse(path.read_text())
    definitions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    contracts = runpy.run_path(str(Path(__file__).with_name("contracts.py"))) if witness else {}
    fields = contracts["FieldTrace"](path, tree) if witness else None
    helpers = runpy.run_path("/boundaries.py") if boundary else {}
    sampler = helpers["Sampler"](path) if boundary else None
    stream = sys.__stdout__

    def consumes_api(statement, name):
        try:
            tree = ast.parse(statement.strip())
        except SyntaxError:
            return False
        if any(isinstance(n, (ast.BoolOp, ast.IfExp)) for n in ast.walk(tree)):
            return False
        parents = {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or getattr(call.func, "attr", getattr(call.func, "id", None)) != name:
                continue
            node = call
            while (node := parents.get(id(node))) is not None:
                if not isinstance(node, ast.Call):
                    continue
                if isinstance(node.func, ast.Name) and node.func.id in {"list", "tuple", "sorted", "set", "len"}:
                    continue
                if (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "self"
                    and node.func.attr == "assertEqual"
                ):
                    continue
                break
            else:
                return True
        return False

    def _witness_literal(value, depth, budget):
        """Render an exact builtin value as a literal; None when unsupported.

        Only identity checks on ``type(value)`` run, so no subject-defined
        ``__hash__``, ``__eq__`` or ``repr`` can execute; scalars are bounded,
        containers are bounded in width and depth, and ``budget`` (a mutable
        remaining-character count) stops construction before growth.
        """
        kind = type(value)
        if kind is bool or kind is type(None):
            text = repr(value)
        elif kind is int:
            if value.bit_length() > 64:
                return None
            text = repr(value)
        elif kind is float:
            if not math.isfinite(value):
                return None
            text = repr(value)
        elif kind is str or kind is bytes:
            if len(value) > 96:
                return None
            text = repr(value)
        elif kind is list or kind is tuple or kind is dict:
            if depth >= 3 or len(value) > 16:
                return None
            # Structural delimiters and separators are charged up front so a
            # container that cannot fit the overall output cap is declined
            # before any element is rendered.
            width = len(value)
            if kind is dict:
                charge = 2 + 2 * width + 2 * max(width - 1, 0)
            else:
                charge = 2 + 2 * max(width - 1, 0) + (1 if width == 1 and kind is tuple else 0)
            if charge > budget[0]:
                return None
            budget[0] -= charge
            if kind is dict:
                parts = []
                for key, item in value.items():
                    k = _witness_literal(key, depth + 1, budget)
                    v = _witness_literal(item, depth + 1, budget)
                    if k is None or v is None:
                        return None
                    parts.append(f"{k}: {v}")
                return "{" + ", ".join(parts) + "}"
            parts = []
            for item in value:
                part = _witness_literal(item, depth + 1, budget)
                if part is None:
                    return None
                parts.append(part)
            if kind is tuple:
                return "(" + ", ".join(parts) + ("," if len(parts) == 1 else "") + ")"
            return "[" + ", ".join(parts) + "]"
        else:
            return None
        if len(text) > budget[0]:
            return None
        budget[0] -= len(text)
        return text

    def _text_type(cls):
        # Use only the builtin equality semantics. Project __str__, __repr__
        # and __len__ must never run in the profiler.
        return (type(cls) is type and issubclass(cls, str)
                and all("__eq__" not in vars(c) for c in cls.__mro__ if c is not str and c is not object))

    def _return_literal(value):
        """Capture only inert scalars within the intervention worker's literal budget."""
        kind = type(value)
        if kind is not str and _text_type(kind):
            if str.__len__(value) > 128:
                return None
            value = str.__str__(value)
            kind = str
        if kind is str:
            if len(value) > 128:
                return None
        elif kind is int:
            # Bound conversion before repr, then apply the exact length cap below.
            if value.bit_length() > 128 * 4:
                return None
        elif kind is float:
            if not math.isfinite(value):
                return None
        elif kind is not bool and value is not None:
            return None
        text = repr(value)
        return text if len(text) <= 128 else None

    def _witness_oracle(node, params):
        """Whether an equality's opposite side is a literal or a parametrized param."""
        if isinstance(node, ast.Name):
            return node.id in params
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return all(_witness_oracle(e, params) for e in node.elts)
        if isinstance(node, ast.Dict):
            return all(
                k is not None and _witness_oracle(k, params) and _witness_oracle(v, params)
                for k, v in zip(node.keys, node.values, strict=False)
            )
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, (ast.UAdd, ast.USub))
            and isinstance(node.operand, ast.Constant)
        ):
            kind = type(node.operand.value)
            return kind is int or kind is float
        return False

    def _witness_args(frame, name, statement, params, transfers=None):
        """Actual positional arguments of one direct same-line call of the owned function.

        The values come from the traced call itself, never from re-execution. Any
        unsupported shape -- keywords, varargs, keyword-only parameters, a default
        value, a second call of the same symbol, a compound condition, a dynamic
        equality oracle, or an unsafe or unbounded value -- yields None so the
        existing evidence is kept.
        """
        if not statement.startswith(("assert ", "self.assertEqual(")) or len(statement) >= 200:
            return None
        try:
            tree = ast.parse(statement)
        except SyntaxError:
            return None
        if any(isinstance(n, (ast.BoolOp, ast.IfExp)) for n in ast.walk(tree)):
            return None
        head = tree.body[0]
        head = head.test if isinstance(head, ast.Assert) else head.value
        if isinstance(head, ast.Compare):
            if len(head.ops) != 1 or not isinstance(head.ops[0], ast.Eq):
                return None
            sides = [head.left, *head.comparators]
        elif (
            isinstance(head, ast.Call)
            and isinstance(head.func, ast.Attribute)
            and head.func.attr == "assertEqual"
            and len(head.args) == 2
            and not head.keywords
        ):
            sides = head.args
        else:
            return None
        calls = [
            n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", None)) == name
        ]
        if len(calls) != 1 or calls[0] not in sides or calls[0].keywords:
            return None
        call = calls[0]
        if any(isinstance(a, ast.Starred) for a in call.args):
            return None
        other = sides[1] if call is sides[0] else sides[0]
        if not _witness_oracle(other, params):
            # A text constructor is only a lead for isolated intervention.
            # Never promote its argument to an expected literal here.
            caller = frame.f_back
            if not (
                isinstance(other, ast.Call) and isinstance(other.func, ast.Name)
                and len(other.args) == 1 and not other.keywords
                and isinstance(other.args[0], ast.Constant) and type(other.args[0].value) is str
                and caller is not None and other.func.id not in caller.f_locals
                and other.func.id in frame.f_globals
                and caller.f_globals.get(other.func.id) is frame.f_globals[other.func.id]
                and _text_type(frame.f_globals[other.func.id])
            ):
                return None
        code = frame.f_code
        # A narrow additional lead for isolated component replay. It never
        # relaxes the positional witness rules (including omitted defaults).
        if (transfers is not None and len(call.args) == 1 and isinstance(call.func, ast.Name)
                and isinstance(tree.body[0], ast.Assert) and len(tree.body) == 1 and code.co_argcount):
            def text(node):
                if isinstance(node, ast.Constant):
                    return node.value
                if isinstance(node, ast.Name) and node.id in params:
                    return frame.f_back.f_locals.get(node.id)
            supplied, wanted = text(call.args[0]), text(other)
            if (type(supplied) is str and type(wanted) is str and supplied.isascii() and len(supplied) <= 128
                    and supplied != wanted and supplied.lower() == wanted
                    and type(frame.f_locals.get(code.co_varnames[0])) is str
                    and frame.f_locals[code.co_varnames[0]] == supplied):
                transfers[frame.f_back.f_lineno] = [supplied, wanted]
        if code.co_flags & 0x0C or code.co_kwonlyargcount or len(call.args) != code.co_argcount:
            return None
        budget = [256]
        parts = []
        for param in code.co_varnames[: code.co_argcount]:
            if param not in frame.f_locals:
                return None
            literal = _witness_literal(frame.f_locals[param], 0, budget)
            if literal is None:
                return None
            parts.append(literal)
        witness = f"{name}({', '.join(parts)})"
        if len(witness) > 256:
            return None
        # Keep quotes, newlines and repeated spaces distinct from pytest's
        # human-readable diff. Dynamic oracles keep the existing transcript.
        expected = _return_literal(other.value) if isinstance(other, ast.Constant) and type(other.value) is str else None
        return witness, expected

    def membership(frame, name, statement, params):
        """Bind a direct 'assert api(arg) in choices' to the actual pytest parameters."""
        if len(statement) >= 200 or not statement.startswith("assert "):
            return
        try:
            check, = ast.parse(statement).body
        except (ValueError, SyntaxError):
            return
        if (not isinstance(check, ast.Assert) or check.msg or not isinstance(check.test, ast.Compare)
                or len(check.test.ops) != 1 or not isinstance(check.test.ops[0], ast.In)):
            return
        call, choices = check.test.left, check.test.comparators[0]
        code = frame.f_code
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != name
                or len(call.args) != 1 or call.keywords or not isinstance(call.args[0], ast.Name)
                or not isinstance(choices, ast.Name) or code.co_argcount < 1 or code.co_qualname != name
                or code.co_firstlineno != definitions[name].lineno):
            return
        arg = call.args[0].id
        scope = frame.f_back.f_locals
        if (arg not in params or choices.id not in params or arg not in scope or choices.id not in scope
                or frame.f_locals.get(code.co_varnames[0]) is not scope[arg]):
            return
        allowed = scope[choices.id]
        if type(allowed) is not list and type(allowed) is not tuple:
            return
        actual = _witness_literal(scope[arg], 0, [96])
        expected = _witness_literal(allowed, 0, [160])
        if actual and expected:
            return f"{name}({actual})", expected

    pending = {}

    def sample(name):
        rows = sampler.collect(name)
        if rows:
            print(json.dumps({"examples": rows}), file=stream, flush=True)

    test_limit = 100

    def direct_checks(tree):
        aliases = {
            alias.asname: alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
            for alias in node.names if alias.asname and alias.name in definitions
        }
        checks, identities = {}, {}
        for call, expected, operator in helpers["direct_comparisons"](tree, source_lines):
            name = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id
            if name in definitions or name in aliases:
                checks[call.lineno] = name, _return_literal(expected)
                if not isinstance(operator, ast.Eq):
                    identities[call.lineno] = isinstance(operator, ast.IsNot)
        for call, params, numeric in contracts["direct_tables"](tree, with_rows=True):
            name = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id
            if name in definitions or name in aliases:
                tables[call.lineno] = params
                if numeric:
                    numeric_rows[call.lineno] = numeric
                checks[call.lineno] = name, None
        # Pytest rewrites every assertion in the file before item selection.
        # Dense suites with direct oracles already supply the source, line,
        # return and traceback independently of the formatted assertion diff.
        dense = bool(checks) and sum(isinstance(n, ast.Assert) for n in ast.walk(tree)) > test_limit
        return checks, aliases, identities, dense

    tables = {}
    numeric_rows = {}
    test_tree = ast.parse(target.read_text()) if witness and boundary else None
    checks, aliases, identities, dense = direct_checks(test_tree) if test_tree else ({}, {}, {}, False)
    exported = contracts["callable_export"](tree, path.stem) if test_tree else None
    results = contracts["ResultTrace"](path, target, definitions, test_tree) if test_tree else None
    saved = {}
    unowned = {}
    text = {}
    generators = {}
    if test_tree and saved_lines:
        # Capture the standard comparator before loading the snapshot.
        from unittest import TestCase

        equal = TestCase.assertEqual.__code__
        allowed = set(saved_lines)
        for spec in contracts["empty_generator_checks"](test_tree, source_lines):
            if spec.line in allowed and spec.name in definitions and not definitions[spec.name].decorator_list:
                generators[spec.method] = spec
        comparators = (equal, TestCase.assertListEqual.__code__, TestCase.assertSequenceEqual.__code__)
        for line, check in contracts["saved_expected_checks"](test_tree, source_lines):
            if line in allowed and check.name in definitions and not definitions[check.name].decorator_list:
                saved[check.method] = line, check
        for spec in contracts["text_checks"](test_tree, source_lines):
            if spec.call in allowed and spec.name in definitions and not definitions[spec.name].decorator_list:
                text[spec.method] = spec
        for line, check in contracts["item_checks"](test_tree, source_lines):
            if check.identity:
                if line in allowed and check.name in definitions and not definitions[check.name].decorator_list:
                    unowned[check.method] = line, check
                continue
            if (line in allowed and check.name in definitions
                    and (check.parameter or check.predicate or check.local or definitions[check.name].decorator_list)):
                unowned[check.method] = line, check
    field_lines = set()
    if results:
        field_lines.update(results.checks, results.iterations, results.tables, results.durations)

    collection_failed = False

    class Plugin:
        def pytest_collectreport(self, report):
            nonlocal collection_failed
            if report.failed:
                collection_failed = True

        def pytest_collection_modifyitems(self, items):
            # An executable contract must identify the reviewed API. Unrelated tests
            # and fixture failures cannot establish a public behavior mismatch.
            self.owners = {}
            groups = {}
            extra = []
            late = []
            remaining = []
            predicates = []
            parameters = []
            self.fallback = {}
            strings = []
            self.text_checks = {}
            for item in items:
                name = (getattr(item, "originalname", None) or item.name).removeprefix("test_")
                options = [k for k in definitions if name == k or name.startswith(k + "_")]
                if not options and item.cls:
                    stem = item.cls.__name__.lower().removesuffix("tests").removeprefix("test")
                    options = [k for k in definitions if k.replace("_", "").lower() == stem]
                if options:
                    owner = max(options, key=len)
                    self.owners[item.nodeid] = owner
                    groups.setdefault(owner, []).append(item)
                elif checks or field_lines or saved or unowned or text:
                    code = getattr(getattr(item, "obj", None), "__code__", None)
                    if code and code.co_filename == str(target) and any(
                        line in checks or line in field_lines for _, _, line in code.co_lines()
                    ):
                        self.owners[item.nodeid] = None
                        extra.append(item)
                        # A spare boolean comparison also needs the actual parameter
                        # bindings and both outcomes, including a passing identity.
                        # A decorator hides the real call from the direct frame check.
                        # Preserve this item's slot and trace that specific wrapper.
                        hint = unowned.get(code.co_firstlineno)
                        if (hint and not hint[1].local and not hint[1].predicate and not hint[1].parameter
                                and not item.cls and type(item.obj) is type(sample)):
                            self.fallback[item.nodeid] = hint
                    elif code and code.co_filename == str(target) and code.co_firstlineno in saved:
                        self.owners[item.nodeid] = None
                        late.append(item)
                    elif (code and not item.cls and code.co_filename == str(target)
                          and code.co_firstlineno in unowned and type(item.obj) is type(sample)):
                        self.owners[item.nodeid] = None
                        hint = unowned[code.co_firstlineno]
                        if hint[1].parameter:
                            params = getattr(getattr(item, "callspec", None), "params", {})
                            if params.get(hint[1].parameter) is None:
                                continue
                            parameters.append(item)
                        else:
                            (predicates if hint[1].predicate else remaining).append(item)
                        self.fallback[item.nodeid] = hint
                    elif (code and not item.cls and code.co_filename == str(target)
                          and code.co_firstlineno in text and type(item.obj) is FunctionType
                          and item.get_closest_marker("xfail") is None):
                        self.owners[item.nodeid] = None
                        self.text_checks[item.nodeid] = text[code.co_firstlineno]
                        strings.append(item)
            # Existing owners keep their slots, including on the released profile.
            selected = ([
                group[i]
                for i in range(max(map(len, groups.values()), default=0))
                for group in groups.values()
                if i < len(group)
            ] + extra + late + remaining + predicates + parameters + strings)[:test_limit]
            self.generators = {}
            # Only a suite with no previous runnable item may use this fallback.
            if not selected and generators:
                for item in items:
                    code = getattr(getattr(item, "obj", None), "__code__", None)
                    if (item.cls and code and code.co_filename == str(target)
                            and code.co_firstlineno in generators and item.get_closest_marker("xfail") is None):
                        self.generators[item.nodeid] = generators[code.co_firstlineno]
                        selected.append(item)
                        if len(selected) == test_limit:
                            break
            items[:] = selected

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):
            self.text = self.generator = None
            if item.nodeid in self.generators:
                spec = self.generators[item.nodeid]
                self.generator = GeneratorComparison(spec, item, path, definitions[spec.name], comparators)
                sys.setprofile(self.generator.capture)
                try:
                    yield
                finally:
                    sys.setprofile(None)
                return
            if item.nodeid in self.text_checks:
                spec = self.text_checks[item.nodeid]
                self.text = TextComparison(spec, item, path, definitions[spec.name])
                sys.setprofile(self.text.capture)
                try:
                    yield
                finally:
                    sys.setprofile(None)
                return
            name = self.owners[item.nodeid]
            if fields:
                fields.reset()
            if field_lines:
                results.reset()
            self.call_lines = set()
            self.direct = {}
            self.export_calls = set()
            self.witnesses = {}
            self.transfers = {}
            self.membership = {}
            self.failed_assertion = None
            self.returns = {}
            self.table_expected = {}
            self.numeric_matches = {}
            pending_returns = {}
            callspec = getattr(item, "callspec", None)
            self.params = frozenset(getattr(callspec, "params", ()) or ())

            self.saved_line = None
            self.by_item = item.nodeid in self.fallback
            if self.by_item:
                self.saved_line, spec = self.fallback[item.nodeid]
                observer = contracts["PredicateComparison" if spec.predicate else "ItemComparison"]
                self.comparison = observer(spec, self.saved_line, item, path, definitions[spec.name])
            elif saved:
                code = getattr(getattr(item, "obj", None), "__code__", None)
                if code and code.co_filename == str(target) and code.co_firstlineno in saved:
                    self.saved_line, spec = saved[code.co_firstlineno]
                    if isinstance(spec, contracts["RaisedCheck"]):
                        self.comparison = contracts["RaisedComparison"](spec, code)
                    else:
                        self.comparison = contracts["SavedComparison"](spec, code, TestCase, equal)

            def trace(frame, event, arg):
                if self.saved_line is not None:
                    trace_saved = self.comparison
                    trace_saved.capture(frame, event, arg)
                    if self.by_item:
                        return
                    if event == "call" and frame is trace_saved.frame:
                        line, spec = self.saved_line, trace_saved.check
                        self.witnesses.pop(line, None)
                        if (frame.f_code.co_filename == str(path) and frame.f_code.co_qualname == spec.name
                                and frame.f_code.co_firstlineno == definitions[spec.name].lineno
                                and frame.f_back.f_lineno == line):
                            if isinstance(spec, contracts["RaisedCheck"]):
                                args = (f"{spec.name}({', '.join(map(repr, spec.arguments))})",)
                            elif spec.loop:
                                # capture() already bound this exact argument to the current key.
                                args = (f"{spec.name}({trace_saved.argument!r})",)
                            else:
                                args = _witness_args(frame, spec.name, source_lines[line - 1].strip(), {spec.local})
                            if args:
                                self.witnesses[line] = args[0], _return_literal(trace_saved.value)
                        else:
                            trace_saved.valid = False
                    return
                if field_lines and frame.f_code.co_filename == results.path:
                    results.capture(frame, event, arg)
                elif field_lines and event == "call" and frame.f_code is results.equal_code:
                    results.compare(frame)
                if fields and fields.calls and fields.destinations and frame.f_code.co_filename == fields.path:
                    fields.capture(frame, event, arg)
                if (exported and event == "call" and frame.f_code.co_name == exported
                        and frame.f_code.co_filename == str(path)):
                    caller = frame.f_back
                    binding = sys.modules.get(exported)
                    if (caller and caller.f_code.co_filename == str(target)
                            and type(binding) is type(trace) and binding.__code__ is frame.f_code
                            and binding.__globals__ is frame.f_globals and frame.f_globals.get(exported) is binding
                            and caller.f_globals.get(exported) is binding and exported not in caller.f_locals):
                        self.export_calls.add(caller.f_lineno)
                if (checks and event == "call" and frame.f_code.co_filename == str(path)
                        and frame.f_code.co_name != name):
                    caller = frame.f_back
                    if caller and caller.f_code.co_filename == str(target):
                        line = caller.f_lineno
                        symbol, _ = checks.get(line, (None, None))
                        actual = frame.f_code.co_name
                        if (actual in definitions and actual in (symbol, aliases.get(symbol))
                                and frame.f_code.co_qualname == actual
                                and frame.f_code.co_firstlineno == definitions[actual].lineno):
                            if line in tables:
                                # Bind both operands to this collected case and the actual call.
                                x, y = tables[line]
                                params = getattr(callspec, "params", {})
                                if (type(params.get(x)) is not str or y not in params
                                        or caller.f_locals.get(x) is not params[x]
                                        or caller.f_locals.get(y) is not params[y]
                                        or not frame.f_code.co_argcount
                                        or frame.f_locals.get(frame.f_code.co_varnames[0]) is not params[x]):
                                    return
                                if line in numeric_rows:
                                    if (type(params[y]) is not int and type(params[y]) is not float
                                            or (params[x], _return_literal(params[y])) not in numeric_rows[line]):
                                        return
                                elif type(params[y]) is not str:
                                    return
                                self.table_expected[line] = _return_literal(params[y])
                            self.direct[line] = actual if line not in self.direct else None
                            if self.direct[line]:
                                args = _witness_args(frame, symbol, source_lines[line - 1].strip(), self.params)
                                if args:
                                    call, expected = args
                                    self.witnesses[line] = actual + call[len(symbol):], self.table_expected.get(line, expected)
                            pending_returns[id(frame)] = line
                    return
                if event == "return" and pending_returns:
                    line = pending_returns.pop(id(frame), None)
                    if line is not None:
                        self.returns[line] = _return_literal(arg)
                        if line in numeric_rows and self.returns[line] is not None and (type(arg) is int or type(arg) is float):
                            # Compare exact builtin values, preserving their original
                            # spellings for the witness (2 == 2.0 and -0.0 == 0).
                            self.numeric_matches[line] = arg == ast.literal_eval(self.table_expected[line])
                if event == "call" and frame.f_code.co_name == name and frame.f_code.co_filename == str(path):
                    if sampler:
                        sampler.capture(frame)
                    caller = frame.f_back
                    while caller and caller.f_code.co_filename != str(target):
                        caller = caller.f_back
                    if caller:
                        self.call_lines.add(caller.f_lineno)
                        if witness:
                            line = caller.f_lineno
                            if caller is frame.f_back and line not in self.membership:
                                self.membership[line] = membership(frame, name, source_lines[line - 1].strip(), self.params)
                                if self.membership[line]:
                                    pending_returns[id(frame)] = line
                            else:
                                self.membership[line] = None
                            # Bind identity checks and unittest helpers to the
                            # direct frame even in a test named after this API.
                            if (caller is frame.f_back and line in checks and checks[line][0] == name
                                    and (line in identities or source_lines[line - 1].strip().startswith("self.assertEqual("))
                                    and frame.f_code.co_qualname == name
                                    and frame.f_code.co_firstlineno == definitions[name].lineno):
                                self.direct[line] = name if line not in self.direct else None
                                pending_returns[id(frame)] = line
                            # A second invocation on the line invalidates both
                            # the arguments and any previously captured result.
                            if caller is not frame.f_back or line in self.witnesses:
                                self.transfers.pop(line, None)
                                self.witnesses[line] = None
                            else:
                                self.witnesses[line] = _witness_args(
                                    frame, name, source_lines[line - 1].strip(), self.params, self.transfers
                                )
                                if self.witnesses[line] or line in self.transfers:
                                    pending_returns[id(frame)] = line

            import random

            random.seed(0)
            sys.setprofile(trace)
            try:
                yield
            finally:
                sys.setprofile(None)

        def attach_witness(self, row, line):
            # Export identity is evidence of ownership, never of omitted arguments.
            if line in self.export_calls and self.direct.get(line) == row["name"] == exported:
                row["callable_export"] = True
            transfer = self.transfers.get(line)
            if witness and transfer and row["status"] == "defect" and self.returns.get(line):
                actual = ast.literal_eval(self.returns[line])
                if type(actual) is str and actual.isascii() and actual != transfer[1] and actual.lower() == transfer[1]:
                    row["case_transfer"] = transfer
                    if actual != transfer[0]:
                        row["case_actual"] = actual
            if not witness or not self.witnesses.get(line):
                return
            row["witness"], expected = self.witnesses[line]
            returned = self.returns.get(line)
            if returned is not None:
                if row["status"] == "defect" or expected is not None:
                    row["return_literal"] = returned
                if expected is not None:
                    row["expected_literal"] = expected

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_makereport(self, item, call):
            outcome = yield
            if call.when != "call":
                return
            report = outcome.get_result()
            if self.generator:
                statement = source_lines[self.generator.spec.line - 1].strip()
                row = self.generator.evidence(item, report, call.excinfo, statement)
                self.generator = None
                if row:
                    print(json.dumps({"examples": [row]}), file=stream, flush=True)
                return
            if self.text:
                row = self.text.evidence(item, report, call.excinfo)
                if row:
                    print(json.dumps({"examples": [row]}), file=stream, flush=True)
                self.text = None
                return
            if self.saved_line is not None:
                line = self.saved_line
                comparison = self.comparison
                if (self.by_item or self.witnesses.get(line)) and comparison.confirmed(report, call.excinfo, line):
                    name = comparison.check.name
                    self.returns[line] = repr(comparison.result) if self.by_item else _return_literal(comparison.result)
                    statement = source_lines[line - 1].strip()
                    row = dict(name=name, line=definitions[name].lineno, test=item.nodeid, test_line=line,
                               expression=statement, expected=statement, source="test", edges=[],
                               observed="assertion passed" if report.passed else "returned " + self.returns[line],
                               status="guarded" if report.passed else "defect")
                    if self.by_item and (comparison.check.parameter or comparison.check.identity):
                        row["boolean_check" if comparison.check.identity else "parameter_check"] = True
                        row["expression"] = f"pytest {item.nodeid[:180]} line {line}: {statement}"
                        if report.failed:
                            row["observed"] += f" (expected {comparison.value!r})"
                    elif self.by_item and comparison.check.predicate:
                        row["predicate_check"] = True
                        row["expression"] = f"pytest {item.nodeid[:180]} line {line}: {statement}"
                        if report.failed:
                            row["observed"] = "predicate was False (expected True)"
                    elif self.by_item and report.failed:
                        row["observed"] += f" (expected {comparison.value!r})"
                    elif report.failed and not isinstance(comparison.check, contracts["RaisedCheck"]):
                        row["unittest_failure"] = True
                    self.attach_witness(row, line)
                    print(json.dumps({"examples": [row]}), file=stream, flush=True)
                return
            if witness and call.excinfo and call.excinfo.type is AssertionError and call.excinfo.traceback:
                last = call.excinfo.traceback[-1]
                if str(last.path) == str(target) and not hasattr(report, "wasxfail"):
                    self.failed_assertion = last.lineno + 1
                    if field_lines and report.failed:
                        evidence = results.failure(last, item.nodeid)
                        if evidence:
                            print(json.dumps({"examples": [evidence]}), file=stream, flush=True)
                elif field_lines and report.failed and not hasattr(report, "wasxfail"):
                    frames = call.excinfo.traceback
                    for entry, helper in zip(frames, frames[1:], strict=False):
                        evidence = results.failure(entry, item.nodeid, equal_frame=helper.frame.raw)
                        if evidence:
                            print(json.dumps({"examples": [evidence]}), file=stream, flush=True)
                            break
            if field_lines and report.passed and not hasattr(report, "wasxfail"):
                evidence = results.duration_evidence(item.nodeid) or results.list_evidence(item.nodeid)
                if evidence:
                    print(json.dumps({"examples": [evidence]}), file=stream, flush=True)
            if not (self.direct or (fields and fields.outputs)):
                return
            if hasattr(report, "wasxfail"):
                return
            if fields and report.failed and call.excinfo and call.excinfo.type is ValueError:
                try:
                    evidence = fields.failure(call.excinfo.traceback, item.nodeid, ROOT)
                except (AttributeError, OSError, TypeError, ValueError, SyntaxError, RecursionError):
                    evidence = None
                if evidence:
                    print(json.dumps({"examples": [evidence]}), file=stream, flush=True)
            if report.passed:
                for line, name in self.direct.items():
                    # Require an exact, non-opaque return. A Python profile callback
                    # also receives None when unwinding an exception.
                    expected = self.table_expected.get(line, checks[line][1])
                    if line in identities or name == self.owners[item.nodeid]:
                        continue  # Existing named pass reporting owns this row.
                    if line in numeric_rows:
                        if not self.numeric_matches.get(line) or not self.witnesses.get(line):
                            continue
                    elif self.returns.get(line) != expected:
                        continue
                    if not name or expected in (None, "None"):
                        continue
                    statement = source_lines[line - 1].strip()
                    row = dict(name=name, line=definitions[name].lineno, test=item.nodeid, test_line=line,
                               expression=statement, expected=statement, observed="assertion passed",
                               status="guarded", source="test", edges=[])
                    self.attach_witness(row, line)
                    print(json.dumps({"examples": [row]}), file=stream, flush=True)
                return
            if not report.failed or not call.excinfo:
                return
            frames = call.excinfo.traceback
            for index, entry in enumerate(frames):
                line = entry.lineno + 1
                name = self.direct.get(line)
                if not name or str(entry.path) != str(target):
                    continue
                if line in numeric_rows and (
                    self.numeric_matches.get(line) is not False or not self.witnesses.get(line)
                    or index + 1 != len(frames)
                ):
                    continue
                # An exception from the direct call violates the literal expectation.
                # A later failure in setup, another wrapper or another assertion does not.
                inside = index + 1 < len(frames) and str(frames[index + 1].path) == str(path)
                if inside:
                    if frames[index + 1].name != name:
                        continue
                    observed = "raised " + call.excinfo.typename
                elif call.excinfo.type is AssertionError:
                    if source_lines[line - 1].strip().startswith("self.assertEqual("):
                        import unittest

                        if (index + 1 == len(frames)
                                or frames[index + 1].frame.code.raw is not unittest.TestCase.assertEqual.__code__):
                            continue
                    returned = self.returns.get(line)
                    expected = self.table_expected.get(line, checks[line][1])
                    if returned is None or expected is None:
                        continue
                    # Literal spelling distinguishes the singletons from 0 and 1.
                    # With "is not", only the prohibited singleton is evidence.
                    negated = identities.get(line, False)
                    violated = returned == expected if negated else returned != expected
                    if not violated:
                        continue
                    observed = "returned " + returned
                else:
                    continue
                statement = source_lines[line - 1].strip()
                row = dict(name=name, line=definitions[name].lineno, test=item.nodeid, test_line=line,
                           expression=statement, expected=statement, observed=observed,
                           status="defect", source="test", edges=[])
                if not inside:
                    self.attach_witness(row, line)
                    if statement.startswith("self.assertEqual("):
                        # Keep both operands even when omitted default arguments
                        # preclude a standalone replay witness.
                        row.update(unittest_failure=True, expected_literal=expected, return_literal=returned)
                print(json.dumps({"examples": [row]}), file=stream, flush=True)
                break

        def pytest_runtest_logreport(self, report):
            if self.owners.get(report.nodeid) is None:
                return
            if sampler and report.when == "call" and (report.failed or self.owners[report.nodeid] in sampler.focus):
                name = self.owners[report.nodeid]
                if witness:
                    pending[name] = None
                else:
                    sample(name)
            if boundary and report.when == "call" and report.passed:
                name = self.owners[report.nodeid]
                rows = []
                for i in sorted(self.call_lines):
                    statement = source_lines[i - 1].strip()
                    if (
                        statement.startswith(("assert ", "self.assertEqual("))
                        and len(statement) < 200
                        and consumes_api(statement, name)
                    ):
                        row = {
                            "name": name,
                            "line": definitions[name].lineno,
                            "source": "test",
                            "test": report.nodeid,
                            "test_line": i,
                            "expression": statement,
                            "expected": statement,
                            "observed": "assertion passed",
                            "edges": [],
                            "status": "guarded",
                        }
                        self.attach_witness(row, i)
                        rows.append(row)
                if rows:
                    print(json.dumps({"examples": rows}), file=stream, flush=True)
            if report.when != "call" or not report.failed or not getattr(self, "call_lines", None):
                return
            crash = getattr(report.longrepr, "reprcrash", None)
            if not crash or Path(crash.path).resolve() != target:
                return
            assertion = source_lines[crash.lineno - 1].strip()
            if self.direct.get(crash.lineno):
                return  # The exact failing call takes precedence over a neighbouring assignment.
            if not assertion.startswith(("assert ", "self.assertEqual(")):
                return
            name = self.owners[report.nodeid]
            detail = re.sub(r" at 0x[0-9a-fA-F]+", "", crash.message)
            related = crash.lineno in self.call_lines and consumes_api(assertion, name)
            if not related:
                # Handle the common adjacent "value = API(...); assert value ..." form.
                call_line = max((n for n in self.call_lines if n < crash.lineno), default=0)
                assign = re.match(r"\s*(\w+)\s*=\s*", source_lines[call_line - 1]) if call_line else None
                related = (
                    assign
                    and consumes_api(source_lines[call_line - 1], name)
                    and all(
                        not s.strip() or s.lstrip().startswith("#") for s in source_lines[call_line : crash.lineno - 1]
                    )
                    and re.search(r"\b" + re.escape(assign[1]) + r"\b", assertion)
                )
            if not related or ("assert " not in detail and "AssertionError" not in detail):
                return
            # Include the setup statements immediately preceding the failing check.
            start = max(0, crash.lineno - 9)
            for i in range(crash.lineno - 2, start - 1, -1):
                if source_lines[i].lstrip().startswith("def test_"):
                    start = i + 1
                    break
            setup = " ".join(
                s.strip()
                for s in source_lines[start : crash.lineno - 1]
                if s.strip() and not s.lstrip().startswith(("#", "assert "))
            )
            row = {
                "line": definitions[name].lineno,
                "name": name,
                "source": "test",
                "test": report.nodeid,
                "test_line": crash.lineno,
                "expression": (setup[-260:] + " " + assertion).strip(),
                "expected": assertion,
                "observed": detail[:400],
                "status": "defect",
                "edges": [],
            }
            pair = self.membership.get(crash.lineno)
            result = self.returns.get(crash.lineno)
            if pair and result is not None and self.failed_assertion == crash.lineno:
                call, choices = pair
                if ast.literal_eval(result) not in ast.literal_eval(choices):
                    row["membership"] = f"{call} returned {result}. Required a member of {choices}."
            self.attach_witness(row, crash.lineno)

            print(json.dumps({"examples": [row]}), file=stream, flush=True)

    # Resolve the collection root and traceback source locations consistently.
    # Every module keeps the snapshot root as its only import root, with the
    # same precedence as before; the project's pytest config stays unloaded.
    # The extended profile additionally imports a conventional src-layout module
    # through the snapshot's fixed src root, which the released default never did.
    sys.path.insert(0, str(ROOT))
    if witness and ROOT / "src" in path.parents:
        sys.path.insert(1, str(ROOT / "src"))
    if witness:
        # Pytest can eagerly import a distribution dependency with the same
        # package name as the subject. Only evict that third-party tree, in
        # this one-shot worker, after loading the trusted test runner.
        base = ROOT / "src" if ROOT / "src" in path.parents else ROOT
        package = path.relative_to(base).parts[0]
        loaded = getattr(sys.modules.get(package), "__file__", None)
        if (loaded and (base / package / "__init__.py").is_file()
                and package not in sys.stdlib_module_names and package not in {"pytest", "_pytest", "pluggy"}
                and {"dist-packages", "site-packages"}.intersection(Path(loaded).parts)):
            for key in list(sys.modules):
                if key == package or key.startswith(package + "."):
                    del sys.modules[key]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        code = pytest.main(
            [
                "-s",
                "--noconftest",
                "-c",
                "/dev/null",
                "--rootdir",
                str(ROOT),
                "--tb=short",
                "--assert=plain" if dense else "--assert=rewrite",
                "-p",
                "no:cacheprovider",
                str(target),
            ],
            plugins=[Plugin()],
        )
        # V6 runs speculative inputs last. A slow sample must not swallow
        # finished assertions from this test or from the rest of the file.
        if pending:
            print(json.dumps({"sampling": True}), file=stream, flush=True)
            for name in pending:
                sample(name)
    gap = {"reason": "paired_tests_unavailable"}
    if witness and collection_failed:
        gap["collection_failed"] = True
    return {"examples": [], "gaps": [] if code in (0, 1) else [gap]}


if __name__ == "__main__":
    request = json.load(sys.stdin)
    print(
        json.dumps(
            _test_rows(
                Path(request["path"]),
                ROOT / request["test"],
                request.get("boundary", False),
                request.get("witness", False),
                request.get("saved_lines", ()),
            )
        )
    )
