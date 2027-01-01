"""Run the GLM import CLI pilot from an empty directory and retain its repositories and receipts."""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode, urlsplit

CLI = Path(__file__).resolve().parents[2] / "scripts/lcb.py"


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


def command(argv, cwd, *, fault=None, expected=0):
    env = os.environ.copy()
    if fault:
        env.update(LCB_TEST_HOOKS="1", LCB_CRASH_AT=fault)
    proc = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=420)
    if proc.returncode != expected:
        raise RuntimeError(f"{argv} exited {proc.returncode}: {proc.stdout[-2500:]} {proc.stderr[-500:]}")
    return proc.stdout.strip()


def exercise(directory, server, recovery):
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    repo = directory / "project"
    repo.mkdir()
    assert not list(repo.iterdir())
    brief = directory / "brief.json"
    brief.write_text(json.dumps({"profile": "records-cli-v1", "storage_format": "json"}))
    cli = [sys.executable, str(CLI), "--repo", str(repo)]
    build = [*cli, "project", "build", "--server", server, "--brief", str(brief)]
    faults = []
    first = None
    if recovery:
        for fault in ("build-after-fast-forward", "opencode-after-integration"):
            command(build, directory, fault=fault, expected=-signal.SIGKILL)
            state = json.loads(command(["git", "show", "refs/worktree/lcb-runs/default:state.json"], repo))
            head = command(["git", "rev-parse", "HEAD"], repo)
            if first is None:
                first_claim = state["claim"]
                assert first_claim["task"] == "persist" and not state["completed"]
                assert first_claim["candidate"]["revision"] == head
            else:
                assert state["claim"] is None and list(state["completed"]) == ["persist"]
                accepted = state["completed"]["persist"]
                assert accepted["commit"] == first and accepted["token"] == first_claim["token"]
                assert accepted["attempts"] == first_claim["attempts"]
            first = head
            faults.append(
                {
                    "point": fault,
                    "exit": -signal.SIGKILL,
                    "head": head,
                    "completed": list(state["completed"]),
                }
            )
    final = json.loads(command(build, directory))
    assert final["status"] == "accepted" and not final["remaining_tasks"]
    state = final["run"]
    red = state["baseline_evidence"]
    assert red["first_failure"] == "persist_sorted" and red["public"]["failures"] == 1 and not red["public"]["errors"]
    proofs = state["completed"]
    assert set(proofs) == {"persist", "validate"}
    if recovery:
        assert proofs["persist"] == accepted
    head = state["integrated_sha"]
    history = command(["git", "rev-list", "--first-parent", "--reverse", "HEAD"], repo).splitlines()
    assert history == [state["base_sha"], proofs["persist"]["commit"], proofs["validate"]["commit"]]
    for name in proofs:
        proof = proofs[name]
        assert (
            command(["git", "show", "-s", "--format=%(trailers:key=LCB-Wave,valueonly)", proof["commit"]], repo)
            == proof["token"]
        )
    receipt = proofs["validate"]["build_receipt"]["observation"]
    receipt_path = directory / "acceptance.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    checkout = directory / "clean"
    command(["git", "clone", "--quiet", "--no-local", str(repo), str(checkout)], directory)
    replay = json.loads(
        command(
            [
                sys.executable,
                str(CLI),
                "--repo",
                str(checkout),
                "project",
                "accept",
                "--brief",
                str(brief),
                "--ref",
                head,
                "--receipt",
                str(receipt_path),
            ],
            directory,
        )
    )
    assert replay["status"] == "accepted" and replay["receipt_comparison"] == {
        "changed_results": [],
        "changed_inputs": [],
    }
    assert len(replay["results"]) == 7 and all(x["outcome"] == "passed" for x in replay["results"].values())
    ref = final["journal_ref"]
    journal = command(["git", "rev-parse", ref], repo)
    assert json.loads(command(build, directory))["run"] == state
    assert command(["git", "rev-parse", ref], repo) == journal

    sessions = {}
    for name in ("persist", "validate"):
        sessions[name] = []
        for a in proofs[name]["attempts"]:
            messages = api(server, a["session"] + "/message?order=asc&limit=100")["data"]
            assert [m["id"] for m in messages if m["type"] == "user"] == [a["message"]]
            if "reply_id" in a:
                reply = next(m for m in messages if m["id"] == a["reply_id"])
                assert reply["model"]["id"] == "glm-5.3" and reply["model"]["providerID"] == "vllm"
            sessions[name].append(
                {
                    "session": a["session"],
                    "message": a["message"],
                    "reply": a.get("reply_id"),
                    "status": a["status"],
                    "reason": a.get("reason"),
                }
            )
    query = urlencode({"directory": str(repo), "limit": 100})
    remote = api(server, "?" + query)["data"]
    # The server may also list other project roots. Compare only this disposable checkout.
    assert {s["id"] for s in remote if s["location"]["directory"] == str(repo)} == {
        a["session"] for wave in sessions.values() for a in wave
    }
    output = {
        "case": "recovery" if recovery else "uninterrupted",
        "host": command(["opencode", "--version"], directory),
        "model": "vllm/glm-5.3",
        "initial_files": [],
        "baseline": red,
        "faults": faults,
        "commits": history,
        "sessions": sessions,
        "status": final["status"],
        "checks": {k: v["outcome"] for k, v in replay["results"].items()},
        "journal_after_replay": journal,
        "receipt_comparison": replay["receipt_comparison"],
    }
    (directory / "run.json").write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["uninterrupted", "recovery"], required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument(
        "--output", type=Path, required=True, help="Fresh directory for project, clean clone and receipts"
    )
    args = parser.parse_args()
    print(json.dumps(exercise(args.output, args.server, args.case == "recovery"), ensure_ascii=False, indent=2))
