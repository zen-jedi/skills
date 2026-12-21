"""Public examples are cues before signing and observations only after signing."""

import copy
import hashlib
import sys

import pytest

from conftest import REPO_ROOT
from lib import alignment, project_spec

sys.path.insert(0, str(REPO_ROOT / "tests/acceptance/phase9"))
import p9_helpers as fixtures
from p9_helpers import owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


def test_conflict_is_advisory_and_does_not_change_approval_or_packet(p9_owner, tmp_path):
    spec = fixtures.fixture_spec()
    second = spec["claims"][1]
    second["positive"] = [fixtures.step(["sum", "-3", "4"], 2)]
    p9_owner.write(spec)
    before = p9_owner.path.read_bytes()
    request = p9_owner.cli(p9_owner.authority, "spec-check")
    packet = p9_owner.cli(p9_owner.authority, "align-pack")
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + before).hexdigest()
    assert request["approval"] is None and request["approval_request"]["id"] == packet["spec_id"] == digest
    cues = request["advisory_prompts"]
    (conflict,) = [c for c in cues if c["kind"] == "conflicting_examples"]
    assert conflict["claim_id"] == "product"
    assert "sum" in conflict["prompt"] and "positive" in conflict["prompt"]
    assert all(c in packet["advisory_prompts"] for c in cues)
    assert p9_owner.path.read_bytes() == before
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"
    core = alignment._packet_core(spec, digest, None)
    assert packet["packet_id"] == alignment._domain_digest(b"lcb-alignment-packet-v1", core)


def test_compare_matching_histories_only_and_preserve_json_types():
    spec = fixtures.fixture_spec("catalog")
    left, right = spec["claims"]
    right["positive"] = copy.deepcopy(left["positive"])
    step = right["positive"][-1]
    for value, conflict in ((["z"], False), (["a"], True)):
        step["value"] = value
        assert any(c["kind"] == "conflicting_examples" for c in project_spec.example_prompts(spec)) is conflict
    right["positive"][0]["argv"][-1] = "a"
    assert not any(c["kind"] == "conflicting_examples" for c in project_spec.example_prompts(spec))
    right["positive"] = copy.deepcopy(left["positive"])
    left["positive"][-1]["value"] = {"items": [1]}
    right["positive"][-1]["value"] = {"items": [True]}
    assert any(c["kind"] == "conflicting_examples" for c in project_spec.example_prompts(spec))


def test_distinct_successful_answer_removes_the_constant_cue():
    spec = fixtures.fixture_spec()

    def narrow():
        return [c["claim_id"] for c in project_spec.example_prompts(spec) if c["kind"] == "single_result"]

    assert narrow() == ["product"]
    spec["claims"][1]["positive"].append(fixtures.step(["product", "3", "4"], 12))
    assert narrow() == []
    # A constant by design is still valid. Advisory wording is outside the signed bytes.
    spec["claims"][1]["positive"][1]["value"] = -12
    assert project_spec.validate(spec) and narrow() == ["product"]


def _graph():
    spec = fixtures.fixture_spec()
    spec["waves"][1]["paths"] = ["sum.py"]
    spec["waves"].append({"id": "unrelated", "paths": ["side.py"], "depends_on": []})
    spec["claims"].append(dict(copy.deepcopy(spec["claims"][0]), id="side", wave="unrelated"))
    return spec


def test_changed_code_with_unchanged_text_replays_only_affected_cases(p9_owner, tmp_path):
    spec = _graph()
    repo = fixtures.new_repo(tmp_path / "app")
    source = repo / "app.py"
    source.write_text(fixtures.MATH)
    base = fixtures.commit(repo)
    p9_owner.write(spec)
    args = ("observe-changes", "--base-ref", base)
    assert p9_owner.cli(repo, *args, rc=3)["code"] == "approval_invalid"
    digest = p9_owner.sign(spec)
    no_change = p9_owner.cli(repo, *args)
    assert no_change["outcome"] == "no_affected_claims" and no_change["checks"] == []
    for expr, matched in (("-int(a) * int(b)", False), ("int(b) * int(a)", True)):
        source.write_text(fixtures.MATH.replace("int(a) * int(b)", expr))
        tip = fixtures.commit(repo)
        source.write_text("raise Exception('dirty working tree')\n")
        report = p9_owner.cli(repo, *args, "--ref", tip)
        assert report["commit"] == tip and report["base_commit"] == base and report["spec_id"] == digest
        assert report["informational_only"] and not report["reuse_permitted"]
        assert report["outcome"] == ("matched" if matched else "mismatch")
        assert report["changed_paths"] == ["app.py"] and report["affected_waves"] == ["second"]
        (row,) = report["checks"]
        assert row["id"] == "product" and row["passed"] is matched
        assert row["positive"][0]["observed"]["value"] == (-12 if matched else 12)
        assert row["counterexample"][0]["passed"] is True
        assert len(p9_owner.cli(repo, "check", "--ref", tip, rc=0 if matched else 3)["checks"]) == 3
    p9_owner.withdraw("deleted")
    assert p9_owner.cli(repo, *args, rc=3)["code"] == "approval_invalid"


def test_changed_signed_requirement_replayed_even_without_code_change(p9_owner, tmp_path):
    spec = _graph()
    repo = fixtures.new_repo(tmp_path / "app")
    (repo / "app.py").write_text(fixtures.MATH)
    base = fixtures.commit(repo)
    spec["claims"][0]["positive"][0]["value"] = 2
    p9_owner.sign(spec)
    previous = tmp_path / "old.json"
    previous.write_bytes(p9_owner.path.read_bytes())
    spec["claims"][0]["positive"][0]["value"] = 1
    p9_owner.sign(spec)
    report = p9_owner.cli(repo, "observe-changes", "--base-ref", base, "--previous-spec", previous)
    assert report["changed_paths"] == []
    assert report["outcome"] == "matched"
    assert {c["id"] for c in report["checks"]} == {"sum", "product"}
    assert report["affected_waves"] == ["first", "second"]


@pytest.mark.parametrize("operator", ["a+b", "b+a", "3", "abs(a)+abs(b)", "a+b if b else 1", "None"])
def test_one_visible_answer_is_not_a_general_oracle(p9_owner, tmp_path, operator):
    repo = fixtures.new_repo(tmp_path / "app")
    target = repo / "app.py"
    target.write_text("pass\n")
    base = fixtures.commit(repo)
    target.write_text("import sys,json\na,b=map(int,sys.argv[1:])\nprint(json.dumps(" + operator + "))\n")
    fixtures.commit(repo)
    spec = fixtures.fixture_spec()
    spec["claims"] = spec["claims"][:1]
    spec["waves"] = spec["waves"][1:]
    spec["claims"][0].update(
        positive=[fixtures.step(["1", "2"], 3)],
        counterexample=[fixtures.step(["0", "0"], 0), fixtures.step(["4", "1"], 5), fixtures.step(["-2", "3"], 1)],
    )
    p9_owner.sign(spec)
    report = p9_owner.cli(repo, "observe-changes", "--base-ref", base)
    (row,) = report["checks"]
    assert row["positive"][0]["passed"] is (operator != "None")
    assert len(row["counterexample"]) == 3
    assert row["passed"] is (operator in {"a+b", "b+a"})


def test_undeclared_path_and_renamed_input_cannot_manufacture_a_pass(p9_owner, tmp_path):
    repo = fixtures.new_repo(tmp_path / "app")
    (repo / "app.py").write_text(fixtures.MATH)
    target = repo / "sum.py"
    target.write_text("# declared\n")
    base = fixtures.commit(repo)
    p9_owner.sign(_graph())
    args = ("observe-changes", "--base-ref", base)
    (repo / "other.py").write_text("# undeclared\n")
    fixtures.commit(repo)
    report = p9_owner.cli(repo, *args)
    assert report["outcome"] == "no_affected_claims" and report["undeclared_path_count"] == 1
    assert not report["checks"] and report["affected_waves"] == []

    target.rename(repo / "renamed.py")
    fixtures.commit(repo)
    report = p9_owner.cli(repo, *args)
    assert report["changed_paths"] == ["sum.py"] and report["undeclared_path_count"] == 2
    assert {c["id"] for c in report["checks"]} == {"sum", "product"}
    assert report["outcome"] == "matched"
    (p9_owner.install / "profiles/cli-json-v1/observer.py").write_text("raise RuntimeError()\n")
    failed = p9_owner.cli(repo, *args, rc=5)
    assert failed["outcome"] == "infrastructure_error" and failed["reason"] == "observer_pin_mismatch"
    assert not failed["checks"]
