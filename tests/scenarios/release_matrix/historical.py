"""Recheck historical Stage-H managed submissions without new model calls."""

import argparse
import concurrent.futures
import gzip
import hashlib
import json
import tempfile
from pathlib import Path

from matrix import PACKAGE, cli, git, save


def replay(source, corpus, output):
    with gzip.open(source / "answers.jsonl.gz", "rt") as f:
        answers = {r["id"]: r["content"] for r in map(json.loads, f)}
    jobs = [r for r in map(json.loads, (source / "runs.jsonl").read_text().splitlines()) if r["job"][2] == "stage_g"]

    def one(row):
        mode, name, _, seed = row["job"]
        text = answers.get(row["id"])
        result = {"id": row["id"], "previous_pass": row["pass"], "fresh_inferences": 0, "pass": False}
        if text is None or not text or row.get("timeout"):
            return {**result, "reason": "original_timeout_or_missing_artifact"}
        digest = hashlib.sha256(text.encode()).hexdigest()
        if digest != row["answer_sha256"]:
            raise ValueError("historical answer digest changed: " + row["id"])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            if mode == "review":
                path = corpus / "owners" / (name + "-contract.json")
                sha = json.loads(path.read_text())["sha"]
                save(work / "response.json", {"sha": sha, "text": text})
                rc, report = cli(
                    PACKAGE,
                    corpus / name,
                    "review",
                    "report",
                    "--ref",
                    sha,
                    "--contract",
                    path,
                    "--response",
                    work / "response.json",
                )
            else:
                repo = work / "project"
                repo.mkdir()
                brief = work / "brief.json"
                save(
                    brief,
                    {
                        "profile": "records-cli-v1",
                        "storage_format": {"portable": "json", "database": "sqlite", "stream": "jsonl"}[name],
                    },
                )
                rc, r = cli(PACKAGE, repo, "project", "init", "--brief", brief)
                if rc != 3 or r.get("first_failure") != "persist_sorted":
                    raise RuntimeError(r)
                (repo / "records.py").write_text(text)
                git(repo, "add", "records.py")
                git(repo, "commit", "--allow-empty", "-qm", "Saved Stage H submission")
                rc, report = cli(
                    PACKAGE, repo, "project", "accept", "--ref", "HEAD", "--brief", brief, "--seed", str(seed)
                )
            return {
                **result,
                "sha256": digest,
                "pass": rc == 0 and report.get("status") == "accepted",
                "status": report.get("status", report.get("code")),
                "problems": report.get("problems"),
            }

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        save(output, list(pool.map(one, jobs)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "corpus", "output"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    replay(args.source, args.corpus, args.output)
