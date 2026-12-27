"""Regression contracts remain explicit, replayed and bound to both snapshots."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import findings, review_intervention, review_packet, review_preservation


def packet(repo, *options, ok=True):
    result = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD", *options],
        capture_output=True, text=True,
    )
    assert (result.returncode == 0) is ok, (result.stdout, result.stderr)
    return json.loads(result.stdout) if ok else None


def test_unrelated_test_title_requires_a_real_failing_direct_call(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "prices.py": (
            "def tax(n): return n - 1\n"
            "def fee(n): raise ValueError('outside range')\n"
            "def gross(n): return n\n"
            "def other(n): return n\n"
        ),
        "test_prices.py": (
            "import unittest, pytest\n"
            "from prices import tax, fee, gross, other\n"
            "def test_invoice():\n    assert gross(1) == 1\n    assert fee(5) == 5\n"
            "def test_later_failure():\n    assert gross(1) == 1\n    assert False\n"
            "def test_wrapped():\n    assert str(other(1)) == '9'\n"
            "@pytest.mark.xfail\ndef test_known():\n    assert other(1) == 2\n"
            "class TestOrder(unittest.TestCase):\n"
            "    def test_checkout(self):\n        self.assertEqual(tax(4), 5)\n"
        ),
    })
    result = packet(repo, "--ballot-version", "6")
    if not findings._namespace_works(tmp_path, 20):
        assert result["probe_diagnostics"]["isolation_unavailable"]
        return
    errors = {r["component"]: r for r in result["packet"]["options"] if r["status"] == "defect"}
    assert set(errors) == {"prices.py::tax", "prices.py::fee"}
    assert "raised ValueError" in errors["prices.py::fee"]["behavior"]
    assert "returned 3" in errors["prices.py::tax"]["behavior"]
    assert all(r["test"].startswith("test_prices.py::") for r in errors.values())


def test_reference_is_explicit_and_sealed(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "logic.py": (
            "def words(s): return s.split()\n"
            "def label(s): return s.lower()\n"
            "def stable(s): return s\n"
            "def reject(s): raise ValueError\n"
        ),
    })
    ref = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    (repo / "logic.py").write_text(
        "def words(s): return s.split(' ')\n"
        "def label(s): raise ValueError\n"
        "def stable(s): pass; return s\n"
        "def reject(s): return s\n"
    )
    subprocess.run(["git", "commit", "-qam", "change behavior"], cwd=repo, check=True)
    option = ["--preserve-behavior-from", ref]
    seal = tmp_path / "seal.json"
    packet(repo, *option, ok=False)
    args = ["--ballot-version", "6", "--budget", "1"]
    packet(repo, *args, *option, "--cases", tmp_path / "unused.json", ok=False)
    assert not packet(repo, *args)["packet"]["options"]
    assert not packet(repo, *args, "--budget", "0", *option)["packet"]["selected"]
    result = packet(repo, *args, *option, "--seal", seal)
    assert packet(repo, *args, *option, "--seal", seal) == result
    packet(repo, *args, "--preserve-behavior-from", "HEAD", "--seal", seal, ok=False)
    packet(repo, *args, "--seal", seal, ok=False)
    if not findings._namespace_works(tmp_path, 20):
        assert result["probe_diagnostics"]["isolation_unavailable"]
        return
    ballot = result["packet"]
    assert ballot["preserve_behavior_from"] == ref
    assert "preservation contract" in result["prompt"]
    accepted = review_packet.expand(ballot, json.dumps({
        "packet": review_packet.packet_id(ballot), "accept": ["PUBLIC"], "omit": [], "gaps": [],
    }))
    assert {r["component"] for r in accepted["findings"]} == {"logic.py::words", "logic.py::label"}
    for row in accepted["findings"]:
        assert ref in row["behavior"]
        assert row["causal_role"] == "unresolved"


@pytest.mark.parametrize("replay", [None, ["3"], ["raises RuntimeError"]])
def test_refuse_unconfirmed_observations(tmp_path, monkeypatch, replay):
    old, new = tmp_path / "old", tmp_path / "new"
    for path, value in [(old, 1), (new, 2)]:
        path.mkdir()
        (path / "f.py").write_text(f"def rate(x): return {value}\n")
    results = iter(["1", "2", "1", replay])

    def run(source, path, calls, deadline):
        value = next(results)
        return [value] * len(calls) if isinstance(value, str) else value

    monkeypatch.setattr(review_preservation, "_run", run)
    rows, gaps = [], []
    review_preservation.compare(old, new, "f.py", "a" * 40, rows, gaps, 2)
    assert not rows and gaps[0]["reason"] == "preservation_unconfirmed"


def test_unsupported_values_are_never_rendered():
    class Custom:
        def __repr__(self):
            raise AssertionError("unsafe repr")

    assert review_intervention._literal_result([Custom()]) is None
    assert review_intervention._literal_result("x" * 129) is None
    assert review_intervention._literal_result(("a", 1)) == "('a', 1)"
