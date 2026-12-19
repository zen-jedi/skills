"""Spec impact is read-only information. It never grants approval or shrinks a verification run."""

import copy
import json

import pytest
from test_spec_versions import _spec

from conftest import git_run, init_git_repo


def contract():
    spec = _spec("2.0")
    for name, dependencies in (("side", []), ("second", ["core"]), ("last", ["second"])):
        spec["waves"].append({"id": name, "depends_on": dependencies, "paths": [name + ".py"]})
        spec["claims"].append(dict(copy.deepcopy(spec["claims"][0]), id=name, wave=name))
    return spec


@pytest.fixture
def compare(tmp_path, run_lcb):
    repo = init_git_repo(tmp_path / "repo")
    old_path, new_path = tmp_path / "old.json", tmp_path / "new.json"

    def invoke(old, new, rc=0):
        for path, data in ((old_path, old), (new_path, new)):
            path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        initial = [path.read_bytes() for path in (old_path, new_path)]
        result = run_lcb("--repo", str(repo), "project", "spec-diff", "--old", str(old_path), "--new", str(new_path))
        assert result.returncode == rc, result.stdout
        assert initial == [path.read_bytes() for path in (old_path, new_path)]
        assert not (repo / ".lcb").exists() and not git_run(repo, "status", "--porcelain").stdout
        data = json.loads(result.stdout)
        if rc == 0:
            assert data["informational_only"] is True and data["reuse_permitted"] is False
            assert {"verdict", "status", "approval", "approved", "ok"}.isdisjoint(data)
        return data

    return invoke


def test_changed_claim_propagates_only_downstream(compare):
    old = contract()
    new = copy.deepcopy(old)
    new["claims"][0]["positive"][0]["value"] = 7
    report = compare(old, new)
    assert report["claims"] == {"added": [], "removed": [], "changed": ["c"]}
    assert report["affected_waves"] == ["core", "last", "second"]
    assert report["affected_claims"] == ["c", "last", "second"]
    assert [check["wave"] for check in report["checks"]] == ["core", "second", "last"]
    assert report["checks"][0] == {
        "wave": "core", "claim_ids": ["c"],
        "verify": ["python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_wave_core.py"],
    }
    assert report["stale_evidence"] == ["approval", "alignment", "project_accept"]
    assert report == compare(old, new)


def test_old_and_new_owners_and_edges_are_both_considered(compare):
    old = contract()
    old["claims"].append(dict(old["claims"][0], id="move"))
    new = copy.deepcopy(old)
    new["claims"][-1]["wave"] = "side"
    assert compare(old, new)["affected_waves"] == ["core", "last", "second", "side"]
    new = copy.deepcopy(old)
    new["waves"][2]["depends_on"] = ["side"]
    report = compare(old, new)
    assert report["waves"]["changed"] == ["second"]
    assert report["affected_waves"] == ["last", "second"]


def test_removed_and_added_wave_checks_are_distinct(compare):
    old = contract()
    new = copy.deepcopy(old)
    new["waves"][1]["id"] = "added"
    new["claims"][1].update(id="added", wave="added")
    report = compare(old, new)
    assert report["waves"] == report["claims"] == {"added": ["added"], "removed": ["side"], "changed": []}
    assert report["affected_waves"] == ["added", "side"]
    assert [check["wave"] for check in report["checks"]] == ["added"]


@pytest.mark.parametrize("field,value", [("version", "2.1"), ("source", "q and more"), ("assumptions", ["test"])])
def test_unscoped_inputs_affect_every_wave(compare, field, value):
    old = contract()
    report = compare(old, {**old, field: value})
    assert report["changed_fields"] == [field]
    assert report["affected_waves"] == ["core", "last", "second", "side"]


def test_even_a_serialization_change_invalidates_spec_bound_records(compare):
    old = contract()
    same = compare(old, old)
    assert same["old_spec_id"] == same["new_spec_id"]
    assert same["stale_evidence"] == same["checks"] == []
    other = compare(old, json.dumps(old, indent=2).encode())
    assert other["old_spec_id"] != other["new_spec_id"]
    assert other["changed_fields"] == other["affected_claims"] == other["checks"] == []
    assert other["stale_evidence"] == ["approval", "alignment", "project_accept"]


def test_nested_json_boolean_is_not_a_number(compare):
    old = contract()
    old["claims"][0]["positive"][0]["value"] = {"items": [1]}
    new = copy.deepcopy(old)
    new["claims"][0]["positive"][0]["value"]["items"][0] = True
    assert compare(old, new)["claims"]["changed"] == ["c"]


@pytest.mark.parametrize("side", ["old", "new"])
@pytest.mark.parametrize("defect", ["empty", "malformed", "cycle", "duplicate", "unsupported"])
def test_invalid_side_produces_no_impact_report(compare, side, defect):
    bad = contract()
    if defect == "empty":
        bad = b""
    elif defect == "malformed":
        bad = b'{"version":"2.0","version":"2.1"}'
    elif defect == "cycle":
        bad["waves"][0]["depends_on"] = ["last"]
    elif defect == "duplicate":
        bad["claims"].append(bad["claims"][0])
    else:
        bad["version"] = "9.9"
    args = {side: bad, "new" if side == "old" else "old": contract()}
    result = compare(**args, rc=2)
    assert result["code"] == "invalid_project_spec" and "affected_waves" not in result
