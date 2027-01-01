"""Does `prove-test` see what plain pytest sees: a changed test that already passes on the old code?

    python3 prove.py --out DIR REPOSITORY...

Each run is isolated: no network, a private /tmp, the repository read-only and only a shared clone writable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from commits import LCB, SINCE, TEST, git, order

COUNT, SECONDS = 40, 240


def select(repos: list[Path]) -> list[dict]:
    rows = []
    for number, repo in enumerate(repos):
        log = git(repo, "log", "--all", "--no-merges", "--min-parents=1", f"--since={SINCE}", "--name-status",
                  "--format=@%H %P %s")
        for block in log.split("\n@"):
            head, *files = block.lstrip("@").splitlines()
            commit, parent, subject = (head.split(" ", 2) + [""])[:3]
            kept = [f.split("\t")[-1] for f in files if "\t" in f and not f.startswith("D")]
            tests = [f for f in kept if re.search(r"(^|/)test_[^/]*\.py$|_test\.(py|go)$", f)]
            code = [f for f in kept if re.search(r"\.(py|go)$", f) and not TEST.search(f)]
            if re.search(r"\bfix", subject, re.I) and tests and code:
                rows.append({"repo": number, "commit": commit, "parent": parent, "tests": tests[:5]})
    return sorted(rows, key=order)[:COUNT]


def boxed(repo: Path, clone: Path, argv: list[str]) -> subprocess.CompletedProcess:
    home = Path.home()
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/", "/", "--proc", "/proc",
            "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", str(home), "--ro-bind", str(repo), str(repo)]
    for extra in (".local/share/uv", ".nvm"):  # interpreters a virtual environment may point to
        if (home / extra).is_dir():
            args += ["--ro-bind", str(home / extra), str(home / extra)]
    args += ["--bind", str(clone), str(clone), "--ro-bind", str(LCB.parents[1]), str(LCB.parents[1]), "--chdir", str(clone),
             "--clearenv"]
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": "src:."}  # relative: prove-test runs the old code in a directory of its own
    args += [x for key, value in env.items() for x in ("--setenv", key, value)]
    return subprocess.run([*args, *argv], capture_output=True, text=True, errors="replace", timeout=2 * SECONDS,
                          stdin=subprocess.DEVNULL)


def one(job: dict, repos: list[Path], out: Path) -> dict:
    repo = repos[job["repo"]]
    if job["tests"][0].endswith(".go"):
        return {**job, "skipped": "go"}
    clone = out / f"prove-{job['commit'][:12]}"
    python = next((str(p) for p in (repo / ".venv/bin/python", repo / "venv/bin/python") if p.exists()), "/usr/bin/python3")
    run = [python, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", *job["tests"]]
    row = dict(job)
    try:
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(repo), str(clone)], check=True)
        git(clone, "checkout", "-q", "--force", "--detach", job["commit"])
        row["new"] = boxed(repo, clone, ["timeout", str(SECONDS), *run]).returncode
        tests = [x for t in job["tests"] for x in ("--test", t)]
        done = boxed(repo, clone, ["python3", str(LCB), "--repo", ".", "prove-test", "--base-ref", job["parent"], *tests,
                                   "--", *run])
        try:
            reply = json.loads(done.stdout)
        except ValueError:
            reply = {"error": (done.stdout + done.stderr)[-300:]}
        row["prove"] = {k: reply.get(k) for k in ("ok", "verdict", "reason", "code", "error")}
        git(clone, "checkout", "-q", "--force", "--detach", job["parent"])
        git(clone, "clean", "-ffdqx")
        git(clone, "checkout", "-q", job["commit"], "--", *job["tests"])
        row["old"] = boxed(repo, clone, ["timeout", str(SECONDS), *run]).returncode
        if len(job["tests"]) > 1:  # prove-test wants every file to fail on the old code, so judge every file as well
            row["old_files"] = [boxed(repo, clone, ["timeout", str(SECONDS), *run[:-len(job["tests"])], t]).returncode
                                for t in job["tests"]]
    except (subprocess.SubprocessError, RuntimeError) as problem:
        row["failed"] = str(problem)[:300]
    subprocess.run(["rm", "-rf", str(clone)])
    return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("repos", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--only", nargs="*", help="commits of the sample to repeat")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    repos = [r.resolve() for r in args.repos]
    jobs = [j for j in select(repos) if not args.only or j["commit"] in args.only]
    with ThreadPoolExecutor(args.workers) as pool, (args.out / "prove.jsonl").open("w") as sink:
        for row in pool.map(lambda job: one(job, repos, args.out), jobs):
            sink.write(json.dumps(row) + "\n")
            sink.flush()


if __name__ == "__main__":
    os.nice(5)
    main()
