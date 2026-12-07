"""The emitted plan can drive ordinary manual verification and integration."""

import json
import subprocess

import pytest
from p9_helpers import MATH, commit, fixture_spec, git, invoke, new_repo, owner_context, packed_installation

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
    assert p9_owner.cli(p9_owner.authority, "slice", rc=2)["code"] == "invalid_project_spec"


def test_manual_run_integrates_only_ready_waves(p9_owner, tmp_path):
    spec = fixture_spec()
    spec["waves"][1]["paths"] += [f"mod_{i}.py" for i in range(9)]
    p9_owner.sign(spec)
    plan = p9_owner.cli(p9_owner.authority, "slice")
    assert plan == p9_owner.cli(p9_owner.authority, "slice")
    assert set(plan) == {"goal", "mode", "tasks", "budget"}
    assert plan["budget"] == 2 and plan["mode"] == "build" and plan["goal"] == spec["source"]
    assert [w["id"] for w in plan["tasks"]] == ["first", "second"]
    assert [w["depends_on"] for w in plan["tasks"]] == [[], ["first"]]
    repo = new_repo(tmp_path / "manual")
    (repo / "tests").mkdir()
    commands = []
    for wave, result in zip(plan["tasks"], ("first", "second"), strict=True):
        name = f"test_wave_{result}.py"
        (repo / "tests" / name).write_text(
            "import pathlib, unittest\nclass Wave(unittest.TestCase):\n"
            f"    def test_state(self): self.assertIn('{result}', pathlib.Path('app.py').read_text())\n")
        cmd = ["python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", name]
        assert wave["verify"] == cmd
        commands.append(cmd)
    (repo / ".lcb-policy.json").write_text(json.dumps({"schema_version": "1.0", "locked_tests": [],
        "protected_paths": [], "approvers": [], "verify_commands": commands, "ci_commands": commands}))
    (repo / "app.py").touch()
    commit(repo)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    invoke(p9_owner.bin, repo, "run", "start", "--plan", path)
    for i, name in enumerate(("first", "second")):
        claim = invoke(p9_owner.bin, repo, "run", "resume", "--worker", "fixture")["run"]["claim"]
        assert claim["task"] == name
        (repo / "app.py").write_text(MATH + ("# first\n" if i == 0 else "# first second\n"))
        git(repo, "add", "app.py")
        git(repo, "commit", "-qm", "Wave", "-m", "LCB-Wave: " + claim["token"])
        if i == 0:
            later = subprocess.run(commands[1], cwd=repo, capture_output=True, text=True)
            assert later.returncode == 1 and "AssertionError" in later.stderr
        invoke(p9_owner.bin, repo, "verify", "--", *commands[i])
        integrated = invoke(p9_owner.bin, repo, "run", "resume", "--token", claim["token"])
        assert integrated["event"] == "integrated"
        assert integrated["next"]["action"] == ("claim" if i == 0 else "done")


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
    assert p9_owner.cli(repo, 'slice', rc=3)["code"] == "approval_invalid"

def test_independent_waves_and_dependencies_are_sorted(p9_owner):
    s = fixture_spec()
    first = s["waves"][1]
    s["waves"].append(dict(first, id="alpha"))
    s["claims"].append(dict(s["claims"][0], id="also", wave="alpha"))
    s["waves"][0]["depends_on"] = ["first", "alpha"]
    p9_owner.sign(s)
    tasks = p9_owner.cli(p9_owner.authority, "slice")["tasks"]
    assert [(w["id"], w["depends_on"]) for w in tasks] == [("alpha", []), ("first", []), ("second", ["alpha", "first"])]

def test_newly_ready_wave_waits_for_current_layer(p9_owner):
    spec = fixture_spec()
    spec["waves"] = [{"id": name, "paths": ["app.py"], "depends_on": deps}
                     for name, deps in [("c", []), ("b", ["a"]), ("a", [])]]
    spec["claims"] = [dict(spec["claims"][0], id=name, wave=name) for name in ("a", "b", "c")]
    p9_owner.sign(spec)
    tasks = p9_owner.cli(p9_owner.authority, "slice")["tasks"]
    assert [task["id"] for task in tasks] == ["a", "c", "b"]
