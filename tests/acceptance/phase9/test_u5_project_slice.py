"""Wave ownership, budget and approval of a project specification. `project slice`, which turned its waves into a
plan for the removed `run`, is gone."""

import subprocess
import sys

import pytest
from p9_helpers import MATH, commit, fixture_spec, new_repo, owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("invalid", ["cycle", "undeclared_wave", "unowned_wave", "duplicate_dep", "duplicate", "unknown_dep", "eleven", "duplicate_path"])
def test_refuse_invalid_wave_ownership_or_budget(p9_owner, invalid):
    spec = fixture_spec()
    first, second = spec["waves"][1], spec["waves"][0]
    if invalid == "cycle":
        first["depends_on"] = ["second"]
    elif invalid == "unowned_wave":
        spec["claims"][0]["wave"] = "second"
    elif invalid == "duplicate_dep":
        second["depends_on"] *= 2
    elif invalid == "undeclared_wave":
        spec["claims"].append(dict(spec["claims"][0], id="extra", wave="other"))
    elif invalid == "duplicate":
        spec["waves"].append(dict(first, paths=["app.py", "extra.py"]))
    elif invalid == "unknown_dep":
        second["depends_on"] = ["third"]
    elif invalid == "eleven":
        first["paths"] += [f"mod_{i}.py" for i in range(10)]
    elif invalid == "duplicate_path":
        first["paths"] *= 2
    p9_owner.sign(spec)
    assert p9_owner.cli(p9_owner.authority, "spec-check", rc=2)["code"] == "invalid_project_spec"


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
    assert p9_owner.cli(repo, "spec-check", "--require-approval", rc=3)["code"] == "approval_invalid"


def test_slice_is_gone(p9_owner):
    p9_owner.sign(fixture_spec())
    proc = subprocess.run([sys.executable, str(p9_owner.bin), "--repo", str(p9_owner.authority), "project", "slice",
                           "--spec", str(p9_owner.path)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2 and "invalid choice: 'slice'" in proc.stdout + proc.stderr, proc
