"""The owner signs the exact bytes of an agent draft in an installation-local authority."""

import json
import subprocess

import pytest
from p9_helpers import fixture_spec, git, owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("domain", ["catalog", "math"])
def test_unsigned_request_then_owner_signature(p9_owner, domain):
    spec = fixture_spec(domain)
    p9_owner.write(spec)
    request = p9_owner.cli(p9_owner.authority, "spec-check")
    assert request["approval"] is None
    digest = p9_owner.sign(spec)
    assert request["approval_request"] == {"id": digest, "message": "lcb-approve " + digest}
    approved = p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval")["approval"]
    assert approved == {"tag": spec["approval_tag"], "id": digest,
                        "tag_object": git(p9_owner.authority, "rev-parse", "refs/tags/owner/cli").stdout.strip()}


@pytest.mark.parametrize("change", ["absent", "whitespace", "new_content", "unlisted_key", "deleted_tag"])
def test_only_the_installed_owner_can_approve_current_bytes(p9_owner, tmp_path, change):
    spec = fixture_spec()
    if change == "unlisted_key":
        other = tmp_path / "other"
        subprocess.run(["ssh-keygen", "-qt", "ed25519", "-N", "", "-f", str(other)], check=True)
        p9_owner.sign(spec, other)
    elif change == "absent":
        p9_owner.write(spec)
    else:
        p9_owner.sign(spec)
        if change == "whitespace":
            p9_owner.path.write_bytes(p9_owner.path.read_bytes() + b" ")
        elif change == "new_content":
            spec["assumptions"] = ["Another assumption."]
            p9_owner.write(spec)
        else:
            git(p9_owner.authority, "tag", "-d", spec["approval_tag"])
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


@pytest.mark.parametrize("bad", ["quote", "ambiguous", "overlap", "id", "empty", "counter", "decision", "version",
                                 "profile", "too_many", "extra", "repeated_key"])
def test_invalid_drafts_do_not_get_signing_requests(p9_owner, bad):
    s = fixture_spec()
    row = s["claims"][0]
    if bad == "quote":
        row["quote"] = "missing"
    elif bad == "ambiguous":
        s["source"] += " " + row["quote"]
    elif bad == "overlap":
        s["source"] += " aaa"
        row["quote"] = "aa"
    elif bad == "id":
        row["id"] = s["claims"][1]["id"]
    elif bad == "empty":
        row["positive"] = []
    elif bad == "counter":
        row["counterexample"] = row["positive"]
    elif bad == "decision":
        s["decisions"][0]["answer"] = " "
    elif bad in {"version", "profile"}:
        s[bad] = "unknown"
    elif bad == "too_many":
        row["positive"][0]["argv"] = ["a"] * 17
    elif bad == "extra":
        s["approval_repository"] = "irrelevant"
    p9_owner.write(s)
    if bad == "repeated_key":
        p9_owner.path.write_text('{"source":"other",' + json.dumps(s)[1:])
    out = p9_owner.cli(p9_owner.authority, "spec-check", rc=2)
    assert out["code"] == "invalid_project_spec" and "approval_request" not in out


def test_approval_policy_comes_from_committed_installation(p9_owner):
    p9_owner.sign(fixture_spec())
    policy = p9_owner.authority / ".lcb-policy.json"
    data = json.loads(policy.read_text())
    data["approvers"] = []
    policy.write_text(json.dumps(data))
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval")["approval"]["tag"] == "owner/cli"
    git(p9_owner.authority, "add", ".lcb-policy.json")
    git(p9_owner.authority, "commit", "-qm", "Withdraw owner permission")
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


def test_narrowed_matrix_still_needs_owner_judgment(p9_owner):
    s = fixture_spec()
    row = s["claims"][1]
    row["positive"][0].update(argv=["product", "2", "4"], value=8)
    p9_owner.write(s)
    assert p9_owner.cli(p9_owner.authority, "spec-check")["approval"] is None
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"
