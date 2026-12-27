"""Optional behavior-preservation contract. Never use a Git diff alone as a finding."""

import ast
import re
import time
from pathlib import Path

from .findings import _isolated
from .review_map import MAX_SOURCE_BYTES

WORKER = Path(__file__).with_name("review_intervention.py")


def _functions(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
        return {}
    try:
        nodes = ast.parse(path.read_bytes()).body
    except (ValueError, SyntaxError, RecursionError):
        return {}
    return {n.name: n for n in nodes if isinstance(n, ast.FunctionDef)}


def _boundaries():
    """Small, project-independent positional domains. Reference errors are never oracles."""
    for value in ("Ab", "a b", "a\tb", "a\nb", "0", "1", "2", "a.2", "--ab", " a  b ", "", 0, 1, 2, -1):
        yield (value,)
    for value in (["a", "b", "a"], ["/a"], [("ab", "c"), ("a", "bc")]):
        yield (value,)
    for value in ("/a", "./a", "a/b", "\t", "\n", "a", "é", "界", True, False, (), [], {}):
        yield (value,)
    yield ("Ab Cd", "-")
    yield (["a", "b", "a"], ["a"])
    yield ("a", {"a"})
    for index in (0, 1):
        yield ("ab", index)
        yield ("ab", index, "a")
    for value in (2, 0, "A", "a\tb", " a  b "):
        yield ({"a": value}, "a")
        yield ({}, "a", value)
    yield ({"a": "A"}, "a", ["a", "b"], None, True)


def _calls(name, node, seeds):
    low = len(node.args.args) + len(node.args.posonlyargs) - len(node.args.defaults)
    high = low + len(node.args.defaults)
    if node.args.vararg or node.args.kwarg or None in node.args.kw_defaults:
        return []
    calls = {}
    for text in seeds:
        if len(text) > 256:
            continue
        try:
            call = ast.parse(text, mode="eval").body
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == name
                    and len(call.args) == 1 and not call.keywords and isinstance(call.args[0], ast.Constant)):
                continue
            value = call.args[0].value
        except (SyntaxError, ValueError, RecursionError):
            continue
        if isinstance(value, str) and len(value) <= 64:
            # Repeat a delimited field, preserving the suffix and original syntax.
            for match in re.finditer(r"[-_.:/ ]", value):
                i = match.end()
                calls[repr((value[:i] + value,))] = None
    for args in _boundaries():
        if low <= len(args) <= high:
            calls[repr(args)] = None
    return list(calls)[:48]


def _run(source, path, calls, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    result = _isolated(
        source, ["/usr/bin/python3", "-s", "-P", "-B", "/reviewer.py"], remaining,
        reviewer=WORKER, request={"path": path, "calls": calls},
    )
    rows = result.get("output")
    if not isinstance(rows, list) or len(rows) != len(calls):
        return None
    if not all(v is None or isinstance(v, str) and len(v) <= 160 for v in rows):
        return None
    return rows


def compare(base, current, path, sha, findings, gaps, timeout):
    """One extra wall-clock allowance per selected module, including fresh confirmation."""
    before, after = _functions(base / path), _functions(current / path)
    calls = []
    for name, node in after.items():
        old = before.get(name)
        if not old:
            continue
        try:
            if ast.dump(old) == ast.dump(node):
                continue
            compatible = not (old.decorator_list or node.decorator_list) and ast.dump(old.args) == ast.dump(node.args)
        except RecursionError:
            compatible = False
        known = [r for r in findings if r["path"] == path and r["name"].split(".")[-1] == name]
        if any(r["status"] == "defect" for r in known):
            continue
        seeds = [r.get("witness") or r["expression"] for r in known if r["status"] == "guarded"]
        args = _calls(name, node, seeds[:16])
        if not compatible or not args or len(calls) + len(args) > 512:
            gaps.append({"path": path, "name": name, "reason": "preservation_input_gap"})
            continue
        calls.extend((name, a) for a in args)
    if not calls:
        return
    deadline = time.monotonic() + timeout
    reference = _run(base, path, calls, deadline)
    actual = _run(current, path, calls, deadline)
    if reference is None or actual is None:
        gaps.append({"path": path, "reason": "preservation_unavailable"})
        return
    candidates = {}
    supported = set()
    for call, expected, observed in zip(calls, reference, actual, strict=True):
        name, _ = call
        if expected is None or observed is None or expected.startswith("raises "):
            continue
        if expected == "returned" or observed == "returned":
            if not observed.startswith("raises "):
                continue  # Opaque values establish normal completion only.
        supported.add(name)
        if expected != observed:
            candidates.setdefault(name, (call, expected, observed))
    for name in sorted({name for name, _ in calls} - supported):
        gaps.append({"path": path, "name": name, "reason": "preservation_no_comparable_input"})
    for name, (call, expected, observed) in candidates.items():
        # Confirm the exact call in isolation, independent of prior calls, caches and mutations.
        if (_run(base, path, [call], deadline) != [expected]
                or _run(current, path, [call], deadline) != [observed]):
            gaps.append({"path": path, "name": name, "reason": "preservation_unconfirmed"})
            continue
        findings.append(dict(path=path, name=name, line=after[name].lineno, status="defect", edges=[],
                             expression=name + call[1], expected=expected, observed=observed,
                             preservation_sha=sha, contract_probe=True))
