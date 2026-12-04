"""P5.U4: the tests of 0be12d3:tests/scenarios/test_opencode_build.py and test_opencode_delivery.py."""

import json
import os
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jsonschema
import pytest
from p5_helpers import CASES, CLI, CONTROL, REPO_ROOT, call, exercise, git_run, init_git_repo

import lcb
from lib import build, coordinator


# From test_opencode_build.py.
def invoke(repo, capsys, *args, rc=0):
    code = lcb.main(["--repo", str(repo), *map(str, args)])
    result = json.loads(capsys.readouterr().out)
    assert code == rc, result
    return result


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
    landed = invoke(repo, capsys, "run", "status")
    assert landed["next"] == {"action": "land", "task": "persist"}
    claim = landed["run"]["claim"]
    first = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    assert first == claim["candidate"]["revision"] and not landed["run"]["completed"]
    selected = "opencode-after-integration"
    with pytest.raises(PowerLoss):
        invoke(repo, capsys, *args)
    checkpoint = invoke(repo, capsys, "run", "status")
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


# From test_opencode_delivery.py.


@pytest.fixture
def host():
    sessions = {}
    options = {"answer": "73", "failure": False, "drop_ack": False, "prompt_posts": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, payload):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/session":
                s = sessions.setdefault(body["id"], {"info": body})
                self.reply({"data": s["info"]})
                return
            _, _, _, sid, endpoint = self.path.split("/")
            s = sessions[sid]
            if endpoint == "interrupt":
                s["outcome"] = "interrupted"
                self.reply({"interrupted": True})
                return
            assert endpoint == "prompt"
            options["prompt_posts"] += 1
            assert s.setdefault("user", {**body, "type": "user"})["id"] == body["id"]
            s["outcome"] = "failed" if options["failure"] else "succeeded"
            s["answer"] = options["answer"]
            if options["drop_ack"]:
                options["drop_ack"] = False
                self.close_connection = True
                return
            self.reply({"data": {"id": body["id"], "sessionID": sid}})

        def do_GET(self):
            sid = self.path.split("/")[3]
            s = sessions[sid]
            messages = []
            if user := s.get("user"):
                messages.append(user)
                if "type=user" not in self.path and not options.get("pending"):
                    if s["outcome"] == "succeeded":
                        messages.append(
                            {
                                "type": "assistant",
                                "id": "msg_answer_" + sid,
                                "model": s["info"]["model"],
                                "finish": "stop",
                                "content": [{"type": "text", "text": s["answer"]}],
                            }
                        )
                    messages.append({"type": "idle", "outcome": s["outcome"]})
            if "order=desc" in self.path:
                messages.reverse()
            self.reply({"data": messages})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", options, sessions
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.mark.parametrize("case", CASES)
def test_process_recovery(host, tmp_path, case):
    url, options, _ = host
    evidence = exercise(case, url, tmp_path)
    assert evidence["status"] == "accepted"
    assert options["prompt_posts"] == (1 if case == "lost-reply" else 2)


@pytest.mark.parametrize(
    ("case", "reason", "status"),
    [
        ("invalid", "reply_rejected", "partial"),
        ("owner", "owner_input_required", "waiting_for_input"),
        ("budget", "host_budget_exhausted", "partial"),
        ("lost-ack", None, "accepted"),
    ],
)
def test_second_wave(host, tmp_path, case, reason, status):
    url, options, sessions = host
    repo = init_git_repo(tmp_path / "repo")
    oracle = [sys.executable, "-c", "import sys; assert sys.stdin.read() == '73'"]
    plan = {
        "mode": "review",
        "goal": "Check inventory",
        "opencode": {"server": url, "max_attempts": 2},
        "tasks": [
            {"id": name, "prompt": name, "verify": oracle, "depends_on": deps}
            for name, deps in (("first", []), ("second", ["first"]))
        ],
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    cli = [sys.executable, str(CLI), "--repo", str(repo), "run"]
    call([*cli, "start", "--plan", str(path)], repo)
    call(
        [*cli, "drive"],
        repo,
        dict(os.environ, LCB_TEST_HOOKS="1", LCB_CRASH_AT="opencode-after-integration"),
        -signal.SIGKILL,
    )
    proof = json.loads(call([*cli, "status"], repo))["run"]["completed"]["first"]
    options.update(
        answer={"invalid": "74", "owner": '{"status":"needs_input","question":"Which version?"}'}.get(case, "73"),
        failure=case == "budget",
        drop_ack=case == "lost-ack",
    )
    rc = 0 if status == "accepted" else 4
    final = json.loads(call([*cli, "drive"], repo, expected=rc))
    assert final["status"] == status and final["reason"] == reason
    assert final["run"]["completed"]["first"] == proof
    assert len(sessions) == (3 if case == "budget" else 2)
    assert options["prompt_posts"] == len(sessions)
    assert final["remaining_tasks"] == ([] if status == "accepted" else ["second"])
    assert json.loads(call([*cli, "drive"], repo, expected=rc))["run"] == final["run"]
    jsonschema.validate(final["run"], json.loads((Path(CLI).parents[1] / "schemas/run.schema.json").read_text()))


def test_wait_budget_retains_the_same_attempt(host, tmp_path):
    url, options, sessions = host
    options["pending"] = True
    repo = init_git_repo(tmp_path / "repo")
    cli = [sys.executable, str(CLI), "--repo", str(repo), "run"]
    plan = {
        "mode": "review",
        "goal": "Check input",
        "opencode": {"server": url, "max_attempts": 1},
        "tasks": [
            {
                "id": "one",
                "prompt": "answer",
                "verify": [sys.executable, "-c", "import sys; assert sys.stdin.buffer.read() == b'73\\r\\n'"],
            }
        ],
    }
    options["answer"] = "73\r\n"
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    call([*cli, "start", "--plan", str(path)], repo)
    paused = json.loads(call([*cli, "drive", "--wait-seconds", "2"], repo, expected=4))
    assert paused["remaining_tasks"] == ["one"]
    assert paused["status"] == "running" and paused["reason"] == "wait_timeout"
    attempt = paused["run"]["claim"]["attempts"][0]
    assert attempt["last_wait"] == "wait_timeout"
    options["pending"] = False
    final = json.loads(call([*cli, "drive"], repo))
    assert final["run"]["completed"]["one"]["attempts"][0]["session"] == attempt["session"]
    assert options["prompt_posts"] == len(sessions) == 1
