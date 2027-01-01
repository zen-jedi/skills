"""P5.U4: the tests of 0be12d3:tests/scenarios/test_opencode_build.py. Those of test_opencode_delivery.py drove the
removed `run drive`; `tests/unit/test_build_journal.py` tests the same recovery on `project build`."""

import argparse
import json

import jsonschema
import pytest
from p5_helpers import CONTROL, REPO_ROOT, git_run

import lcb
from lib import build, coordinator, run


def invoke(repo, capsys, *args, rc=0):
    code = lcb.main(["--repo", str(repo), *map(str, args)])
    result = json.loads(capsys.readouterr().out)
    assert code == rc, result
    return result


def journal(repo):
    return run.transition(argparse.Namespace(repo=repo, id="default", operation="status"))


def install_host(monkeypatch, deliveries):
    sessions = []

    def receive(server, root, attempt, deadline):
        sessions.append(attempt["session"])
        return "answered", {"text": json.dumps({"files": deliveries[len(sessions) - 1]}), "reply_id": "msg_answer"}

    monkeypatch.setattr(coordinator, "_receive", receive)
    return sessions


class PowerLoss(BaseException):
    pass


def test_recovers_verified_candidate_and_accepted_wave(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "new"
    args = ["project", "build", "--server", "http://127.0.0.1:8080"]
    deliveries = [
        {"records.py": "import storage\n", "storage.py": CONTROL},
        {"storage.py": '"""Reject malformed batches and keep the first record."""\n' + CONTROL},
    ]
    # A valid-only storage implementation in the first wave overwrites previous values.
    deliveries[0]["storage.py"] = CONTROL.replace(
        "records.setdefault(row['id'], {k:row[k] for k in ('id','value')})",
        "records[row['id']] = {k:row[k] for k in ('id','value')}",
    )
    sessions = install_host(monkeypatch, deliveries)

    def cut(point):
        if point == selected:
            raise PowerLoss

    monkeypatch.setattr(build, "crash_point", cut)
    monkeypatch.setattr(coordinator, "crash_point", cut)
    selected = "build-after-fast-forward"
    with pytest.raises(PowerLoss):
        invoke(repo, capsys, *args)
    landed = journal(repo)
    assert landed["next"] == {"action": "land", "task": "persist"}
    claim = landed["run"]["claim"]
    first = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    assert first == claim["candidate"]["revision"] and not landed["run"]["completed"]
    selected = "opencode-after-integration"
    with pytest.raises(PowerLoss):
        invoke(repo, capsys, *args)
    checkpoint = journal(repo)
    assert checkpoint["next"] == {"action": "claim", "task": "validate"} and len(sessions) == 1
    selected = None
    final = invoke(repo, capsys, *args)
    assert final["status"] == "accepted"
    assert final["run"]["completed"]["persist"] == checkpoint["run"]["completed"]["persist"]
    assert final["run"]["completed"]["validate"]["build_receipt"]["observation"]["status"] == "accepted"
    assert invoke(repo, capsys, *args)["run"] == final["run"]
    assert len(set(sessions)) == len(sessions) == 2
    assert git_run(repo, "rev-list", "--count", "HEAD").stdout.strip() == "3"
    for state in (landed, checkpoint, final):
        jsonschema.validate(state["run"], json.loads((REPO_ROOT / "schemas/run.schema.json").read_text()))


@pytest.mark.parametrize("failure", ["protected-file", "public-test", "storage-format", "blank-line"])
def test_rejected_candidate_cannot_land(tmp_path, capsys, monkeypatch, failure):
    repo = tmp_path / "target"
    brief = tmp_path / "brief.json"
    requirements = {"profile": "records-cli-v1"}
    if failure != "blank-line":
        requirements["storage_format"] = "json"
    brief.write_text(json.dumps(requirements))
    good = {"records.py": "import storage\n", "storage.py": CONTROL}
    deliveries = {
        "protected-file": [{"tests/test_records.py": "pass"}],
        "blank-line": [
            good,
            {
                "storage.py": CONTROL.replace(
                    "row=json.loads(line)", "if not line.strip(): continue\n            row=json.loads(line)"
                )
            },
        ],
        "public-test": [{"records.py": "print('[]')", "storage.py": "pass"}],
        "storage-format": [
            good,
            {"storage.py": "# Persist as an object, conflicting with the required array.\n" + CONTROL},
        ],
    }
    sessions = install_host(monkeypatch, deliveries[failure])
    args = ["project", "build", "--brief", brief, "--server", "http://127.0.0.1:8080", "--max-attempts", "1"]
    final = invoke(repo, capsys, *args, rc=4)
    assert final["reason"] == "host_budget_exhausted"
    state = final["run"]
    last = state["claim"]["attempts"][-1]
    assert (
        last["reason"]
        == {
            "protected-file": "invalid_source_reply",
            "public-test": "public_test_failed",
            "storage-format": "contract_failed",
            "blank-line": "contract_failed",
        }[failure]
    )
    if failure == "blank-line":
        assert final["status"] == "partial" and last["verification"]["criteria"] == ["invalid_json"]
        assert git_run(repo, "rev-parse", "HEAD").stdout.strip() == state["completed"]["persist"]["commit"]
    elif failure == "storage-format":
        assert final["status"] == "partial" and last["verification"]["problems"] == ["unproven:storage_format"]
        assert git_run(repo, "rev-parse", "HEAD").stdout.strip() == state["completed"]["persist"]["commit"]
    else:
        assert final["status"] == "failed" and git_run(repo, "rev-parse", "HEAD").stdout.strip() == state["base_sha"]
    assert invoke(repo, capsys, *args, rc=4)["run"] == state
    assert len(sessions) == len(deliveries[failure])


def test_compact_wave_deliveries_survive_resume(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "new"
    store = """import json

def load(path):
    return json.loads(path.read_text()) if path.exists() else []

def save(path, rows):
    path.write_text(json.dumps(rows))
"""
    merge = """def merge(rows, text):
    import json
    known = {row['id']: row for row in rows}
    for line in text.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k] for k in ('id','value')):
            raise ValueError('invalid record')
        known.setdefault(row['id'], {k: row[k] for k in ('id', 'value')})
    return list(known.values())
"""
    replies = iter(
        ["Here is the module.\n```python\n" + store + "```\nNotes: storage only.", "```python\n" + merge + "```"]
    )
    monkeypatch.setattr(
        coordinator, "_receive", lambda *a: ("answered", {"text": next(replies), "reply_id": "msg_answer"})
    )
    args = ["project", "build", "--server", "http://127.0.0.1:8080"]
    final = invoke(repo, capsys, *args)
    assert final["status"] == "accepted"
    assert (repo / "storage.py").read_text() == store + "\n" + merge
    assert invoke(repo, capsys, *args)["run"] == final["run"]
