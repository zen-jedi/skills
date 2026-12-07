"""Unit tests for the weakened-test audit's limits: warnings, the parser's nesting limits, deep trees."""

from __future__ import annotations

import ast
import subprocess
import warnings
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib.git_ops import EXIT_POLICY_FAIL, LcbError
from lib.weakened_tests import audit_change, collect_tests

BASE = "def test_a():\n    assert compute() == 3\n    assert compute() > 0\n"


def _repo(tmp_path: Path) -> tuple[Path, str]:
    root = init_git_repo(tmp_path / "repo", files={"tests/test_a.py": BASE})
    base = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    return root, base.stdout.strip()


def test_a_syntax_warning_is_parsed_whatever_the_warning_filter() -> None:
    source = b'def test_a():\n    assert "\\d" == compute()\n'
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        found = collect_tests(source)
    assert found is not None and found["test_a"].counts() == {"checks": 1, "trivial": 0, "skips": 0}


def test_a_copy_beyond_the_parsers_nesting_limit_does_not_parse() -> None:
    assert collect_tests("def test_a():\n    assert " + "not " * 20000 + "x\n") is None


def test_a_copy_that_parses_but_nests_too_deep_to_walk_fails_closed(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)
    deep = "def test_a():\n    assert " + "not " * 1500 + "1\n    assert compute() > 0\n"
    compile(deep, "test_a.py", "exec")  # Python itself runs this file
    (root / "tests" / "test_a.py").write_text(deep, encoding="utf-8")
    with pytest.raises(LcbError) as caught:
        audit_change(root, base, ["tests/test_a.py"], skip=lambda rel: False)
    assert (caught.value.code, caught.value.exit_code) == ("test_audit_failed", EXIT_POLICY_FAIL)


def test_a_recursion_error_from_the_parser_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # ast.parse turns the parse tree into Python objects, which compile() does not, so a RecursionError there says
    # nothing about whether pytest can import the file: it must stop guard, not list the file as not parsing
    root, base = _repo(tmp_path)
    new = b"def test_a():\n    assert compute() == 3\n"
    (root / "tests" / "test_a.py").write_bytes(new)
    parse = ast.parse

    def refuse(source: str | bytes, *args: Any, **kwargs: Any) -> ast.AST:  # only the new copy; pytest parses too
        if source == new:
            raise RecursionError("maximum recursion depth exceeded during ast construction")
        return parse(source, *args, **kwargs)

    monkeypatch.setattr(ast, "parse", refuse)
    with pytest.raises(LcbError) as caught:
        audit_change(root, base, ["tests/test_a.py"], skip=lambda rel: False)
    assert (caught.value.code, caught.value.exit_code) == ("test_audit_failed", EXIT_POLICY_FAIL)


def test_tracked_edits_are_not_listed_without_a_test_path(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)

    def listed() -> list[str]:
        raise AssertionError("tracked edits listed for a change without test files")

    audit = audit_change(root, base, ["src/calc.py"], skip=lambda rel: False, snapshot="head_and_tracked_edits",
                         tracked_edits=listed)
    assert audit.violations == []
    assert audit.summary == {"base": base, "snapshot": "head_and_tracked_edits", "checked": [], "not_checked": []}
