"""The owner signs the exact bytes of an agent draft in an installation-local authority."""

import copy
import json
import os
import shutil
import subprocess
import tempfile

import pytest
from p9_helpers import Owner, commit, fixture_spec, git, invoke, new_repo, owner_context, packed_installation, read_only

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("domain", ["catalog", "math"])
def test_unsigned_request_then_owner_signature(p9_owner, domain):
    spec = fixture_spec(domain)
    p9_owner.write(spec)
    request = p9_owner.cli(p9_owner.authority, "spec-check")
    assert request["approval"] is None
    digest = p9_owner.sign(spec)
    assert request["approval_request"] == {"id": digest, "message": "lcb-approve " + digest}
    (p9_owner.authority / "note.txt").write_text("after tag\n")
    head = commit(p9_owner.authority, "Advance authority HEAD")
    assert head != git(p9_owner.authority, "rev-parse", "refs/tags/owner/cli^{commit}").stdout.strip()
    approved = p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval")["approval"]
    assert approved["tag"] == spec["approval_tag"] and approved["id"] == digest
    assert approved["tag_object"] == git(p9_owner.authority, "rev-parse", "refs/tags/owner/cli").stdout.strip()
    assert approved["authority_commit"] == head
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
    approved = p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=2)
    assert approved["code"] == "invalid_project_spec" and "approval_request" not in approved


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
                                 "tag_dots", "tag_lock", "tag_refs", "nested_duplicate", "nested_unknown", "nonfinite",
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
        s["approval_tag"] = {"tag_dots": "a..b", "tag_lock": "x.lock", "tag_refs": "refs/x"}[bad]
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

@pytest.mark.parametrize("side", ["leading", "trailing"])
def test_exact_bytes_and_first_signature_message_line(p9_owner, side):
    import hashlib

    s = fixture_spec()
    p9_owner.write(s)
    raw = p9_owner.path.read_bytes().replace(b"\n", b"\r\n")
    p9_owner.path.write_bytes(raw)
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + raw).hexdigest()
    assert p9_owner.cli(p9_owner.authority, "spec-check")["approval_request"]["id"] == digest
    message = "lcb-approve " + digest
    signing = ["-c", "gpg.format=ssh", "-c", "user.signingkey=" + str(p9_owner.key)]
    git(p9_owner.authority, *signing, "tag", "-s", "-m", message, s["approval_tag"])
    valid = p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval")
    assert valid["approval"]["id"] == digest
    first_line = " " + message if side == "leading" else message + " "
    # Supply the newline explicitly so the SSH signature starts on its own line.
    git(p9_owner.authority, *signing, "tag", "-fs", "--cleanup=verbatim", "-m", first_line + "\n", s["approval_tag"])
    tag = git(p9_owner.authority, "cat-file", "tag", s["approval_tag"]).stdout.partition("\n\n")[2]
    assert tag.splitlines()[0] == first_line and "\n-----BEGIN SSH SIGNATURE-----" in tag
    signers = p9_owner.path.with_name("signers")
    signers.write_text("owner " + p9_owner.key.with_suffix(".pub").read_text())
    git(p9_owner.authority, "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag", s["approval_tag"])
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


@pytest.mark.parametrize(("install_writable", "authority_writable"), [(False, False), (True, False), (False, True)])
def test_read_only_authority_is_reported_independently(p9_owner, tmp_path, install_writable, authority_writable):
    target = new_repo(tmp_path / "target")
    p9_owner.sign(fixture_spec())
    tree = p9_owner.authority if install_writable else p9_owner.install
    keep = p9_owner.authority if authority_writable else None
    with read_only(tree, keep=keep):
        result = p9_owner.cli(target, "spec-check", "--require-approval")
        assert result["authority_writable"] is authority_writable
        assert result["installation_writable"] is install_writable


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

@pytest.mark.parametrize("part", ["HEAD", "refs/heads", "refs/heads/team", "refs/heads/team/main", "refs/tags/owner"])
def test_authority_ref_path_requires_regular_components(p9_owner, tmp_path, part):
    target = new_repo(tmp_path / "target")
    git(p9_owner.authority, "branch", "-m", "team/main")
    p9_owner.sign(fixture_spec())
    assert p9_owner.cli(target, "spec-check", "--require-approval")["approval"]
    authority = p9_owner.authority / ".git"
    path = authority / part
    # The target stays inside the same authority and retains the identical legitimate contents.
    original = path.rename(path.with_name("fixture-original"))
    path.symlink_to(original.name)
    assert p9_owner.cli(target, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


def test_packed_branch_and_detached_authority_head(p9_owner, tmp_path):
    target = new_repo(tmp_path / "target")
    p9_owner.sign(fixture_spec())
    revision = git(p9_owner.authority, "rev-parse", "HEAD").stdout.strip()
    git(p9_owner.authority, "pack-refs", "--all")
    for detached in (False, True):
        if detached:
            git(p9_owner.authority, "checkout", "--detach", revision)
        report = p9_owner.cli(target, "spec-check", "--require-approval")
        assert report["approval"]["authority_commit"] == revision


def test_unreachable_agent_refuses_approval(p9_owner, monkeypatch, tmp_path):
    p9_owner.sign(fixture_spec())
    monkeypatch.setenv("SSH_AUTH_SOCK", "")
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval")["approval"]
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "no-agent"))
    assert p9_owner.cli(p9_owner.authority, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


def test_structural_request_from_install_inside_linked_worktree(p9_packed, tmp_path):
    target = new_repo(tmp_path / "source")
    (target / "ordinary").touch()
    commit(target)
    linked = tmp_path / "linked"
    git(target, "worktree", "add", "--detach", linked, "HEAD")
    bundle = linked / "lcb"
    shutil.copytree(p9_packed, bundle)
    path = tmp_path / "spec.json"
    spec = fixture_spec()
    for tag, rc in [("owner/cli", 0), ("bad..tag", 2)]:
        spec["approval_tag"] = tag
        path.write_text(json.dumps(spec))
        report = invoke(bundle / "scripts/lcb.py", target, "project", "spec-check", "--spec", path, rc=rc)
        if rc:
            assert report["code"] == "invalid_project_spec"
        else:
            assert report["approval"] is None and report["approval_request"]["id"]
