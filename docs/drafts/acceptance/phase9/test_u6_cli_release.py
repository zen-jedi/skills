"""Accept the approved tree, then independently replay it with the fixed observer."""

import json

import jsonschema
import pytest
from p9_helpers import BASE, CATALOG, MATH, commit, fixture_spec, git, invoke, owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("domain", ["math", "catalog"])
def test_empty_to_release_and_replay(p9_owner, tmp_path, domain):
    spec = fixture_spec(domain)
    digest = p9_owner.sign(spec)
    repo = tmp_path / "app"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    plan = p9_owner.cli(repo, "slice")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    invoke(p9_owner.bin, repo, "run", "start", "--plan", path)
    program = MATH if domain == "math" else CATALOG
    first = program.replace("int(a) * int(b)", "0") if domain == "math" else program.replace("sorted(tags)", "tags")
    for task, text in zip(plan["tasks"], (first, program), strict=True):
        claim = invoke(p9_owner.bin, repo, "run", "resume", "--worker", "developer")["run"]["claim"]
        (repo / "app.py").write_text(text)
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Wave", "-m", "LCB-Wave: " + claim["token"])
        invoke(p9_owner.bin, repo, "verify", "--", *task["verify"])
        result = invoke(p9_owner.bin, repo, "run", "resume", "--token", claim["token"])
        assert result["event"] == "integrated"
        if task["id"] == "first":
            assert p9_owner.cli(repo, "check", rc=3)["status"] == "red"
    receipt = p9_owner.cli(repo, "accept")
    jsonschema.validate(receipt, json.loads((p9_owner.install / "schemas/release_receipt.schema.json").read_text()))
    assert receipt["status"] == "accepted" and receipt["inputs"]["spec_id"] == digest
    assert set(receipt["results"]) == {row["id"] for row in spec["claims"]}
    assert all(r["outcome"] == "passed" for r in receipt["results"].values())
    assert {"observer.py", "project_spec.schema.json", "project_cli.py"} <= receipt["checker_files"].keys()
    path.write_text(json.dumps(receipt))
    (repo / "app.py").write_text("raise SystemExit(1)\n")
    replay = p9_owner.cli(repo, "accept", "--ref", receipt["artifact"]["commit"], "--receipt", path)
    assert replay["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}
    assert replay["results"] == receipt["results"]
    commit(repo, "Behavior changed")
    changed = p9_owner.cli(repo, "accept", "--receipt", path, rc=3)
    assert changed["status"] == "partial" and "artifact" in changed["receipt_comparison"]["changed_inputs"]
    assert changed["receipt_comparison"]["changed_results"]


@pytest.mark.parametrize("protected", ["project/contract.json", ".lcb-policy.json", "tests/test_wave_first.py"])
def test_release_binds_protected_inputs_even_with_working_cli(p9_owner, tmp_path, protected):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "app"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    path = repo / protected
    path.write_bytes(path.read_bytes() + b"\n")
    commit(repo)
    out = p9_owner.cli(repo, "accept", rc=3)
    assert out["status"] == "partial" and f"protected_input_changed:{protected}" in out["problems"]
    assert out["inputs"]["base"] == git(repo, "rev-parse", BASE).stdout.strip()


@pytest.mark.parametrize("case", ["unrelated", "missing_checker", "changed_checker"])
def test_release_requires_ancestry_and_the_installed_checker(p9_owner, tmp_path, case):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "app"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    previous = tmp_path / "previous.json"
    previous.write_text(json.dumps(p9_owner.cli(repo, "accept")))
    observer = p9_owner.install / "profiles/cli-json-v1/observer.py"
    if case == "unrelated":
        orphan = git(repo, "commit-tree", "HEAD^{tree}", "-m", "Independent root").stdout.strip()
        report = p9_owner.cli(repo, "accept", "--ref", orphan, rc=3)
        assert "unrelated_project_base" in report["problems"]
    elif case == "missing_checker":
        observer.unlink()
        report = p9_owner.cli(repo, "accept", rc=3)
        assert "missing_checker:observer.py" in report["problems"]
    else:
        observer.write_bytes(observer.read_bytes() + b"\n# Fixture release of the installed checker.\n")
        report = p9_owner.cli(repo, "accept", "--receipt", previous, rc=3)
        assert {"checker_files", "checker_sha256"} <= set(report["receipt_comparison"]["changed_inputs"])
    assert report["status"] == "partial"


def test_external_signed_replacement_does_not_change_the_base(p9_owner, tmp_path):
    spec = fixture_spec()
    p9_owner.sign(spec)
    target = tmp_path / "project"
    p9_owner.cli(target, "init", rc=3)
    spec["assumptions"].append("Revised environment")
    p9_owner.sign(spec)
    report = p9_owner.cli(target, "accept", rc=3)
    assert report["status"] == "partial" and "protected_input_changed:project/contract.json" in report["problems"]
