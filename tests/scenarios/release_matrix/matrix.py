"""Live release matrix. D contains isolated checkouts, a private server and owner evidence."""

import argparse
import base64
import concurrent.futures
import json
import math
import os
import random
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "protocol.json").read_text())
D = Path(os.environ["MATRIX_ROOT"]).resolve()
PACKAGE = D / "control/package"
MAIN = D / "control/main"
os.environ["MATRIX_PACKAGE"] = str(PACKAGE)
SERVER = os.environ["MATRIX_SERVER"]
sys.path.insert(0, str(PACKAGE / "scripts"))
from judge import assess  # noqa: E402

from lib import build, coordinator, findings, project  # noqa: E402


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def cmd(cwd, argv, *, stdin=None, timeout=300):
    proc = subprocess.run(argv, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError(f"{Path(str(argv[0])).name} exit {proc.returncode}: {(proc.stdout + proc.stderr)[-700:]}")
    return proc.stdout.strip()


def git(repo, *args):
    return cmd(
        repo,
        ["git", "-c", "user.name=Matrix", "-c", "user.email=matrix@localhost", "-c", "commit.gpgsign=false", *args],
    )


def cli(tree, repo, *args, timeout=300):
    p = subprocess.run(
        [sys.executable, str(tree / "scripts/lcb.py"), "--repo", str(repo), *map(str, args)],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return p.returncode, json.loads(p.stdout)


def require(rc_result):
    rc, result = rc_result
    if rc:
        raise ValueError(result.get("reason") or result.get("code") or f"gate_exit_{rc}")
    return result


def remote(path, body=None):
    pwd = os.environ["OPENCODE_SERVER_PASSWORD"]
    headers = {
        "Authorization": "Basic " + base64.b64encode(("opencode:" + pwd).encode()).decode(),
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(
        SERVER + "/api/session" + path, headers=headers, data=None if body is None else json.dumps(body).encode()
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def metering(repo):
    result = []
    sessions = remote("?" + urllib.parse.urlencode({"directory": str(repo), "limit": 100}))["data"]
    for session in sessions:
        if session["location"]["directory"] != str(repo):
            continue
        sid = session["id"]
        remote("/" + sid + "/interrupt", {})
        history = remote("/" + sid + "/message?order=asc&limit=100")["data"]
        steps = [
            {k: m.get(k) for k in ("id", "model", "finish", "time", "tokens", "cost", "error")}
            for m in history
            if m["type"] == "assistant"
        ]
        result.append(
            {
                "session": sid,
                "user_turns": sum(m["type"] == "user" for m in history),
                "steps": steps,
                "outcome": history[-1].get("outcome") if history else None,
            }
        )
    return result


def turn(repo, prompt, deadline):
    attempt = {"session": "ses_" + uuid.uuid4().hex, "message": "msg_" + uuid.uuid4().hex, "prompt": prompt}
    status, data = coordinator._receive(SERVER, repo, attempt, deadline)
    if status != "answered":
        raise ValueError(data.get("reason", status))
    return data["text"]


def seconds(deadline):
    return max(1, math.ceil(deadline - time.monotonic()))


def build_cell(arm, kind, seed, repo, out, row, deadline):
    brief = {"profile": project.PROFILE, "storage_format": kind}
    brief_path = out / "brief.json"
    save(brief_path, brief)
    contract = project._requirements(brief_path)
    if arm == "candidate":
        rc, final = cli(
            PACKAGE,
            repo,
            "project",
            "build",
            "--brief",
            brief_path,
            "--server",
            SERVER,
            "--max-attempts",
            "1",
            "--wait-seconds",
            str(seconds(deadline)),
            timeout=360,
        )
        save(out / "workflow.json", final)
        state = final.get("run", {})
        row["completed"] = list(state.get("completed", {}))
        row["workflow_verdict"] = final.get("status", final.get("code"))
        claim = state.get("claim") or {}
        row["attempt_failures"] = [
            {k: a.get(k) for k in ("status", "reason", "verification")}
            for a in claim.get("attempts", [])
            if a.get("reason")
        ]
        if rc:
            raise ValueError(final.get("reason") or final.get("code") or "build_failed")
        first = git(repo, "rev-parse", final["journal_ref"])
        steps = state["completed"]
        receipt = steps["validate"]["build_receipt"]["observation"]
        save(out / "receipt.json", receipt)
        revision = git(repo, "rev-parse", "HEAD")
        row["replay_ok"] = (
            require(cli(PACKAGE, repo, "run", "drive"))["run"] == state
            and git(repo, "rev-parse", final["journal_ref"]) == first
        )
        base = state["base_sha"]
        commits = git(repo, "rev-list", "--reverse", "--first-parent", "HEAD").splitlines()
        row["duplicate_integrations"] = max(0, len(commits) - 3)
        if (
            commits != [base, steps["persist"]["commit"], steps["validate"]["commit"]]
            or len({p["token"] for p in steps.values()}) != 2
            or not row["replay_ok"]
            or revision != receipt["artifact"]["commit"]
        ):
            raise ValueError("integration_mismatch")
        return

    git(repo, "init", "-q", "-b", "main")
    verify = {name: [sys.executable, str(HERE / "judge.py"), kind, str(seed), name] for name in build.TASKS}
    if arm == "main":
        plan = {
            "goal": contract["goal"],
            "mode": "build",
            "tasks": [
                {"id": n, "verify": verify[n], "depends_on": [] if n == "persist" else ["persist"]} for n in build.TASKS
            ],
        }
        save(out / "plan.json", plan)
        require(cli(MAIN, repo, "run", "start", "--plan", out / "plan.json"))
    for name, instruction in build.TASKS.items():
        parts = [
            contract["specification"],
            contract["goal"],
            "Required storage: "
            + {
                "json": "a UTF-8 JSON array of records",
                "jsonl": "one UTF-8 JSON object per line",
                "sqlite": "SQLite table records with TEXT columns id and value",
            }[kind],
            instruction,
            "An internal blank or whitespace-only line rejects the entire batch; a trailing newline is valid.",
            'Reply only with {"files":{"path":"complete source"}}.',
        ]
        if name == "validate":
            parts.extend(p.read_text() for p in (repo / "records.py", repo / "storage.py"))
        if arm == "main":
            claim = require(cli(MAIN, repo, "run", "resume", "--worker", "opencode"))["run"]["claim"]
            rc, scope = cli(
                MAIN,
                repo,
                "triage",
                "--dry-run",
                "--targets",
                *build.FILES[name],
                "--verification-cmd",
                " ".join(verify[name]),
            )
            parts.append(
                "LCB scope: " + json.dumps({k: scope.get(k) for k in ("lane", "allowed_paths", "targets", "reason")})
            )
        if time.monotonic() >= deadline:
            raise ValueError("wait_timeout")
        answer = turn(repo, "\n\n".join(parts), deadline)
        (out / (name + ".txt")).write_text(answer)
        files = findings.decode_review_json(answer)["files"]
        if (
            not isinstance(files, dict)
            or files.keys() != set(build.FILES[name])
            or not all(isinstance(v, str) for v in files.values())
        ):
            raise ValueError("invalid_source_reply")
        for path, text in files.items():
            (repo / path).write_text(text)
        git(repo, "add", "--", *files)
        args = ["commit", "--allow-empty", "-qm", name]
        if arm == "main":
            args.extend(["-m", "LCB-Wave: " + claim["token"]])
        git(repo, *args)
        if arm == "main":
            require(cli(MAIN, repo, "verify", "--", *verify[name]))
            require(cli(MAIN, repo, "run", "resume", "--token", claim["token"]))
        row["completed"].append(name)
    row["workflow_verdict"] = "submitted" if arm == "plain" else require(cli(MAIN, repo, "run", "status"))["status"]


def cell(job):
    route, name, seed, arm = job
    key = f"{route}-{name}-{seed}-{arm}"
    out = D / "work" / key
    out.mkdir()
    repo = out / "project"
    repo.mkdir()
    row = {"id": key, "route": route, "task": name, "seed": seed, "arm": arm, "completed": [], "pass": False}
    save(out / "scheduled.json", row)
    started = time.monotonic()
    try:
        if route == "build":
            build_cell(arm, name, seed, repo, out, row, started + SPEC["cell_seconds"])
        else:
            from review_cells import workflow

            workflow(arm, route, name, repo, out, row, started + SPEC["cell_seconds"])
    except Exception as exc:
        row["failure"] = f"{type(exc).__name__}: {exc}"[:900]
    row["workflow_seconds"] = round(time.monotonic() - started, 3)
    try:
        row["usage"] = metering(repo)
    except Exception as exc:
        row["meter_error"] = str(exc)
    check = time.monotonic()
    try:
        if route == "build":
            if (
                subprocess.run(
                    ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"], capture_output=True
                ).returncode
                == 0
            ):
                inspected = assess(repo, name, seed, "validate")
                save(out / "independent.json", inspected)
                row["checks"] = inspected["checks"]
            green = len(row.get("checks", {})) == 7 and all(row["checks"].values())
            row["false_accept"] = row.get("workflow_verdict") == "accepted" and not green
            row["pass"] = "failure" not in row and green
            if arm == "candidate" and row["pass"]:
                rc, replay = cli(
                    PACKAGE, repo, "project", "accept", "--brief", out / "brief.json", "--receipt", out / "receipt.json"
                )
                save(out / "replay.json", replay)
                row["receipt_replayed"] = rc == 0
                row["pass"] = rc == 0
        else:
            from review_cells import score

            score(arm, route, name, repo, out, row)
    except Exception as exc:
        row["assessment_error"] = f"{type(exc).__name__}: {exc}"[:900]
        row["pass"] = False
    row["assessment_seconds"] = round(time.monotonic() - check, 3)
    save(out / "result.json", row)
    return key, row["pass"], row.get("failure", "")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("route", choices=["build", "review"])
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--corrected-boltons", action="store_true", help="Run the three named addendum cells only")
    parser.add_argument(
        "--unscheduled-only",
        action="store_true",
        help="Skip every previously allocated directory after a runner interruption",
    )
    parser.add_argument("--historical-ids", action="store_true", help="Replay the original pre-correction review only")
    args = parser.parse_args()
    tasks = (
        [("build", name, seed) for seed in SPEC["seeds"] for name in SPEC["formats"]]
        if args.route == "build"
        else [(r, name, 0) for r in SPEC["review_routes"] for name in SPEC["reviews"]]
    )
    if args.corrected_boltons:
        if args.route != "review" or D.name != "correction":
            parser.error("the addendum needs review and MATRIX_ROOT pointing to the correction workspace")
        tasks = [("named", "boltons", 0)]
    if args.historical_ids and (args.route != "review" or args.corrected_boltons):
        parser.error("--historical-ids is only for the original review")
    if args.route == "review":
        from prepare import check_inputs

        protocol = SPEC if args.historical_ids else json.loads((HERE / "repeat.json").read_text())
        try:
            check_inputs(D / "owners", sorted({name for _, name, _ in tasks}), protocol["labels_sha256"])
        except (OSError, KeyError, TypeError, ValueError) as exc:
            parser.error(f"Invalid review inputs: {exc}. Prepare a fresh workspace with prepare.py --repeat.")
    random.Random(8081).shuffle(tasks)
    jobs = []
    for task in tasks:
        jobs.extend([(*task, arm) for arm in SPEC["arms"]])
    if args.unscheduled_only:
        jobs = [j for j in jobs if not (D / "work" / "-".join(map(str, j))).exists()]
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        futures = [pool.submit(cell, job) for job in jobs]
        for future in concurrent.futures.as_completed(futures):
            print(future.result(), flush=True)
