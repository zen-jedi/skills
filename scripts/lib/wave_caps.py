"""CI wave caps (Python 3 stdlib only): at most 10 non-test files per LCB-Wave commit.

Split from guard.py to honor its line contract: the wave-cap policy, its history read, and its refusal
vocabulary live here. guard.py still calls `ci_wave_caps` and reports `waves` unchanged."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .ci_guard import _resolve_commit_sha
from .git_ops import head_sha, run_git
from .scope_paths import _normalize_rel

WAVE_TOKEN = re.compile(r"[0-9a-f]{32}")  # run.schema.json `$defs/token`: what `uuid.uuid4().hex` gives
WAVE_REFUSALS = {
    "merge_commit": "a merge commit",
    "several_trailers": "more than one LCB-Wave trailer",
    "token_format": "the token is not 32 lowercase hex digits",
}


class WaveHistoryUnreadable(Exception):
    def __init__(self, what: str, stderr: str, commit: str | None) -> None:
        super().__init__(what)
        self.what, self.stderr, self.commit = what, stderr, commit


def wave_group(token: str | None, commit: str | None, paths: set[str]) -> dict[str, Any]:
    return {"token": token, "commit": commit, "nontest_count": len(paths), "nontest_files": sorted(paths)}


def wave_history(
    root: Path, ref: str | None, nontest: set[str]
) -> tuple[list[tuple[str, list[str], list[str]]], dict[str, set[str]]]:
    """`(commits, touched)`: each commit in `ref..HEAD` (range order) with its parents and `LCB-Wave` values, and
    for each commit with at most one parent the non-test files of `nontest` its own diff names."""
    base = _resolve_commit_sha(root, ref) if ref and ".." not in ref else None
    cur = head_sha(root)
    commits: list[tuple[str, list[str], list[str]]] = []
    touched: dict[str, set[str]] = {}
    if not (base and cur):
        return commits, touched
    fmt = "--format=%H %P%x1f%(trailers:key=LCB-Wave,valueonly,unfold)"
    log = run_git(root, ["log", "-z", "--no-show-signature", "--reverse", "--topo-order", fmt, f"{base}..{cur}"])
    if log.returncode != 0:
        raise WaveHistoryUnreadable(f"the commits after {ref}", log.stderr, None)
    for record in filter(None, log.stdout.split("\0")):
        ids, _, values = record.partition("\x1f")
        sha, *parents = ids.split()
        # One line per trailer: "" is no trailer, "\n" is one empty value.
        commits.append((sha, parents, values.removesuffix("\n").split("\n") if values else []))
        if len(parents) <= 1:
            args = ["-c", "core.quotePath=false", "diff-tree", "--no-commit-id", "-r", "--root", "--no-renames",
                    "--name-only", "-z", sha]
            res = run_git(root, args)
            if res.returncode != 0:
                raise WaveHistoryUnreadable(f"the diff of commit {sha}", res.stderr, sha)
            touched[sha] = {_normalize_rel(p) for p in res.stdout.split("\0") if p} & nontest
    return commits, touched


def wave_cap_violations(waves: list[dict[str, Any]]) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for group in waves:
        if group["nontest_count"] <= 10:
            continue
        if group["token"] is not None:
            violations.append({
                "code": "nontest_file_cap_exceeded",
                "message": f"LCB-Wave {group['token']} (commit {group['commit']}) modified {group['nontest_count']} "
                "non-test files, exceeding cap 10",
                "path": None,
                "wave": group["token"],
                "commit": group["commit"],
            })
        else:
            where = " outside LCB waves" if len(waves) > 1 else ""
            violations.append({
                "code": "nontest_file_cap_exceeded",
                "message": f"Modified {group['nontest_count']} non-test files{where}, exceeding cap 10",
                "path": None,
            })
    return violations


def ci_wave_caps(
    root: Path, ref: str | None, nontest_files: list[str], working_changed: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Cap each wave commit in `ref..HEAD` at 10 non-test files, and everything else together at 10.

    A wave is a commit with at most one parent and exactly one well-formed `LCB-Wave` token that no other commit
    in the range carries (lcb makes one commit per claim; the first wave of an unborn run is a root commit).
    Each path of the final change counts in every group whose commits name it; a path no such commit names
    and every uncommitted change count in the shared group, so no path escapes every cap. A history lcb
    cannot read is refused, and the whole change then gets one cap, as before waves.
    """
    nontest = set(nontest_files)
    try:
        commits, touched = wave_history(root, ref, nontest)
    except WaveHistoryUnreadable as exc:
        waves = [wave_group(None, None, nontest)]
        unreadable = {
            "code": "wave_history_unreadable",
            "message": f"Cannot read {exc.what} ({exc.stderr.strip() or 'git failed'}), so lcb cannot attribute "
            "files to waves; the whole change gets one cap of 10",
            "path": None,
            "commit": exc.commit,
        }
        return [unreadable, *wave_cap_violations(waves)], waves
    violations: list[dict[str, Any]] = []
    by_token: dict[str, list[str]] = {}  # every commit that yields exactly one well-formed token, merges included
    refused: set[str] = set()
    for sha, parents, tokens in commits:
        well_formed = len(tokens) == 1 and WAVE_TOKEN.fullmatch(tokens[0]) is not None
        if well_formed:
            by_token.setdefault(tokens[0], []).append(sha)
        reason = None
        if len(parents) > 1 and tokens:
            reason = "merge_commit"
        elif len(tokens) > 1:
            reason = "several_trailers"
        elif tokens and not well_formed:
            reason = "token_format"
        if reason is not None:
            refused.add(sha)
            violations.append({
                "code": "invalid_wave_trailer",
                "message": f"Commit {sha} has an LCB-Wave trailer lcb does not write ({WAVE_REFUSALS[reason]}); "
                "its files count with the commits without a trailer",
                "path": None,
                "commit": sha,
                "reason": reason,
            })
    wave_of: dict[str, str] = {}
    for tok, shas in by_token.items():
        if len(shas) == 1:
            if shas[0] not in refused:
                wave_of[shas[0]] = tok
            continue
        violations.append({
            "code": "wave_token_reused",
            "message": f"LCB-Wave {tok} is on {len(shas)} commits, and lcb writes each token on one commit; their "
            "files count with the commits without a trailer",
            "path": None,
            "wave": tok,
            "commits": shas,
        })
    waves = [wave_group(wave_of[sha], sha, touched[sha]) for sha, _p, _t in commits if sha in wave_of]
    shared = nontest - set().union(*touched.values())
    shared |= nontest & working_changed
    shared |= set().union(*(paths for sha, paths in touched.items() if sha not in wave_of))
    waves.append(wave_group(None, None, shared))
    return violations + wave_cap_violations(waves), waves
