"""A failed nested doctest may be explained by an independent sequence example."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, review_packet

PRODUCER = '''def parts(n):
    """
    >>> list(parts(1))
    [1, 2, 3]
    """
    return reversed([n, 2, 3])
'''
CONSUMER = '''def score(tokens):
    """
    >>> from seq import parts
    >>> score(parts(1))
    123
    """
    return int("".join(map(str, tokens)))
'''


def packet(tmp_path, producer=PRODUCER, consumer=CONSUMER, **extra):
    repo = init_git_repo(tmp_path / "repo", files={"seq.py": producer, "counting.py": consumer, **extra})
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    result = subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--ballot-version", "6", "--timeout", "10",
    ])
    return json.loads(result)["packet"]


def vote(p, keys):
    return review_packet.expand(p, json.dumps({"packet": review_packet.packet_id(p), "accept": keys}))


@pytest.mark.parametrize("sequence", ["reversed([n, 2, 3])", "iter([2, 3, n])", "[2, n, 3]"])
def test_only_the_nested_example_is_secondary_when_both_votes_survive(tmp_path, sequence):
    p = packet(tmp_path, PRODUCER.replace("reversed([n, 2, 3])", sequence))
    proof, = p["interventions"]
    assert proof["method"] == "sequence-order" and proof["replays"] == 2
    assert proof["call"] == "parts(1)"
    assert proof["substitute"] == "[1, 2, 3]" and proof["caller_after"] == "123"
    result = vote(p, [proof["cause"], proof["symptom"]])
    assert [f["component"] for f in result["findings"] if f["status"] == "defect"] == ["seq.py::parts"]
    symptom, = result["secondary_symptoms"]
    assert symptom["component"] == "counting.py::score"
    alone = vote(p, [proof["symptom"], "unknown"])
    assert not alone.get("secondary_symptoms")
    assert alone["findings"][0]["causal_role"] == "unresolved"


def test_residual_failure_of_same_consumer_keeps_its_own_primary(tmp_path):
    code = CONSUMER.replace('    """\n    return', '    >>> score([4, 5])\n    45\n    """\n    return')
    p = packet(tmp_path, consumer=code.replace("return int", "return -1 if tokens == [4, 5] else int"))
    result = vote(p, ["PUBLIC"])
    assert len(result["secondary_symptoms"]) == 1
    assert {f["component"] for f in result["findings"] if f["status"] == "defect"} == {
        "seq.py::parts", "counting.py::score",
    }


@pytest.mark.parametrize(("producer", "consumer"), [
    (PRODUCER, CONSUMER.replace("return int", "return 1 + int")),
    (PRODUCER, CONSUMER.replace("parts(1)", "parts(4)").replace("123", "423")),
    (PRODUCER.replace("[1, 2, 3]", "[1, 2, 4]"), CONSUMER),
    (PRODUCER.replace("2, 3", "2, 2"), CONSUMER.replace("123", "122")),
    (PRODUCER.replace("reversed([n, 2, 3])", "(x for x in [3, 2, n])"), CONSUMER),
    (PRODUCER, CONSUMER.split("return int")[0] + "return 123 if type(tokens) is list else 321\n"),
    (PRODUCER, CONSUMER.replace("score(parts(1))", "score(list(parts(1)))")),
    (PRODUCER, CONSUMER.replace(">>> score", ">>> parts = lambda x: [3, 2, 1]\n    >>> score")),
    (PRODUCER, CONSUMER.replace("from seq", "from other")),
    (PRODUCER.replace("[1, 2, 3]", "[1, 2, 3]\n    >>> list(parts(+1))\n    [2, 1, 3]"), CONSUMER),
    (PRODUCER.replace("[1, 2, 3]", "[1, 2, 3]\n    >>> list(parts(1))\n    [2, 1, 3]"), CONSUMER),
])
def test_shared_call_or_ambiguous_order_is_insufficient(tmp_path, producer, consumer):
    p = packet(tmp_path, producer, consumer, **{"other.py": "def parts(n): return [3, 2, n]\n"})
    assert {f["component"] for f in p["options"] if f["status"] == "defect"} >= {
        "seq.py::parts", "counting.py::score",
    }
    assert not p["interventions"]


def test_untrusted_proof_must_bind_both_expressions_and_all_outputs(monkeypatch):
    direct = dict(name="seq.parts", path="seq.py", expression="list(parts(1))", status="defect",
                  observed="[3, 2, 1]", expected="[1, 2, 3]")
    composed = dict(name="totals.score", path="totals.py", expression="score(parts(1))", status="defect",
                    observed="321", expected="123")
    proof = dict(method="sequence-order", call="parts(1)", observed=direct["observed"],
                 substitute=direct["expected"], caller_before="321", caller_after="123")
    monkeypatch.setattr(discovery, "_isolated", lambda *a, **kw: {"output": [[1, 0, proof]]})
    assert discovery._interventions(None, [direct, composed], 8, [])
    for row in [direct, composed]:
        for key in ["observed", "expected", "expression", "name"]:
            assert not discovery._interventions(None, [{**r, key: "other"} if r is row else r
                                                        for r in [direct, composed]], 8, [])
    direct["expected"] = proof["substitute"] = "[0, 1, 2]"
    assert not discovery._interventions(None, [direct, composed], 8, [])


def test_structured_records_keep_their_objects_and_need_no_field_convention(tmp_path):
    producer = '''from collections import namedtuple
Item = namedtuple("Item", "code group")

def parts(n):
    """
    >>> list(parts(1))
    [Item(code=1, group='a'), Item(code=2, group='a'), Item(code=3, group='a')]
    """
    return reversed([Item(n, 'a'), Item(2, 'a'), Item(3, 'a')])
'''
    consumer = CONSUMER.replace("map(str, tokens)", "str(item.code) for item in tokens")
    p = packet(tmp_path, producer, consumer)
    proof, = p["interventions"]
    assert proof["caller_before"] == "321"
    assert proof["caller_after"] == "123"
    assert proof["substitute"].startswith("[Item(code=1, group='a')")
