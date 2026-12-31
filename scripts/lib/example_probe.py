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
from types import FunctionType, GetSetDescriptorType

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


def _asserted_text(test, example, returned, argument):
    """Read one failed direct string equality. Never evaluate a doc expression here."""
    if not returned or example.want or example.exc_msg or len(example.source) > 384:
        return
    code, value = returned
    owner = test.globs.get(code.co_name)
    if (type(owner) is not FunctionType or owner.__code__ is not code or code.co_filename != test.filename
            or code.co_qualname != code.co_name or test.name != f"{owner.__module__}.{owner.__qualname__}"):
        return
    try:
        (statement,) = ast.parse(example.source).body
        if not isinstance(statement, ast.Assert) or statement.msg is not None:
            return
        check = statement.test
        if not isinstance(check, ast.Compare) or len(check.ops) != 1 or not isinstance(check.ops[0], ast.Eq):
            return
        call, expected = check.left, check.comparators[0]
        if isinstance(expected, ast.Call):
            call, expected = expected, call
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                or call.func.id != code.co_name or call.keywords or not isinstance(expected, ast.Constant)
                or type(expected.value) is not str or len(expected.value) > 180 or expected.value == value):
            return
        (arg,) = call.args
        supplied = test.globs.get(arg.id) if isinstance(arg, ast.Name) else ast.literal_eval(arg)
        if type(supplied) is str and len(supplied) <= 128 and type(argument) is str and argument == supplied:
            return f"{code.co_name}({ascii(supplied)})", ascii(expected.value), ascii(value)
    except (TypeError, ValueError, SyntaxError, RecursionError):
        return


def _conflicting_example(test, cls, method, field, supplied, want, actual):
    """An asserted value may belong to a different input in the same snapshot.

    Require a parameterized method test with both prefixed and bare inputs,
    then run both controls here. A similar-looking string alone proves nothing.
    """
    if (not supplied or not actual.endswith(supplied) or not want or len(actual) != len(supplied) + 1
            or actual[0].isalnum() or not want.startswith(actual[0]) or supplied.startswith(actual[0])):
        return False
    module = Path(test.filename).stem
    fixture = ROOT / "tests" / f"test_{module}.py"
    try:
        if not fixture.is_file() or fixture.stat().st_size > 256_000:
            return False
        tree = ast.parse(fixture.read_bytes())
        package = cls.__module__.rpartition(".")[0]
        if not any(isinstance(n, ast.ImportFrom) and not n.level and n.module == package
                   and any(a.name == module and not a.asname for a in n.names) for n in tree.body):
            return False
        (fn,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == f"test_{method}"]
        (mark,) = fn.decorator_list
        (param,) = fn.args.args
        name = param.arg
        if (not isinstance(mark, ast.Call) or ast.unparse(mark.func) != "pytest.mark.parametrize"
                or mark.keywords or len(mark.args) != 2 or ast.literal_eval(mark.args[0]) != name):
            return False
        controls = ast.literal_eval(mark.args[1])
        if (type(controls) not in (list, tuple) or len(controls) != 2 or not all(type(v) is str for v in controls)
                or set(controls) != {want, want[1:]} or supplied in controls):
            return False
        assignment, assertion = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        if not isinstance(assignment, ast.Assign) or not isinstance(assertion, ast.Assert):
            return False
        (target,) = assignment.targets
        if (not isinstance(target, ast.Name) or assertion.msg is not None
                or ast.unparse(assignment.value) != f"{module}.{cls.__name__}().{method}({name})"
                or ast.unparse(assertion.test) != f"{target.id}.{field} == {want!r}"):
            return False
        for arg in controls:
            result = vars(cls)[method](cls(), arg)
            if type(result) is not cls:
                return False
            item = object.__getattribute__(result, "__dict__")[field]
            if type(item) is not str or item != want:
                return False
        return True
    except (Exception, SystemExit):
        return False


def _record_display(test, example, got, returned):
    """Match a fluent result to *all* its documented fields and exact unquoted display."""
    if not returned or max(len(example.source), len(example.want), len(got)) > 1024:
        return
    code, value = returned
    cls = type(value)
    if (type(cls) is not type or cls.__base__ is not object or code.co_filename != test.filename
            or test.name != f"{cls.__module__}.{code.co_qualname}" or test.globs.get(cls.__name__) is not cls
            or code.co_qualname != f"{cls.__name__}.{code.co_name}"):
        return
    try:
        call = ast.parse(example.source, mode="eval").body
        expected = ast.parse(example.want.strip(), mode="eval").body
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute)
                or call.func.attr != code.co_name or not isinstance(call.func.value, ast.Call)
                or not isinstance(call.func.value.func, ast.Name) or call.func.value.func.id != cls.__name__
                or not isinstance(expected, ast.Call) or not isinstance(expected.func, ast.Name)
                or expected.func.id != cls.__name__ or expected.args or not 1 <= len(expected.keywords) <= 16
                or type(vars(cls).get("__dict__")) is not GetSetDescriptorType):
            return
        fields = object.__getattribute__(value, "__dict__")
        keys = [k.arg for k in expected.keywords]
        if (type(fields) is not dict or len(fields) != len(keys) or not all(type(k) is str for k in fields)
                or set(keys) != fields.keys() or any(k in vars(cls) for k in keys)):
            return
        different = []
        for kw in expected.keywords:
            item = fields[kw.arg]
            if (not isinstance(kw.value, ast.Constant) or type(kw.value.value) is not type(item)
                    or type(item) not in (str, int, bool, type(None)) or len(str(item)) > 256):
                return
            if kw.value.value != item:
                different.append((kw.arg, kw.value.value, item))
        display = ", ".join(f"{k}={fields[k]}" for k in keys)
        if got != f"{cls.__name__}({display})\n":
            return
        if not different:
            return "representation_only", None
        # Preserve genuine field changes. A disagreement about an identifier
        # copied verbatim from the example is not enough to blame the method.
        (field, want, actual), = different
        (argument,) = call.args
        if type(actual) is not str or not isinstance(argument, ast.Constant) or type(argument.value) is not str:
            return
        supplied = argument.value
        if (not call.keywords and not call.func.value.args and not call.func.value.keywords
                and _conflicting_example(test, cls, code.co_name, field, supplied, want, actual)):
            return "conflicting_example", None
        if (actual == supplied and want == actual.lower() and not call.keywords
                and not call.func.value.args and not call.func.value.keywords):
            return "defect", [actual, want, cls.__name__, field]
    except (AttributeError, SyntaxError, TypeError, ValueError, RecursionError):
        return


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


def _plain_text_display(test, example, got, returned):
    """Unquoted prose may document the text rather than its interactive display."""
    if not returned or max(len(example.source), len(example.want), len(got)) > 180:
        return False
    code, value = returned
    if (type(value) is not str or not value or not value.isprintable() or example.want != value + "\n"
            or got != repr(value) + "\n" or code.co_filename != test.filename or code.co_qualname != code.co_name):
        return False
    try:
        call = ast.parse(example.source, mode="eval").body
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != code.co_name:
            return False
        owner = test.globs.get(call.func.id)
        if type(owner) is not FunctionType or owner.__code__ is not code or test.name != f"{owner.__module__}.{owner.__name__}":
            return False
        for arg in [*call.args, *(k.value for k in call.keywords)]:
            ast.literal_eval(arg)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return False
    try:
        # Valid Python output could specify a different type (e.g. 42 versus '42').
        ast.parse(value.strip(), mode="eval")
    except SyntaxError:
        return True
    return False


def _ambiguous_print(test, example, got, returned):
    """Keep a display-only discrepancy out of the defect ballot, never mark it as passing."""
    if not returned or "print" in test.globs or max(len(example.source), len(example.want), len(got)) > 240:
        return
    code, value = returned
    if (type(value) is not str or not value or got != value + "\n" or "\n" in value
            or code.co_filename != test.filename or not test.name.endswith("." + code.co_name)):
        return
    try:
        outer = ast.parse(example.source, mode="eval").body
        if not (isinstance(outer, ast.Call) and isinstance(outer.func, ast.Name) and outer.func.id == "print"
                and len(outer.args) == 1 and not outer.keywords):
            return
        call = outer.args[0]
        if (not isinstance(call, ast.Call) or not call.args or any(k.arg is None for k in call.keywords)
                or getattr(call.func, "attr", getattr(call.func, "id", None)) != code.co_name):
            return
        arg = ast.literal_eval(call.args[0])
        for v in [*call.args[1:], *(k.value for k in call.keywords)]:
            ast.literal_eval(v)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return
    want = example.want.removesuffix("\n")
    if type(arg) is not str or "\n" in want:
        return
    if want.startswith(value + " # ") and any(c.isalpha() for c in want[len(value) + 3:]):
        return "possible_output_annotation"
    if (value[-1] in "\ufe0e\ufe0f" and value[:-1] == want and want and not want[-1].isascii()
            and want[-1] not in "\ufe0e\ufe0f" and value[-1] not in arg):
        return "ambiguous_presentation_selector"
    # The transformed suffix agrees, but a word copied from the input
    # has extra leading letters in the expected transcript.
    if want.endswith(value) and want[:-len(value)].isalpha() and value[0].isalpha():
        prefix, space, tail = arg.rpartition(" ")
        if prefix and space and tail and value.startswith(prefix + space) and value != arg and value[len(prefix) + 1:]:
            return "inconsistent_example_prefix"


def _abbreviated_sequence(example, got):
    """Withhold an elided middle only when both visible ends agree exactly."""
    want = example.want
    if ("..." not in want or max(len(want), len(got)) > 650
            or example.options.get(doctest.ELLIPSIS) is False
            or not doctest.OutputChecker().check_output(want, got, doctest.ELLIPSIS)):
        return False
    try:
        shown, actual = (ast.parse(s.strip(), mode="eval").body for s in (want, got))
        if not isinstance(shown, (ast.List, ast.Tuple)) or type(shown) is not type(actual):
            return False
        index, = [i for i, item in enumerate(shown.elts) if isinstance(item, ast.Constant) and item.value is ...]
        if not 0 < index < len(shown.elts) - 1 or len(actual.elts) < len(shown.elts):
            return False
        # Limit the comparison to literal displays. AST equality keeps bool
        # distinct from int and quoted dots distinct from an elision.
        ast.literal_eval(shown)
        ast.literal_eval(actual)
        end = index + 1 - len(shown.elts)
        visible = [*actual.elts[:index], shown.elts[index], *actual.elts[end:]]
        return all(ast.dump(x) == ast.dump(y) for x, y in zip(shown.elts, visible, strict=True))
    except (ValueError, SyntaxError, TypeError, RecursionError):
        return False


def _singleton_comparison(test, example, got, returned):
    """Bind a literal singleton example to its direct return, without formatting subject objects."""
    if not returned or max(len(example.source), len(example.want), len(got)) > 180:
        return
    code, actual = returned
    owner = test.globs.get(code.co_name)
    if (type(owner) is not FunctionType or owner.__code__ is not code or code.co_filename != test.filename
            or code.co_qualname != code.co_name or test.name != f"{owner.__module__}.{code.co_name}"):
        return
    try:
        call = ast.parse(example.source, mode="eval").body
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == code.co_name
                and len(call.args) == 1 and not call.keywords):
            return
        arg = ast.literal_eval(call.args[0])
        want = ast.literal_eval(example.want.strip())
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return
    if type(arg) not in (list, tuple) or len(arg) != 1 or type(arg[0]) not in (str, bytes, bool, int):
        return

    def shape(value):
        if type(value) is type(arg[0]) and value == arg[0]:
            return type(value).__name__
        if type(value) is type(arg) and len(value) == 1 and type(value[0]) is type(arg[0]) and value[0] == arg[0]:
            return type(value).__name__

    required, observed = shape(want), shape(actual)
    if (required and observed and required != observed and got == repr(actual) + "\n"
            and example.want == repr(want) + "\n"):
        return (f"Executable doctest {example.source.strip()} with a one-element {type(arg).__name__}. "
                f"Required {required} {want!r}. Both runs returned {observed} {actual!r}.")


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
            if self.local and self.owner.endswith("." + frame.f_code.co_qualname) and arg is not None:
                self.direct_return = frame.f_code, arg
            if type(arg) is OrderedDict:
                self.returned = frame.f_code.co_name, arg
            elif type(arg) is bytes and len(arg) <= 180:
                self.byte_return = frame.f_code, arg
            elif type(arg) is str and len(arg) <= 180:
                self.string_return = frame.f_code, arg
        if event != "call" or parent is None:
            return
        if (self.witness and self.local and parent.f_code.co_filename.startswith("<doctest ")
                and self.owner.endswith("." + frame.f_code.co_qualname) and frame.f_code.co_argcount):
            self.argument = frame.f_locals.get(frame.f_code.co_varnames[0])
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
        self.returned = self.string_return = self.byte_return = self.direct_return = None
        self.owner = test.name
        self.argument = None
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
            if _plain_text_display(test, example, got, self.direct_return):
                self.record(test, example, "representation_only", got)
                return
            ambiguity = _ambiguous_print(test, example, got, self.direct_return)
            if ambiguity:
                self.record(test, example, ambiguity, got)
                return
            if _abbreviated_sequence(example, got):
                self.record(test, example, "abbreviated_sequence", got)
                return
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
            display = _record_display(test, example, got, self.direct_return)
            if display:
                status, transfer = display
                self.record(test, example, status, got)
                if transfer:
                    self.rows[-1]["case_transfer"] = transfer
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

        if self.witness and self.local and self.rows[-1]["status"] == "defect":
            comparison = _singleton_comparison(test, example, got, self.direct_return)
            if comparison:
                self.rows[-1]["singleton_comparison"] = comparison
        if direct:
            self.rows[-1]["string_example"] = True

    def report_unexpected_exception(self, out, test, example, exc_info):
        sys.setprofile(None)
        if (self.local and self.witness and exc_info[0] is AssertionError and self._called_owner(test)
                and not self.prior_expression):
            result = _asserted_text(test, example, self.string_return, self.argument)
            if result:
                call, wanted, actual = result
                self.record(test, example, "defect", actual)
                self.rows[-1].update(expression=call, expected=wanted, string_example=True)
                return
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


def _script_observations(request, deadline):
    # A fresh process per owner prevents earlier examples from supplying
    # state. Keep the paired observer's single deadline and literal call cap.
    examples, gaps = [], []
    names = request["script_names"]
    if len(names) > 32:
        gaps.append({"reason": "literal_assertion_budget"})
    for name in names[:32]:
        if time.monotonic() >= deadline:
            gaps.append({"reason": "script_incomplete"})
            break
        rows, issues = collect_stream(
            [sys.executable, "-s", "-P", "-B", __file__, "--table"],
            dict(request, script_owner=name), deadline, "script_incomplete",
        )
        examples.extend(rows)
        gaps.extend(issues)
    return examples, gaps


def paired_observations(request):
    # Both observers share the same wall clock and namespace. The parent can
    # return a finished public assertion when the doctest stream times out.
    deadline = request.get("deadline", time.monotonic() + request["timeout"]) - 0.7
    test = {
        "path": str(ROOT / request["path"]),
        "test": request["test"],
        "boundary": request.get("boundary", False),
        "witness": request.get("witness", False),
        "saved_lines": request.get("saved_lines", ()),
    }
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        docs = pool.submit(
            collect_stream,
            [sys.executable, "-s", "-P", "-B", __file__, "--docs"],
            request,
            deadline,
            "doctest_incomplete",
        )
        if request.get("witness") and request.get("script_names"):
            tests = pool.submit(_script_observations, request, deadline)
        else:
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


def _declared_src_package(path):
    """A pytest src root can have a documentation-only package marker."""
    import importlib.util
    import tomllib

    src = ROOT / "src"
    if src not in path.parents or path.parent == src:
        return False
    package = path.relative_to(src).parts[0]
    if (not package.isidentifier() or package in sys.stdlib_module_names or package in sys.modules
            or (ROOT / package).exists() or (ROOT / (package + ".py")).exists()
            or not (src / package / "__init__.py").is_file() or importlib.util.find_spec(package) is not None):
        return False
    # Read only the exact declaration. Never run project configuration, evaluate
    # paths supplied by it, or retry a failed import under another identity.
    marker = src / "__init__.py"
    settings = ROOT / "pyproject.toml"
    try:
        if (marker.is_symlink() or settings.is_symlink() or not settings.is_file()
                or marker.stat().st_size > 4096 or settings.stat().st_size > 262144):
            return False
        tree = ast.parse(marker.read_bytes())
        if tree.body and not (len(tree.body) == 1 and ast.get_docstring(tree) is not None):
            return False
        with settings.open("rb") as stream:
            pytest = tomllib.load(stream)["tool"]["pytest"]
        if not isinstance(pytest, dict) or ("ini_options" in pytest and "pythonpath" in pytest):
            return False
        options = pytest.get("ini_options", pytest)
        return isinstance(options, dict) and options.get("pythonpath") == ["src"]
    except (OSError, SyntaxError, LookupError, TypeError, ValueError, RecursionError):
        return False


def inspect(request, stream=None):
    path = ROOT / request["path"]
    parent = path.parent
    while (parent / "__init__.py").is_file() and parent != ROOT:
        parent = parent.parent
    if request.get("witness") and (parent != path.parent or path.stem in sys.stdlib_module_names):
        # A package may sit below an implicit namespace (PEP 420). Dropping
        # that prefix can resolve the leaf to an already loaded stdlib module.
        base = ROOT / "src" if ROOT / "src" in path.parents else ROOT
        if base in parent.parents and all(p.isidentifier() for p in parent.relative_to(base).parts):
            parent = base
    declared_src = request.get("witness") and parent == ROOT and _declared_src_package(path)
    if declared_src:
        parent = ROOT / "src"
    parts = list(path.relative_to(parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    if not parts or not all(p.isidentifier() for p in parts):
        return {"error": "unsupported_module_layout"}
    contracts = runpy.run_path(str(Path(__file__).with_name("contracts.py"))) if request.get("witness") else None
    if declared_src:
        # Keep the interpreter and previously installed packages ahead of src.
        sys.path.append(str(parent))
    else:
        sys.path.insert(0, str(parent))
    module = importlib.import_module(".".join(parts))
    if request.get("witness") and not getattr(module, "__file__", None):
        return {"error": "module_origin_mismatch"}
    if Path(module.__file__).resolve() != path:
        return {"error": "module_origin_mismatch"}
    examples, gaps = [], []
    if contracts and sys.argv[1:] == ["--table"]:
        rows = contracts["probe"](module, path, ROOT, request["test"], gaps, script_owner=request.get("script_owner"))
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
