"""P11.U3: stdlib-only brownfield `lcb.py prove-test`.

Closes the external report's section 3.3 gap (a test locked after the change can be trivial: nothing shows it
fails on the old code) and the trivial-oracle half of audit D5a (`docs/FOLLOWUPS.md` lines 218 and 219): a
named test must fail on the base code with a genuine test failure (not exit 0, not an `ImportError`, not a
`SyntaxError`, not zero executed tests) and pass on the change with at least one executed test.

Planted negative controls: a trivial `assert True`, an import of a symbol only the change adds, a base module
with a syntax error, a test file with no tests, a test skipped on the base, a test that fails on the change,
a command that never runs the named test, a failure in another test file, a change with no non-test code,
a policy-forbidden command, a `.lcb` symlink, and five usage errors. Counts checked: `tests_executed` of
both snapshot runs, `executed_per_test`, `failures`, and this file's collected item count.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from p11_helpers import LCB, PY, ROOT, clean_env, collected, commit, git, lcb, new_repo, write

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
OLD_TEST = "from calc import add\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n"
REGRESSION = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
PYTEST = [PY, "-m", "pytest", "-q"]
REASONS = {
    "no_non_test_change", "candidate_failed", "candidate_no_tests", "test_not_executed", "base_passed",
    "base_import_error", "base_syntax_error", "base_no_tests", "base_test_error", "base_failure_outside_tests",
}


def _schema() -> dict[str, Any]:
    path = ROOT / "schemas" / "prove_receipt.schema.json"
    assert path.is_file(), "schemas/prove_receipt.schema.json is missing"
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "https://lcb.local/schemas/prove_receipt.schema.json"
    return schema


def _repo(tmp_path: Path, *, base_calc: str = BUGGY) -> Path:
    """Base commit: `calc.py` (buggy by default) and a passing `tests/test_old.py`; the tree changes nothing yet."""
    return new_repo(tmp_path / "repo", {"calc.py": base_calc, "tests/test_old.py": OLD_TEST})


def _prove(repo: Path, tmp_path: Path, tests: list[str], cmd: list[str], *extra: str, rc: int | None = None):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    env = clean_env(tmp_path / "home", TMPDIR=str(tmpdir))
    args: list[str] = ["prove-test"]
    for test in tests:
        args += ["--test", test]
    code, out = lcb(repo, *args, *extra, "--", *cmd, env=env, rc=rc)
    assert list(tmpdir.iterdir()) == [], f"prove-test left temporary files: {list(tmpdir.iterdir())}"
    return code, out


def _receipt(repo: Path, out: dict[str, Any]) -> dict[str, Any]:
    path = repo / ".lcb" / "prove_receipt.json"
    assert path.is_file() and not path.is_symlink(), "prove-test must write .lcb/prove_receipt.json"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(_schema()).validate(receipt)
    assert out["receipt_path"] == ".lcb/prove_receipt.json"
    assert {k: v for k, v in out.items() if k not in ("ok", "receipt_path")} == receipt
    return receipt


def _tree_hash(repo: Path, tmp_path: Path) -> str:
    """The working tree's content tree without `.lcb`, computed independently through a private index."""
    index = tmp_path / "independent-index"
    env = clean_env(tmp_path / "home", GIT_INDEX_FILE=str(index))
    git(repo, "read-tree", "HEAD", env=env)
    git(repo, "add", "-A", "--", ".", ":!.lcb", env=env)
    return git(repo, "write-tree", env=env)


# --- PROVEN ---------------------------------------------------------------------------------------------


def test_regression_test_is_proven_and_receipt_binds_the_tree(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write(repo, "calc.py", FIXED)
    write(repo, "tests/test_add.py", REGRESSION)
    status_before = git(repo, "status", "--porcelain", "--untracked-files=all")
    index_before = (repo / ".git" / "index").read_bytes()
    head = git(repo, "rev-parse", "HEAD")

    code, out = _prove(repo, tmp_path, ["tests/test_add.py"], [*PYTEST, "tests/test_add.py"])
    assert code == 0 and out["ok"] is True, out
    receipt = _receipt(repo, out)
    assert (receipt["verdict"], receipt["reason"], receipt["runner"]) == ("PROVEN", None, "pytest")
    assert receipt["tree_hash"] == _tree_hash(repo, tmp_path)
    assert (receipt["base_ref"], receipt["base_sha"], receipt["head_sha"]) == ("HEAD", head, head)
    assert receipt["tests"] == ["tests/test_add.py"] and receipt["non_test_paths"] == ["calc.py"]
    # The base snapshot is HEAD's tree with the changed test files taken from the change.
    assert git(repo, "rev-parse", f"{receipt['base_tree']}:calc.py") == git(repo, "rev-parse", "HEAD:calc.py")
    assert git(repo, "cat-file", "-p", f"{receipt['base_tree']}:tests/test_add.py") == REGRESSION.rstrip("\n")
    base, cand = receipt["base"], receipt["candidate"]
    assert (base["classification"], base["exit_code"], base["tests_executed"], base["failures"]) == (
        "assertion_failure", 1, 1, 1)
    assert base["failed_tests"] == ["tests/test_add.py::test_add"]
    assert (cand["classification"], cand["exit_code"], cand["tests_executed"]) == ("passed", 0, 1)
    assert cand["executed_per_test"] == {"tests/test_add.py": 1}

    # Nothing but the receipt changed: no worktree entry, same index, same status apart from `.lcb/`.
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert not (repo / ".git" / "worktrees").exists()
    assert (repo / ".git" / "index").read_bytes() == index_before
    status_after = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
    assert [ln for ln in status_after if ln != "?? .lcb/prove_receipt.json"] == status_before.splitlines()


def test_changed_test_support_files_stay_at_the_change_on_the_base(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write(repo, "calc.py", FIXED)
    write(repo, "tests/conftest.py", "import pytest\n\n\n@pytest.fixture\ndef pair():\n    return (1, 2)\n")
    write(repo, "tests/test_add.py", "from calc import add\n\n\ndef test_pair(pair):\n    assert add(*pair) == 3\n")
    code, out = _prove(repo, tmp_path, ["tests/test_add.py"], [*PYTEST, "tests/test_add.py"], rc=0)
    receipt = _receipt(repo, out)
    assert receipt["verdict"] == "PROVEN" and receipt["non_test_paths"] == ["calc.py"]
    assert receipt["base"]["errors"] == 0 and receipt["base"]["failures"] == 1


def test_base_ref_selects_the_commit_whose_code_is_reverted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = git(repo, "rev-parse", "HEAD")
    write(repo, "calc.py", FIXED)
    write(repo, "tests/test_add.py", REGRESSION)
    commit(repo, "fix add")
    code, out = _prove(repo, tmp_path, ["tests/test_add.py"], [*PYTEST, "tests/test_add.py"], rc=3)
    assert _receipt(repo, out)["reason"] == "no_non_test_change"
    code, out = _prove(repo, tmp_path, ["tests/test_add.py"], [*PYTEST, "tests/test_add.py"], "--base-ref",
                       "HEAD~1", rc=0)
    receipt = _receipt(repo, out)
    assert (receipt["verdict"], receipt["base_ref"], receipt["base_sha"]) == ("PROVEN", "HEAD~1", first)


def test_unittest_runner_is_proven_from_its_failure_counts(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write(repo, "calc.py", FIXED)
    write(repo, "tests/test_add_unit.py",
          "import unittest\n\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
          "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n")
    code, out = _prove(repo, tmp_path, ["tests/test_add_unit.py"], [PY, "-m", "unittest", "tests/test_add_unit.py"],
                       rc=0)
    receipt = _receipt(repo, out)
    assert (receipt["verdict"], receipt["runner"]) == ("PROVEN", "unittest")
    assert (receipt["base"]["failures"], receipt["base"]["errors"], receipt["base"]["tests_executed"]) == (1, 0, 1)
    assert receipt["candidate"]["tests_executed"] == 1


# --- UNPROVEN (planted negative controls) --------------------------------------------------------------


def _plant(repo: Path, case: str) -> tuple[list[str], list[str]]:
    """Plant one weak or broken proof attempt; return `(tests, command)`."""
    run = [*PYTEST, "tests/test_add.py"]
    if case != "syntax_error_on_base":
        write(repo, "calc.py", FIXED)
    if case == "trivial_assert_true":
        write(repo, "tests/test_add.py", "def test_add():\n    assert True\n")
    elif case == "import_of_new_symbol":
        write(repo, "calc.py", FIXED + "\n\ndef mul(a, b):\n    return a * b\n")
        write(repo, "tests/test_add.py", "from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n")
    elif case == "syntax_error_on_base":
        write(repo, "calc.py", FIXED)
        write(repo, "tests/test_add.py", REGRESSION)
    elif case == "no_test_functions":
        write(repo, "tests/test_add.py", "from calc import add\n\n\ndef helper():\n    return add(1, 2)\n")
    elif case == "skipped_on_base":
        write(repo, "tests/test_add.py",
              "import pytest\n\nfrom calc import add\n\n\n@pytest.mark.skipif(add(1, 2) != 3, reason='old code')\n"
              "def test_add():\n    assert add(1, 2) == 3\n")
    elif case == "fails_on_change":
        write(repo, "tests/test_add.py", "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 4\n")
    elif case == "named_test_not_run":
        write(repo, "tests/test_add.py", REGRESSION)
        run = [*PYTEST, "tests/test_old.py"]
    elif case == "failure_outside_named_test":
        write(repo, "tests/test_add.py", "def test_add():\n    assert True\n")
        write(repo, "tests/test_other.py", REGRESSION)
        run = [*PYTEST, "tests/test_add.py", "tests/test_other.py"]
    elif case == "only_tests_changed":
        git(repo, "checkout", "--", "calc.py")
        write(repo, "tests/test_add.py", REGRESSION)
    return ["tests/test_add.py"], run


# case -> (reason, base executed, candidate executed); None means that run did not happen.
UNPROVEN = {
    "trivial_assert_true": ("base_passed", 1, 1),
    "import_of_new_symbol": ("base_import_error", 0, 1),
    "syntax_error_on_base": ("base_syntax_error", 0, 1),
    "no_test_functions": ("candidate_no_tests", 0, 0),
    "skipped_on_base": ("base_no_tests", 0, 1),
    "fails_on_change": ("candidate_failed", 1, 1),
    "named_test_not_run": ("test_not_executed", 1, 1),
    "failure_outside_named_test": ("base_failure_outside_tests", 2, 2),
    "only_tests_changed": ("no_non_test_change", None, None),
}


@pytest.mark.parametrize("case", sorted(UNPROVEN))
def test_weak_or_broken_proofs_are_unproven(tmp_path: Path, case: str) -> None:
    reason, base_ran, cand_ran = UNPROVEN[case]
    repo = _repo(tmp_path, base_calc="def add(a, b) return a - b\n" if case == "syntax_error_on_base" else BUGGY)
    tests, run = _plant(repo, case)
    code, out = _prove(repo, tmp_path, tests, run, rc=3)
    assert out["ok"] is False, out
    receipt = _receipt(repo, out)
    assert (receipt["verdict"], receipt["reason"]) == ("UNPROVEN", reason)
    assert receipt["reason"] in REASONS
    if base_ran is None:
        assert receipt["base"] is None and receipt["candidate"] is None and receipt["non_test_paths"] == []
    else:
        assert receipt["base"]["tests_executed"] == base_ran, receipt["base"]
        assert receipt["candidate"]["tests_executed"] == cand_ran, receipt["candidate"]
    if case == "named_test_not_run":
        assert receipt["candidate"]["executed_per_test"] == {"tests/test_add.py": 0}


def test_unittest_import_error_on_base_is_unproven(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write(repo, "calc.py", FIXED + "\n\ndef mul(a, b):\n    return a * b\n")
    write(repo, "tests/test_mul_unit.py",
          "import unittest\n\nfrom calc import mul\n\n\nclass T(unittest.TestCase):\n"
          "    def test_mul(self):\n        self.assertEqual(mul(2, 3), 6)\n")
    code, out = _prove(repo, tmp_path, ["tests/test_mul_unit.py"], [PY, "-m", "unittest", "tests/test_mul_unit.py"],
                       rc=3)
    receipt = _receipt(repo, out)
    assert (receipt["verdict"], receipt["reason"]) == ("UNPROVEN", "base_import_error")
    assert receipt["base"]["errors"] >= 1 and receipt["base"]["classification"] == "import_error"


# --- usage, policy and state-file refusals --------------------------------------------------------------


@pytest.mark.parametrize(
    ("case", "expected_code"),
    [
        ("missing_cmd", "missing_cmd"),
        ("not_a_test_path", "not_a_test_path"),
        ("missing_target", "missing_target"),
        ("unsupported_test_runner", "unsupported_test_runner"),
        ("invalid_base_ref", "invalid_base_ref"),
    ],
)
def test_usage_errors_exit_2_without_a_receipt(tmp_path: Path, case: str, expected_code: str) -> None:
    repo = _repo(tmp_path)
    write(repo, "calc.py", FIXED)
    write(repo, "tests/test_add.py", REGRESSION)
    tests, cmd, extra = ["tests/test_add.py"], [*PYTEST, "tests/test_add.py"], []
    if case == "not_a_test_path":
        tests = ["calc.py"]
    elif case == "missing_target":
        tests = ["tests/test_missing.py"]
    elif case == "unsupported_test_runner":
        cmd = ["bash", "-c", "true"]
    elif case == "invalid_base_ref":
        extra = ["--base-ref", "no-such-ref"]
    env = clean_env(tmp_path / "home")
    args: list[str] = ["prove-test"]
    for test in tests:
        args += ["--test", test]
    tail = [] if case == "missing_cmd" else ["--", *cmd]
    code, out = lcb(repo, *args, *extra, *tail, env=env)
    assert (code, out.get("code")) == (2, expected_code), out
    assert not (repo / ".lcb" / "prove_receipt.json").exists()


def _policy(verify_commands: list[list[str]]) -> str:
    return json.dumps({
        "schema_version": "1.0",
        "verify_commands": verify_commands,
        "ci_commands": verify_commands,
        "protected_paths": [],
        "locked_tests": [],
        "approvers": [],
    })


@pytest.mark.parametrize("allowed", [False, True])
def test_policy_verify_commands_bound_the_command(tmp_path: Path, allowed: bool) -> None:
    repo = _repo(tmp_path)
    write(repo, ".lcb-policy.json", _policy([[PY, "-m", "pytest"]] if allowed else [["pytest"]]))
    commit(repo, "policy")
    write(repo, "calc.py", FIXED)
    write(repo, "tests/test_add.py", REGRESSION)
    if allowed:
        code, out = _prove(repo, tmp_path, ["tests/test_add.py"], [*PYTEST, "tests/test_add.py"], rc=0)
        assert _receipt(repo, out)["verdict"] == "PROVEN"
    else:
        code, out = lcb(repo, "prove-test", "--test", "tests/test_add.py", "--", *PYTEST, "tests/test_add.py",
                        env=clean_env(tmp_path / "home"), rc=3)
        assert out["code"] == "verify_command_not_allowed", out
        assert not (repo / ".lcb" / "prove_receipt.json").exists()


@pytest.mark.parametrize(("where", "expected_code"), [("outside", "invalid_path"), ("inside", "invalid_path")])
def test_lcb_symlink_is_never_written_through(tmp_path: Path, where: str, expected_code: str) -> None:
    repo = _repo(tmp_path)
    target = tmp_path / "outside" if where == "outside" else repo / "lcb-state"
    target.mkdir()
    (repo / ".lcb").symlink_to(target, target_is_directory=True)
    write(repo, "calc.py", FIXED)
    write(repo, "tests/test_add.py", REGRESSION)
    code, out = lcb(repo, "prove-test", "--test", "tests/test_add.py", "--", *PYTEST, "tests/test_add.py",
                    env=clean_env(tmp_path / "home"), rc=3)
    assert out["code"] == expected_code, out
    assert list(target.iterdir()) == []


# --- CLI surface and regression controls ----------------------------------------------------------------


def _help_subcommands() -> list[str]:
    proc = subprocess.run([PY, str(LCB), "--help"], cwd=ROOT, env=clean_env(ROOT.parent / ".p11u3-home"),
                          capture_output=True, text=True, timeout=60, check=True)
    cmds, in_pos = [], False
    for line in proc.stdout.splitlines():
        if line.strip() == "positional arguments:":
            in_pos = True
            continue
        if in_pos:
            if line and not line.startswith(" "):
                break
            match = re.match(r"^\s{4}([a-z][a-z0-9-]+)(?:\s|$)", line)
            if match:
                cmds.append(match.group(1))
    return cmds


def test_prove_test_is_a_documented_subcommand_without_touching_the_lcb_module_loop() -> None:
    assert "prove-test" in _help_subcommands()
    source = (ROOT / "scripts" / "lcb.py").read_text(encoding="utf-8")
    assert (
        "for module in (triage, guard, ground, worktree, pack, goldfish, sandbox, run, review, project):\n"
        "        module.register_subparsers(subparsers)"
    ) in source
    assert "prove-test" not in source
    assert (ROOT / "scripts" / "lib" / "prove_test.py").is_file()
    schemas = sorted(p.name for p in (ROOT / "schemas").glob("*.json"))
    assert "prove_receipt.schema.json" in schemas
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    support = (ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    assert f"{len(schemas)} JSON schemas" in readme
    match = re.search(r"`(\d+)`\s+subcommands\s*\(([^)]+)\)", support)
    assert match is not None and "`prove-test`" in match.group(2), support
    assert "`prove_receipt`" in support


def test_regression_control_strict_validation_and_empty_verify_oracle(tmp_path: Path) -> None:
    """Passes before and after U3: the repo validates, and `verify` still refuses a run with zero tests."""
    code, out = lcb(ROOT, "validate", "--strict", "--require-skills", "--builtin-collisions",
                    home=tmp_path / "home", cwd=ROOT)
    assert code == 0 and out["ok"] is True and out["errors"] == [] and out["warnings"] == [], out
    repo = new_repo(tmp_path / "empty", {"tests/test_none.py": "def helper():\n    return 1\n"})
    code, out = lcb(repo, "verify", "--", *PYTEST, "tests/test_none.py", home=tmp_path / "home", rc=3)
    assert out["passed"] is False and out["tests_executed"] == 0, out
    assert not os.path.lexists(repo / ".lcb" / "prove_receipt.json")


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert collected(Path(__file__), tmp_path / "home") == 26
