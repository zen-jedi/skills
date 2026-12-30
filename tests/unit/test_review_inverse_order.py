"""An observed reversible mapping can explain a different input, never a shared call alone."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, review_packet

CODE = '''def label(n):
    """
    >>> label(1)
    'BC'
    >>> label(0)
    'A'
    """
    return {0: "A", 1: "CB", 2: "DFE"}[n]

def number(text):
    """
    >>> number("A")
    0
    """
    return {"A": 0, "BC": 1, "DEF": 2}.get(text, -1)

def show(n):
    return "[" + label(n) + "]"
'''
TEST = '''from labels import show

def test_format():
    assert show(2) == "[DEF]"
'''


def rows():
    def example(name, arg, expected, actual, line):
        return dict(path="labels.py", name=name, line=line, expression=f"{name}({arg!r})",
                    status="guarded" if expected == actual else "defect", expected=repr(expected), observed=repr(actual))

    return [
        example("label", 1, "BC", "CB", 3),
        example("label", 0, "A", "A", 5),
        example("number", "A", 0, 0, 12),
        dict(path="labels.py", name="show", line=17, status="defect", test="test_labels.py::test_format",
             test_line=4, expression=TEST.splitlines()[3].strip(), expected=TEST.splitlines()[3].strip(),
             observed="returned '[DFE]'"),
    ]


def links(tmp_path, code=CODE, evidence=None):
    (tmp_path / "labels.py").write_text(code)
    (tmp_path / "test_labels.py").write_text(TEST)
    if not findings._namespace_works(tmp_path, 8):
        pytest.skip("needs isolated replay")
    gaps = []
    result = discovery._interventions(tmp_path, rows() if evidence is None else evidence, 8, gaps)
    assert not gaps
    return result


def test_distinct_argument_needs_an_independent_inverse_and_a_restored_caller(tmp_path):
    (child, parent, proof), = links(tmp_path)
    assert (child, parent) == (3, 0)
    assert proof == dict(method="inverse-order", inverse="number", call="label(2)", observed="DFE",
                         substitute="DEF", caller_before="[DFE]", caller_after="[DEF]", control_call="label(1)",
                         control_before="CB", control_after="BC", guard_input=0, guard_output="A", replays=2)


def test_only_an_endorsed_cause_can_explain_a_caller_in_the_real_packet(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={"labels.py": CODE, "tests/test_labels.py": TEST})
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    p = json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "2", "--timeout", "16", "--ballot-version", "6",
    ]))["packet"]
    link, = p["interventions"]

    def expand(accept):
        return review_packet.expand(p, json.dumps({"packet": review_packet.packet_id(p), "accept": accept}))

    alone = expand([link["symptom"]])
    assert "secondary_symptoms" not in alone and alone["gaps"]
    both = expand([link["symptom"], link["cause"]])
    assert [v["component"] for v in both["findings"]] == ["labels.py::label"]
    assert [v["component"] for v in both["secondary_symptoms"]] == ["labels.py::show"]


@pytest.mark.parametrize(("old", "new"), [
    ('"DEF": 2', '"DEF": 2, "EFD": 2'),
    ('"DEF": 2', '"DFE": 2'),
    ('"DEF": 2', '"DEF": True'),
    ('"BC": 1', '"BC": 0'),
    ('"A": 0', '"A": 3'),
    ('"BC": 1', '"BC": 1, "CB": 1'),
    ('"DFE"', '"DFF"'),
    ('return "[" + label(n)', 'return "[" + (label(n) and label(n))'),
    ('return "[" + label(n)', 'return "[" + label(n).replace("DEF", "FX")'),
    ('return "[" + label(n)', 'return "[" + "DFE"'),
])
def test_collision_unrelated_error_or_repeated_call_is_not_a_symptom(tmp_path, old, new):
    assert not links(tmp_path, CODE.replace(old, new))


@pytest.mark.parametrize("remove", [0, 1, 2, 3])
def test_no_inference_from_an_incomplete_reciprocal_pair(tmp_path, remove):
    evidence = rows()
    evidence.pop(remove)
    assert not links(tmp_path, evidence=evidence)


def test_competing_inverse_and_conflicting_control_are_inconclusive(tmp_path):
    evidence = rows()
    evidence.append(dict(evidence[2], name="other", expression="other('A')"))
    code = CODE + "\ndef other(text):\n    return number(text)\n"
    assert not links(tmp_path, code, evidence)
    evidence[-1] = dict(evidence[1], expected="'X'", observed="'X'")
    assert not links(tmp_path, code, evidence)


def test_binding_restored_on_a_failed_trial(tmp_path):
    code = CODE + '''
def other(n):
    return label(n)
'''
    # The original caller still fails after substitution. The next must see the original binding.
    code = code.replace('return "[" + label(n)', 'return "[" + label(n).replace("DEF", "FX")')
    evidence = rows()
    evidence.append(dict(evidence[3], name="other", line=20, expected='assert other(2) == "DEF"',
                         expression='assert other(2) == "DEF"', observed="returned 'DFE'"))
    (child, parent, _), = links(tmp_path, code, evidence)
    assert (child, parent) == (4, 0)


@pytest.mark.parametrize(("field", "bad"), [
    ("caller_before", "DFE"),
    ("caller_after", "DEF"),
    ("control_call", "label(9)"),
    ("control_before", "BC"),
    ("control_after", "CB"),
    ("guard_input", True),
    ("inverse", "other()"),
    ("substitute", "XYZ"),
])
def test_order_evidence_must_bind_both_replayed_observations(monkeypatch, field, bad):
    proof = dict(method="inverse-order", inverse="number", call="label(2)", observed="DFE",
                 substitute="DEF", caller_before="[DFE]", caller_after="[DEF]", control_call="label(1)",
                 control_before="CB", control_after="BC", guard_input=0, guard_output="A")
    monkeypatch.setattr(discovery, "_isolated", lambda *a, **kw: {"output": [[3, 0, proof]]})
    assert discovery._interventions(None, rows(), 1, [])
    proof[field] = bad
    assert not discovery._interventions(None, rows(), 1, [])


def test_named_test_uses_traced_literals_even_when_pytest_truncates_the_diff(tmp_path):
    evidence = rows()
    evidence[3].update(witness="show(2)", return_literal="'[DFE]'", expected_literal="'[DEF]'",
                       observed="AssertionError: assert '[D…")
    (child, parent, proof), = links(tmp_path, evidence=evidence)
    assert (child, parent, proof["caller_after"]) == (3, 0, "[DEF]")


@pytest.mark.parametrize(("field", "bad"), [
    ("witness", "show(1)"), ("return_literal", "'[DEF]'"), ("expected_literal", None),
])
def test_contradictory_trace_is_not_overridden_by_display_text(tmp_path, field, bad):
    evidence = rows()
    evidence[3].update(witness="show(2)", return_literal="'[DFE]'", expected_literal="'[DEF]'")
    evidence[3][field] = bad
    assert not links(tmp_path, evidence=evidence)
