"""Accept the approved tree, then independently replay it with the fixed observer."""

import hashlib
import json
import subprocess

import jsonschema
import pytest
from p9_helpers import (
    BASE,
    CATALOG,
    MATH,
    at_last_observation,
    commit,
    fixture_spec,
    git,
    invoke,
    new_repo,
    owner_context,
    packed_installation,
    read_only,
)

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
            intermediate = p9_owner.cli(repo, "check", rc=3)
            assert intermediate["status"] == "red"
            assert {r["id"] for r in intermediate["checks"] if not r["passed"]} == {spec["claims"][1]["id"]}
            assert any(not step["passed"] for step in intermediate["checks"][1]["positive"])
    with read_only(p9_owner.authority):
        receipt = p9_owner.cli(repo, "accept")
    assert receipt["authority_writable"] is False and receipt["installation_writable"] is True
    jsonschema.validate(receipt, json.loads((p9_owner.install / "schemas/release_receipt.schema.json").read_text()))
    assert receipt["status"] == "accepted" and receipt["inputs"]["spec_id"] == digest
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert receipt["artifact"] == {"commit": sha, "tree": tree} and receipt["route"] == "project"
    assert receipt["replay"] == ["project", "accept", "--spec", str(p9_owner.path), "--ref", sha]
    observed = p9_owner.cli(repo, "check", "--ref", sha)["checks"]
    for claim, row in zip(spec["claims"], observed, strict=True):
        def digest_of(value):
            data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            return hashlib.sha256(data.encode("utf-8")).hexdigest()
        entry = receipt["results"][claim["id"]]
        assert entry["requirement_sha256"] == digest_of(claim) and entry["evidence_sha256"] == digest_of(row)
    assert set(receipt["results"]) == {row["id"] for row in spec["claims"]}
    assert all(r["outcome"] == "passed" for r in receipt["results"].values())
    assert {"observer.py", "project_spec.schema.json", "project_cli.py"} <= receipt["checker_files"].keys()
    observer = p9_owner.install / "profiles/cli-json-v1/observer.py"
    assert receipt["checker_files"]["observer.py"] == hashlib.sha256(observer.read_bytes()).hexdigest()
    path.write_text(json.dumps(receipt))
    (repo / "app.py").write_text("raise SystemExit(1)\n")
    replay = p9_owner.cli(repo, "accept", "--ref", receipt["artifact"]["commit"], "--receipt", path)
    assert replay["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}
    assert replay["results"] == receipt["results"]
    commit(repo, "Behavior changed")
    changed = p9_owner.cli(repo, "accept", "--receipt", path, rc=3)
    assert changed["status"] == "partial" and "artifact" in changed["receipt_comparison"]["changed_inputs"]
    assert changed["receipt_comparison"]["changed_results"]
    assert "behavior_mismatch" in changed["problems"]


@pytest.mark.parametrize("protected", ["project/contract.json", ".lcb-policy.json", "tests/test_wave_first.py", "mode", "delete"])
def test_release_binds_protected_inputs_even_with_working_cli(p9_owner, tmp_path, protected):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "app"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    kind = protected
    protected = "project/contract.json" if kind in ("mode", "delete") else protected
    path = repo / protected
    if kind == "mode":
        path.chmod(0o755)
    elif kind == "delete":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + b"\n")
    marker = tmp_path / "observer-ran"
    observer = p9_owner.install / "profiles/cli-json-v1/observer.py"
    with observer.open("a") as stream:
        stream.write(f"\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
    p9_owner.pin()
    commit(p9_owner.authority, "Provision observer with call counter")
    commit(repo)
    out = p9_owner.cli(repo, "accept", rc=3)
    assert out["status"] == "partial" and f"protected_input_changed:{protected}" in out["problems"]
    assert not marker.exists()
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
        report = p9_owner.cli(repo, "accept", rc=5)
        assert "missing_checker:observer.py" in report["problems"]
    else:
        observer.write_bytes(observer.read_bytes() + b"\n# Fixture release of the installed checker.\n")
        first = p9_owner.cli(repo, "accept", rc=5)
        assert "observer_pin_mismatch" in first["problems"] and first["results"] == {}
        p9_owner.pin()
        commit(p9_owner.authority, "Owner provisions a revised checker")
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


@pytest.mark.parametrize("kind", ["unsigned", "deleted", "withdrawn"])
def test_current_installation_approval_is_required(p9_owner, tmp_path, kind):
    repo = new_repo(tmp_path / "candidate")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    spec = fixture_spec()
    if kind == "unsigned":
        p9_owner.write(spec)
    else:
        p9_owner.sign(spec)
        p9_owner.withdraw(kind)
    assert p9_owner.cli(repo, 'accept', rc=3)["code"] == "approval_invalid"

def test_approval_identity_survives_only_same_key_and_document(p9_owner, tmp_path):
    spec = fixture_spec()
    p9_owner.sign(spec)
    repo = tmp_path / "candidate"
    first = p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    branch = git(repo, "symbolic-ref", "HEAD").stdout.strip()
    (repo / "app.py").write_text(MATH)
    sha = commit(repo)
    previous = tmp_path / "receipt.json"
    receipt = p9_owner.cli(repo, "accept")
    previous.write_text(json.dumps(receipt))
    # Rotate the tag evidence deterministically by signing at a fresh provisioning commit.
    key = tmp_path / "alternate"
    subprocess.run(["ssh-keygen", "-qt", "ed25519", "-N", "", "-f", key], check=True)
    policy = p9_owner.authority / ".lcb-policy.json"
    data = json.loads(policy.read_bytes())
    data["approvers"].append("second " + key.with_suffix(".pub").read_text().strip())
    policy.write_text(json.dumps(data))
    commit(p9_owner.authority)
    p9_owner.sign(spec)
    replay = p9_owner.cli(repo, "accept", "--receipt", previous)
    assert replay["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}
    assert replay["approval_evidence"]["tag_object"] != receipt["approval_evidence"]["tag_object"]
    git(repo, "checkout", "-q", "-B", "baseline", first["commit"])
    assert p9_owner.cli(repo, "init", rc=3)["commit"] == first["commit"]
    p9_owner.sign(spec, key)
    assert p9_owner.cli(repo, "init", rc=3)["code"] == "project_not_empty"
    git(repo, "checkout", "-q", branch.removeprefix("refs/heads/"))
    changed = p9_owner.cli(repo, "accept", "--ref", sha, "--receipt", previous, rc=3)
    assert "inputs" in changed["receipt_comparison"]["changed_inputs"]
    assert "protected_input_changed:project/contract.json" in changed["problems"]


def test_private_base_must_still_be_the_initial_root(p9_owner, tmp_path):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    sha = commit(repo)
    git(repo, "update-ref", BASE, sha)
    assert "unrelated_project_base" in p9_owner.cli(repo, "accept", rc=3)["problems"]


@pytest.mark.parametrize("ref,problem", [("HEAD", "ref_moved"), (BASE, "project_base_moved")])
def test_ref_is_rechecked_at_publication(p9_owner, tmp_path, ref, problem):
    spec = fixture_spec()
    p9_owner.sign(spec)
    repo = tmp_path / "candidate"
    base = p9_owner.cli(repo, "init", rc=3)["commit"]
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    sha = commit(repo)

    def publish():
        old, new = (sha, base) if ref == "HEAD" else (base, sha)
        git(repo, "update-ref", ref, new, old)

    rc, report = at_last_observation(p9_owner, repo, "accept", spec, publish)
    assert rc == 3 and report["status"] == "partial" and report["problems"] == [problem]
    assert report["artifact"]["commit"] == sha and report["inputs"]["base"] == base
    assert report["observation"]["status"] == "green"


def test_infrastructure_failure_propagates_through_accept(p9_owner, tmp_path):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text("import time; time.sleep(30)")
    commit(repo)
    report = p9_owner.cli(repo, "accept", rc=5)
    assert report["status"] == "partial" and report["results"] == {} and "timeout" in report["problems"]

def test_first_accept_already_requires_owner_checker_pin(p9_owner, tmp_path):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    path = p9_owner.install / "profiles/cli-json-v1/observer.py"
    path.write_bytes(path.read_bytes() + b"\n")
    out = p9_owner.cli(repo, "accept", rc=5)
    assert out["status"] == "partial" and out["results"] == {} and "observer_pin_mismatch" in out["problems"]

@pytest.mark.parametrize("observer,reason", [
    ("def observe(*args): raise KeyError('sample')", "invalid_observation"),
    ("raise SystemExit(0)", "observer_unavailable"),
    ("def observe(*args): raise SystemExit(0)", "invalid_observation"),
])
def test_observer_exception_yields_partial_receipt(p9_owner, tmp_path, observer, reason):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    assert p9_owner.cli(repo, "accept")["status"] == "accepted"
    (p9_owner.install / "profiles/cli-json-v1/observer.py").write_text(observer)
    p9_owner.pin()
    commit(p9_owner.authority)
    report = p9_owner.cli(repo, "accept", rc=5)
    assert report["status"] == "partial" and report["results"] == {}
    assert set(report["problems"]) == {reason, "incomplete_oracle"}
    assert report["observation"] == {"status": "infrastructure_error", "reason": reason, "checks": []}
    schema = json.loads((p9_owner.install / "schemas/release_receipt.schema.json").read_text())
    jsonschema.validate(report, schema)


@pytest.mark.parametrize("case,problem", [
    ("tampered_seed", "observer_pin_mismatch"),
    ("missing_observer", "missing_checker:observer.py"),
    ("missing_seed", "missing_checker:project_seed.py"),
])
def test_accept_checks_pins_before_comparing_protected_inputs(p9_owner, tmp_path, case, problem):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    contract = repo / "project/contract.json"
    contract.write_bytes(contract.read_bytes() + b"\n")
    commit(repo)
    clean = p9_owner.cli(repo, "accept", rc=3)
    assert clean["status"] == "partial" and "protected_input_changed:project/contract.json" in clean["problems"]
    marker = tmp_path / "seed-ran"
    if case == "tampered_seed":
        seed_mod = p9_owner.install / "scripts/lib/project_seed.py"
        with seed_mod.open("a") as stream:
            stream.write(f"\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
    elif case == "missing_observer":
        (p9_owner.install / "profiles/cli-json-v1/observer.py").unlink()
    else:
        (p9_owner.install / "scripts/lib/project_seed.py").unlink()
    report = p9_owner.cli(repo, "accept", rc=5)
    assert report["status"] == "partial" and report["results"] == {}
    assert set(report["problems"]) == {problem, "incomplete_oracle"}
    assert not marker.exists()
    schema = json.loads((p9_owner.install / "schemas/release_receipt.schema.json").read_text())
    jsonschema.validate(report, schema)


def test_deterministic_seed_and_receipt_byte_limit(p9_owner, tmp_path):
    p9_owner.sign(fixture_spec())
    repo = tmp_path / "candidate"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    assert p9_owner.cli(repo, "accept", "--seed", "0", rc=2)["code"] == "invalid_project_seed"
    receipt = tmp_path / "receipt.json"
    receipt.write_bytes(json.dumps(p9_owner.cli(repo, "accept")).encode().ljust(1 << 20, b" "))
    replay = p9_owner.cli(repo, "accept", "--receipt", receipt)
    assert replay["status"] == "accepted" and replay["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}
    with receipt.open("ab") as stream:
        stream.write(b" ")
    assert p9_owner.cli(repo, "accept", "--receipt", receipt, rc=2)["code"] == "invalid_release_receipt"
