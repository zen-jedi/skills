"""Helpers for phase-5 acceptance tests. Frozen: do not edit (see docs/specs/phase-5.md).

The phase-5 tests are copied from Codex's scenario files at `0be12d3`. What they imported from scenario files that
phase 5 does not port as tests (`test_project_init.py`, `test_review_start.py`) or that U5 ports later
(`run_opencode_delivery.py`) is copied here, unchanged, so no unit's acceptance depends on an unfrozen file.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import signal
import subprocess
import sys
from urllib.parse import urlsplit

from conftest import LCB_ENTRYPOINT, REPO_ROOT, git_run, init_git_repo

__all__ = [
    "CASES",
    "CLI",
    "CONTROL",
    "FIXTURE",
    "LCB_ENTRYPOINT",
    "REPO_ROOT",
    "api",
    "call",
    "checkout",
    "exercise",
    "git_run",
    "init_git_repo",
]

# The Stage A and Stage D fixtures (`phase_a/queue`, `phase_d/queue_*`) that `test_review_report.py` reads next to
# itself at 0be12d3. They are on `main` unchanged.
FIXTURE = REPO_ROOT / "tests" / "scenarios"


# From tests/scenarios/test_review_start.py (on `main`, unchanged at 0be12d3).
def checkout(repo):
    return {
        p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).digest()
        for p in repo.rglob("*")
        if p.is_file() and (".git" not in p.relative_to(repo).parts or p == repo / ".git/index")
    }


# From 0be12d3:tests/scenarios/test_project_init.py.
# A positive control for the trusted judge; kept outside all generated projects.
CONTROL = """import argparse, json, sys
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('--store',type=Path,required=True)
p.add_argument('op',choices=['list','import'])
p.add_argument('input',nargs='?',type=Path)
a=p.parse_args()
records=json.loads(a.store.read_text()) if a.store.exists() else {}
if a.op=='list':
    print(json.dumps([records[k] for k in sorted(records)]))
else:
    try:
        for line in a.input.read_text(encoding='utf-8').splitlines():
            row=json.loads(line)
            if not isinstance(row, dict) or not all(isinstance(row.get(k),str) and row[k] for k in ('id','value')):
                raise ValueError('invalid record')
            records.setdefault(row['id'], {k:row[k] for k in ('id','value')})
    except ValueError as exc:
        sys.exit(str(exc))
    a.store.write_text(json.dumps(records))
"""


# From 0be12d3:tests/scenarios/run_opencode_delivery.py (the process-level fault runner; U5 ports the file itself).
CLI = LCB_ENTRYPOINT
CASES = ("interrupt", "lost-reply", "redelivery")


def call(argv, root, env=None, expected=0):
    result = subprocess.run(argv, cwd=root, env=env, capture_output=True, text=True, timeout=150)
    assert result.returncode == expected, (argv, result.returncode, result.stdout[-1500:], result.stderr[-600:])
    return result.stdout


def api(server, path, body=None):
    url = urlsplit(server)
    conn = http.client.HTTPConnection(url.hostname, url.port, timeout=25)
    headers = {"Content-Type": "application/json"}
    if password := os.environ.get("OPENCODE_SERVER_PASSWORD"):
        secret = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode") + ":" + password
        headers["Authorization"] = "Basic " + base64.b64encode(secret.encode()).decode()
    try:
        conn.request(
            "POST" if body is not None else "GET",
            "/api/session/" + path,
            None if body is None else json.dumps(body),
            headers,
        )
        response = conn.getresponse()
        raw = response.read()
        assert response.status == 200, (path, response.status, raw[:300])
        return json.loads(raw)
    finally:
        conn.close()


def exercise(case, server, directory):
    repo = directory / "repo"
    repo.mkdir(parents=True)
    call(["git", "init", "-q", "-b", "main"], repo)
    (repo / "counts.txt").write_text("17\n31\n25\n")
    verifier = (
        "from pathlib import Path\nimport sys\n"
        "total = sum(map(int, Path('counts.txt').read_text().split()))\n"
        "assert sys.stdin.read().strip() == str(total), 'reply differs from source data'\n"
    )
    (repo / "verify.py").write_text(verifier)
    call(["git", "add", "."], repo)
    identity = dict(os.environ, GIT_AUTHOR_DATE="2025-01-01T00:00:00Z", GIT_COMMITTER_DATE="2025-01-01T00:00:00Z")
    call(
        ["git", "-c", "user.name=LCB", "-c", "user.email=lcb@localhost", "commit", "-qm", "Counter fixture"],
        repo,
        identity,
    )
    plan = {
        "goal": "Check an inventory total",
        "mode": "review",
        "opencode": {"server": server, "max_attempts": 2},
        "tasks": [
            {
                "id": "inventory",
                "prompt": "Read counts.txt and sum its numbers. The verifier reads your entire reply as decimal digits. Output only the digits, matching ^[0-9]+$.",
                "verify": [sys.executable, "verify.py"],
            }
        ],
    }
    plan_path = directory / "plan.json"
    plan_path.write_text(json.dumps(plan))
    cli = [sys.executable, str(CLI), "--repo", str(repo), "run"]
    start = json.loads(call([*cli, "start", "--plan", str(plan_path)], repo))
    drive = [*cli, "drive", "--wait-seconds", "100"]
    checkpoint = "opencode-before-record-reply" if case == "lost-reply" else "opencode-after-submit"
    call(drive, repo, dict(os.environ, LCB_TEST_HOOKS="1", LCB_CRASH_AT=checkpoint), -signal.SIGKILL)
    status = json.loads(call([*cli, "status"], repo))
    claim = status["run"]["claim"]
    first = claim["attempts"][0]
    sid = first["session"]
    assert first["status"] == "pending" and not status["run"]["completed"]
    fault = {"checkpoint": checkpoint, "first_driver_exit": -signal.SIGKILL}
    if case == "interrupt":
        fault["interrupt"] = api(server, sid + "/interrupt", {})
        assert fault["interrupt"]["interrupted"] is True
    elif case == "redelivery":
        body = {"id": first["message"], "text": first["prompt"]}
        ack = api(server, sid + "/prompt", body)["data"]
        assert ack["id"] == first["message"]
        fault["redelivered_message"] = ack["id"]
    else:
        messages = api(server, sid + "/message?order=desc")["data"]
        assert messages[0]["outcome"] == "succeeded"
        fault["remote_reply_before_recovery"] = next(m["id"] for m in messages if m["type"] == "assistant")
    final = json.loads(call(drive, repo))
    assert final["status"] == "accepted" and final["remaining_tasks"] == []
    proof = final["run"]["completed"]["inventory"]
    assert proof["token"] == claim["token"] and proof["commit"] == start["run"]["base_sha"]
    attempts = proof["attempts"]
    expected = ["failed", "answered"] if case == "interrupt" else ["answered"]
    assert [a["status"] for a in attempts] == expected
    sessions = []
    for attempt in attempts:
        history = api(server, attempt["session"] + "/message?order=asc&limit=100")["data"]
        users = [m["id"] for m in history if m["type"] == "user"]
        assert users == [attempt["message"]]
        assistants = [m for m in history if m["type"] == "assistant"]
        answers = [m["id"] for m in assistants if m.get("finish") == "stop"]
        assert answers == ([attempt["reply_id"]] if attempt["status"] == "answered" else [])
        assert all(m["model"]["providerID"] == "vllm" and m["model"]["id"] == "glm-5.3" for m in assistants)
        sessions.append(
            {
                "session": attempt["session"],
                "user_messages": users,
                "terminal_answers": answers,
                "model_steps": len(assistants),
                "outcome": history[-1]["outcome"],
            }
        )
    if case == "lost-reply":
        assert fault["remote_reply_before_recovery"] == attempts[0]["reply_id"]
    ref = final["journal_ref"]
    journal = call(["git", "rev-parse", ref], repo).strip()
    chain = call(["git", "rev-list", ref, "^" + proof["commit"]], repo).splitlines()
    integrated = [
        sha for sha in chain if "inventory" in json.loads(call(["git", "show", sha + ":state.json"], repo))["completed"]
    ]
    assert integrated == [journal]
    replay = json.loads(call([*cli, "resume", "--token", proof["token"]], repo))
    again = json.loads(call(drive, repo))
    assert replay["event"] == "already_integrated" and again["run"] == final["run"]
    assert call(["git", "rev-parse", ref], repo).strip() == journal
    receipt_bytes = (repo / ".lcb/verify_receipt.json").read_bytes()
    receipt = json.loads(receipt_bytes)
    assert proof["receipt_sha256"] == hashlib.sha256(receipt_bytes).hexdigest()
    assert receipt["stdin_sha256"] == hashlib.sha256(attempts[-1]["text"].encode()).hexdigest()
    return {
        "case": case,
        "base_sha": proof["commit"],
        "status": final["status"],
        "fault": fault,
        "sessions": sessions,
        "answer": attempts[-1]["text"],
        "verification_exit": receipt["exit_code"],
        "integration_checkpoints": integrated,
        "model": "vllm/glm-5.3",
        "integrated_tasks": list(final["run"]["completed"]),
        "token_replay": replay["event"],
        "journal_after_drive_and_replay": journal,
        "receipt_sha256": proof["receipt_sha256"],
    }
