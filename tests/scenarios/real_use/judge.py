"""Ask the later history about every objection in rows.jsonl. Prints counts only.

    python3 judge.py --out DIR REPOSITORY...
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from commits import SINCE, git


def wilson(hits: int, total: int, z: float = 1.959964) -> list[float]:
    if not total:
        return [0.0, 1.0]
    rate, square = hits / total, z * z / total
    middle = (rate + square / 2) / (1 + square)
    half = z * ((rate * (1 - rate) + square / 4) / total) ** 0.5 / (1 + square)
    return [round(max(0.0, middle - half), 3), round(min(1.0, middle + half), 3)]


@lru_cache(None)
def reverted(repo: Path) -> frozenset[str]:
    text = git(repo, "log", "--all", "--format=%B")
    return frozenset(w.strip(".,") for line in text.splitlines() if "This reverts commit" in line for w in line.split())


@lru_cache(None)
def additions(repo: Path) -> dict[str, list[str]]:
    """Every commit that adds a test function, by the name of the function."""
    found: dict[str, list[str]] = {}
    commit = ""
    log = git(repo, "log", "--all", "--no-merges", f"--since={SINCE}", "--format=@%H", "-p", "-U0", "--no-renames",
              "-G", r"def test_", "--", "*.py")
    for line in log.splitlines():
        if re.fullmatch(r"@[0-9a-f]{40}", line):
            commit = line[1:]
        elif match := re.match(r"\+\s*(?:async )?def (test_\w+)\(", line):
            found.setdefault(match[1], []).append(commit)
    return found


def returned(repo: Path, commit: str, name: str) -> bool:
    """A descendant commit adds a test of this name again."""
    short = name.rsplit(".", 1)[-1].split("[")[0]
    return any(
        later != commit and subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", commit, later]).returncode == 0
        for later in additions(repo).get(short, ()))


@lru_cache(4096)
def text_at(repo: Path, commit: str, path: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{path}"], capture_output=True, text=True, errors="replace").stdout


@lru_cache(None)
def repaired(repo: Path, commit: str, doc: str, text: str) -> bool:
    """A descendant commit leaves the document in place with fewer mentions. Adding one more is no repair."""
    later = git(repo, "log", "--all", "--no-merges", f"--ancestry-path={commit}", f"^{commit}", "--format=%H", f"-S{text}", "--", doc,
                check=False).split()
    for after in later:
        now, before = text_at(repo, after, doc), text_at(repo, f"{after}^", doc)
        if now and now.count(text) < before.count(text):
            return True
    return False


def verdict(job: tuple[Path, dict]) -> dict:
    repo, row = job
    out = {"repo": row["repo"], "sample": row["sample"], "commit": row["commit"], "failed": row.get("failed"), "rules": {}}
    undone = row["commit"] in reverted(repo)
    guard = row.get("guard") or {}
    out["no_answer"] = [k for k in ("guard", "ground") if (row.get(k) or {}).get("code")]
    for item in guard.get("violations") or []:
        rule = out["rules"].setdefault(item["code"], {"items": 0, "real": 0})
        rule["items"] += 1
        if item["code"] == "weakened_test" and item.get("change") == "deleted" and item.get("function"):
            rule["real"] += rule["items"] <= 40 and returned(repo, row["commit"], item["function"])
        else:
            rule["real"] += undone
    drift = (row.get("ground") or {}).get("diff_drift") or {}
    for item in drift.get("stale_mentions") or []:
        rules = [out["rules"].setdefault(name, {"items": 0, "real": 0, "new": 0, "new_real": 0})
                 for name in ("ground", f"ground: {item.get('reason')}")]
        text, doc = item["mention"], item["doc"]
        old = text_at(repo, row["parent"], doc)
        gone = item.get("reason") in ("removed_or_renamed_symbol", "deleted_file")
        if text not in old or gone:  # this commit wrote the citation or broke its target
            fixed = repaired(repo, row["commit"], doc, text)
            for rule in rules:
                rule["new"] += 1
                rule["new_real"] += fixed
        for rule in rules:
            rule["items"] += 1
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("repos", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = [json.loads(line) for line in (args.out / "rows.jsonl").open()]
    for repo in args.repos:  # build the shared indexes before the threads start
        additions(repo), reverted(repo)
    with ThreadPoolExecutor(6) as pool:
        judged = list(pool.map(verdict, [(args.repos[r["repo"]], r) for r in rows]))
    (args.out / "judged.json").write_text(json.dumps(judged))
    report = {}
    for sample in ("rate", "search"):
        part = [r for r in judged if r["sample"] == sample and not r["failed"]]
        names = Counter(name for r in part for name in r["rules"])
        report[sample] = {"commits": len(part), "no_answer": Counter(k for r in part for k in r["no_answer"])}
        for name in names:
            hit = [r["rules"][name] for r in part if name in r["rules"]]
            real = sum(bool(h["real"] or h.get("new_real")) for h in hit)
            harmless = len(part) - real
            report[sample][name] = {
                "commits_refused": len(hit), "real": real, "harmless_refused": len(hit) - real,
                "harmless_rate": round((len(hit) - real) / harmless, 3) if harmless else None,
                "interval": wilson(len(hit) - real, harmless), "items": sum(h["items"] for h in hit),
            }
            if name.startswith("ground"):
                fresh = [h for h in hit if h["new"]]
                good = sum(bool(h["new_real"]) for h in fresh)
                report[sample][name]["only_new"] = {
                    "commits_refused": len(fresh), "real": good, "harmless_refused": len(fresh) - good,
                    "interval": wilson(len(fresh) - good, len(part) - good)}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
