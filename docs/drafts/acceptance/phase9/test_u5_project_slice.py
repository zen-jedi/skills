"""The emitted plan can drive ordinary manual verification and integration."""

import json

import pytest
from p9_helpers import MATH, commit, fixture_spec, git, invoke, new_repo, owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


@pytest.mark.parametrize("invalid", ["cycle", "orphan", "duplicate", "unknown_dep", "eleven", "duplicate_path"])
def test_refuse_invalid_wave_ownership_or_budget(p9_owner, invalid):
    spec = fixture_spec()
    first, second = spec["waves"][1], spec["waves"][0]
    if invalid == "cycle":
        first["depends_on"] = ["second"]
    elif invalid == "orphan":
        spec["claims"][0]["wave"] = "other"
    elif invalid == "duplicate":
        second["id"] = "first"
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
        invoke(p9_owner.bin, repo, "verify", "--", *commands[i])
        integrated = invoke(p9_owner.bin, repo, "run", "resume", "--token", claim["token"])
        assert integrated["event"] == "integrated"
        assert integrated["next"]["action"] == ("claim" if i == 0 else "done")
