"""Run documented Python examples and observe package boundaries. Executed only in the review namespace."""

import ast
import concurrent.futures
import contextlib
import doctest
import importlib
import io
import json
import random
import re
import resource
import runpy
import subprocess
import sys
import time
from collections import OrderedDict
from enum import IntEnum
from inspect import signature
from pathlib import Path
from types import FunctionType

ROOT = Path("/snapshot")


def _ordered_display(source, want, got, returned):
    """Ignore only a direct OrderedDict result rendered with different container syntax."""
    if returned is None or max(len(source), len(want), len(got)) > 1024:
        return False
    name, value = returned
    if type(value) is not OrderedDict:
        return False
    try:
        call = ast.parse(source, mode="eval").body
        expected = ast.parse(want.strip(), mode="eval").body
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == name
            and isinstance(expected, ast.Call)
            and isinstance(expected.func, ast.Name)
            and expected.func.id == "OrderedDict"
            and not expected.keywords
            and len(expected.args) == 1
        ):
            return False
        arg = expected.args[0]
        if isinstance(arg, ast.Dict):
            pairs = list(zip(arg.keys, arg.values, strict=True))
        elif isinstance(arg, ast.List) and all(isinstance(t, ast.Tuple) and len(t.elts) == 2 for t in arg.elts):
            pairs = [t.elts for t in arg.elts]
        else:
            return False
        if len(pairs) != len(value) or len(pairs) > 64:
            return False
        # No constructor evaluation, mapping equality, or user-defined repr/equality.
        for pair, actual in zip(pairs, value.items(), strict=True):
            for node, item in zip(pair, actual, strict=True):
                if type(item) not in (str, bytes, int, bool, type(None)):
                    return False
                if not isinstance(node, ast.Constant) or type(node.value) is not type(item) or node.value != item:
                    return False
        return got == repr(value) + "\n"
    except (SyntaxError, TypeError, ValueError, RecursionError):
        return False


def _strings(value):
    return type(value) is list and len(value) <= 16 and all(type(v) is str and len(v) <= 80 for v in value)


def _delegation(test, example):
    """Recognize one documented, same-module forwarding call. Never evaluate doc text."""
    matches = re.findall(r"\bwrapper around\s+[\x60]*([a-zA-Z_]\w*)\((\w+),\s*(\w+)=(\w+)\.(\w+)\)", test.docstring or "")
    if len(matches) != 1 or len(example.source) > 256:
        return
    callee, param, option, space, key = matches[0]
    expression = re.fullmatch(r"(\w+)\((\w+)\)", example.source.strip())
    if not expression or not test.name.endswith("." + expression[1]) or callee == expression[1]:
        return
    owner, target = (test.globs.get(n) for n in (expression[1], callee))
    if not all(type(f) is FunctionType and f.__code__.co_filename == test.filename for f in (owner, target)):
        return
    if owner.__globals__.get(callee) is not target or owner.__code__.co_varnames[:1] != (param,):
        return
    values, enum = test.globs.get(expression[2]), test.globs.get(space)
    if not _strings(values) or type(enum) is not type(IntEnum) or not issubclass(enum, IntEnum):
        return
    member = vars(enum).get(key)
    if type(member) is not enum or key.startswith("_"):
        return
    return Delegation(owner, target, list(values), option, member)


class Delegation:
    """Keep an ambiguous location out of primary claims without inventing a root cause."""

    def __init__(self, owner, target, values, option, member):
        self.owner = owner
        self.target = target
        self.values = values
        self.option = option
        self.member = member
        self.calls = 0
        self.result = self.saved = self.arguments = None
        self.forwarded = False

    def observe(self, frame, event, result):
        if event == "return" and frame.f_code is self.owner.__code__:
            self.forwarded = self.result is result and _strings(result)
        if frame.f_code is not self.target.__code__ or frame.f_back.f_code is not self.owner.__code__:
            return
        if event == "call":
            self.calls += 1
            self.arguments = {
                k: list(v) if _strings(v) else v for k, v in frame.f_locals.items()
            }
        elif event == "return" and _strings(result):
            self.result = result
            self.saved = list(result)

    def ambiguous(self, got):
        if (not self.forwarded or self.calls != 1 or not self.arguments or not _strings(self.result)
                or self.result != self.saved or got != repr(self.saved) + "\n"):
            return False
        try:
            # Check the observed binding against the documented invocation,
            # including every default. An independently misrouted option stays visible.
            call = signature(self.target, follow_wrapped=False).bind(self.values, **{self.option: self.member})
            call.apply_defaults()
            for name, expected in call.arguments.items():
                observed = self.arguments[name]
                if expected is self.values:
                    if not _strings(observed) or observed != expected:
                        return False
                elif expected is self.member:
                    if observed is not expected and (type(observed) is not int or observed != int.__index__(expected)):
                        return False
                elif expected is not observed:
                    return False
            replay = self.target(list(self.values), **{self.option: self.member})
            return _strings(replay) and replay == self.saved
        except (Exception, SystemExit):
            return False


def _string_example(test, example, got, returned):
    """Bind one direct, literal call and its displayed string to the same owner."""
    if not returned or max(len(example.source), len(example.want), len(got)) > 180:
        return False
    code, value = returned
    if (code.co_filename != test.filename or not test.name.endswith("." + code.co_name)
            or got != repr(value) + "\n" or code.co_qualname != code.co_name):
        return False
    try:
        call = ast.parse(example.source, mode="eval").body
        want = ast.parse(example.want.strip(), mode="eval").body
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                and all(k.arg is not None for k in call.keywords)
                and isinstance(want, ast.Constant) and type(want.value) is str and want.value != value):
            return False
        if call.func.id != code.co_name:
            owner = test.globs.get(code.co_name)
            if (type(owner) is not FunctionType or owner.__code__ is not code
                    or test.globs.get(call.func.id) is not owner
                    or test.name != f"{owner.__module__}.{owner.__qualname__}"):
                return False
        for arg in [*call.args, *(k.value for k in call.keywords)]:
            ast.literal_eval(arg)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return False
    return True


def _record_fields(value):
    """Bound access to ordinary named tuple fields without invoking user getters."""
    cls = type(value)
    if type(cls) is not type or len(cls.__bases__) != 1 or cls.__base__ is not tuple:
        return ()
    fields = vars(cls).get("_fields")
    if (type(fields) is not tuple or not 1 <= len(fields) == tuple.__len__(value) <= 12
            or not all(type(f) is str and f.isidentifier() and len(f) <= 48 for f in fields)):
        return ()
    return fields


def _field_change(record, supplied, expected, actual):
    """Find one discrepant field with a matching peer in the same factory result."""
    fields = _record_fields(record)
    candidates = []
    for i, outer in enumerate(fields):
        part = tuple.__getitem__(record, i)
        for j, inner in enumerate(_record_fields(part)):
            old = tuple.__getitem__(part, j)
            if type(old) is not str or old == supplied or len(old) > 16 or expected.replace(supplied, old) != actual:
                continue
            if not any(type(other) is type(part) and tuple.__len__(other) > j
                       and type(tuple.__getitem__(other, j)) is str
                       and tuple.__getitem__(other, j) == supplied for other in tuple.__iter__(record)):
                continue
            changed = list(tuple.__iter__(part))
            changed[j] = supplied
            updated = list(tuple.__iter__(record))
            updated[i] = tuple.__new__(type(part), changed)
            candidates.append((tuple.__new__(type(record), updated), f"{outer}.{inner}", old))
    if len(candidates) == 1:
        return candidates[0]


def _factory_example(test, example, got, returned):
    """Check a documented factory -> consumer comparison by varying one field.

    None leaves ordinary doctests alone. False withholds ambiguous attribution.
    """
    if got != "False\n" or example.want != "True\n" or len(example.source) > 380:
        return
    body = ast.parse(example.source).body
    if len(body) != 2 or not isinstance(body[0], ast.Assign) or not isinstance(body[1], ast.Expr):
        return
    binding, compare = body[0], body[1].value
    maker = binding.value
    if not (len(binding.targets) == 1 and isinstance(binding.targets[0], ast.Name)
            and isinstance(maker, ast.Call) and isinstance(maker.func, ast.Name)
            and test.name.endswith("." + maker.func.id) and len(maker.args) == 1 and not maker.keywords
            and isinstance(maker.args[0], ast.Constant) and type(maker.args[0].value) is str
            and isinstance(compare, ast.Compare) and len(compare.ops) == 1 and isinstance(compare.ops[0], ast.Eq)
            and isinstance(compare.left, ast.Call) and isinstance(compare.left.func, ast.Name)
            and isinstance(compare.comparators[0], ast.Constant) and type(compare.comparators[0].value) is str):
        return
    call, variable = compare.left, binding.targets[0].id
    uses = [k.arg for k in call.keywords if isinstance(k.value, ast.Name) and k.value.id == variable]
    if len(uses) != 1 or not uses[0]:
        return
    code, actual = returned
    expected, supplied = compare.comparators[0].value, maker.args[0].value
    producer = test.globs.get(maker.func.id)
    if (type(producer) is not FunctionType or producer.__code__.co_filename != test.filename
            or test.name != f"{producer.__module__}.{producer.__qualname__}"):
        return False
    consumer = test.globs.get(call.func.id)
    record = test.globs.get(variable)
    if (type(consumer) is not FunctionType or consumer.__code__ is not code or code.co_filename != test.filename
            or not 0 < len(supplied) <= 16 or len(expected) > 180 or supplied not in expected or actual == expected):
        return False
    try:
        change = _field_change(record, supplied, expected, actual)
        if not change:
            return False
        revised, field, old = change

        def run(config):
            args = [ast.literal_eval(a) for a in call.args]
            kwargs = {k.arg: ast.literal_eval(k.value) for k in call.keywords if k.arg != uses[0]}
            return consumer(*args, **kwargs, **{uses[0]: config})

        control = run(record)
        if type(control) is not str or control != actual:
            return False
        replay = run(revised)
        if type(replay) is not str or replay != expected:
            return False
        # A stateful consumer might return the right answer on a later call
        # regardless of the argument. Restore the original input to check it.
        restored = run(record)
        if type(restored) is not str or restored != actual:
            return False
    except (Exception, SystemExit):
        return False
    return (f"Expected {expected!r}, returned {actual!r}. Changing only {variable}.{field} "
            f"from {old!r} to the supplied argument {supplied!r} restored the expected output.")


def _identity_check(test, example):
    """An exact doctest comparing the documented call with a module singleton."""
    if example.want not in ("True\n", "False\n") or len(example.source) > 256:
        return
    try:
        expr = ast.parse(example.source, mode="eval").body
        if (not isinstance(expr, ast.Compare) or len(expr.ops) != 1
                or not isinstance(expr.ops[0], (ast.Is, ast.IsNot))):
            return
        call, ref = expr.left, expr.comparators[0]
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                or not isinstance(ref, ast.Name) or ref.id not in test.globs or call.keywords):
            return
        for arg in call.args:
            ast.literal_eval(arg)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return
    owner = test.globs.get(call.func.id)
    sentinel = test.globs[ref.id]
    if (type(owner) is FunctionType and owner.__code__.co_filename == test.filename
            and test.name == f"{owner.__module__}.{owner.__qualname__}"
            and ref.id in owner.__globals__ and owner.__globals__[ref.id] is sentinel):
        return owner.__code__, ref.id, sentinel, isinstance(expr.ops[0], ast.IsNot), owner.__globals__


def _exception_text(example, got):
    """Matching exception types with different messages do not identify a faulty owner."""
    if not example.exc_msg or not got.startswith("Traceback (most recent call last):"):
        return False
    kind, sep, _ = example.exc_msg.partition(":")
    return bool(sep and kind.isidentifier() and got.splitlines()[-1].startswith(kind + ":"))


def _encoded_text(test, example, got, returned, guarded):
    """Require a real bytes result and a previously accepted bytes example of this API."""
    if not returned or returned[0] not in guarded or got != repr(returned[1]) + "\n":
        return False
    try:
        code = returned[0]
        if code.co_filename != test.filename or Path(test.filename).stat().st_size > 512_000:
            return False
        definitions = ast.parse(Path(test.filename).read_bytes()).body
        if not any(isinstance(fn, ast.FunctionDef) and fn.lineno == code.co_firstlineno
                   and fn.name == code.co_name and isinstance(fn.returns, ast.Name)
                   and fn.returns.id == "bytes" for fn in definitions):
            return False
        expected = ast.literal_eval(example.want.strip())
        expression = ast.parse(example.source, mode="eval").body
        return (type(expected) is str and expected.encode() == returned[1]
                and isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name)
                and expression.func.id == code.co_name)
    except (SyntaxError, TypeError, ValueError, RecursionError, OSError):
        return False


def _callback_pair(test, source):
    """Identify a documented mapping call with an explicit Python callback argument."""
    if len(source) > 512:
        return
    try:
        body = ast.parse(source).body
    except (SyntaxError, ValueError, RecursionError):
        return
    if len(body) != 1 or not isinstance(body[0], (ast.Expr, ast.Assign)):
        return
    call = body[0].value
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or len(call.args) != 2
            or not isinstance(call.args[0], ast.Name) or call.keywords):
        return
    owner, callback = test.globs.get(call.func.id), test.globs.get(call.args[0].id)
    if (type(owner) is FunctionType and type(callback) is FunctionType and owner is not callback
            and owner.__code__.co_filename == callback.__code__.co_filename == test.filename
            and test.name == f"{owner.__module__}.{owner.__qualname__}"
            and callback.__code__.co_argcount == 1):
        return owner.__code__, callback.__code__


def _mapped_keys(want, got, pairs):
    """Withhold a caller only when all changed keys came from observed callback returns."""
    if not pairs or max(len(want), len(got)) > 1024:
        return False
    try:
        expected, actual = ast.literal_eval(want), ast.literal_eval(got)
    except (ValueError, TypeError, SyntaxError, RecursionError):
        return False
    # Match the whole nested structure. A missing item or altered payload is
    # independent evidence that the callback's output alone cannot explain.
    changed = False
    keys = iter(pairs)

    def matches(left, right):
        nonlocal changed
        if type(left) is not dict or type(right) is not dict:
            return repr(left) == repr(right)
        if len(left) != len(right):
            return False
        for (a, x), (b, y) in zip(left.items(), right.items(), strict=True):
            if type(a) is not str or type(b) is not str or b != next(keys, None):
                return False
            if a != b:
                changed = True
            if not matches(x, y):
                return False
        return True

    return matches(expected, actual) and changed and next(keys, None) is None


class Observer(doctest.DocTestRunner):
    """Record only calls made during the example whose output is being judged."""

    def __init__(self, local, sampler=None, *, witness=False):
        self.witness = witness
        self.guarded_bytes = set()
        self.identity = None
        self.callback = None
        self.returned = self.delegation = self.string_return = None
        super().__init__(verbose=True, optionflags=0 if local else doctest.FAIL_FAST)
        self.sampler = sampler
        self.local = local
        self.called = set()
        self.rows = []
        self.edges = set()
        self.assignment = None
        self.prior_expression = ""

    def profile(self, frame, event, arg):
        parent = frame.f_back
        if self.callback and event == "return" and parent and frame.f_code is self.callback[1]:
            caller = parent.f_back if parent.f_code.co_name == "<dictcomp>" else parent
            if (caller and caller.f_code is self.callback[0] and type(arg) is str
                    and len(arg) <= 128 and len(self.mapped) < 64):
                self.mapped.append(arg)
        if self.delegation and parent is not None:
            self.delegation.observe(frame, event, arg)
        if (self.witness and event == "return" and parent is not None
                and parent.f_code.co_filename.startswith("<doctest ")):
            if self.identity and frame.f_code is self.identity[0]:
                self.identical = arg is self.identity[2]
            if type(arg) is OrderedDict:
                self.returned = frame.f_code.co_name, arg
            elif type(arg) is bytes and len(arg) <= 180:
                self.byte_return = frame.f_code, arg
            elif type(arg) is str and len(arg) <= 180:
                self.string_return = frame.f_code, arg
        if event != "call" or parent is None:
            return
        a, b = parent.f_code.co_filename, frame.f_code.co_filename
        if self.sampler and b == self.sampler.path:
            self.sampler.capture(frame)
        if self.local and b.startswith("/snapshot/"):
            self.called.add((b, frame.f_code.co_qualname))
        if not (a.startswith("/snapshot/") and b.startswith("/snapshot/")):
            return
        if parent.f_globals.get("__package__") == frame.f_globals.get("__package__"):
            return
        self.edges.add(
            (a.removeprefix("/snapshot/"), parent.f_lineno, b.removeprefix("/snapshot/"), frame.f_code.co_firstlineno)
        )

    def report_start(self, out, test, example):
        self.returned = self.string_return = self.byte_return = None
        self.identity = _identity_check(test, example) if self.local and self.witness else None
        self.identical = None
        self.callback = _callback_pair(test, example.source) if self.local and self.witness else None
        self.mapped = []
        self.delegation = _delegation(test, example) if self.witness and example.want else None
        self.edges.clear()
        self.called.clear()
        self.prior_expression = ""
        if self.assignment:
            variable, expression, called, mapped = self.assignment
            if example.source.strip() == variable:
                self.called.update(called)
                self.mapped = mapped
                self.prior_expression = expression + "\n"
            self.assignment = None
        sys.setprofile(self.profile)

    def record(self, test, example, status, observed):
        self.rows.append(
            {
                "line": test.lineno + example.lineno + 1,
                "name": test.name,
                "expression": self.prior_expression + example.source.rstrip(),
                "expected": example.want.rstrip(),
                "observed": observed.rstrip(),
                "status": status,
                "edges": sorted(self.edges),
            }
        )

    def report_success(self, out, test, example, got):
        sys.setprofile(None)
        if example.want and self.localized(test, self.prior_expression + example.source):
            if self.byte_return and repr(self.byte_return[1]) + "\n" == example.want:
                self.guarded_bytes.add(self.byte_return[0])
            self.record(test, example, "guarded", got)
        elif not example.want and self._called_owner(test):
            # Doctests often assign the return value, then display it on the next line.
            statements = ast.parse(example.source).body
            if len(statements) == 1 and isinstance(statements[0], ast.Assign):
                targets = statements[0].targets
                if len(targets) == 1 and isinstance(targets[0], ast.Name) and isinstance(statements[0].value, ast.Call):
                    self.assignment = targets[0].id, example.source.rstrip(), set(self.called), self.mapped

    def _called_owner(self, test):
        return self.local and any(
            path == test.filename and test.name.endswith("." + qualname) for path, qualname in self.called
        )

    def localized(self, test, expression):
        if not self.local:
            return bool(self.edges)
        if not self._called_owner(test):
            return False
        # A mismatch in project_wrapper(subject(...)) does not localize to the
        # documented subject. Accept transparent builtin materializers only.
        body = ast.parse(expression)
        parents = {id(child): node for node in ast.walk(body) for child in ast.iter_child_nodes(node)}
        name = test.name.rsplit(".", 1)[-1]
        for call in ast.walk(body):
            if not isinstance(call, ast.Call) or getattr(call.func, "id", getattr(call.func, "attr", "")) != name:
                continue
            current = call
            while (current := parents.get(id(current))) is not None:
                if isinstance(current, ast.Call) and not (
                    isinstance(current.func, ast.Name)
                    and current.func.id in {"list", "tuple", "sorted", "set", "len", "print"}
                    and current.func.id not in test.globs
                ):
                    break
            else:
                return True
        return False

    def report_failure(self, out, test, example, got):
        sys.setprofile(None)
        if self.local and self.witness and self._called_owner(test):
            if self.identity:
                _, name, sentinel, negated, namespace = self.identity
                if (self.identical is None or name not in test.globs or test.globs[name] is not sentinel
                        or name not in namespace or namespace[name] is not sentinel
                        or got != repr(self.identical != negated) + "\n" or got == example.want):
                    self.record(test, example, "unconfirmed_mismatch", got)
                    return
                self.record(test, example, "defect", got)
                self.rows[-1]["identity_check"] = f"Return object is {'also' if self.identical else 'distinct from'} {name}."
                return
            if _exception_text(example, got):
                self.record(test, example, "unconfirmed_exception_text", got)
                return
            if _encoded_text(test, example, got, self.byte_return, self.guarded_bytes):
                self.record(test, example, "conflicting_representation", got)
                return
            if _mapped_keys(example.want, got, self.mapped):
                self.record(test, example, "ambiguous_delegation", got)
                return
        if self.delegation and self.delegation.ambiguous(got):
            self.record(test, example, "ambiguous_delegation", got)
            return
        if (
            self.returned
            and test.name.endswith("." + self.returned[0])
            and self._called_owner(test)
            and _ordered_display(example.source, example.want, got, self.returned)
        ):
            self.record(test, example, "representation_only", got)
            return
        direct = self._called_owner(test) and _string_example(test, example, got, self.string_return)
        if self.local and self.witness and self.string_return and self._called_owner(test):
            comparison = _factory_example(test, example, got, self.string_return)
            if comparison is False:
                self.record(test, example, "ambiguous_delegation", got)
                return
            if comparison:
                self.record(test, example, "defect", got)
                self.rows[-1]["factory_example"] = comparison
                return
        self.record(
            test,
            example,
            "defect"
            if direct or (self.localized(test, self.prior_expression + example.source) and example.want)
            else "unconfirmed_mismatch",
            got,
        )

        if direct:
            self.rows[-1]["string_example"] = True

    def report_unexpected_exception(self, out, test, example, exc_info):
        sys.setprofile(None)
        self.record(test, example, "example_error", exc_info[0].__name__)


def collect_stream(argv, request, deadline, timeout_reason):
    # Child processes emit complete JSON records as they finish. Keep the completed
    # records even if the sibling stream or a later test consumes the deadline.
    try:
        proc = subprocess.run(
            argv, input=json.dumps(request).encode(), capture_output=True, timeout=max(0, deadline - time.monotonic())
        )
        data, finished = proc.stdout, proc.returncode == 0
    except subprocess.TimeoutExpired as exc:
        data, finished = exc.stdout or b"", False
    rows, gaps = [], []
    for line in data.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(event, dict):
            if event.get("sampling") is True:
                timeout_reason = "boundary_sampling_incomplete"
            if event.get("error"):
                gaps.append({"reason": str(event["error"])})
            rows.extend(event.get("examples", []))
            gaps.extend(event.get("gaps", []))
    if not finished:
        gaps.append({"reason": timeout_reason})
    return rows, gaps


def paired_observations(request):
    # Both observers share the same wall clock and namespace. The parent can
    # return a finished public assertion when the doctest stream times out.
    deadline = request.get("deadline", time.monotonic() + request["timeout"]) - 0.7
    test = {
        "path": str(ROOT / request["path"]),
        "test": request["test"],
        "boundary": request.get("boundary", False),
        "witness": request.get("witness", False),
    }
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        docs = pool.submit(
            collect_stream,
            [sys.executable, "-s", "-P", "-B", __file__, "--docs"],
            request,
            deadline,
            "doctest_incomplete",
        )
        tests = pool.submit(
            collect_stream,
            [sys.executable, "-s", "-P", "-B", "/probe_helper.py"],
            test,
            deadline,
            "paired_tests_unavailable",
        )
        # Each observer publishes its finished records as it completes, whichever
        # finishes first: an outer wall-clock cutoff can then never discard the
        # records a second time. The final summary carries no rows, so a stream
        # interrupted in between cannot re-emit them. Emission order between the
        # two observers is canonicalized downstream: replays are matched by
        # observation identity, not position, and the packet re-sorts its rows.
        for future in concurrent.futures.as_completed((docs, tests)):
            examples, gaps = future.result()
            print(json.dumps({"examples": examples, "gaps": gaps}), file=sys.__stdout__, flush=True)
            if future is tests and request.get("witness") and any(g.get("collection_failed") for g in gaps):
                # A fresh interpreter can recover a literal assertion without loading
                # the broken suite. Keep the original gap and the same wall deadline.
                examples, gaps = collect_stream(
                    [sys.executable, "-s", "-P", "-B", __file__, "--table"], request, deadline, "table_incomplete"
                )
                print(json.dumps({"examples": examples, "gaps": gaps}), file=sys.__stdout__, flush=True)
    return {"examples": [], "gaps": []}


def inspect(request, stream=None):
    path = ROOT / request["path"]
    parent = path.parent
    while (parent / "__init__.py").is_file() and parent != ROOT:
        parent = parent.parent
    parts = list(path.relative_to(parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    if not parts or not all(p.isidentifier() for p in parts):
        return {"error": "unsupported_module_layout"}
    contracts = runpy.run_path(str(Path(__file__).with_name("contracts.py"))) if request.get("witness") else None
    sys.path.insert(0, str(parent))
    module = importlib.import_module(".".join(parts))
    if Path(module.__file__).resolve() != path:
        return {"error": "module_origin_mismatch"}
    examples, gaps = [], []
    if contracts and sys.argv[1:] == ["--table"]:
        rows = contracts["probe"](module, path, ROOT, request["test"], gaps)
        return {"examples": list(rows), "gaps": gaps}
    sampler = runpy.run_path("/boundaries.py")["Sampler"](path) if request.get("boundary") else None
    pending = {}
    for test in doctest.DocTestFinder().find(module):
        if not test.examples or Path(test.filename).resolve() != path:
            continue
        if test.lineno is None:
            gaps.append({"name": test.name, "reason": "unknown_source_line"})
            continue
        observer = Observer(request.get("local", False), sampler, witness=request.get("witness", False))
        try:
            result = observer.run(test, out=lambda _: None)
        finally:
            sys.setprofile(None)
        if request.get("witness") and observer.rows:
            # Packet components use the checkout path. The actual import prefix
            # can omit src/ and __init__; retain any class qualification.
            prefix = ".".join(path.relative_to(ROOT).with_suffix("").parts)
            for row in observer.rows:
                if row["name"].startswith(module.__name__ + "."):
                    row["name"] = prefix + row["name"][len(module.__name__) :]
        if sampler and observer.rows:
            name = test.name.rsplit(".", 1)[-1]
            if name in sampler.focus or any(row["status"] == "defect" for row in observer.rows):
                if request.get("witness"):
                    pending[name] = None
                else:
                    observer.rows.extend(sampler.collect(name))
        if stream is None:
            examples.extend(observer.rows)
        elif observer.rows:
            print(json.dumps({"examples": observer.rows}), file=stream, flush=True)
        if result.attempted < len(test.examples):
            gaps.append({"name": test.name, "reason": "skipped_or_unreached_examples"})
    # Keep v6 public examples ahead of speculative inputs under the same deadline.
    if pending and stream is not None:
        print(json.dumps({"sampling": True}), file=stream, flush=True)
    for name in pending:
        rows = sampler.collect(name)
        if stream is None:
            examples.extend(rows)
        elif rows:
            print(json.dumps({"examples": rows}), file=stream, flush=True)
    if contracts:
        for row in contracts["probe"](module, path, ROOT, None, gaps):
            if stream is None:
                examples.append(row)
            else:
                print(json.dumps({"examples": [row]}), file=stream, flush=True)
    return {"examples": examples, "gaps": gaps}


if __name__ == "__main__":
    random.seed(0)
    resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            request = json.load(sys.stdin)
            if sys.argv[1:] in (["--docs"], ["--table"]) or not request.get("test"):
                # Stream every completed record, with or without a paired test:
                # one slow later example must not discard the module's earlier
                # finished observations when the replay is interrupted.
                report = inspect(request, sys.__stdout__)
            else:
                report = paired_observations(request)
    except Exception as exc:
        report = {"error": "probe_error", "detail": type(exc).__name__ + ": " + str(exc)[:300]}
    print(json.dumps(report, allow_nan=False))
