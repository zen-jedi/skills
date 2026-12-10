"""`prove-test`: show that a brownfield test fails on the base code and passes on the change (P11.U3).

The candidate is the working tree's content tree (`compute_tree_hash`, `.lcb` excluded). The base snapshot is
`--base-ref`'s tree with every changed test path (`is_test_path`, plus each `--test` file) taken from the
candidate, so only non-test code goes back to the base. Both snapshots are materialised with git plumbing
(`read-tree` + `checkout-index` into a private index and a temporary directory outside the repository): no hook
runs, no `git worktree` entry is made, and the repository's index and working tree are never written. Only
`.lcb/prove_receipt.json` is written.

pytest counts come from an lcb-owned JUnit report whose naming flags lcb forces after the command's own options
(as `verify` does); which node ran, which failed and how comes from a probe plugin with a per-run module name
and nonce, so a test that rewrites its JUnit `file`, `classname` or `name` cannot move a failure into a named
file. unittest is read from its summary lines (best-effort, fail-closed) and only for targets the command names.
Code under test runs in-process with the runner and can still imitate either; the proof is not tamper-proof
against it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    compute_tree_hash,
    head_sha,
    is_test_path,
    json_emit,
    repo_root,
    run_git,
    without_crash_hook,
    without_graft_env,
    write_state_file,
)
from .junit import (
    JUnitReportError,
    _load_suites,
    _python_m_pytest_args,
    is_pytest_command,
    is_unittest_command,
    unittest_tests_ran,
    uv_run_command,
    with_pytest_flags,
)

RECEIPT_REL = ".lcb/prove_receipt.json"
SCHEMA_VERSION = "1.0"
_IMPORT_RE = re.compile(r"\b(?:ImportError|ModuleNotFoundError)\b")
_SYNTAX_RE = re.compile(r"\b(?:SyntaxError|IndentationError|TabError)\b")
# unittest's result line: "OK", "OK (skipped=1)", "FAILED (failures=1, errors=2)", "NO TESTS RAN".
_UNITTEST_RESULT_RE = re.compile(r"^(OK|FAILED|NO TESTS RAN)(?: \(([^)\n]*)\))?\s*$", re.MULTILINE)
_UNITTEST_RAN_RE = re.compile(r"^Ran \d+ tests? in \d+(?:\.\d+)?s\s*$", re.MULTILINE)
_UNITTEST_VALUE_OPTS = ("-k", "--durations")
# Git variables that would point a `git` the tests start at the repository instead of the snapshot.
_GIT_LOCATION_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX")
_PROBE_PREFIX = "lcb_prove_probe_"
_PROBE_ENV = "LCB_PROVE_PROBE_OUT"
# pytest's own reports per node id: each phase's outcome and whether its failure text names an import or a
# syntax error (decided here on the whole text, so nothing is lost to truncation). The nonce lives in the
# source, never in argv or the environment; the output path is popped from the environment on import.
_PROBE_SOURCE = '''"""lcb prove-test probe: per node id, each phase's outcome and how it failed."""
import json
import os
import re

_NONCE = @NONCE@
_OUT = os.environ.pop(@ENV@, "")
_IMPORT = re.compile(@IMPORT@)
_SYNTAX = re.compile(@SYNTAX@)
_tests = {}
_collect = []


def _kind(report):
    text = str(getattr(report, "longreprtext", "") or "")
    return "import" if _IMPORT.search(text) else "syntax" if _SYNTAX.search(text) else ""


def pytest_runtest_logreport(report):
    phases = _tests.setdefault(report.nodeid, {})
    seen = phases.get(report.when)
    if seen is None or seen[0] != "failed":
        phases[report.when] = [report.outcome, _kind(report) if report.failed else ""]


def pytest_collectreport(report):
    if report.failed:
        _collect.append([report.nodeid, _kind(report)])


def pytest_sessionfinish(session):
    if _OUT:
        with open(_OUT, "w", encoding="utf-8") as fh:
            json.dump({"nonce": _NONCE, "tests": _tests, "collect_errors": _collect}, fh)
'''


def _snapshot_error(what: str, stderr: str) -> LcbError:
    return LcbError(
        f"git {what} failed while building a prove-test snapshot: {stderr.strip()[-500:]}",
        EXIT_MISSING_BINARY,
        code="prove_snapshot_failed",
        details={"git": what, "stderr": stderr.strip()[-2000:]},
    )


def _git(root: Path, args: list[str], index: Path | None = None, stdin: str | None = None) -> str:
    env = {"GIT_INDEX_FILE": str(index)} if index is not None else None
    res = run_git(root, args, env=env, stdin=stdin)
    if res.returncode != 0:
        raise _snapshot_error(" ".join(args[:2]), res.stderr)
    return res.stdout


def _tree_entries(root: Path, tree: str) -> dict[str, str]:
    """`path -> "<mode> <type> <oid>\\t<path>"` for every non-tree entry of `tree` (no pathspec matching)."""
    out: dict[str, str] = {}
    for entry in _git(root, ["ls-tree", "-r", "-z", "--full-tree", tree]).split("\0"):
        if entry:
            out[entry.partition("\t")[2]] = entry
    return out


def _changed_paths(root: Path, base_sha: str, tree: str) -> list[str]:
    raw = _git(root, ["diff-tree", "-r", "-z", "--no-renames", "--name-status", base_sha, tree])
    items = raw.split("\0")
    return [items[i + 1] for i in range(0, len(items) - 1, 2) if items[i]]


def _base_tree(root: Path, base_sha: str, cand: dict[str, str], keep: list[str], tmp: Path) -> str:
    """`base_sha`'s tree with every path in `keep` set to its candidate entry, or removed (mode 0)."""
    index = tmp / "base-index"
    _git(root, ["read-tree", base_sha], index)
    zero = "0" * len(base_sha)
    lines = [cand[rel] if rel in cand else f"0 {zero}\t{rel}" for rel in keep]
    if lines:
        _git(root, ["update-index", "-z", "--index-info"], index, stdin="".join(f"{line}\0" for line in lines))
    return _git(root, ["write-tree"], index).strip()


def _materialise(root: Path, tree: str, tmp: Path, label: str) -> Path:
    """Check `tree` out into `<random dir>/<repo name>`; both snapshots get the same shape of path."""
    index = tmp / f"{label}-index"
    _git(root, ["read-tree", tree], index)
    dest = Path(tempfile.mkdtemp(dir=tmp)) / root.name
    dest.mkdir()
    _git(root, ["checkout-index", "-a", "-f", f"--prefix={dest}/"], index)
    return dest


def _junit_counts(report: Path) -> tuple[int, int, int]:
    """`(executed, failures, errors)` from lcb's JUnit report: a skipped case or a collection error is not
    executed."""
    executed = failures = errors = 0
    for suite in _load_suites(report):
        for case in suite.iter("testcase"):
            failed = case.findall("failure")
            errored = case.findall("error")
            failures += len(failed)
            errors += len(errored)
            collection = any((node.get("message") or "").startswith("collection failure") for node in errored)
            if case.find("skipped") is None and not collection:
                executed += 1
    return executed, failures, errors


def _read_probe(out: Path, nonce: str) -> dict[str, Any]:
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JUnitReportError(f"lcb's prove-test probe left no usable output ({exc})") from exc
    if not isinstance(data, dict) or data.get("nonce") != nonce:
        raise JUnitReportError("lcb's prove-test probe output lacks this run's nonce (written by other code)")
    tests, collect = data.get("tests"), data.get("collect_errors")
    if not isinstance(tests, dict) or not isinstance(collect, list):
        raise JUnitReportError("lcb's prove-test probe output is malformed")
    return data


def _kind(tag: str, when: str) -> str:
    if tag == "import":
        return "import_error"
    if tag == "syntax":
        return "syntax_error"
    return "assertion" if when == "call" else "test_error"


def _pytest_result(result: dict[str, Any], report: Path, probe: dict[str, Any] | None, tests: list[str]) -> None:
    """Fill `result` from the JUnit report (counts) and the probe (which node ran, which failed and how)."""
    try:
        if probe is None:
            raise JUnitReportError(result["report_error"] or "no probe output")
        executed, failures, errors = _junit_counts(report)
    except JUnitReportError as exc:
        result["report_error"] = str(exc)
        result["_kinds"].append("no_report")
        return
    result.update(tests_executed=executed, failures=failures, errors=errors)
    for nodeid, phases in sorted(probe["tests"].items()):
        file = str(nodeid).split("::", 1)[0]
        if not isinstance(phases, dict):
            result["_kinds"].append("test_error")
            continue
        call = phases.get("call")
        if isinstance(call, list) and call[:1] in (["passed"], ["failed"]) and file in result["executed_per_test"]:
            result["executed_per_test"][file] += 1
        for when, entry in sorted(phases.items()):
            if not isinstance(entry, list) or len(entry) != 2 or entry[0] != "failed":
                continue
            kind = _kind(str(entry[1]), str(when))
            result["_kinds"].append(kind)
            if kind == "assertion" and file in tests:
                result["_in_tests"] += 1
                result["failed_tests"].append(str(nodeid))
    for entry in probe["collect_errors"]:
        tag = str(entry[1]) if isinstance(entry, list) and len(entry) == 2 else ""
        result["_kinds"].append(_kind(tag, "collect"))


def _unittest_targets(cmd: list[str]) -> list[str] | None:
    """The test names a `python -m unittest` command passes (paths or dotted names); None for discovery."""
    start, module = uv_run_command(cmd) or (0, False)
    first = start + 1 if module else _python_m_pytest_args(cmd, start, "unittest")
    if first is None:
        return None
    args, targets, i = cmd[first:], [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            targets += args[i + 1:]
            break
        if arg.startswith("-") and arg != "-":
            i += 2 if arg in _UNITTEST_VALUE_OPTS else 1
            continue
        targets.append(arg)
        i += 1
    if not targets or targets[0].lower() == "discover":
        return None
    return targets


def _unittest_target_file(target: str, tests: list[str]) -> str | None:
    name = target.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    if name.endswith(".py"):
        return name if name in tests else None
    for rel in tests:
        module = rel[: -len(".py")].replace("/", ".")
        if rel.endswith(".py") and (name == module or name.startswith(module + ".")):
            return rel
    return None


def _unittest_result(result: dict[str, Any], cmd: list[str], stdout: str, stderr: str, tests: list[str]) -> None:
    """Fill `result` from unittest's summary lines on stderr (its runner's stream; a test's `print` goes to
    stdout). The run controls that output, so anything ambiguous (no summary, or more than one) fails closed,
    and failures count for the named files only when every target the command names is one of them."""
    text = stdout + "\n" + stderr
    lines = _UNITTEST_RESULT_RE.findall(stderr)
    ran_lines = _UNITTEST_RAN_RE.findall(stderr)
    result["tests_executed"] = unittest_tests_ran(cmd, stdout, stderr) or 0
    for _verdict, inner in lines:
        for part in (inner or "").split(","):
            key, _, val = part.strip().partition("=")
            if val.isdigit() and key in ("failures", "errors"):
                result[key] = max(result[key], int(val))
            elif val.isdigit() and key == "unexpected successes":
                result["failures"] = max(result["failures"], int(val))
    if len(lines) != 1 or len(ran_lines) != 1:
        result["report_error"] = f"unittest printed {len(ran_lines)} 'Ran N tests' and {len(lines)} result lines"
        result["_kinds"].append("no_report" if not lines or not ran_lines else "test_error")
    elif lines[0][0] == "FAILED" and not (result["failures"] or result["errors"]):
        result["_kinds"].append("test_error")
    if result["errors"]:
        result["_kinds"].append("import_error" if _IMPORT_RE.search(text) else
                                "syntax_error" if _SYNTAX_RE.search(text) else "test_error")
    targets = _unittest_targets(cmd) or []
    mapped = [_unittest_target_file(t, tests) for t in targets]
    if result["failures"]:
        result["_kinds"].append("assertion")
        if mapped and all(mapped):  # unittest does not name files: attribute only when every target is named
            result["_in_tests"] = result["failures"]
    for rel in tests:
        result["executed_per_test"][rel] = result["tests_executed"] if rel in mapped else 0


def _run(cmd: list[str], cwd: Path, tests: list[str], tmp: Path) -> dict[str, Any]:
    """Run `cmd` in `cwd` and record what it executed and how it failed."""
    from .ci_guard import _pycache_argv

    rundir = Path(tempfile.mkdtemp(dir=tmp))
    for sub in ("tmp", "pycache", "probe"):
        (rundir / sub).mkdir()
    env = without_crash_hook(without_graft_env(os.environ.copy()))
    for key in (*_GIT_LOCATION_ENV, _PROBE_ENV):
        env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTEST_ADDOPTS="", PYTEST_PLUGINS="", PWD=str(cwd),
               TMPDIR=str(rundir / "tmp"), PYTHONPYCACHEPREFIX=str(rundir / "pycache"),
               GIT_CEILING_DIRECTORIES=str(tmp))
    pytest = is_pytest_command(cmd)
    report = rundir / "report.xml"
    probe_out, nonce = rundir / "probe.json", secrets.token_hex(16)
    argv = cmd
    if pytest:
        module = _PROBE_PREFIX + secrets.token_hex(8)
        source = (_PROBE_SOURCE.replace("@NONCE@", repr(nonce)).replace("@ENV@", repr(_PROBE_ENV))
                  .replace("@IMPORT@", repr(_IMPORT_RE.pattern)).replace("@SYNTAX@", repr(_SYNTAX_RE.pattern)))
        (rundir / "probe" / f"{module}.py").write_text(source, encoding="utf-8")
        env[_PROBE_ENV] = str(probe_out)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(rundir / "probe"), env.get("PYTHONPATH")) if p)
        # After the command's own options and `addopts`, so neither can rename a case or drop the probe.
        argv = with_pytest_flags(cmd, [f"--junitxml={report}", "-o", "junit_family=xunit1", "--junit-prefix=",
                                       f"--rootdir={cwd}", "-p", "no:cacheprovider", "-p", module])
    try:
        proc = subprocess.run(_pycache_argv(argv, str(rundir / "pycache")), cwd=str(cwd), env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    except FileNotFoundError as exc:
        raise LcbError(f"Test command not found: {cmd[0]}", EXIT_MISSING_BINARY, code="missing_binary",
                       details={"executable": cmd[0], "cmd": cmd}) from exc
    output = (proc.stdout or "") + (proc.stderr or "")
    result: dict[str, Any] = {"exit_code": proc.returncode, "tests_executed": 0, "failures": 0, "errors": 0,
                              "failed_tests": [], "executed_per_test": dict.fromkeys(tests, 0),
                              "report_error": None, "output_tail": output[-2000:], "_kinds": [], "_in_tests": 0}
    if pytest:
        probe = None
        try:
            probe = _read_probe(probe_out, nonce)
        except JUnitReportError as exc:
            result["report_error"] = str(exc)
        _pytest_result(result, report, probe, tests)
    else:
        _unittest_result(result, cmd, proc.stdout or "", proc.stderr or "", tests)
    return result


def _base_reason(base: dict[str, Any]) -> str | None:
    kinds = base.pop("_kinds")
    in_tests = base.pop("_in_tests")
    for kind, reason in (("import_error", "base_import_error"), ("syntax_error", "base_syntax_error")):
        if kind in kinds:
            base["classification"] = kind
            return reason
    if base["tests_executed"] == 0 or "no_report" in kinds:
        base["classification"] = "no_tests"
        return "base_no_tests"
    if "test_error" in kinds or base["errors"]:  # a setup, teardown or collection error, not the test failing
        base["classification"] = "test_error"
        return "base_test_error"
    if base["exit_code"] == 0:
        base["classification"] = "passed"
        return "base_passed"
    if base["exit_code"] != 1:  # both runners exit 1 for failed tests; not a crash, an interrupt or an internal error
        base["classification"] = "test_error"
        return "base_test_error"
    if not in_tests:
        base["classification"] = "failure_outside_tests"
        return "base_failure_outside_tests"
    base["classification"] = "assertion_failure"
    return None


def _candidate_reason(cand: dict[str, Any]) -> str | None:
    kinds = cand.pop("_kinds")
    cand.pop("_in_tests")
    if cand["tests_executed"] == 0 or "no_report" in kinds:
        cand["classification"] = "no_tests"
        return "candidate_no_tests"
    if cand["exit_code"] != 0 or cand["failures"] or cand["errors"] or kinds:
        cand["classification"] = "failed"
        return "candidate_failed"
    if any(n == 0 for n in cand["executed_per_test"].values()):
        cand["classification"] = "test_not_executed"
        return "test_not_executed"
    cand["classification"] = "passed"
    return None


def _missing(item: str, why: str) -> LcbError:
    return LcbError(f"--test {item}: {why}", EXIT_CLI_ERROR, code="missing_target", details={"path": item})


def _tests(root: Path, raw: list[str]) -> list[str]:
    """Repository-relative `--test` paths: regular files reached without a symlink or `..`, and test paths."""
    out: list[str] = []
    for item in raw:
        text = item.replace("\\", "/")
        full = Path(text) if Path(text).is_absolute() else root / text
        lexical = Path(os.path.normpath(full))
        try:
            rel = lexical.relative_to(root).as_posix()
        except ValueError:
            raise _missing(item, "outside the repository") from None
        if rel == "." or ".." in PurePosixPath(text).parts or rel.split("/")[0] == ".git":
            raise _missing(item, "not a file path inside the working tree")
        if os.path.realpath(full) != str(lexical) or not lexical.is_file() or lexical.is_symlink():
            raise _missing(item, "not a regular file reached without a symlink")
        if not is_test_path(rel):
            raise LcbError(f"{rel} is not a test path (git_ops.is_test_path)", EXIT_CLI_ERROR,
                           code="not_a_test_path", details={"path": rel})
        if rel not in out:
            out.append(rel)
    return out


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def handle(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    cmd = list(args.cmd or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise LcbError("Missing test command after `--`", EXIT_CLI_ERROR, code="missing_cmd")
    if not (is_pytest_command(cmd) or is_unittest_command(cmd)):
        raise LcbError("prove-test runs pytest or `python -m unittest` commands only", EXIT_CLI_ERROR,
                       code="unsupported_test_runner", details={"cmd": cmd})
    for rel, is_dir in ((".lcb", True), (RECEIPT_REL, False)):  # refuse before running; write_state_file re-checks
        path = root / rel
        if path.is_symlink() or (os.path.lexists(path) and not (path.is_dir() if is_dir else path.is_file())):
            raise LcbError(f"{rel} is a symlink or not a regular {'directory' if is_dir else 'file'}; lcb never "
                           "writes its state through one", EXIT_POLICY_FAIL, code="invalid_path",
                           details={"path": rel})
    tests = _tests(root, list(args.test or []))
    if not tests:
        raise LcbError("Name at least one --test file", EXIT_CLI_ERROR, code="missing_target")
    base_ref = str(args.base_ref)
    res = run_git(root, ["rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"])
    base_sha = res.stdout.strip()
    if base_ref.startswith("-") or res.returncode != 0 or not base_sha:
        raise LcbError(f"Cannot resolve --base-ref {base_ref!r} to a commit", EXIT_CLI_ERROR,
                       code="invalid_base_ref", details={"base_ref": base_ref})
    from .policy import policy_ref, read_policy_at, require_verify_command
    from .triage import read_active_scope

    ref = policy_ref(read_active_scope(root) or None)
    require_verify_command(cmd, read_policy_at(root, ref), ref)

    tmp = Path(tempfile.mkdtemp(prefix="lcb-prove-")).resolve()
    try:
        if tmp == root or root in tmp.parents:
            raise LcbError("TMPDIR is inside the repository; prove-test snapshots must live outside it. Next: set "
                           "TMPDIR to a directory outside the repository and rerun.", EXIT_CLI_ERROR,
                           code="invalid_tmpdir", details={"tmpdir": str(tmp)})
        started = _now()
        tree_hash = compute_tree_hash(root, exclude_lcb=True)
        cand_entries = _tree_entries(root, tree_hash)
        for rel in tests:  # an ignored file is not part of the candidate the runs see
            if cand_entries.get(rel, "").split(" ", 1)[0] not in ("100644", "100755"):
                raise _missing(rel, "not a regular file in the working tree's content tree (ignored?)")
        # `.lcb/` is lcb's state, never code: the candidate tree leaves it out even when the base tracked it.
        changes = [rel for rel in _changed_paths(root, base_sha, tree_hash) if rel.split("/", 1)[0] != ".lcb"]
        keep = sorted({rel for rel in changes if is_test_path(rel)} | set(tests))
        non_test = sorted(rel for rel in changes if rel not in keep)
        receipt: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION, "verdict": "UNPROVEN", "reason": None, "tree_hash": tree_hash,
            "head_sha": head_sha(root), "base_ref": base_ref, "base_sha": base_sha, "base_tree": None,
            "tests": tests, "cmd": cmd, "runner": "pytest" if is_pytest_command(cmd) else "unittest",
            "non_test_paths": non_test, "base": None, "candidate": None, "started_at": started, "finished_at": None,
        }
        if not non_test:
            receipt["reason"] = "no_non_test_change"
        else:
            base_tree = _base_tree(root, base_sha, cand_entries, keep, tmp)
            receipt["base_tree"] = base_tree
            cand_dir = _materialise(root, tree_hash, tmp, "candidate")
            base_dir = _materialise(root, base_tree, tmp, "base")
            cand = _run(cmd, cand_dir, tests, tmp)
            base = _run(cmd, base_dir, tests, tmp)
            cand_reason, base_reason = _candidate_reason(cand), _base_reason(base)
            receipt.update(candidate=cand, base=base, reason=cand_reason or base_reason)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if receipt["reason"] is None:
        receipt["verdict"] = "PROVEN"
    receipt["finished_at"] = _now()
    write_state_file(root, RECEIPT_REL, json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    proven = receipt["verdict"] == "PROVEN"
    json_emit({"ok": proven, "receipt_path": RECEIPT_REL, **receipt}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK if proven else EXIT_POLICY_FAIL


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--test", action="append", default=[], metavar="PATH",
                        help="Test file that must fail on the base code and pass on the change (repeatable)")
    parser.add_argument("--base-ref", default="HEAD", help="Commit whose non-test code is the base (default: HEAD)")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="pytest or unittest command (pass after --)")
