"""An installed observer measures committed CLI programs from outside their namespaces."""

import hashlib
import json
import shutil
import subprocess
import sys

import pytest
from p9_helpers import (
    CATALOG,
    MATH,
    commit,
    fixture_spec,
    invoke,
    new_repo,
    owner_context,
    packed_installation,
    read_only,
)

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("domain,good,old,new,claim", [
    ("catalog", CATALOG, "sorted(tags)", "tags", "order"),
    ("math", MATH, "int(a) * int(b)", "abs(int(a) * int(b))", "product"),
])
def test_packed_observer_uses_only_the_pinned_tree(p9_owner, tmp_path, domain, good, old, new, claim):
    repo = new_repo(tmp_path / "app")
    p9_owner.sign(fixture_spec(domain))
    app = repo / "app.py"
    app.write_text(good)
    ref = commit(repo)
    app.write_text(good.replace(old, new))
    green = p9_owner.cli(repo, "check", "--ref", ref)
    assert green["status"] == "green" and green["installation_writable"] is True and green["authority_writable"] is True
    commit(repo)
    result = p9_owner.cli(repo, "check", rc=3)
    assert result["status"] == "red"
    assert [r["id"] for r in result["checks"] if not r["passed"]] == [claim]


@pytest.mark.parametrize("defect,reason", [("missing", "missing_entrypoint"), ("syntax", "build_failed"),
                                           ("observer", "invalid_observation"), ("stream", "output_limit")])
def test_invalid_artifact_or_runner_cannot_supply_a_red(p9_owner, tmp_path, defect, reason):
    repo = new_repo(tmp_path / "repo")
    p9_owner.sign(fixture_spec())
    (repo / "seed").touch()
    if defect != "missing":
        program = {"syntax": "if :\n", "observer": MATH, "stream": "print('x' * 80000)\n"}[defect]
        (repo / "app.py").write_text(program)
    if defect == "observer":
        observer = p9_owner.install / "profiles/cli-json-v1/observer.py"
        observer.parent.mkdir(exist_ok=True)
        observer.write_text("def observe(*args): return {}\n")
        p9_owner.pin()
        commit(p9_owner.authority, "Provision diagnostic sampler")
    commit(repo)
    infrastructure = defect in ("observer", "stream")
    out = p9_owner.cli(repo, "check", rc=5 if infrastructure else 3)
    assert (out["status"], out["reason"], out["checks"]) == (
        "infrastructure_error" if infrastructure else "invalid_artifact", reason, [])


@pytest.mark.parametrize("legacy", [True, False])
def test_present_but_unusable_isolation_is_named(p9_owner, tmp_path, legacy):
    repo = tmp_path / "repo"
    if legacy:
        invoke(p9_owner.bin, repo, "project", "init", "--brief", p9_owner.install / "profiles/records-cli-v1/brief.md", rc=3)
        args = ["accept"]
    else:
        new_repo(repo)
        (repo / "app.py").write_text(MATH)
        commit(repo)
        p9_owner.sign(fixture_spec())
        args = ["check", "--spec", str(p9_owner.path)]
    bins = tmp_path / "bins"
    bins.mkdir()
    for name in ("git", "ssh-keygen", "bwrap"):
        (bins / name).symlink_to(shutil.which("false" if name == "bwrap" else name))
    harness = ("import sys;sys.path.insert(0,sys.argv.pop(1));import lcb;from lib import git_ops;"
               "git_ops.SYSTEM_BIN_PATH=sys.argv.pop(1);sys.exit(lcb.main(sys.argv[1:]))")
    p = subprocess.run([sys.executable, "-c", harness, str(p9_owner.bin.parent), str(bins),
                        "--repo", str(repo), "project", *args], text=True, capture_output=True)
    out = json.loads(p.stdout)
    observed = out.get("observation", out)
    assert p.returncode == 5 and observed["status"] == "infrastructure_error"
    assert observed["reason"] == "isolation_unavailable"
    if legacy:
        assert observed["runner"]["error"] == "isolation_unavailable"


def test_cli_can_import_a_sibling_from_snapshot(p9_owner, tmp_path):
    spec = fixture_spec()
    spec["waves"][0]["paths"].append("math_impl.py")
    p9_owner.sign(spec)
    repo = new_repo(tmp_path / "multifile")
    (repo / "app.py").write_text("import math_impl\n")
    (repo / "math_impl.py").write_text(MATH)
    commit(repo)
    assert p9_owner.cli(repo, "check")["status"] == "green"


def test_json_boolean_and_number_are_distinct(p9_owner, tmp_path):
    s = fixture_spec()
    s["claims"][0]["positive"][0]["value"] = True
    p9_owner.sign(s)
    repo = new_repo(tmp_path / "repo")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    assert p9_owner.cli(repo, "check", rc=3)["checks"][0]["positive"][0]["passed"] is False

@pytest.mark.parametrize("case,reason", [("timeout", "timeout"), ("signal", "abnormal_exit"), ("exit126", "abnormal_exit"),
                                        ("exit_negative", "abnormal_exit"), ("sibling", "build_failed"),
                                        ("snapshot", "unsupported_snapshot_link")])
def test_execution_boundaries(p9_owner, tmp_path, case, reason):
    repo = new_repo(tmp_path / "repo")
    p9_owner.sign(fixture_spec())
    program = {"timeout": "import time; time.sleep(30)", "signal": "import os, signal; os.kill(os.getpid(), signal.SIGTERM)",
               "exit126": "raise SystemExit(126)", "exit_negative": "raise SystemExit(-1)"}
    (repo / "app.py").write_text(program.get(case, MATH))
    if case == "sibling":
        (repo / "lib.py").write_text("if :")
    if case == "snapshot":
        (repo / "unsupported").symlink_to("/nowhere")
    commit(repo)
    rc = 3 if case in ("sibling", "snapshot") else 5
    report = p9_owner.cli(repo, "check", rc=rc)
    assert (report["reason"], report["checks"]) == (reason, [])


@pytest.mark.parametrize("case", ["limit", "over", "state", "readonly", "stderr", "empty", "null", "bad_json",
                                  "int_expected", "decimal_expected"])
def test_observation_and_stdout_boundaries(p9_owner, tmp_path, case):
    s = fixture_spec()
    row = s["claims"][0]["positive"][0]
    if case == "decimal_expected":
        row["value"] = 1.0
    p9_owner.sign(s)
    repo = new_repo(tmp_path / "repo")
    prefix = {"limit": "print(' ' * 65534 + '1'); raise SystemExit",
              "over": "print(' ' * 65535 + '1'); raise SystemExit",
              "state": "from pathlib import Path; Path('state.bin').write_bytes(b'x' * 70000)",
              "readonly": "import os; assert os.statvfs(os.path.dirname(__file__)).f_flag & os.ST_RDONLY",
              "stderr": "import sys; print('diagnostic', file=sys.stderr)",
              "empty": "raise SystemExit", "null": "print('null'); raise SystemExit",
              "bad_json": "print('{'); raise SystemExit", "int_expected": "print('1.0'); raise SystemExit"}
    (repo / "app.py").write_text(prefix.get(case, "") + "\n" + MATH)
    commit(repo)
    rc = 0 if case in ("state", "readonly", "stderr") else 5 if case == "over" else 3
    report = p9_owner.cli(repo, "check", rc=rc)
    if case == "over":
        assert report["reason"] == "output_limit" and report["checks"] == []
    else:
        result = report["checks"][0]["positive"][0]
        assert result["passed"] == (case in ("limit", "state", "readonly", "stderr"))
        if case in ("empty", "null"):
            assert result["observed"] == {"exit": 0, "expect": "empty" if case == "empty" else "json", "value": None}
        if case == "bad_json":
            assert result["observed"]["invalid_json_sha256"] == hashlib.sha256(b"{\n").hexdigest()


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
    assert p9_owner.cli(repo, 'check', rc=3)["code"] == "approval_invalid"

@pytest.mark.parametrize("change", ["observer", "checker", "no_pins", "dirty_pins"])
def test_execution_uses_committed_checker_pins(p9_owner, tmp_path, change):
    repo = new_repo(tmp_path / "candidate")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    p9_owner.sign(fixture_spec())
    pinfile = p9_owner.authority / "observer-pins.json"
    if change == "no_pins":
        pinfile.unlink()
        commit(p9_owner.authority)
    else:
        path = (p9_owner.install / "scripts/lib/findings.py" if change == "checker" else
                p9_owner.install / "profiles/cli-json-v1/observer.py")
        with path.open("ab") as stream:
            stream.write(b"\n# Reviewed fixture revision.\n")
        if change == "dirty_pins":
            p9_owner.pin()
    result = p9_owner.cli(repo, "check", rc=5)
    assert (result["status"], result["reason"], result["checks"]) == ("infrastructure_error", "observer_pin_mismatch", [])

@pytest.mark.parametrize("observer,reason", [
    ("raise NameError('fixture during loading')", "observer_unavailable"),
    ("raise SystemExit(0)", "observer_unavailable"),
    ("def observe(*args): return {}['absent']", "invalid_observation"),
    ("def observe(*args): raise AttributeError('fixture during sampling')", "invalid_observation"),
    ("def observe(*args): raise SystemExit(0)", "invalid_observation"),
])
def test_pinned_observer_failure_is_infrastructure(p9_owner, tmp_path, observer, reason):
    repo = new_repo(tmp_path / "repo")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    p9_owner.sign(fixture_spec())
    assert p9_owner.cli(repo, "check")["status"] == "green"
    (p9_owner.install / "profiles/cli-json-v1/observer.py").write_text(observer)
    p9_owner.pin()
    commit(p9_owner.authority)
    out = p9_owner.cli(repo, "check", rc=5)
    assert (out["status"], out["reason"], out["checks"]) == ("infrastructure_error", reason, [])


def test_subject_environment_in_each_invocation(p9_owner, tmp_path):
    repo = new_repo(tmp_path / "repo")
    environment = """import os, stat, sys
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
fd = os.fstat(0)
assert stat.S_ISCHR(fd.st_mode) and fd.st_rdev == os.stat('/dev/null').st_rdev and sys.stdin.buffer.read() == b''
assert os.getcwd() == '/state'
assert [os.environ.get(k) for k in ('PATH','HOME','LC_ALL')] == ['/usr/bin:/bin','/tmp','C.UTF-8']
"""
    (repo / "app.py").write_text(environment + MATH)
    commit(repo)
    p9_owner.sign(fixture_spec())
    with read_only(p9_owner.authority):
        out = p9_owner.cli(repo, "check", stdin="x\n")
    assert out["status"] == "green" and out["installation_writable"] is True and out["authority_writable"] is False

def test_unavailable_sampler_runner(p9_owner, tmp_path):
    repo = new_repo(tmp_path / "repo")
    (repo / "app.py").write_text(MATH)
    commit(repo)
    p9_owner.sign(fixture_spec())
    observer = p9_owner.install / "profiles/cli-json-v1/observer.py"
    # Exercise the real sampler's exec failure without altering the host Python or bubblewrap.
    with observer.open("a") as stream:
        stream.write(f"""
sample = observe
def observe(namespace, state, argv):
    return sample([{str(tmp_path / 'missing-runner')!r}, *namespace[1:]], state, argv)
""")
    p9_owner.pin()
    commit(p9_owner.authority)
    out = p9_owner.cli(repo, "check", rc=5)
    assert (out["status"], out["reason"], out["checks"]) == ("infrastructure_error", "runner_unavailable", [])
