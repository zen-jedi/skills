"""Count fix commits that carry a `Found-by` trailer. It only reports; no gate reads it.

Units are the commits on the first-parent chain of the branch (merged pull requests and direct
commits). Fix commits are the non-merge commits each unit brought in whose subject starts with
`fix`, `hotfix` or `revert`. See docs/found-by.md for the values.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections import Counter

VALUES = ("review", "tests", "ci", "audit", "owner", "live", "author", "other")
FIX = re.compile(r'^\s*(fix|hotfix|revert)(\([^)]*\))?!?:|^Revert "', re.IGNORECASE)
# One record per commit: hash, subject and every Found-by value, as scripts/lib/run_steps.py reads LCB-Wave.
RECORD = "%H%x1f%s%x1f%(trailers:key=Found-by,valueonly,unfold,separator=%x1e)%x1d"


def git(*args: str) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"found_by: git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout


def units(rev: str, since: str | None) -> list[tuple[str, str | None]]:
    """The first-parent chain, oldest first, as (commit, first parent or None)."""
    span = f"{since}..{rev}" if since else rev
    rows = [line.split() for line in git("log", "--first-parent", "--reverse", "--format=%H %P", span).splitlines()]
    return [(row[0], row[1] if len(row) > 1 else None) for row in rows if row]


def classify(values: list[str]) -> str:
    found = [value.strip().lower() for value in values if value.strip()]
    if not found:
        return "missing"
    return found[0] if len(found) == 1 and found[0] in VALUES else "invalid"


def fix_commits(rev: str, since: str | None) -> tuple[int, list[tuple[str, str, str]]]:
    """Unit count and (commit, subject, status) for every fix commit, in the order it reached the branch."""
    chain = units(rev, since)
    fixes = []
    for commit, parent in chain:
        span = f"{parent}..{commit}" if parent else commit
        log = git("log", "--no-merges", "--topo-order", "--reverse", f"--format={RECORD}", span)
        for record in filter(None, (part.strip("\n") for part in log.split("\x1d"))):
            sha, subject, trailers = record.split("\x1f")
            if FIX.search(subject):
                fixes.append((sha, subject, classify(trailers.split("\x1e"))))
    return len(chain), fixes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rev", default="origin/main", help="branch to read (default: origin/main)")
    parser.add_argument("--since", help="count only units that reached the branch after this commit")
    parser.add_argument("--first", type=int, help="count only the first N fix commits")
    parser.add_argument("--list", action="store_true", help="also print fix commits without a valid trailer")
    args = parser.parse_args()

    unit_count, fixes = fix_commits(args.rev, args.since)
    if args.first is not None:
        fixes = fixes[: max(args.first, 0)]
    total = len(fixes)
    counts = Counter(status for _, _, status in fixes)

    def row(count: int) -> str:
        return f"{count} ({100 * count / total if total else 0:.1f}%)"

    span = f"{args.since}..{args.rev}" if args.since else args.rev
    print(f"range: {span}, {unit_count} units on the first-parent chain")
    print(f"fix commits: {total}")
    print(f"with Found-by: {row(sum(counts[value] for value in VALUES))}")
    for value in VALUES:
        print(f"  {value:<7} {row(counts[value])}")
    print(f"invalid value: {row(counts['invalid'])}")
    print(f"no trailer: {row(counts['missing'])}")
    if args.list:
        for sha, subject, status in fixes:
            if status in ("invalid", "missing"):
                print(f"{sha[:12]} {status} {subject}")


if __name__ == "__main__":
    main()
