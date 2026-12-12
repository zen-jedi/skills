"""Optional pytest observer, executed only in the isolated snapshot."""

import contextlib
import io
import json
import runpy
import sys
from pathlib import Path

ROOT = Path("/snapshot")


def _test_rows(path, target, boundary=False):
    """Observe the paired test module with the distribution's optional pytest, in the snapshot namespace."""
    import ast
    import os
    import re

    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    import pytest

    source_lines = target.read_text().splitlines()
    definitions = {n.name: n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef)}
    sampler = runpy.run_path("/boundaries.py")["Sampler"](path) if boundary else None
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

    class Plugin:
        def pytest_collection_modifyitems(self, items):
            # An executable contract must identify the reviewed API. Unrelated tests
            # and fixture failures cannot establish a public behavior mismatch.
            self.owners = {}
            groups = {}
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
            items[:] = [
                group[i]
                for i in range(max(map(len, groups.values()), default=0))
                for group in groups.values()
                if i < len(group)
            ][:100]

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):
            name = self.owners[item.nodeid]
            self.call_lines = set()

            def trace(frame, event, arg):
                if event == "call" and frame.f_code.co_name == name and frame.f_code.co_filename == str(path):
                    if sampler:
                        sampler.capture(frame)
                    caller = frame.f_back
                    while caller and caller.f_code.co_filename != str(target):
                        caller = caller.f_back
                    if caller:
                        self.call_lines.add(caller.f_lineno)

            import random

            random.seed(0)
            sys.setprofile(trace)
            try:
                yield
            finally:
                sys.setprofile(None)

        def pytest_runtest_logreport(self, report):
            if sampler and report.when == "call" and (report.failed or self.owners[report.nodeid] in sampler.focus):
                rows = sampler.collect(self.owners[report.nodeid])
                if rows:
                    print(json.dumps({"examples": rows}), file=stream, flush=True)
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
                        rows.append(
                            {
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
                        )
                if rows:
                    print(json.dumps({"examples": rows}), file=stream, flush=True)
            if report.when != "call" or not report.failed or not getattr(self, "call_lines", None):
                return
            crash = getattr(report.longrepr, "reprcrash", None)
            if not crash or Path(crash.path).resolve() != target:
                return
            assertion = source_lines[crash.lineno - 1].strip()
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

            print(json.dumps({"examples": [row]}), file=stream, flush=True)

    # Resolve the collection root and traceback source locations consistently.
    # A conventional src-layout module lives under the snapshot's src/ root and
    # is imported through that fixed package root -- never through the project's
    # pytest config, which stays unloaded. Source paths directly inside src and
    # nested namespace packages are both ordinary layouts, so no __init__ walk
    # is needed. Every other module keeps the snapshot root as its only import
    # root, with the same precedence as before.
    src = ROOT / "src"
    sys.path.insert(0, str(ROOT))
    if src in path.parents:
        sys.path.insert(1, str(src))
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
                "--assert=rewrite",
                "-p",
                "no:cacheprovider",
                str(target),
            ],
            plugins=[Plugin()],
        )
    return {"examples": [], "gaps": [] if code in (0, 1) else [{"reason": "paired_tests_unavailable"}]}


if __name__ == "__main__":
    request = json.load(sys.stdin)
    print(json.dumps(_test_rows(Path(request["path"]), ROOT / request["test"], request.get("boundary", False))))
