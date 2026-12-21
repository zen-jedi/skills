"""Observe calls from passing unittest cases in one read-only Git snapshot.

This is a diagnostic for cooperative Python projects. Test code and the profiler
share an interpreter. This evidence is unsuitable for a release verdict.
"""

import argparse
import ast
import contextlib
import hashlib
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath

ADAPTER = "python-unittest-calls-v1"


def inventory(root, targets):
    """Count top-level function definitions, including decorated and async functions."""
    if not targets or len(set(targets)) != len(targets):
        raise ValueError("invalid_targets")
    objects = []
    for name in sorted(targets):
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != name or rel.suffix != ".py":
            raise ValueError("invalid_target")
        path = root / rel
        if path.resolve() != path or not path.is_file():
            raise ValueError("missing_target")
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        functions = [node for node in ast.parse(raw).body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        if not functions:
            raise ValueError("empty_target")
        for node in functions:
            line = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            objects.append({"path": name, "sha256": digest, "name": node.name, "line": line})
    return objects


def sample():
    """Child entry point. The installed isolation launcher provides /snapshot and a fresh interpreter."""
    request = json.load(sys.stdin)
    source = Path("/snapshot")
    objects = inventory(source, request["targets"])
    by_location = {(str(source / o["path"]), o["name"], o["line"]): i for i, o in enumerate(objects)}
    covered, passed = set(), []

    class Calls(unittest.TestResult):
        complete = True

        def record(self, frame, event, arg):
            if event == "call":
                code = frame.f_code
                key = (code.co_filename, code.co_name, code.co_firstlineno)
                if key in by_location:
                    self.calls.add(by_location[key])

        def startTest(self, test):
            super().startTest(test)
            self.calls = set()
            self.callback = self.record
            sys.setprofile(self.callback)

        def addSuccess(self, test):
            super().addSuccess(test)
            passed.append(test.id())
            covered.update(self.calls)

        def stopTest(self, test):
            if sys.getprofile() is not self.callback:
                self.complete = False
            sys.setprofile(None)
            super().stopTest(test)

    sys.path.insert(0, str(source))
    result = Calls()
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        suite = unittest.TestLoader().discover("/snapshot/tests")
        suite.run(result)
    print(
        json.dumps(
            {
                "commit": request["commit"],
                "objects": objects,
                "python": sys.version.split()[0],
                "success": result.wasSuccessful(),
                "complete": result.complete,
                "tests": passed,
                "called": sorted(covered),
            }
        )
    )


def measurement(data, commit, objects):
    """Validate the returned inventory before assigning any meaning to an empty hit set."""
    if (
        not isinstance(data, dict)
        or data.get("commit") != commit
        or not objects
        or json.dumps(data.get("objects"), sort_keys=True, allow_nan=False) != json.dumps(objects, sort_keys=True)
    ):
        raise ValueError("snapshot_mismatch")
    if data.get("success") is not True:
        raise ValueError("baseline_failed")
    if data.get("complete") is not True:
        raise ValueError("profiler_interrupted")
    tests, called, version = data.get("tests"), data.get("called"), data.get("python")
    if not isinstance(tests, list) or not tests or not all(isinstance(t, str) and t for t in tests):
        raise ValueError("no_passing_tests")
    if (
        not isinstance(version, str)
        or not version
        or not isinstance(called, list)
        or not all(type(n) is int and 0 <= n < len(objects) for n in called)
        or len(set(called)) != len(called)
    ):
        raise ValueError("invalid_measurement")
    hits = set(called)
    return {
        "status": "measured",
        "python": version,
        "passing_tests": tests,
        "unit": "top-level function definitions",
        "called": len(hits),
        "total": len(objects),
        "objects": [{**obj, "called": i in hits} for i, obj in enumerate(objects)],
    }


def observe(root, sha, targets, timeout):
    from lib import findings

    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp).resolve()
        problem = findings._copy_snapshot(root, sha, source)
        if problem:
            raise ValueError(problem)
        objects = inventory(source, targets)
        if not (source / "tests").is_dir():
            raise ValueError("missing_tests")
        result = findings._isolated(
            source,
            [
                "/usr/bin/python3",
                "-I",
                "-S",
                "-B",
                "-c",
                "import runpy; runpy.run_path('/probe_helper.py')['sample']()",
            ],
            timeout,
            helper=Path(__file__).resolve(),
            request={"commit": sha, "targets": targets},
            review_json=True,
        )
        if "error" in result:
            raise ValueError(result["error"])
        return measurement(result["output"], sha, objects)


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from lib.git_ops import LcbError, repo_root
    from lib.release import _resolve

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--targets", nargs="+", required=True)
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("timeout must be finite and positive")
    report = {
        "adapter": ADAPTER,
        "informational_only": True,
        "targets": args.targets,
        "origin": "fresh sys.setprofile during passing unittest cases in the snapshot",
    }
    try:
        root = repo_root(args.repo)
        sha = _resolve(root, args.ref)
        report["commit"] = sha
        report.update(observe(root, sha, args.targets, args.timeout))
    except (ValueError, LcbError, SyntaxError, OSError, RecursionError) as exc:
        reason = exc.code if isinstance(exc, LcbError) else str(exc) if type(exc) is ValueError else type(exc).__name__
        report.update(status="no_data", reason=reason)
    print(json.dumps(report))
    return 0 if report["status"] == "measured" else 5


if __name__ == "__main__":
    raise SystemExit(main())
