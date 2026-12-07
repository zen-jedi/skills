"""An installed observer measures committed CLI programs from outside their namespaces."""

import json
import shutil
import subprocess
import sys

import pytest
from p9_helpers import CATALOG, MATH, commit, fixture_spec, invoke, new_repo, owner_context, packed_installation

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
    assert p9_owner.cli(repo, "check", "--ref", ref)["status"] == "green"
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
