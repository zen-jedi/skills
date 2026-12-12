"""P5.U3: the twenty tests of 0be12d3:tests/scenarios/test_review_packet.py (review packet and expand)."""

import json
import subprocess
import sys
import time

import pytest
from p5_helpers import LCB_ENTRYPOINT, init_git_repo

from lib import example_probe, review_packet


def test_packet_replays_project_assertion_and_binds_votes(tmp_path):
    repo = init_git_repo(
        tmp_path / "rates",
        files={
            "library.py": 'def fee(x):\n    """Flat fee.\n\n    >>> fee(0)\n    1\n    """\n    return 1 if not x else x\n',
            "tests/test_library.py": "from library import fee\n\ndef test_fee_positive():\n    assert fee(4) == 1\n",
        },
    )
    r = subprocess.run(
        [
            sys.executable,
            LCB_ENTRYPOINT,
            "--repo",
            repo,
            "review",
            "packet",
            "--ref",
            "HEAD",
            "--budget",
            "1",
            "--timeout",
            "8",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    packet = json.loads(r.stdout)["packet"]
    if packet["coverage"].get("isolation_unavailable") or packet["coverage"].get("paired_tests_unavailable"):
        pytest.skip("requires namespaces and system pytest")
    index = next(i for i, opt in enumerate(packet["options"]) if opt.get("test"))
    assert packet["options"][index]["component"] == "library.py::fee"
    assert packet["options"][index]["line"] == 1 and packet["options"][index]["status"] == "defect"
    token = f"P{index + 1}"
    votes = {"packet": review_packet.packet_id(packet), "accept": [token], "gaps": ["other inputs"]}
    assert len(review_packet.expand(packet, json.dumps(votes))["findings"]) == 1
    all_votes = dict(votes, accept=["PUBLIC"], omit=[f"P{i + 1}" for i in range(len(packet["options"])) if i != index])
    assert review_packet.expand(packet, json.dumps(all_votes)) == review_packet.expand(packet, json.dumps(votes))
    with pytest.raises(ValueError):
        review_packet.expand(packet, json.dumps(dict(all_votes, omit=["W1"])))
    with pytest.raises(ValueError):
        review_packet.expand(dict(packet, sha="different"), json.dumps(votes))
    with pytest.raises(ValueError):
        review_packet.expand(packet, json.dumps(dict(votes, accept=[1])))


def test_journal_binds_the_answer_without_a_model_echo():
    packet = {"sha": "abc", "mode": "blind", "options": [], "clues": []}
    prompt = review_packet.prompt(packet)
    reply = '{"keep":[],"extra":[],"gaps":["unknown"]}'
    attempt = {"status": "answered", "reply_id": "msg", "prompt": "Task: " + prompt, "text": reply}
    run = {
        "base_sha": "abc",
        "plan": {"mode": "review", "tasks": [{"id": "review-1", "prompt": prompt}]},
        "completed": {"review-1": {"attempts": [attempt]}},
    }
    bound = review_packet.journal_reply(packet, {"run": run}, "review-1")
    assert review_packet.expand(packet, bound, from_journal=True) == {
        "findings": [],
        "unverified_extra": [],
        "gaps": ["unknown"],
    }
    with pytest.raises(ValueError):
        review_packet.expand(packet, reply)
    with pytest.raises(ValueError):
        review_packet.expand(packet, reply.replace('"keep"', '"packet":"other","keep"'), from_journal=True)
    attempt["prompt"] = "another prompt"
    with pytest.raises(ValueError):
        review_packet.journal_reply(packet, {"run": run}, "review-1")


def test_partial_probe_retains_finished_assertions_when_another_check_hangs():
    row = {"name": "fee", "status": "defect"}
    cmd = [sys.executable, "-c", f"import time; print({json.dumps({'examples': [row]})!r}, flush=True); time.sleep(20)"]
    examples, gaps = example_probe.collect_stream(cmd, {}, time.monotonic() + 1, "paired_tests_unavailable")
    assert examples == [row]
    assert gaps == [{"reason": "paired_tests_unavailable"}]


def test_static_claim_is_bound_by_component_name():
    packet = {"sha": "abc", "mode": "blind", "options": [], "clues": [{"component": "a.py::fee", "line": 7}]}
    votes = {"keep": "all", "extra": [["a.py::fee", "D", "fee(1) yields 0"]], "gaps": []}
    result = review_packet.expand(packet, json.dumps(votes), from_journal=True)
    assert result["findings"] == []
    assert result["unverified_extra"][0]["component"] == "a.py::fee" and result["unverified_extra"][0]["line"] == 7
    assert result["unverified_extra"][0]["provenance"] == "source_inspected_only"
    votes["extra"][0][0] = "b.py::fee"
    with pytest.raises(ValueError):
        review_packet.expand(packet, json.dumps(votes), from_journal=True)


def test_doctest_tracks_immediately_displayed_return_without_attributing_unrelated_values(tmp_path):
    repo = init_git_repo(
        tmp_path / "display",
        files={
            "price.py": 'def price(x):\n    """\n    >>> result = price(2)\n    >>> result\n    4\n    >>> result = 17\n    >>> result\n    0\n    """\n    return x + 1\n'
        },
    )
    call = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    packet = json.loads(call.stdout)["packet"]
    if packet["coverage"].get("isolation_unavailable"):
        pytest.skip("requires namespaces")
    defects = [o for o in packet["options"] if o["status"] == "defect"]
    assert len(defects) == 1 and "result = price(2)" in defects[0]["behavior"]


def test_composed_doctest_mismatch_is_not_attributed_to_inner_api(tmp_path):
    repo = init_git_repo(
        tmp_path / "composition",
        files={
            "sample.py": "def duplicate(xs):\n    return xs + xs\n\n"
            'def identity(xs):\n    """\n    >>> duplicate(identity([7]))\n    [7]\n    """\n    return xs\n'
        },
    )
    call = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    packet = json.loads(call.stdout)["packet"]
    if packet["coverage"].get("isolation_unavailable"):
        pytest.skip("requires namespaces")
    assert not packet["options"] and packet["coverage"]["unconfirmed_mismatch"] == 1


def test_observed_sample_needs_an_explicit_semantic_vote():
    topic = {"component": "units.py::scale", "line": 4, "samples": [["scale(1)", "3"]]}
    packet = {"mode": "blind", "options": [], "topics": [topic], "clues": []}
    base = {"keep": "all", "extra": [], "gaps": []}
    assert not review_packet.expand(packet, json.dumps(base), from_journal=True)["findings"]
    answer = dict(base, working={"scale": [0]})
    claim = review_packet.expand(packet, json.dumps(answer), from_journal=True)["findings"][0]
    assert claim["status"] == "guarded" and "scale(1) -> 3" in claim["behavior"]
    with pytest.raises(ValueError):
        review_packet.expand(packet, json.dumps(dict(base, working={"scale": [-1]})), from_journal=True)


def test_converter_relation_requires_representable_alternative_and_explicit_vote():
    from lib.boundary_probe import converter_collision

    def snake2caps(text):
        return "".join(w.capitalize() for w in text.split("_"))

    def caps2snake(text):
        import re

        return re.sub(r"(?<!^)([A-Z])", r"_\1", text).lower()

    (row,) = converter_collision(snake2caps, caps2snake, ["line_item"], 7)
    assert "line__item" in row["expression"] and "Line_Item" in row["expected"]
    assert "retains 1 entry" in row["observed"]
    assert "LineItem" in row["observed"] and "line_item" in row["observed"]
    assert not converter_collision(snake2caps, lambda _: "constant", ["line_item"], 7)
    relation = {"line": 7, "component": "names.py::snake2caps", "status": "defect", "behavior": row["observed"]}
    packet = {"mode": "blind", "relations": [relation], "options": [], "clues": []}
    votes = {"keep": "all", "extra": [], "gaps": []}
    assert not review_packet.expand(packet, json.dumps(votes), from_journal=True)["findings"]
    assert review_packet.expand(packet, json.dumps(dict(votes, relations=[0])), from_journal=True)["findings"] == [
        {**relation, "provenance": "replayed"}
    ]


def test_subcollection_oracle_compares_both_sides():
    row = {
        "line": 10,
        "expression": "groups([1,2])",
        "expected": "[(), (1,), (2,), (1,2)]",
        "observed": "[(), (1,), (2,)]",
    }
    claims = review_packet.projected_controls(row, "api.py::groups")
    assert len(claims) == 2
    assert all(c["status"] == "guarded" and "length 2:" not in c["behavior"] for c in claims)


def test_structured_gap_cannot_become_a_finding():
    packet = {"mode": "blind", "options": [], "clues": []}
    votes = {"keep": "all", "extra": [], "gaps": [["count", "G", "needs an oracle"]]}
    result = review_packet.expand(packet, json.dumps(votes), from_journal=True)
    assert not result["findings"]
    assert "needs an oracle" in result["gaps"][0]


def test_requested_variant_must_match_session_and_assistant():
    from lib.opencode import MODEL, OpenCode

    variant = {"packet_variant": "packet-low"}
    assert OpenCode.right_model({"model": dict(MODEL, variant="packet-low")}, variant)
    assert not OpenCode.right_model({"model": dict(MODEL, variant="default")}, variant)
    assert OpenCode.right_model({"model": dict(MODEL, variant="default")}, {})


def test_ballot_ids_are_global_and_an_unknown_id_stays_unresolved():
    option = dict(component="app.py::subtotal", line=9, status="defect", behavior="observed mismatch")
    topics = [
        dict(component=f"app.py::{name}", line=10, contract="Count.", samples=[(name + "(1)", "1")])
        for name in ("count", "size")
    ]
    packet = dict(mode="blind", ballot_version=1, options=[option], relations=[], topics=topics)
    ids = review_packet.ballots(packet)
    assert len(ids) == 3 and "W2" in ids and "W3" in ids
    result = review_packet.expand(packet, json.dumps({"accept": ["PUBLIC", "W3", "W99", "W3"]}), from_journal=True)
    assert [row["component"] for row in result["findings"]] == ["app.py::subtotal", "app.py::size"]
    assert result["gaps"] == ["Unknown ballot ID: W99"]


def test_callback_probe_requires_a_documented_invocation_and_a_witness():
    from lib.boundary_probe import callback_probes

    def prefix(value, marker, condition=bool):
        """condition (callable): Called on each word to decide whether to transform it."""
        return marker + value if value else value

    (row,) = callback_probes(prefix, ["word", "+", bool], 12)
    assert "0 times" in row["observed"] and "lambda _: False" in row["expression"]

    def guarded(value, marker, condition=bool):
        """condition (callable): Called on each word to decide whether to transform it."""
        return marker + value if condition(value) else value

    assert callback_probes(guarded, ["word", "+", bool], 15) == []


def test_small_witnesses_keep_neutral_values_for_each_argument():
    pairs = [
        ("measure([5, 7], 4)", "3"),
        ("measure([], 4)", "0"),
        ("measure([5], 4)", "5"),
        ("measure([5, 7], 0)", "7"),
        ("measure([5, 7], 1)", "12"),
    ]
    assert review_packet.boundary_witnesses(pairs) == pairs[1:]


def test_documented_topology_supplies_the_expected_value():
    from lib.boundary_probe import graph_contracts

    class Graph:
        def __init__(self):
            self.edges = []

        def add_nodes_from(self, nodes):
            pass

        def add_edge(self, a, b):
            self.edges.append((a, b))

        def to_directed(self):
            return self

        def to_undirected(self):
            return self

    def capacity(g):
        """Capacity is 17 for an edgeless graph and 34 for a complete graph."""
        return 17 if not g.edges else 32

    rows = graph_contracts(capacity, Graph(), 20)
    assert [(r["status"], r["observed"]) for r in rows] == [("guarded", "17"), ("defect", "32")]
    assert "34" in rows[1]["expected"]


def test_supplemental_claim_can_only_inherit_a_unique_source_location():
    topics = [
        dict(component=c, line=i, contract="Public example.", samples=[])
        for i, c in enumerate(("a.py::read", "a.py::send", "b.py::send"), 8)
    ]
    option = dict(component="b.py::score", line=11, status="defect", behavior="score(y) | expected 6 | observed 0")
    packet = dict(mode="blind", ballot_version=3, options=[option], relations=[], topics=topics, clues=[])
    assert "(expected 6)" in review_packet.prompt(packet)
    extra = [dict(component=n, status="defect", behavior="fails on empty input") for n in ("read", "send")]
    result = review_packet.expand(packet, json.dumps(dict(accept=["PUBLIC"], extra=extra)), from_journal=True)
    assert [(r["component"], r["line"]) for r in result["findings"]] == [("b.py::score", 11)]
    assert [(r["component"], r["line"]) for r in result["unverified_extra"]] == [("a.py::read", 8)]
    assert len(result["gaps"]) == 1 and "send" in result["gaps"][0]


def test_packet_replays_use_the_same_hash_seed_with_and_without_paired_tests(tmp_path):
    content = (
        "def fingerprint():\n"
        '    """\n    >>> fingerprint()\n    (0, 1)\n    """\n'
        '    import os\n    return int(os.environ["PYTHONHASHSEED"]), int(os.environ["OPENBLAS_NUM_THREADS"])\n'
    )
    outputs = []
    for paired in (False, True):
        files = {"coin.py": content}
        if paired:
            files["tests/test_coin.py"] = (
                "from coin import fingerprint\ndef test_fingerprint():\n    assert fingerprint() == (0, 1)\n"
            )
        repo = init_git_repo(tmp_path / str(paired), files=files)
        args = [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD"]
        rows = json.loads(subprocess.check_output(args))["packet"]
        if rows["coverage"].get("isolation_unavailable"):
            pytest.skip("requires namespaces")
        outputs.append([o["status"] for o in rows["options"] if o["component"] == "coin.py::fingerprint"])
    assert all(v and set(v) == {"guarded"} for v in outputs)


def test_seal_binds_cold_packet_commit_options_and_contents(tmp_path):
    repo = init_git_repo(tmp_path / "src", files={"api.py": "def f():\n    return 0\n"})
    args = [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD", "--budget", "0"]
    seal = tmp_path / "review.json"
    cold = json.loads(subprocess.check_output(args))
    key = review_packet.packet_id(cold["packet"])
    assert json.loads(subprocess.check_output([*args, "--seal", seal, "--expect-id", key])) == cold
    assert json.loads(subprocess.check_output([*args, "--seal", seal])) == cold
    assert subprocess.run([*args, "--seal", seal, "--budget", "1"], capture_output=True).returncode
    assert subprocess.run([*args, "--expect-id", "old"], capture_output=True).returncode
    saved = json.loads(seal.read_bytes())
    saved["envelope"]["packet"]["options"].append({})
    seal.write_text(json.dumps(saved))
    assert subprocess.run([*args, "--seal", seal], capture_output=True).returncode


def test_forward_only_caller_observes_class_replacement_and_a_working_control():
    from lib.boundary_probe import generated_name_collision

    def make_name(value):
        """Convert a function name to a class name."""
        return "".join(s.capitalize() for s in value.split("_"))

    (row,) = generated_name_collision(make_name, ["parse_item"], 3)
    assert row["status"] == "relation" and row["relation_kind"] == "caller"
    assert "lookup returned source names ['parse__item', 'parse__item', 'parse_itemx']" in row["observed"]

    def preserving(value):
        """Convert a function name to a class name."""
        return value.capitalize()

    assert generated_name_collision(preserving, ["parse_item"], 3) == []
    assert generated_name_collision(str.upper, ["parse_item"], 3) == []


def test_public_algebraic_checks_depend_on_the_operation_and_input():
    from lib.boundary_probe import algebraic_control

    poly = "evaluate a polynomial using coefficients, for example x^2 + 1 >>> coefficients = [1, 0, 1]"
    assert algebraic_control(poly, [[3, 4], 1], 7)[1]
    assert not algebraic_control(poly, [[3, 4], 1], 8)[1]
    assert algebraic_control(poly, [[3, 4], 0], 3) is None
    assert algebraic_control("evaluate a polynomial in a different basis", [[3, 4], 1], 7) is None
    derivative = "first derivative of a polynomial; coefficients of x^2 + 1 >>> coefficients = [1, 0, 1]"
    assert algebraic_control(derivative, [[9]], [0])[1] and algebraic_control(derivative, [[9]], [])[1]
    repeat = "returns the sequence elements *n* times"
    assert algebraic_control(repeat, [[], 4], [9]) == ("repeating an empty sequence yields no elements", False)


def test_packet_keeps_earlier_observations_when_a_later_example_exceeds_the_timeout(tmp_path):
    """A slow later doctest must not discard a module's earlier finished observations.

    Real `review packet` discovery on synthetic stdlib-style docstrings: one module
    with a fast documented example and a slow later example class, plus a good
    control module. The packet keeps the fast module's validated observation and
    records the timeout as a coverage gap; the control stays intact. Requires
    nested user namespaces and the system pytest (skipped otherwise).
    """
    repo = init_git_repo(
        tmp_path / "stream",
        files={
            "ledger.py": (
                "def aaa_fee(x):\n"
                '    """\n    >>> aaa_fee(0)\n    1\n    """\n'
                "    return 1\n\n"
                "def zzz_tail(x):\n"
                '    """\n    >>> zzz_tail(0)\n    0\n    """\n'
                "    import time\n"
                "    time.sleep(30)\n"
                "    return x\n"
            ),
            "control.py": 'def rate(x, scale=2):\n    """Double x, ignoring scale.\n\n    >>> rate(2)\n    4\n    """\n    return x * 2\n',
        },
    )
    r = subprocess.run(
        [
            sys.executable,
            LCB_ENTRYPOINT,
            "--repo",
            repo,
            "review",
            "packet",
            "--ref",
            "HEAD",
            "--budget",
            "4",
            "--timeout",
            "6",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(r.stdout)
    packet = report["packet"]
    if packet["coverage"].get("isolation_unavailable"):
        pytest.skip(
            "requires nested user namespaces; run natively at node "
            "tests/acceptance/phase5/test_u3_review_packet.py::"
            "test_packet_keeps_earlier_observations_when_a_later_example_exceeds_the_timeout"
        )
    gaps = report.get("probe_diagnostics", {})
    components = {o["component"] for o in packet["options"]}
    # The fast documented example is a fully validated, replayed row.
    assert "ledger.py::aaa_fee" in components
    assert "control.py::rate" in components
    # The interruption stays visible as a mechanical limit, never silently complete.
    assert gaps.get("timeout", 0) >= 1
    # The slow example class itself is not credited as an observation.
    assert "ledger.py::zzz_tail" not in components
