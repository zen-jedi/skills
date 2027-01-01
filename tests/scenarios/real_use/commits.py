"""Run the finished-tree checks on real commits and ask the later history whether each objection was right.

    python3 commits.py --out DIR REPOSITORY...

The repositories are only read: every worker has its own shared clone under DIR.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import queue
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LCB = Path(__file__).resolve().parents[3] / "scripts/lcb.py"
SINCE, RATE, PER_REPO, SEARCH = "2026-11-20", 300, 120, 150
TEST = re.compile(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*\.py$|_test\.[a-z]+$|\.(test|spec)\.[jt]sx?$")


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, errors="replace")
    if check and done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr[:300]}")
    return done.stdout


def order(row: dict) -> str:
    return hashlib.sha256(row["commit"].encode()).hexdigest()


def select(repos: list[Path]) -> list[dict]:
    every = []
    for number, repo in enumerate(repos):
        rows, row = [], None
        log = git(repo, "log", "--all", "--no-merges", "--min-parents=1", f"--since={SINCE}", "--numstat", "--format=@%H %P")
        for line in log.splitlines():
            if line.startswith("@"):
                commit, parent = line[1:].split()
                rows.append(row := {"repo": number, "commit": commit, "parent": parent, "cuts": False})
            elif line.strip():
                _, gone, path = line.split("\t", 2)
                row["cuts"] |= gone not in ("-", "0") and bool(TEST.search(path))
        every += [{**r, "rank": i} for i, r in enumerate(sorted(rows, key=order))]
    ordered = sorted(every, key=order)
    rate = [r for r in ordered if r["rank"] < PER_REPO][:RATE]
    taken = {(r["repo"], r["commit"]) for r in rate}
    search = [r for r in ordered if r["cuts"] and (r["repo"], r["commit"]) not in taken][:SEARCH]
    return [{**r, "sample": "rate"} for r in rate] + [{**r, "sample": "search"} for r in search]


def ask(clone: Path, *args: str) -> dict:
    try:
        done = subprocess.run([sys.executable, str(LCB), "--repo", str(clone), *args], capture_output=True, text=True,
                              timeout=180, errors="replace")
        return json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        return {"error": "timeout", "code": "timeout"}
    except ValueError:
        return {"error": done.stderr[-300:], "code": "no_json"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("repos", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    jobs = select([r.resolve() for r in args.repos])
    (args.out / "selected.json").write_text(json.dumps(jobs))
    done = {json.loads(line)["commit"] for line in (args.out / "rows.jsonl").open()} if (args.out / "rows.jsonl").exists() else set()
    free: queue.Queue[int] = queue.Queue()
    for number in range(args.workers):
        free.put(number)

    def one(job: dict) -> dict:
        worker = free.get()
        try:
            clone = args.out / f"clone-{job['repo']}-{worker}"
            if not clone.exists():
                subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(args.repos[job["repo"]].resolve()), str(clone)],
                               check=True)
            # refs of other work trees are not cloned; the shared object store still has the commits
            git(clone, "checkout", "-q", "--force", "--detach", job["commit"])
            git(clone, "clean", "-ffdqx")
            return {**job, "guard": ask(clone, "guard", "--mode", "ci", "--base-ref", job["parent"]),
                    "ground": ask(clone, "ground", "--diff", f"{job['parent']}..{job['commit']}")}
        except (RuntimeError, subprocess.SubprocessError) as problem:
            return {**job, "failed": str(problem)[:300]}
        finally:
            free.put(worker)

    with ThreadPoolExecutor(args.workers) as pool, (args.out / "rows.jsonl").open("a") as sink:
        for row in pool.map(one, [j for j in jobs if j["commit"] not in done]):
            sink.write(json.dumps(row) + "\n")
            sink.flush()


if __name__ == "__main__":
    main()
