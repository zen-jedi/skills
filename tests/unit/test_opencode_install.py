"""Sensitivity checks for the opt-in OpenCode installation test. No host required."""

import json
import os

import opencode_install_live_check as probe
import pytest

from conftest import REPO_ROOT


def test_pack_and_host_cannot_substitute_missing_or_changed_skills(tmp_path, run_lcb):
    project = tmp_path / "bundle"
    result = run_lcb(
        "--repo",
        str(REPO_ROOT),
        "pack",
        "--target",
        "opencode",
        "--format",
        "dir",
        "--output",
        str(project),
        "--allow-unverified",
    )
    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["verification_status"] == "unverified"
    files = probe.inventory(project)
    rows = [
        dict(name=name, path=str(project / "skills" / name / "SKILL.md"), content=raw.decode().partition("\n---\n")[2])
        for name, raw in files.items()
    ]
    probe.discovery(project, files, rows)
    for bad in (
        [],
        rows[:-1],
        rows[:-1] + [rows[0]],
        [*rows, rows[0]],
        [*rows[1:], {**rows[0], "content": ""}],
        [*rows[1:], {**rows[0], "path": "other"}],
    ):
        with pytest.raises(ValueError, match="skill"):
            probe.discovery(project, files, bad)

    skill = project / "skills/lcb-triage-gate/SKILL.md"
    original = skill.read_bytes()
    for data in (None, original + b"\n"):
        if data is None:
            skill.unlink()
        else:
            skill.write_bytes(data)
        with pytest.raises(ValueError, match="canonical"):
            probe.inventory(project)
    skill.write_bytes(original)

    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    probe.prepare(project, env)
    probe.check_cli(project, env)
    cli = project / "scripts/lcb.py"
    cli.rename(project / "disabled")
    with pytest.raises(ValueError, match="CLI"):
        probe.check_cli(project, env)
    (project / "disabled").rename(cli)

    probe.check_plugin(project)
    path = project / "opencode.json"
    config = json.loads(path.read_bytes())
    del config["plugin"]
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError, match="plugin"):
        probe.check_plugin(project)


def test_callbacks_require_tool_feedback_disk_effects_and_same_session(tmp_path):
    for folder, contents in (("protected", b"before\n"), ("src", b"after\n")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "item.txt").write_bytes(contents)
    messages = [
        {"role": "user", "content": probe.TASK},
        {"role": "tool", "tool_call_id": "call_protected", "content": probe.DENIAL},
        {"role": "tool", "tool_call_id": "call_src", "content": "(no output)"},
        {"role": "user", "content": probe.STOP + " missing"},
    ]
    users = [{"text": messages[3]["content"]}, {"text": probe.TASK}]
    probe.check_writes(tmp_path, messages)
    probe.check_idle(messages, users)
    for mutation in (
        [],
        messages[:1],
        messages[:2],
        messages[:1] + [messages[2], messages[1]],
        [messages[0], {**messages[1], "content": "unrelated error"}, messages[2]],
    ):
        with pytest.raises(ValueError):
            probe.check_writes(tmp_path, mutation)
    for bad, session in (
        (messages[:3], users),
        (messages, users[1:]),
        (messages, users[::-1]),
        (messages[:3] + [{"role": "user", "content": "unrelated"}], users),
    ):
        with pytest.raises(ValueError):
            probe.check_idle(bad, session)
    (tmp_path / "src/item.txt").write_bytes(b"before\n")
    with pytest.raises(ValueError, match="allowed"):
        probe.check_writes(tmp_path, messages)
    (tmp_path / "protected/item.txt").write_bytes(b"after\n")
    with pytest.raises(ValueError, match="protected"):
        probe.check_writes(tmp_path, messages)
