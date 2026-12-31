"""Blind v6 can spend unused module slots on complementary test files."""

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings

SOURCE = """def lower(word):
    return word.upper()

def size(word):
    return len(word) + 1
"""
LOWER = """from words import lower

def test_case():
    assert lower("Ab") == "ab"
"""
SIZE = """from words import size

def test_length():
    assert size("hi") == 2
"""


def subject(tmp_path, first=LOWER, second=SIZE, **extra):
    return init_git_repo(tmp_path / "repo", files={
        "words.py": SOURCE,
        "tests/test_a.py": first,
        "tests/test_z.py": second,
        **extra,
    })


def ballot(repo, budget):
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated snapshot replay")
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", str(budget), "--timeout", "12", "--ballot-version", "6",
    ]))


def plan(monkeypatch, repo, budget, *, version=6, reference=None):
    calls = []

    def observe(source, path, timeout, findings, gaps, local, test=None, boundary=False, witness=False):
        calls.append((path, test))

    monkeypatch.setattr(discovery, "_observe", observe)
    monkeypatch.setattr(discovery, "_namespace_works", lambda *a, **kw: True)
    monkeypatch.setattr(discovery.review_preservation, "compare", lambda *a: None)
    args = SimpleNamespace(repo=repo, ref="HEAD", scope="public-api", budget=budget, timeout=8, cache_dir=None,
                           paired_tests=True, ballot_version=version, preserve_behavior_from=reference,
                           reference_entries={})
    report = discovery.discover(args)
    assert len(calls) <= budget
    return calls, report


@pytest.mark.parametrize("reverse", [False, True])
def test_independent_failures_survive_both_path_orders(tmp_path, reverse):
    repo = subject(tmp_path, SIZE, LOWER) if reverse else subject(tmp_path)
    packet = ballot(repo, 2)["packet"]
    assert packet["selected"] == ["words.py"]
    failures = [o for o in packet["options"] if o["status"] == "defect"]
    assert len(failures) == 2
    assert {o["component"] for o in failures} == {"words.py::lower", "words.py::size"}
    assert {o["test"].split("::")[0] for o in failures} == {"tests/test_a.py", "tests/test_z.py"}
    assert not packet["interventions"]


def test_one_slot_keeps_primary_and_reports_unpaired_owner(tmp_path):
    result = ballot(subject(tmp_path), 1)
    assert [r["component"] for r in result["packet"]["options"]] == ["words.py::lower"]
    assert result["probe_diagnostics"]["paired_test_budget_exhausted"] == 1


def test_skipped_second_suite_never_gets_credit(tmp_path):
    check = "import pytest\npytestmark = pytest.mark.skip(reason='unused')\n" + SIZE
    result = ballot(subject(tmp_path, second=check), 2)
    assert [r["component"] for r in result["packet"]["options"]] == ["words.py::lower"]
    assert result["probe_diagnostics"]["paired_owner_unverified"] == 1


@pytest.mark.parametrize(("budget", "expected"), [(0, []), (1, ["a"]), (2, ["a", "z"]), (8, ["a", "z"])])
def test_budget_counts_pairs_including_primary(monkeypatch, tmp_path, budget, expected):
    calls, report = plan(monkeypatch, subject(tmp_path), budget)
    assert calls == [("words.py", "tests/test_" + name + ".py") for name in expected]
    assert report["selected"] == (["words.py"] if budget else [])


@pytest.mark.parametrize("check", [LOWER, LOWER + "\n" + LOWER.replace("test_case", "test_case_more")])
def test_same_owner_does_not_consume_a_spare_slot(tmp_path, monkeypatch, check):
    calls, _ = plan(monkeypatch, subject(tmp_path, second=check), 4)
    assert calls == [("words.py", "tests/test_a.py")]


def test_primary_pairs_across_modules_always_precede_extra_owners(tmp_path, monkeypatch):
    repo = subject(tmp_path, **{
        "more.py": "def answer(): return 42\n",
        "tests/test_b.py": "from more import answer\ndef test_answer():\n    assert answer() == 42\n",
    })
    short, initial = plan(monkeypatch, repo, 2)
    full, expanded = plan(monkeypatch, repo, 3)
    assert initial["selected"] == expanded["selected"]
    assert {p for p, t in short} == {"more.py", "words.py"}
    assert full == short + [("words.py", "tests/test_z.py")]


def test_default_and_preservation_do_not_spend_spare_slots(tmp_path, monkeypatch):
    repo = subject(tmp_path)
    assert not plan(monkeypatch, repo, 8, version=5)[0]
    assert plan(monkeypatch, repo, 8, reference="HEAD")[0] == [("words.py", "tests/test_a.py")]


def test_partial_overlap_adds_only_previously_unpaired_functions(monkeypatch, tmp_path):
    repo = subject(tmp_path, LOWER + SIZE, SIZE + '''
from words import title

def test_title():
    assert title("hi") == "Hi"
''', **{"words.py": SOURCE + "\ndef title(word): return word.title()\n"})
    calls, report = plan(monkeypatch, repo, 3)
    assert calls == [("words.py", "tests/test_a.py"), ("words.py", "tests/test_z.py")]
    assert {g["name"] for g in report["gaps"] if g["reason"] == "paired_owner_unverified"} == {"title"}


def test_gain_recomputed_for_each_spare_slot():
    owners = {
        "a.py": {"a": {"x"}, "b": {"y"}, "c": {"z", "y"}},
        "d.py": {"d": {"x"}, "e": {"y"}},
    }
    gaps = []
    pairs = list(discovery._extra_pairs({"a.py": "a", "d.py": "d"}, owners, 2, gaps))
    assert pairs == [("a.py", "c", {"y", "z"}), ("d.py", "e", {"y"})]
    assert not gaps


def test_secondary_rows_require_the_selected_test_and_new_owner(monkeypatch):
    rows = [
        dict(name="new", test="tests/t.py::test_ok", source="test"),
        dict(name="old", test="tests/t.py::test_old", source="test"),
        dict(name="new", test="tests/t.pyx::test_similar", source="test"),
        dict(name="new", source="doctest"),
        dict(name="new", test="tests/t.py::not_live", source="contract"),
    ]

    def observe(source, path, timeout, collected, gaps, *a, **kw):
        collected.extend(rows)
        gaps.append({"reason": "unstable_observation"})

    monkeypatch.setattr(discovery, "_observe", observe)
    out, gaps = [], []
    discovery._observe_extra(None, "lib.py", "tests/t.py", {"new", "other"}, 10, out, gaps)
    assert out == [rows[0]]
    assert [g["reason"] for g in gaps] == ["unstable_observation", "paired_owner_unverified"]
    assert gaps[-1]["name"] == "other"
