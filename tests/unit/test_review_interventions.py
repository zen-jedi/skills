"""Isolated counterfactuals and partial ballot failures, including negative controls."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, review_packet


def _packet():
    return {
        "ballot_version": 6,
        "mode": "blind",
        "vote_format": "independent-v1",
        "options": [
            dict(component="m.py::" + n, line=i, behavior="replay", status="defect")
            for i, n in enumerate(("tax", "total", "copy"), 1)
        ],
        "relations": [],
        "topics": [dict(component="m.py::tax", line=1, samples=[["tax(1)", "2"]])],
        "interventions": [],
    }


def _expand(packet, accept, **kwargs):
    data = dict(packet=review_packet.packet_id(packet), accept=accept, **kwargs)
    return review_packet.expand(packet, json.dumps(data))


def test_mixed_bad_votes_and_known_boundary_omission_are_local():
    packet = _packet()
    data = _expand(packet, ["P1", "P1", 2, None, "3", "W4", "P3"], omit=["W4", "P3"], gaps=["check", {}])
    assert [r["component"] for r in data["findings"]] == ["m.py::tax"]
    assert "Conflicting vote: W4" in data["gaps"]
    assert "Conflicting vote: P3" in data["gaps"]
    assert "Unknown ballot ID: 3" in data["gaps"]
    assert len(_expand(packet, ["PUBLIC"], omit=["W4"])["findings"]) == 3


def test_bad_exception_withholds_only_implicit_assent():
    packet = _packet()
    result = _expand(packet, ["PUBLIC", "P2"], omit=["P99", 1], extra=[{"component": "unknown"}])
    assert [r["component"] for r in result["findings"]] == ["m.py::total"]
    assert "PUBLIC withheld: ambiguous omission" in result["gaps"]
    assert not result["unverified_extra"]
    with pytest.raises(ValueError):
        _expand(packet, "PUBLIC")
    with pytest.raises(ValueError):
        review_packet.expand(packet, '{"packet":"mismatch","accept":["P1"]}')
    with pytest.raises(ValueError):
        review_packet.expand(packet, '{"accept":["P1"],"accept":["P2"]}', from_journal=True)


def test_v5_contract_is_strict_and_model_cannot_provide_proof():
    packet = _packet()
    data = _expand(packet, ["P1", "P2"], interventions=[{"cause": "P1", "symptom": "P2"}])
    assert len(data["findings"]) == 2 and "secondary_symptoms" not in data
    packet.pop("vote_format")
    packet["ballot_version"] = 5
    with pytest.raises(ValueError):
        _expand(packet, ["P1"], omit=["W4"])


def test_intervention_timeout_or_disagreement_keeps_both_observations(monkeypatch):
    rows = [dict(status="defect", name=name, path="m.py") for name in ("a", "b")]
    for responses, reason in (
        ([{"error": "timeout"}], "intervention_unavailable"),
        ([{"output": []}, {"output": [[0, 1, {}]]}], "unstable_intervention"),
    ):
        monkeypatch.setattr(discovery, "_isolated", lambda *a, batch=responses, **kw: batch.pop(0))
        gaps = []
        assert discovery._interventions(None, rows, 1, gaps) == []
        assert gaps == [{"reason": reason}]


def _cli(repo, timeout=8):
    call = subprocess.run(
        [
            sys.executable,
            LCB_ENTRYPOINT,
            "--repo",
            repo,
            "review",
            "packet",
            "--ref",
            "HEAD",
            "--ballot-version",
            "6",
            "--timeout",
            str(timeout),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(call.stdout)


@pytest.mark.parametrize("doctest", [False, True])
def test_only_the_matching_failing_input_is_explained(tmp_path, doctest):
    contracts = {
        "tax": (3, "x + 2"),
        "total": (6, "tax(x) * 2"),
        "separate": (6, "tax(x) * 2 + 1"),
        "same": (3, "x + 2"),
        "other": (4, "tax(x + 1)"),
        "multi": (6, "tax(x) + tax(x)"),
    }
    code, tests = "", ""
    for name, (expected, body) in contracts.items():
        code += f"def {name}(x):\n"
        if doctest:
            code += f'    """\n    >>> {name}(2)\n    {expected}\n    """\n'
        code += f"    return {body}\n"
        tests += f"def test_{name}():\n    assert {name}(2) == {expected}\n"
    files = {"billing.py": code}
    if not doctest:
        files["tests/test_receipts.py"] = "from billing import " + ", ".join(contracts) + "\n" + tests
    repo = init_git_repo(tmp_path / "subject", files=files)
    result = _cli(repo)
    if not findings._namespace_works(tmp_path, 20):
        assert result["probe_diagnostics"]["isolation_unavailable"]
        return
    packet = result["packet"]
    (link,) = packet["interventions"]
    assert link["replays"] == 2 and link["caller_before"] == 8 and link["caller_after"] == 6
    assert link["observed"] == 4 and link["substitute"] == 3
    data = _expand(packet, ["PUBLIC"])
    (symptom,) = data["secondary_symptoms"]
    assert symptom["component"] == "billing.py::total"
    assert symptom["cause_component"] == "billing.py::tax"
    roles = {r["component"].split("::")[1]: r["causal_role"] for r in data["findings"] if r["status"] == "defect"}
    assert roles.pop("tax") == "root_candidate"
    assert roles == dict.fromkeys(["separate", "same", "other", "multi"], "unresolved")
    alone = _expand(packet, [link["symptom"]])
    assert "secondary_symptoms" not in alone
    assert alone["findings"][0]["causal_role"] == "unresolved"
    assert alone["gaps"]


def test_chains_and_conflicting_interventions_cannot_silently_collapse():
    packet = _packet()
    proof = {"symptom": "P2", "cause": "P1", "replays": 2}
    for other in ({"symptom": "P1", "cause": "P2"}, {"symptom": "P2", "cause": "P3"}):
        packet["interventions"] = [proof, dict(other, replays=2)]
        data = _expand(packet, ["PUBLIC"])
        assert len(data["findings"]) == 3 and "secondary_symptoms" not in data
        assert all(f["causal_role"] == "unresolved" for f in data["findings"])
        assert data["gaps"]


def test_multiple_or_contradictory_oracles_remain_unresolved(tmp_path):
    repo = init_git_repo(
        tmp_path / "competing",
        files={
            "invoice.py": (
                'def fee(x):\n    """\n    >>> fee(1)\n    2\n    >>> fee(1)\n    3\n    """\n    return 4\n'
                'def cost(x):\n    """\n    >>> cost(1)\n    2\n    """\n    return fee(x)\n'
            )
        },
    )
    result = _cli(repo)
    assert not result["packet"]["interventions"]
    if findings._namespace_works(tmp_path, 20):
        assert {r["component"] for r in result["packet"]["options"] if r["status"] == "defect"} == {
            "invoice.py::fee",
            "invoice.py::cost",
        }


def test_local_delegation_requires_a_single_consumed_assignment(tmp_path):
    repo = init_git_repo(
        tmp_path / "local",
        files={
            "gateway.py": (
                "def units(n): return n + 2\n"
                "def quoted(n):\n    item = units(n)\n    return item + 1\n"
                "def reset(n):\n    item = units(n)\n    item = n\n    return item\n"
                "def either(n):\n    item = units(n)\n    return item if n else 0\n"
                "def other(n):\n    item = units(n)\n    return n\n"
            ),
            "test_gateway.py": (
                "from gateway import units, quoted, reset, either, other\n"
                "def test_units():\n    assert units(2) == 3\n"
                "def test_quoted():\n    assert quoted(2) == 4\n"
                "def test_reset():\n    assert reset(2) == 3\n"
                "def test_either():\n    assert either(2) == 3\n"
                "def test_other():\n    assert other(2) == 3\n"
            ),
        },
    )
    result = _cli(repo)
    if not findings._namespace_works(tmp_path, 20):
        assert result["probe_diagnostics"]["isolation_unavailable"]
        return
    data = _expand(result["packet"], ["PUBLIC"])
    assert [s["component"] for s in data["secondary_symptoms"]] == ["gateway.py::quoted"]
    assert {r["component"].split("::")[1] for r in data["findings"] if r["status"] == "defect"} == {
        "units",
        "reset",
        "either",
        "other",
    }


def test_pytest_outcome_guidance_is_bound_to_new_packets():
    packet = _packet()
    packet["topics"] = []
    packet["options"][0].update(status="guarded", behavior="assert tax(1) == 2 | observed 'assertion passed'")
    assert "'assertion passed' means it held" in review_packet.prompt(packet)
    del packet["vote_format"]
    assert "'assertion passed' means it held" not in review_packet.prompt(packet)


def test_slow_speculative_input_cannot_erase_completed_public_checks(tmp_path):
    repo = init_git_repo(
        tmp_path / "deferred",
        files={
            "battery.py": (
                "import time\n"
                "def level(x):\n"
                "    if x < 0:\n        time.sleep(20)\n"
                "    return x + 2\n"
                "def display(x):\n    return level(x) + 1\n"
            ),
            "test_battery.py": (
                "from battery import level, display\n"
                "def test_level():\n    assert level(2) == 3\n"
                "def test_display():\n    assert display(2) == 4\n"
            ),
        },
    )
    if not findings._namespace_works(tmp_path, 20):
        pytest.skip("requires the read-only snapshot namespace")
    result = _cli(repo, timeout=4)
    assert result["probe_diagnostics"]["boundary_sampling_incomplete"] == 1
    data = _expand(result["packet"], ["PUBLIC"])
    assert [s["component"] for s in data["secondary_symptoms"]] == ["battery.py::display"]
    assert [r["component"] for r in data["findings"] if r["status"] == "defect"] == ["battery.py::level"]


def test_same_named_module_keeps_only_concrete_direct_test_calls(tmp_path):
    repo = init_git_repo(
        tmp_path / "subject",
        files={
            "fare.py": (
                "def fare(x): return x + 1\n"
                "def journey(x): return fare(x) * 2\n"
            ),
            "test_fare.py": (
                "from fare import fare, journey\n"
                "def test_fare_low():\n    assert fare(2) == 2\n"
                "def test_fare_high():\n    assert fare(4) == 5\n"
                "def test_fare_pair():\n    assert fare(3) + fare(3) == 6\n"
                "def test_journey():\n    assert journey(2) == 4\n"
            ),
        },
    )
    if not findings._namespace_works(tmp_path, 20):
        pytest.skip("requires the read-only snapshot namespace")
    packet = _cli(repo)["packet"]
    rows = [r for r in packet["options"] if r["component"] == "fare.py::fare"]
    assert [(r["status"], r["behavior"].split(" | ")[0]) for r in rows] == [
        ("defect", "fare(2)"),
        ("guarded", "fare(4)"),
    ]
    vote = _expand(packet, ["PUBLIC"])
    symptom, = vote["secondary_symptoms"]
    assert symptom["component"] == "fare.py::journey"
    assert symptom["cause_component"] == "fare.py::fare"


def test_module_example_cannot_supply_its_own_call_witness(tmp_path):
    repo = init_git_repo(tmp_path / "module", files={"fare.py": "def fare(n): return n + 1\n"})
    sha = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    example = dict(
        name="fare", path="fare.py", status="defect", expression="fare(2)", expected="2",
        observed="3", line=1, witness="fare(2)",
    )
    report = {
        "sha": sha, "selected": ["fare.py"], "findings": [example],
        "review_input": {"gap_counts": {}, "static_leads_to_verify": []},
    }
    assert review_packet.blind(repo, report, 6)["options"] == []
    example.update(source="test", test="test_fare.py::test_fare", test_line=5)
    assert review_packet.blind(repo, report, 5)["options"] == []
    assert [o["component"] for o in review_packet.blind(repo, report, 6)["options"]] == ["fare.py::fare"]


@pytest.mark.parametrize("reversed_equality", [False, True])
def test_long_pytest_returns_require_an_exact_replayed_value(tmp_path, reversed_equality):
    # The middle differs, while the prefix, suffix and literal ellipses are shared.
    wanted = "catalogue... " + "A" * 28 + "✓" + "B" * 30 + " 'tail'"
    actual = wanted.replace("✓", "×")
    code = (
        f"def title(n): return {actual!r}\n"
        "def card(n): return title(n) + '!'\n"
        "def copy(n):\n    text = title(n)\n    return text + '!'\n"
        "def separate(n): return title(n) + '?'\n"
        f"def control(n): return {wanted!r}\n"
    )
    tests = "from store import title, card, copy, separate, control\n"
    tests += f"def test_control():\n    assert control(1) == {wanted!r}\n"
    for name in ("title", "card", "copy", "separate"):
        lhs, rhs = f"{name}(1)", repr(wanted if name == "title" else wanted + "!")
        if reversed_equality:
            lhs, rhs = rhs, lhs
        tests += f"def test_{name}():\n    assert {lhs} == {rhs}\n"
    repo = init_git_repo(tmp_path / "subject", files={"store.py": code, "test_store.py": tests})
    if not findings._namespace_works(tmp_path, 20):
        pytest.skip("requires the read-only snapshot namespace")
    envelope = _cli(repo)
    packet = envelope["packet"]
    prompt = envelope["prompt"]
    assert f"defect title(1) -> {actual!r} (expected {wanted!r})" in prompt
    assert f"guarded control(1) -> {wanted!r} (expected {wanted!r})" in prompt
    result = _expand(packet, ["PUBLIC"])
    assert {r["component"] for r in result["findings"] if r["status"] == "defect"} == {
        "store.py::title", "store.py::separate",
    }
    assert {r["component"] for r in result["secondary_symptoms"]} == {"store.py::card", "store.py::copy"}
    for row in result["secondary_symptoms"]:
        assert row["cause_component"] == "store.py::title"
        proof = row["evidence"]
        assert proof["observed"] == actual and proof["substitute"] == wanted
        assert proof["caller_before"] == actual + "!" and proof["caller_after"] == wanted + "!"
        assert proof["replays"] == 2


def test_over_budget_return_never_collapses_a_caller(tmp_path):
    repo = init_git_repo(
        tmp_path / "subject",
        files={
            "store.py": "def title(n): return 'z' * 129\ndef card(n): return title(n) + '!'\n",
            "test_store.py": (
                "from store import title, card\n"
                "def test_title():\n    assert title(1) == 'ok'\n"
                "def test_card():\n    assert card(1) == 'ok!'\n"
            ),
        },
    )
    if not findings._namespace_works(tmp_path, 20):
        pytest.skip("requires the read-only snapshot namespace")
    packet = _cli(repo)["packet"]
    assert not packet["interventions"]
    result = _expand(packet, ["PUBLIC"])
    assert len([r for r in result["findings"] if r.get("causal_role") == "unresolved"]) == 2


def test_repeated_call_line_cannot_donate_an_earlier_return(tmp_path):
    repo = init_git_repo(
        tmp_path / "subject",
        files={
            "store.py": "def title(x): return x + '!'\ndef card(x): return title(x) + '?'\n",
            "test_store.py": (
                "from store import title, card\n"
                "def test_title():\n"
                "    for x in ('a', 'b'):\n"
                "        assert title(x) == 'a!'\n"
                "def test_card():\n    assert card('b') == 'a!?'\n"
            ),
        },
    )
    if not findings._namespace_works(tmp_path, 20):
        pytest.skip("requires the read-only snapshot namespace")
    packet = _cli(repo)["packet"]
    assert not packet["interventions"]
    owner, = [r for r in packet["options"] if r["component"] == "store.py::title"]
    assert owner["status"] == "defect" and "assert title(x)" in owner["behavior"].split(" | ", 1)[0]


def test_named_unittest_uses_the_failing_call_frame(tmp_path):
    repo = init_git_repo(tmp_path / "unit", files={
        "names.py": "def tag(x, prefix=''): return prefix + x\ndef upper(x): return x.lower()\ndef echo(x): return x\n",
        "tests/test_names.py": (
            "import unittest\nfrom names import tag, upper, echo\n"
            "class Names(unittest.TestCase):\n"
            "    def test_tag(self):\n        self.assertEqual(tag(''), '!')\n"
            "    def test_upper_case(self):\n        self.assertEqual('OK', upper('Ok'))\n"
            "    def test_echo(self):\n        self.assertEqual(echo(4), 4)\n"
            "    def test_tag_later(self):\n        self.assertEqual(tag('a'), 'a')\n        self.fail('later')\n"
            "    def test_upper_twice(self):\n        for s in ('a', 'B'):\n            self.assertEqual(upper(s), s)\n"
            "class Custom(unittest.TestCase):\n"
            "    def assertEqual(self, a, b): raise AssertionError('different check')\n"
            "    def test_echo(self):\n        self.assertEqual(echo(3), 4)\n"
        ),
    })
    packet = _cli(repo)["packet"]
    if findings._namespace_works(tmp_path, 20):
        rows = [(r["test_line"], r["status"]) for r in packet["options"] if r.get("test")]
        assert sorted(rows) == [(5, "defect"), (7, "defect"), (9, "guarded")]
        prompt = review_packet.prompt(packet)
        assert "unittest tests/test_names.py::Names::test_tag line 5 failed twice" in prompt
        assert "self.assertEqual(tag(''), '!'). Required '!', returned ''" in prompt
        assert "self.assertEqual('OK', upper('Ok')). Required 'OK', returned 'ok'" in prompt
        assert "executable contract for that input" in prompt


def test_text_replay_requires_two_independent_repairs_and_transparent_forwarding(tmp_path):
    repo = init_git_repo(tmp_path / "text", files={
        "tags.py": (
            "class Label(str):\n"
            "    def __repr__(self): return 'masked'\n"
            "    def __str__(self): return 'masked'\n"
            "    def __len__(self): return 1000\n"
            "class Special(str):\n    def __eq__(self, other): return False\n"
            "def spell(s): return Label(s if type(s) is str else s.upper() + ';')\n"
            "def optional(s):\n    if s is None: return Label()\n    return spell(s)\n"
            "def changed(s): return spell(s.strip())\n"
            "def own(s): return spell(s)\n"
            "def opaque(s): return Special(s)\n"
            "def skip(s): return Label(s)\n"
        ),
        "tests/test_tags.py": (
            "from tags import Label, spell, optional, changed, own, opaque, skip\n"
            "def test_words():\n    assert spell('é') == 'É;'\n"
            "def test_optional():\n    assert optional('a') == Label('A;')\n"
            "def test_changed():\n    assert changed('c') == Label('C;')\n"
            "def test_own():\n    assert own('b') == Label('other')\n"
            "def test_custom():\n    assert opaque('q') == 'Q'\n"
            "def test_combined():\n    assert skip('a') == 'A'; assert skip('b') == 'B'\n"
        ),
    })
    packet = _cli(repo)["packet"]
    if not findings._namespace_works(tmp_path, 20):
        return
    (proof,) = packet["interventions"]
    assert proof["replays"] == 2 and proof["method"] == "text-subclass"
    assert (proof["control_call"], proof["control_before"], proof["control_after"]) == ("spell('é')", "é", "É;")
    assert (proof["call"], proof["caller_before"], proof["caller_after"]) == ("spell('a')", "a", "A;")
    data = _expand(packet, ["PUBLIC"])
    assert [r["component"] for r in data["secondary_symptoms"]] == ["tags.py::optional"]
    assert {r["component"] for r in data["findings"] if r["status"] == "defect"} == {
        "tags.py::spell", "tags.py::changed", "tags.py::own",
    }
    assert "secondary_symptoms" not in _expand(packet, [proof["symptom"]])
