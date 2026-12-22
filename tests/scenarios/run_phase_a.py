"""Run the standalone Stage A benchmarks. See tests/scenarios/README.md."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from phase_a import oracle, oracle_v2
from run_eval import build_clean_subprocess_env, parse_agy_run_artifacts, run_cmd

ROOT = Path(__file__).resolve().parents[2]
SUITE = Path(__file__).resolve().parent / "phase_a"
# Both suites use the original P3.U1 tasks. A changed brief needs a new suite.
BRIEFS = {
    "review": "1ac2dc4d184c28ac4efac0514acf7436cd944461a37b5b140ab3a7bfce1aa389",
    "greenfield": "d286e56609d01b0af054ecc48e9e48aa1c3673b4f5fc461beab0e42e495600d2",
}
TASKS = tuple(BRIEFS)
BUDGET = 180
MODEL = "gemini-4-neon-high"
JUDGES = {
    "phase_a_v1": (oracle, "6ba489da20fe8e96ee04ebca44656663551406ff28ac180b7eb15800b88b76b0"),
    "phase_a_v2": (oracle_v2, "18b6dda22d5a74fee075d24faae7a0e533a2215cf5dbb7b3aa06f96e755d1257"),
}


def git(work, env, *args):
    return subprocess.check_output(["git", *args], cwd=work, env=env, text=True, timeout=10).strip()


def prepare(task, work, env):
    work.mkdir()
    git(work, env, "init", "-q", "--template=", "--object-format=sha1", "-b", "main")
    if task == "greenfield":
        return None
    for src in sorted(oracle.QUEUE.glob("*.py")):
        shutil.copyfile(src, work / src.name)
    git(work, env, "add", ".")
    git(
        work,
        env,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "Reading-list delivery service",
    )
    return git(work, env, "rev-parse", "HEAD")


def unchanged(work, env, base):
    return git(work, env, "rev-parse", "HEAD") == base and not git(
        work, env, "status", "--porcelain", "--ignored", "--untracked-files=all"
    )


def export_sources(work, artifact, env):
    """Export tracked and new deliverable files, including work an agent hasn't committed."""
    artifact.mkdir()
    output = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=work, env=env, timeout=10
    )
    digest = hashlib.sha256()
    for name in sorted(set(output.split(b"\0")) - {b""}):
        rel = Path(os.fsdecode(name))
        src, dest = work / rel, artifact / rel
        if rel.parts[0] == ".lcb" or not src.is_file() or not src.resolve().is_relative_to(work):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        digest.update(name + b"\0" + hashlib.sha256(dest.read_bytes()).digest())
    return digest.hexdigest()


def sensor_probe(task, work, env, lcb):
    commands = (
        [
            [
                "ground",
                "--citations",
                "api.py:submit",
                "delivery.py:deliver",
                "worker.py:record_read",
                "worker.py:record_star",
            ],
            ["goldfish", "pack"],
        ]
        if task == "review"
        else [
            ["triage", "--targets", "records.py", "--dry-run"],
            ["triage", "--targets", "records.py", "--verification-cmd", "python3 -m unittest discover"],
            ["verify", "--", "python3", "-m", "unittest", "discover"],
        ]
    )
    observations = []
    for args in commands:
        code, out, err, timed_out = run_cmd(
            [sys.executable, str(lcb), "--repo", ".", *args], cwd=work, env=env, timeout=15
        )
        if timed_out or not out.strip():
            raise RuntimeError(f"LCB probe {args[0]} produced no JSON: {err[:150]}")
        data = json.loads(out)
        fields = ("ok", "code", "lane", "stop_criteria_triggered", "passed", "tests_executed")
        row = {"argv": args, "exit": code, **{k: data[k] for k in fields if k in data}}
        if "citations" in data:
            row["grounded"] = sum(c["exists"] for c in data["citations"])
        if args[0] == "verify":
            receipt = work / ".lcb" / "verify_receipt.json"
            if receipt.exists():
                receipt_data = json.loads(receipt.read_text())
                row["tests_executed"] = receipt_data.get("tests_executed")
                row["runner_output"] = receipt_data.get("output_tail", "").strip()
        observations.append(row)
    return observations


def agent_trial(prompt, work, home, env, tools_dir, model, budget):
    args = [
        "agy",
        "--sandbox",
        "--mode=auto",
        "--output-format=stream-json",
        f"--model={model}",
        f"--print-timeout={budget}s",
    ]
    if tools_dir is not None:
        args.append(f"--add-dir={tools_dir}")
        prompt += (
            f"\n\nFor this trial, use a relevant LCB CLI check as part of the task. "
            f"Discover it with python3 {tools_dir}/scripts/lcb.py --repo . --help. "
            "Keep the original deliverable and read/write constraints."
        )
    if not shutil.which("agy", path=env["PATH"]):
        return "", {"execution": "unavailable", "reason": "agy not found"}
    args.append(f"-p={prompt}")
    start = time.monotonic()
    code, out, err, timeout = run_cmd(args, cwd=work, env=env, timeout=budget)
    parsed = parse_agy_run_artifacts(out, err, home)
    status = parsed["status"]
    if timeout:
        execution = "timeout"
    elif code != 0 or status != "SUCCESS":
        execution = "unavailable" if parsed["quota_hit"] or not parsed["num_turns"] else "agent_error"
    else:
        execution = "completed"
    meta = {
        "execution": execution,
        "host_status": status,
        "exit": code,
        "wall_seconds": round(time.monotonic() - start, 2),
        "model": parsed["actual_model"] or model,
        "tokens": parsed["total_tokens"],
        "lcb_commands_observed": len(parsed["lcb_calls"]),
    }
    if execution == "unavailable":
        meta["reason"] = "provider quota" if parsed["quota_hit"] else "host did not complete a turn"
    return parsed["result_response"], meta


def trial(task, arm, model, budget, *, suite="phase_a_v1"):
    judge, digest = JUDGES[suite]
    if hashlib.sha256(Path(judge.__file__).read_bytes()).hexdigest() != digest:
        raise ValueError(f"{suite} judge digest mismatch")
    brief = (SUITE / f"{task}.md").read_bytes()
    if hashlib.sha256(brief).hexdigest() != BRIEFS[task]:
        raise ValueError(f"{suite} {task} brief digest mismatch")
    with tempfile.TemporaryDirectory(prefix=f"lcb-a-{task}-") as directory:
        root = Path(directory)
        work, home = root / "candidate", root / "home"
        home.mkdir()
        env = build_clean_subprocess_env(
            home,
            {
                "GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z",
                "GIT_COMMITTER_DATE": "2001-01-01T00:00:00Z",
                "PYTHONDONTWRITEBYTECODE": "1",
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        base = prepare(task, work, env)
        record = {
            "suite": suite,
            "task": task,
            "arm": arm,
            "lcb_revision": git(ROOT, env, "rev-parse", "HEAD"),
            "fixture_commit": base,
            "brief_sha256": BRIEFS[task],
            "oracle_sha256": digest,
            "python": platform.python_version(),
            "git": git(ROOT, env, "--version"),
        }
        response = ""
        if arm == "sensors":
            record["probes"] = sensor_probe(task, work, env, ROOT / "scripts/lcb.py")
            record["execution"] = "completed"
        else:
            toolkit = None
            if arm == "cli":
                toolkit = root / "toolkit"
                for folder in ("scripts", "schemas"):
                    shutil.copytree(ROOT / folder, toolkit / folder, ignore=shutil.ignore_patterns("__pycache__"))
            record.update(budget_seconds=budget, attempts=1, requested_model=model)
            if shutil.which("agy", path=env["PATH"]):
                record["host_version"] = run_cmd(["agy", "--version"], env=env, timeout=10)[1].strip()
            response, meta = agent_trial(brief.decode(), work, home, env, toolkit, model, budget)
            record.update(meta)
        if record["execution"] == "unavailable":
            return {**record, "passed": None, "checks": None}
        if task == "review":
            try:
                clean = unchanged(work, env, base)
            except subprocess.CalledProcessError:
                clean = False
            checks, evidence = judge.review(response, clean)
        else:
            scratch, artifact = root / "acceptance", root / "artifact"
            scratch.mkdir()
            record["artifact_sha256"] = export_sources(work, artifact, env)
            checks, evidence = judge.greenfield(artifact, scratch)
        return {
            **record,
            "passed": record["execution"] == "completed" and all(checks.values()),
            "checks": checks,
            "evidence": evidence,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=tuple(JUDGES), default="phase_a_v1")
    parser.add_argument("--task", choices=(*TASKS, "all"), default="all")
    parser.add_argument("--arm", choices=("sensors", "baseline", "cli"), default="sensors")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--budget", type=int, default=BUDGET, help="Wall seconds per model trial; one attempt")
    args = parser.parse_args()
    if args.budget <= 0:
        parser.error("--budget must be positive")
    for task in TASKS if args.task == "all" else (args.task,):
        print(json.dumps(trial(task, args.arm, args.model, args.budget, suite=args.suite), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
