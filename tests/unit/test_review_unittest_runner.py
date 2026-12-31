"""Only a self-contained unittest entry point can supply a nonstandard root hint."""

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, git_ops

SOURCE = """def double(n):
    return n + 2
"""
SUITE = '''import unittest
from amounts import double

class Bills(unittest.TestCase):
    def test_value(self):
        self.assertEqual(double(3), 6)

if __name__ == "__main__":
    unittest.main()
'''


def subject(tmp_path, suite=SUITE, name="receipts.py", **files):
    return init_git_repo(tmp_path / "repo", files={"amounts.py": SOURCE, name: suite, **files})


def plan(repo, monkeypatch, *, reference=None, budget=1, version=6, cache=None):
    calls = []

    def observe(source, path, timeout, findings, gaps, local, test=None, **kwargs):
        calls.append((path, test))

    monkeypatch.setattr(discovery, "_observe", observe)
    monkeypatch.setattr(discovery, "_namespace_works", lambda *a: True)
    monkeypatch.setattr(discovery.review_preservation, "compare", lambda *a: None)
    args = SimpleNamespace(repo=repo, ref="HEAD", scope="public-api", budget=budget, timeout=8,
                           cache_dir=cache, paired_tests=True, ballot_version=version,
                           preserve_behavior_from=reference, reference_entries={})
    result = discovery.discover(args)
    assert len(calls) <= budget
    return calls, result


def ballot(repo):
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires isolated replay")
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "10", "--ballot-version", "6",
    ]))["packet"]


@pytest.mark.parametrize("path", ["receipts.py", "ledger_checks.py", "check_irregular.py"])
def test_rename_does_not_change_replayed_owner_or_global_role(tmp_path, path):
    repo = subject(tmp_path, name=path)
    assert not git_ops.is_test_path(path)
    p = ballot(repo)
    assert p["selected"] == ["amounts.py"]
    failure, = [o for o in p["options"] if o["status"] == "defect"]
    assert failure["component"] == "amounts.py::double"
    assert failure["test"].startswith(path + "::") and failure["test_line"] == 6


@pytest.mark.parametrize(("statement", "base", "runner"), [
    ("import unittest", "unittest.TestCase", "unittest.main"),
    ("import unittest as ut", "ut.TestCase", "ut.main"),
    ("from unittest import TestCase as C, main as start", "C", "start"),
])
def test_only_blind_v6_uses_cached_entrypoint(tmp_path, monkeypatch, statement, base, runner):
    suite = SUITE.replace("import unittest", statement).replace("unittest.TestCase", base).replace("unittest.main", runner)
    repo = subject(tmp_path, suite)
    cache = tmp_path / "inventory"
    for ref in ["HEAD", None, "HEAD", None]:
        calls, _ = plan(repo, monkeypatch, cache=cache, reference=ref)
        assert calls == ([] if ref else [("amounts.py", "receipts.py")])
    assert not plan(repo, monkeypatch, cache=cache, version=5)[0]
    calls, report = plan(repo, monkeypatch, budget=0)
    assert not calls and not report["selected"]
    assert any(g.get("path") == "amounts.py" and g["reason"] == "budget_exhausted" for g in report["gaps"])


@pytest.mark.parametrize(("old", "new"), [
    ("import unittest", "import custom as unittest"),
    ("import unittest", "from . import unittest"),
    ("class Bills", "unittest = substitute\nclass Bills"),
    ("class Bills", "from shadow import unittest\nclass Bills"),
    ("class Bills", "unittest.TestCase = object\nclass Bills"),
    ("class Bills", "def run(): pass\nclass Bills"),
    ("class Bills", "@unittest.skip('inactive')\nclass Bills"),
    ("def test_value", "@unittest.skip('inactive')\n    def test_value"),
    ("unittest.TestCase", "object"),
    ("unittest.TestCase", "Mixin, unittest.TestCase"),
    ("__main__", "disabled"),
    ("unittest.main()", "run()"),
    ("unittest.main()", "unittest.main(argv=['ignored'])"),
    ("unittest.main()", "unittest.main()\n    run()"),
    ("self.assertEqual", "self.assertNotEqual"),
    ("test_value", "not_a_test"),
])
def test_entrypoint_or_base_alone_cannot_activate_ordinary_code(tmp_path, monkeypatch, old, new):
    assert old in SUITE
    assert not plan(subject(tmp_path, SUITE.replace(old, new)), monkeypatch)[0]


@pytest.mark.parametrize("shadow", ["unittest.py", "unittest/__init__.py"])
def test_repository_shadow_does_not_supply_the_base(tmp_path, monkeypatch, shadow):
    repo = subject(tmp_path, **{shadow: "class TestCase: pass\n"})
    assert not plan(repo, monkeypatch)[0]


def test_nested_runner_is_outside_root_scope(tmp_path, monkeypatch):
    assert not plan(subject(tmp_path, name="tools/receipts.py"), monkeypatch)[0]


@pytest.mark.parametrize("change", ["self.skipTest('inactive')", "return", "double = lambda n: 1"])
def test_skipped_unreached_or_substituted_call_is_not_a_finding(tmp_path, change):
    p = ballot(subject(tmp_path, SUITE.replace("self.assertEqual", change + "\n        self.assertEqual")))
    # Rebinding the imported name removes the call edge before replay.
    assert p["selected"] == ([] if change.startswith("double =") else ["amounts.py"])
    assert not [o for o in p["options"] + p["relations"] if o["status"] == "defect"]


def test_ordinary_pair_keeps_priority_and_repeated_owner_gets_no_extra_slot(tmp_path, monkeypatch):
    repo = subject(tmp_path, **{"tests/test_rates.py": SUITE.split("if __name__")[0]})
    calls, _ = plan(repo, monkeypatch, budget=8)
    assert calls == [("amounts.py", "tests/test_rates.py")]


def test_new_root_link_does_not_evict_an_established_module(tmp_path, monkeypatch):
    repo = subject(tmp_path, **{
        "zoo.py": "def count(n): return n * 2\n",
        "tests/test_count.py": "from zoo import count\ndef test_number():\n    assert count(2) == 4\n",
    })
    first, report = plan(repo, monkeypatch)
    assert first == [("zoo.py", "tests/test_count.py")]
    assert any(g.get("path") == "amounts.py" and g["reason"] == "budget_exhausted" for g in report["gaps"])
    assert plan(repo, monkeypatch, budget=2)[0] == [*first, ("amounts.py", "receipts.py")]


def test_same_module_fallback_cannot_override_a_conventional_pair(tmp_path, monkeypatch):
    repo = subject(tmp_path, **{"test_amounts.py": "def test_no_direct_call(): pass\n"})
    assert plan(repo, monkeypatch)[0] == [("amounts.py", "test_amounts.py")]
    assert plan(repo, monkeypatch, budget=2)[0][-1] == ("amounts.py", "receipts.py")
