"""The owner signs the exact bytes of an agent draft in an installation-local authority."""

import copy
import json
import os
import shutil
import subprocess
import tempfile

import pytest
from p9_helpers import Owner, fixture_spec, git, new_repo, owner_context, packed_installation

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
    assert approved["tag"] == spec["approval_tag"] and approved["id"] == digest
    assert approved["tag_object"] == git(p9_owner.authority, "rev-parse", "refs/tags/owner/cli").stdout.strip()
    fingerprint = subprocess.check_output(["ssh-keygen", "-lf", str(p9_owner.key) + ".pub"], text=True).split()[1]
    assert approved["signer_fingerprint"] == fingerprint
    assert request["profile"] == spec["profile"] and p9_owner.cli(p9_owner.authority, "spec-check")["approval"] is None
    assert request["authority_writable"] is True and request["installation_writable"] is True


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
    """Record the owner withholding a signature. Semantic sufficiency requires that human decision."""
    s = fixture_spec()
    row = s["claims"][1]
    row["positive"][0].update(argv=["product", "2", "4"], value=8)
    p9_owner.write(s)
    assert p9_owner.cli(p9_owner.authority, "spec-check")["approval"] is None
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


@pytest.mark.parametrize("limit", ["bytes", "source", "quote", "claims", "waves", "steps", "argc", "argument",
                                   "tag", "id", "stem", "exit", "depth", "integer", "assumption", "decision"])
def test_last_valid_value_and_first_invalid_value(p9_owner, limit):
    for over in (0, 1):
        s = fixture_spec()
        row = s["claims"][0]
        pos = row["positive"][0]
        if limit == "bytes":
            p9_owner.write(s)
            p9_owner.path.write_bytes(p9_owner.path.read_bytes().ljust(65536 + over, b" "))
        elif limit == "source":
            s["source"] = s["source"].ljust(4096 + over)
        elif limit == "quote":
            s["claims"] = [row]
            s["waves"] = [s["waves"][1]]
            s["source"] = row["quote"] = "X" * (4096 + over)
        elif limit in ("claims", "waves"):
            n = (24 if limit == "claims" else 12) + over
            for i in range(2, n):
                extra = dict(copy.deepcopy(row), id="c" + str(i))
                if limit == "waves":
                    extra["wave"] = "w" + str(i)
                    s["waves"].append(dict(s["waves"][1], id=extra["wave"]))
                s["claims"].append(extra)
        elif limit == "steps":
            row["positive"] *= 12 + over
        elif limit == "argc":
            pos["argv"] = ["x"] * (16 + over)
        elif limit == "argument":
            pos["argv"] = ["x" * (256 + over)]
        elif limit == "tag":
            s["approval_tag"] = "x" * (96 + over)
        elif limit == "id":
            row["id"] = "a" * (32 + over)
        elif limit == "stem":
            s["entrypoint"] = "a" * (48 + over) + ".py"
            s["waves"][0]["paths"] = [s["entrypoint"]]
        elif limit == "exit":
            row["counterexample"][0]["exit"] = 125 + over
        elif limit == "depth":
            value = 0
            for _ in range(59 + over):  # five enclosing containers from the document to the step
                value = [value]
            pos["value"] = value
        elif limit == "integer":
            pos["value"] = (1 << 63) - 1 + over
        elif limit == "assumption":
            s["assumptions"] = ["x" * (4096 + over)]
        else:
            s["decisions"][0]["answer"] = "x" * (4096 + over)
        if limit != "bytes":
            p9_owner.write(s)
        out = p9_owner.cli(p9_owner.authority, "spec-check", rc=2 if over else 0)
        assert (out.get("code"), "approval_request" in out) == (("invalid_project_spec", False) if over else (None, True))


@pytest.mark.parametrize("bad", ["bad_id", "no_paths", "entry_dir", "entry_absent", "empty_value", "positive_exit",
                                 "tag_dots", "tag_lock", "nested_duplicate", "nested_unknown", "nonfinite",
                                 "overflow_float", "blank_quote", "empty_assumption", "argv_nul", "source_nul",
                                 "exit_decimal", "negative_exit", "low_integer", "surrogate", "bom"])
def test_grammar_rejects_invalid_values_before_request(p9_owner, bad):
    s = fixture_spec()
    row = s["claims"][0]
    step = row["positive"][0]
    if bad == "bad_id":
        row["id"] = "A-x"
    elif bad == "no_paths":
        s["waves"][0]["paths"] = []
    elif bad.startswith("entry"):
        s["entrypoint"] = "sub/app.py" if bad == "entry_dir" else "missing.py"
    elif bad == "empty_value":
        step["expect"] = "empty"
    elif bad == "positive_exit":
        step["exit"] = 1
    elif bad.startswith("tag_"):
        s["approval_tag"] = "a..b" if bad == "tag_dots" else "x.lock"
    elif bad == "nested_unknown":
        step["extra"] = 0
    elif bad == "blank_quote":
        row["quote"] = " "
    elif bad == "empty_assumption":
        s["assumptions"] = [""]
    elif bad == "argv_nul":
        step["argv"] = ["a\0b"]
    elif bad == "source_nul":
        s["source"] += "\0"
    elif bad in ("exit_decimal", "negative_exit"):
        step["exit"] = 0.0 if bad == "exit_decimal" else -1
    elif bad == "low_integer":
        step["value"] = -(1 << 63) - 1
    raw = json.dumps(s).encode()
    if bad == "nested_duplicate":
        raw = raw.replace(b'"exit":', b'"exit": 0, "exit":', 1)
    if bad in ("nonfinite", "overflow_float", "surrogate"):
        token = {"nonfinite": b"NaN", "overflow_float": b"1e400", "surrogate": b'"\\ud800"'}[bad]
        raw = raw.replace(b'"value": 1', b'"value": ' + token, 1)
    if bad == "bom":
        raw = b"\xef\xbb\xbf" + raw
    p9_owner.path.write_bytes(raw)
    assert p9_owner.cli(p9_owner.authority, "spec-check", rc=2)["code"] == "invalid_project_spec"


@pytest.mark.parametrize("layout", ["target_only", "absent", "directory_link", "gitfile", "refs", "refs/tags",
                                    "packed-refs", "objects", "unsafe", "reftable"])
def test_only_fixed_regular_authority_storage_is_eligible(p9_owner, p9_packed, tmp_path, layout):
    spec = fixture_spec()
    p9_owner.sign(spec)
    target = new_repo(tmp_path / "target")
    authority = p9_owner.authority
    admin = authority / ".git"
    expected = "approval_invalid"
    if layout == "target_only":
        # Two real owners authorize the same bytes in independently provisioned installations.
        other = tmp_path / "independent"
        other.mkdir()
        local = Owner(other, p9_packed)
        local.sign(spec)
        target = local.authority
        p9_owner.withdraw("deleted")
    elif layout in ("absent", "directory_link"):
        saved = authority.rename(tmp_path / "saved")
        if layout == "directory_link":
            authority.symlink_to(saved, target_is_directory=True)
    elif layout == "gitfile":
        saved = admin.rename(tmp_path / "saved")
        admin.write_text(f"gitdir: {saved}\n")
    elif layout == "unsafe":
        (admin / "config").write_text("[invalid\n")
        expected = "unsafe_git_config"
    elif layout == "reftable":
        shutil.rmtree(authority)
        subprocess.run(["git", "init", "-q", "--ref-format=reftable", str(authority)], check=True)
        expected = "unsupported_ref_storage"
    else:
        original = admin / layout
        if not original.exists():
            original.touch()
        saved = original.rename(tmp_path / "storage")
        original.symlink_to(saved)
    assert p9_owner.cli(target, "spec-check", "--require-approval", rc=3)["code"] == expected


def test_uncommitted_grant_has_no_effect(p9_owner):
    p9_owner.sign(fixture_spec())
    policy = p9_owner.authority / ".lcb-policy.json"
    grant = policy.read_bytes()
    p9_owner.withdraw("withdrawn")
    policy.write_bytes(grant)
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


@pytest.mark.parametrize("place", ["authority", "target", "global"])
def test_approval_key_must_be_distinct_from_visible_commit_key(p9_owner, tmp_path, place):
    p9_owner.sign(fixture_spec())
    target = new_repo(tmp_path / "target")
    args = ["config", "user.signingkey", str(p9_owner.key) + ".pub"]
    if place == "global":
        config = tmp_path / "global"
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("GIT_CONFIG_GLOBAL", str(config))
            git(target, "config", "--global", *args[1:])
            assert p9_owner.cli(target, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"
    else:
        git(target if place == "target" else p9_owner.authority, *args)
        assert p9_owner.cli(target, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


def test_only_an_agent_holding_an_approver_key_causes_refusal(p9_owner, monkeypatch):
    p9_owner.sign(fixture_spec())
    # Keep the socket short even when pytest is using a deeply nested basetemp.
    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
        sock = os.path.join(tmp, "s")
        with subprocess.Popen(["ssh-agent", "-D", "-a", sock], stdout=subprocess.PIPE, text=True) as agent:
            try:
                agent.stdout.readline()
                monkeypatch.setenv("SSH_AUTH_SOCK", sock)
                assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval")["approval"]
                subprocess.run(["ssh-add", str(p9_owner.key)], check=True, capture_output=True)
                assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"
            finally:
                agent.terminate()

def test_exact_bytes_and_first_signature_message_line(p9_owner):
    import hashlib

    s = fixture_spec()
    p9_owner.write(s)
    raw = p9_owner.path.read_bytes().replace(b"\n", b"\r\n")
    p9_owner.path.write_bytes(raw)
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + raw).hexdigest()
    assert p9_owner.cli(p9_owner.authority, "spec-check")["approval_request"]["id"] == digest
    git(p9_owner.authority, "-c", "gpg.format=ssh", "-c", "user.signingkey=" + str(p9_owner.key),
        "tag", "-s", "--cleanup=verbatim", "-m", " lcb-approve " + digest, s["approval_tag"])
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


def test_read_only_installation_and_authority_are_reported(p9_owner, tmp_path):
    target = new_repo(tmp_path / "target")
    p9_owner.sign(fixture_spec())
    paths = [*p9_owner.install.rglob("*"), p9_owner.install]
    modes = {p: p.stat().st_mode & 0o777 for p in paths if not p.is_symlink()}
    try:
        for path, mode in modes.items():
            path.chmod(mode & ~0o222)
        result = p9_owner.cli(target, "spec-check", "--require-approval")
        assert result["authority_writable"] is False and result["installation_writable"] is False
    finally:
        for path, mode in modes.items():
            path.chmod(mode)

def test_smallest_document_fields_and_signed_integer_minimum(p9_owner):
    s = fixture_spec()
    s.update(source="Q", entrypoint="a.py", approval_tag="x", assumptions=[], decisions=[])
    s["waves"] = [{"id": "z", "paths": ["a.py"], "depends_on": []}]
    claim = s["claims"][0]
    claim.update(id="c", wave="z", quote="Q")
    claim["positive"][0].update(argv=[], value=-(1 << 63))
    s["claims"] = [claim]
    p9_owner.write(s)
    assert p9_owner.cli(p9_owner.authority, "spec-check")["profile"] == "cli-json-v1"
