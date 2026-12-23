"""LCB triage subsystem: churn, temporal coupling, package seams, stop-criteria, and scope lock."""

from __future__ import annotations

import argparse
import ast
import functools
import heapq
import json
import os
import re
import shutil
import stat
import warnings
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any

from . import c_source
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    WORKTREE_RECORDS,
    LcbError,
    git_state_dir,
    head_sha,
    is_empty_mount_point,
    is_sandbox_placeholder,
    is_test_path,
    json_emit,
    read_regular_file,
    realpath_in_repo,
    recheck_git_dirs,
    repo_root,
    run_git,
    untracked_placeholder_test,
    write_state_file,
)

_NON_SOURCE_EXTS = frozenset(
    {
        ".md",
        ".markdown",
        ".mdx",
        ".txt",
        ".rst",
        ".adoc",
        ".json",
        ".jsonc",
        ".json5",
        ".lock",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".pdf",
        ".map",
    }
)

_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lockb",
        "bun.lock",
        "cargo.lock",
        "poetry.lock",
        "pipfile.lock",
        "uv.lock",
        "gemfile.lock",
        "composer.lock",
        "go.sum",
        "flake.lock",
    }
)

_PKG_MANIFESTS = ("package.json", "pyproject.toml", "Cargo.toml", "go.mod")
_PY_EXTS = frozenset({".py", ".pyi"})
_TS_JS_EXTS = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
_GENERIC_LAYOUT_DIRS = frozenset({"src", "lib", "tests", "test", "__tests__", "dist", "build"})
_IGNORED_WALK_DIRS = frozenset({".git", ".lcb", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "dist"})

_TS_COMMENT_BLOCK_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_TS_COMMENT_LINE_RE = re.compile(r"//[^\n]*")
_TS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^;"']*?\s+from\s+)?['"]([^'"]+)['"]"""
    r"""|(?:require|import)\(\s*['"]([^'"]+)['"]\s*\)""",
    re.MULTILINE,
)
_TS_LINE_IMPORT_RE = re.compile(
    r"""(?:(?:import|export)\b[^'"\n]*?\bfrom\s+|(?:import|export)\s+|(?:require|import)\s*\(\s*|\}\s*from\s+)['"]([^'"]+)['"]"""
)
_TS_BRANCH_RE = re.compile(
    r"\b(?:if|else\s+if|switch|catch|enum)\b|:\s*boolean\b|=\s*(?:true|false)\b"
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_rel(rel: str) -> str:
    cleaned = rel.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/")


def _is_lcb_path(relpath: str) -> bool:
    norm = _normalize_rel(relpath)
    return norm == ".lcb" or norm.startswith(".lcb/")


def _is_source_churn_file(relpath: str) -> bool:
    norm = _normalize_rel(relpath)
    if not norm or _is_lcb_path(norm):
        return False
    posix = PurePosixPath(norm)
    name_lower = posix.name.lower()
    if name_lower in _LOCKFILE_NAMES:
        return False
    if name_lower.endswith(".min.js") or name_lower.endswith(".min.css"):
        return False
    if posix.suffix.lower() in _NON_SOURCE_EXTS:
        return False
    return True


def _glob_class(members: str) -> str:
    """Regex body of a glob class: every member escaped, `-` raw only between two members (a range)."""
    out: list[str] = []
    i = 0
    while i < len(members):
        out.append(re.escape(members[i]))
        if i + 2 < len(members) and members[i + 1] == "-":
            out.append("-" + re.escape(members[i + 2]))
            i += 3
        else:
            i += 1
    return "".join(out)


@functools.lru_cache(maxsize=512)
def _glob_to_regex(pattern: str, legacy: bool = False) -> re.Pattern[str]:
    norm = _normalize_rel(pattern)
    if pattern.replace("\\", "/").endswith("/"):
        norm = f"{norm}/**" if norm else "**"
    parts: list[str] = ["^"]
    i = 0
    n = len(norm)
    while i < n:
        ch = norm[i]
        if ch == "*":
            if i + 1 < n and norm[i + 1] == "*":
                if i + 2 < n and norm[i + 2] == "/":
                    parts.append("(?:.+/)?")
                    i += 3
                    continue
                if i > 0 and norm[i - 1] == "/":
                    parts.append(".*")
                else:
                    parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
        elif ch == "?":
            parts.append("[^/]")
        elif ch == "[" and legacy:
            # The class-only translation before P11.U2, kept so a pattern never matches less than it did.
            end = norm.find("]", i + 1)
            if end == -1:
                parts.append(re.escape(ch))
            else:
                body = norm[i + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                parts.append(f"[{body}]")
                i = end
        elif ch == "[":
            end = norm.find("]", i + 1)
            body = norm[i + 1 : end] if end != -1 else ""
            negate = body[:1] in ("!", "^")
            members = body[1:] if negate else body
            if not members:
                # An unclosed `[`, or `[]`, `[!]`, `[^]` with no class member, is literal text.
                stop = i if end == -1 else end
                parts.append(re.escape(norm[i : stop + 1]))
                i = stop
            else:
                # A bracket expression matches one character of its class, or its own literal text
                # (`app/users/[id]/page.tsx` names a Next.js dynamic segment).
                parts.append(f"(?:{re.escape(norm[i : end + 1])}|[{'^' if negate else ''}{_glob_class(members)}])")
                i = end
        else:
            parts.append(re.escape(ch))
        i += 1
    parts.append("$")
    return re.compile("".join(parts))


@functools.lru_cache(maxsize=512)
def _legacy_glob_regex(pattern: str) -> re.Pattern[str] | None:
    """The pre-P11.U2 translation of a bracket pattern, or None where it did not compile."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        try:
            return _glob_to_regex(pattern, legacy=True)
        except re.error:
            return None


def _glob_syntax_problem(pattern: str) -> str | None:
    """Why `pattern` cannot compile as a glob (a reversed bracket range such as `[z-a]`), or None.

    The shared boundary check for a user-supplied glob: `policy.validate_policy`, `scope_rules.validate_scope`
    and triage's own target / allowed-path / locked-test inputs refuse it here with an exact code, so no
    later `_matches_glob` call dies on a runtime `re.error` that denies the whole call unstructured. Only a
    pattern the matcher cannot compile is refused; valid classes, wildcards and literals are untouched.
    """
    try:
        _glob_to_regex(pattern)
    except re.error as exc:
        return str(exc)
    return None


def _matches_glob(relpath: str, pattern: str) -> bool:
    norm_path = _normalize_rel(relpath)
    norm_pat = _normalize_rel(pattern)
    if not norm_pat:
        return False
    if norm_path == norm_pat:
        return True
    if not any(ch in norm_pat for ch in "*?[") and not pattern.replace("\\", "/").endswith("/"):
        return norm_path == norm_pat or norm_path.startswith(f"{norm_pat}/")
    if _glob_to_regex(pattern).match(norm_path):
        return True
    # A protected, locked or allowed bracket pattern never covers less than before P11.U2.
    legacy = _legacy_glob_regex(pattern) if "[" in norm_pat else None
    return bool(legacy and legacy.match(norm_path))


def _list_repo_and_untracked_files(
    root: Path,
    resolved_base: str | None,
    current_head: str | None = None,
) -> tuple[list[str], list[str]]:
    """Return (all_repo_files, untracked_files) without redundant git subprocesses."""
    found: set[str] = set()
    untracked: set[str] = set()
    res_tracked = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-z"])
    if res_tracked.returncode == 0 and res_tracked.stdout:
        for item in res_tracked.stdout.split("\0"):
            norm = _normalize_rel(item)
            if norm and not _is_lcb_path(norm):
                found.add(norm)
    res_untracked = run_git(
        root, ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"]
    )
    if res_untracked.returncode == 0 and res_untracked.stdout:
        is_placeholder = untracked_placeholder_test(root)
        for item in res_untracked.stdout.split("\0"):
            norm = _normalize_rel(item)
            if norm and not _is_lcb_path(norm) and not is_placeholder(item):
                found.add(norm)
                untracked.add(norm)
    if resolved_base and resolved_base != current_head:
        res_tree = run_git(
            root, ["-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", "-z", resolved_base]
        )
        if res_tree.returncode == 0 and res_tree.stdout:
            for item in res_tree.stdout.split("\0"):
                norm = _normalize_rel(item)
                if norm and not _is_lcb_path(norm):
                    found.add(norm)
    return sorted(found), sorted(untracked)


def _list_repo_files(root: Path, resolved_base: str | None) -> list[str]:
    """Return sorted repo-relative files from working tree (tracked + untracked non-ignored) and base_ref."""
    repo_files, _ = _list_repo_and_untracked_files(root, resolved_base)
    return repo_files


def _git_grep_files(
    root: Path,
    patterns: list[str],
    *,
    word_regexp: bool = False,
    pathspecs: list[str] | None = None,
) -> set[str] | None:
    """Run fast fixed-string `git grep -l -F -z` and return matching repo-relative paths, or None on git error."""
    cleaned = [p for p in dict.fromkeys(patterns) if p]
    if not cleaned:
        return set()
    git_args = ["-c", "core.quotePath=false", "grep", "-l", "-F", "-z"]
    if word_regexp:
        git_args.append("-w")
    for pat in cleaned:
        git_args.extend(["-e", pat])
    if pathspecs:
        git_args.append("--")
        git_args.extend(pathspecs)
    res = run_git(root, git_args)
    if res.returncode == 1:
        return set()
    if res.returncode != 0:
        return None
    matched: set[str] = set()
    if res.stdout:
        for item in res.stdout.split("\0"):
            norm = _normalize_rel(item)
            if norm and not _is_lcb_path(norm):
                matched.add(norm)
    return matched


def _git_grep_matching_lines(
    root: Path,
    patterns: list[str],
) -> dict[str, list[str]] | None:
    """Run fast `git grep -F -z` returning {relpath: [matching_lines]} or None on git error."""
    cleaned = [p for p in dict.fromkeys(patterns) if p]
    if not cleaned:
        return {}
    git_args = ["-c", "core.quotePath=false", "grep", "-F", "-z"]
    for pat in cleaned:
        git_args.extend(["-e", pat])
    res = run_git(root, git_args)
    if res.returncode == 1:
        return {}
    if res.returncode != 0:
        return None
    by_file: dict[str, list[str]] = defaultdict(list)
    if res.stdout:
        for raw_line in res.stdout.splitlines():
            nul = raw_line.find("\0")
            if nul == -1:
                continue
            norm = _normalize_rel(raw_line[:nul])
            if norm and not _is_lcb_path(norm):
                by_file[norm].append(raw_line[nul + 1 :])
    return by_file


def _walk_dir_files(root: Path, dir_rel: str) -> list[str]:
    base_dir = root if dir_rel in ("", ".") else (root / dir_rel)
    results: list[str] = []
    if not base_dir.is_dir():
        return results
    for cur_root, dirs, files in os.walk(base_dir):
        dirs[:] = sorted(d for d in dirs if d not in _IGNORED_WALK_DIRS)
        cur_path = Path(cur_root)
        for fname in sorted(files):
            fpath = cur_path / fname
            if fpath.is_symlink():
                try:
                    resolved = fpath.resolve(strict=False)
                except OSError:
                    continue
                if not resolved.is_relative_to(root):
                    continue
            rel = _normalize_rel(fpath.relative_to(root).as_posix())
            if rel and not _is_lcb_path(rel):
                results.append(rel)
    return results


def _literal_target(root: Path, raw: str) -> tuple[str, bool]:
    """Resolve the entire file path, including a final link and any uncreated suffix."""
    def invalid(why: str, status: int = EXIT_CLI_ERROR) -> LcbError:
        return LcbError(f"Invalid literal target {raw!r}: {why}", status,
                        code="invalid_target", details={"target": raw})

    def check(spelling: str) -> None:
        if _is_lcb_path(spelling):
            raise invalid("internal .lcb path", EXIT_POLICY_FAIL)
        if (spelling != spelling.strip() or any(c in spelling for c in "*?\\")
                or _glob_syntax_problem(spelling)):
            raise invalid("use a single file path without wildcards or malformed classes")

    if Path(raw).is_absolute():
        raise LcbError(f"Literal target must be repository relative: {raw!r}", EXIT_POLICY_FAIL,
                       code="path_escapes_repo", details={"target": raw})
    if raw.split("/")[-1] in ("", ".", ".."):
        raise invalid("expected a file basename")
    check(raw)
    try:
        resolved = realpath_in_repo(root, raw)
        rel = resolved.relative_to(root).as_posix()
        check(rel)
        try:
            info = resolved.lstat()
        except FileNotFoundError:
            return rel, True
    except (OSError, RuntimeError) as exc:
        raise invalid("cannot resolve file path") from exc
    if not stat.S_ISREG(info.st_mode):
        raise invalid("expected a regular file")
    return rel, False


def _resolve_targets(
    root: Path,
    raw_targets: list[str],
    repo_files: list[str],
    *, literal_targets: list[str] | None = None,
) -> tuple[list[str], list[str], list[str], set[str], set[str]]:
    """Resolve CLI targets into (expanded_files, default_allowed_globs, warnings, planned_targets,
    literal_file_paths)."""
    expanded: list[str] = []
    seen_files: set[str] = set()
    allowed_globs: list[str] = []
    seen_globs: set[str] = set()
    warnings: list[str] = []
    planned_targets: set[str] = set()
    # File paths this function adds to `allowed_globs` (P13.U9): each also becomes a `literal_paths`
    # entry when its text holds a glob character, so the scope admits that file only.
    literal_files: set[str] = set()

    def _add_file(rel: str) -> None:
        if rel not in seen_files:
            seen_files.add(rel)
            expanded.append(rel)

    def _add_glob(pat: str) -> None:
        if pat not in seen_globs:
            seen_globs.add(pat)
            allowed_globs.append(pat)

    repo_file_set = set(repo_files)
    for raw in raw_targets:
        has_glob = any(ch in raw for ch in "*?[") and _normalize_rel(raw) not in repo_file_set
        if has_glob:
            norm_pat = _normalize_rel(raw)
            problem = _glob_syntax_problem(norm_pat)
            if problem is not None:
                raise LcbError(
                    f"Target glob {raw!r} is not a valid glob: {problem}",
                    EXIT_CLI_ERROR,
                    code="invalid_target",
                    details={"target": raw, "problem": problem},
                )
            prefix = raw.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/\\")
            if prefix:
                realpath_in_repo(root, prefix)
            matches = [f for f in repo_files if _matches_glob(f, norm_pat)]
            if not matches:
                raise LcbError(
                    f"Target glob matched no repository files: {raw}",
                    EXIT_CLI_ERROR,
                    code="missing_target",
                    details={"target": raw},
                )
            _add_glob(norm_pat)
            for match in matches:
                _add_file(match)
            continue

        resolved = realpath_in_repo(root, raw)
        rel = _normalize_rel(resolved.relative_to(root).as_posix()) if resolved != root else "."
        if rel and _is_lcb_path(rel):
            raise LcbError(
                f"Cannot target internal .lcb path: {raw}",
                EXIT_POLICY_FAIL,
                code="invalid_target",
                details={"target": raw},
            )
        if resolved.is_dir():
            dir_glob = "**" if rel == "." else f"{rel}/**"
            _add_glob(dir_glob)
            dir_files = _walk_dir_files(root, rel)
            if not dir_files and rel != ".":
                prefix = f"{rel}/"
                dir_files = [f for f in repo_files if f.startswith(prefix)]
            if not dir_files:
                warnings.append(f"Target directory contains no files: {rel}")
            for df in dir_files:
                _add_file(df)
        elif resolved.is_file() or rel in repo_file_set:
            _add_file(rel)
            _add_glob(rel)
            if any(ch in rel for ch in _GLOB_CHARS):
                literal_files.add(rel)
        elif (
            rel not in ("", ".")
            and not raw.replace("\\", "/").endswith("/")
            and resolved.parent.is_dir()
            and resolved.parent.resolve(strict=True).is_relative_to(root)
        ):
            _add_file(rel)
            _add_glob(rel)
            planned_targets.add(rel)
        else:
            raise LcbError(
                f"Target path does not exist in repository: {raw}",
                EXIT_CLI_ERROR,
                code="missing_target",
                details={"target": raw},
            )

    if literal_targets:
        from .scope_rules import allowed_by_scope

        ordinary = {"allowed_paths": allowed_globs.copy(), "literal_paths": sorted(literal_files)}
        for raw in literal_targets:
            rel, planned = _literal_target(root, raw)
            if allowed_by_scope(rel, ordinary):
                raise LcbError(f"Literal target {raw!r} overlaps --targets", EXIT_CLI_ERROR,
                               code="invalid_target", details={"target": raw})
            _add_file(rel)
            _add_glob(rel)
            literal_files.add(rel)
            if planned:
                planned_targets.add(rel)
    return expanded, allowed_globs, warnings, planned_targets, literal_files


def _resolve_base_ref(root: Path, base_ref: str) -> tuple[str, str | None]:
    """Return (scope_base_ref, resolved_commit_sha_or_none)."""
    current_head = head_sha(root)
    if current_head is None and base_ref == "HEAD":
        return "HEAD", None
    res = run_git(root, ["rev-parse", "--verify", f"{base_ref}^{{commit}}"])
    if res.returncode != 0 or not res.stdout.strip():
        raise LcbError(
            f"Invalid --base-ref '{base_ref}': cannot resolve commit",
            EXIT_CLI_ERROR,
            code="invalid_base_ref",
            details={"base_ref": base_ref, "stderr": res.stderr.strip()},
        )
    sha = res.stdout.strip()
    return sha, sha


def _dirty_status_paths(root: Path, *, untracked: bool = True, literal_names: bool = False) -> list[str]:
    """Return dirty working tree paths from git status --porcelain -z, excluding .lcb/.

    Literal names are for display only. Filter on the same normalized paths the guard uses.
    With `untracked=False`, only tracked files that differ from HEAD (staged or not) are returned.
    """
    # Untracked files one by one (`all`): a `dir/` entry would hide whether it holds only sandbox placeholders.
    cmd = ["-c", "core.quotePath=false", "status", "--porcelain", "-z"]
    cmd.append("--untracked-files=all" if untracked else "--untracked-files=no")
    res = run_git(root, cmd, check=True)
    raw = res.stdout
    if not raw:
        return []
    is_placeholder = untracked_placeholder_test(root)
    tokens = raw.split("\0")
    dirty: list[str] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry:
            continue
        status_code = entry[:2]
        path_part = entry[3:] if len(entry) > 3 else ""
        norm = _normalize_rel(path_part)
        if status_code[0] in ("R", "C") and idx < len(tokens):
            old_path = tokens[idx]
            orig = _normalize_rel(old_path)
            idx += 1
            if orig and not _is_lcb_path(orig):
                dirty.append(old_path if literal_names else orig)
        if status_code == "??" and is_placeholder(path_part):
            continue  # an untracked sandbox placeholder (`git_ops.is_sandbox_placeholder`)
        if norm and not _is_lcb_path(norm):
            dirty.append(path_part if literal_names else norm)
    return dirty


def _dirty_warning(paths: list[str]) -> str:
    """Keep filenames quoted, including terminal controls, and bound the rendered size."""
    def display(path: str) -> str:
        prefix = path[:120]
        while len(json.dumps(prefix)) > 122:
            prefix = prefix[:-1]
        return json.dumps(prefix) + ("..." if len(prefix) < len(path) else "")

    sample = heapq.nsmallest(5, paths)
    remainder = len(paths) - len(sample)
    names = ", ".join(display(path) for path in sample)
    if remainder:
        names += f" and {remainder} more"
    noun = "path" if len(paths) == 1 else "paths"
    return f"mixed_tidy_and_fix found {len(paths)} dirty {noun} ({names})."


def _parse_git_log_commits(
    root: Path,
    resolved_base: str | None,
    since_commits: int,
    target_files: list[str] | None = None,
) -> list[tuple[str, int, list[tuple[str, int, int]]]]:
    """Parse git log commit history fast using --name-only + target-scoped --numstat."""
    if resolved_base is None:
        return []
    res = run_git(
        root,
        [
            "-c",
            "core.quotePath=false",
            "log",
            f"-n{since_commits}",
            "--name-only",
            "--format=%H%x09%ct",
            "--no-renames",
            resolved_base,
        ],
        check=True,
    )
    raw_commits: list[tuple[str, int, list[str]]] = []
    cur_sha: str | None = None
    cur_ts = 0
    cur_paths: list[str] = []

    for line in res.stdout.splitlines():
        if not line:
            continue
        if "\t" in line:
            parts = line.split("\t")
            if len(parts) == 2 and len(parts[0]) >= 40 and parts[1].isdigit():
                if cur_sha is not None:
                    raw_commits.append((cur_sha, cur_ts, cur_paths))
                cur_sha = parts[0]
                cur_ts = int(parts[1])
                cur_paths = []
                continue
        if cur_sha is not None:
            fpath = _normalize_rel(line)
            if fpath and not _is_lcb_path(fpath):
                cur_paths.append(fpath)

    if cur_sha is not None:
        raw_commits.append((cur_sha, cur_ts, cur_paths))

    # Fetch exact insertions/deletions only for commits touching target_files.
    numstat_map: dict[tuple[str, str], tuple[int, int]] = {}
    if target_files:
        target_set = set(target_files)
        hit_shas = [sha for sha, _ts, paths in raw_commits if any(p in target_set for p in paths)]
        if hit_shas:
            ns_res = run_git(
                root,
                [
                    "-c",
                    "core.quotePath=false",
                    "log",
                    "--no-walk",
                    "--numstat",
                    "--format=%H%x09%ct",
                    "--no-renames",
                    *hit_shas,
                    "--",
                    *target_files,
                ],
                check=False,
            )
            if ns_res.returncode == 0 and ns_res.stdout:
                ns_sha: str | None = None
                for line in ns_res.stdout.splitlines():
                    if not line:
                        continue
                    parts = line.split("\t")
                    if len(parts) == 2 and len(parts[0]) >= 40 and parts[1].isdigit():
                        ns_sha = parts[0]
                    elif len(parts) >= 3 and ns_sha is not None:
                        added = int(parts[0]) if parts[0].isdigit() else 0
                        deleted = int(parts[1]) if parts[1].isdigit() else 0
                        fpath = _normalize_rel("\t".join(parts[2:]))
                        if fpath:
                            numstat_map[(ns_sha, fpath)] = (added, deleted)

    commits: list[tuple[str, int, list[tuple[str, int, int]]]] = []
    for sha, ts, paths in raw_commits:
        entries = [(fp, *numstat_map.get((sha, fp), (0, 0))) for fp in paths]
        commits.append((sha, ts, entries))
    return commits


def _compute_churn_and_coupling(
    commits: list[tuple[str, int, list[tuple[str, int, int]]]],
    target_files: list[str],
    repo_files: list[str],
    min_cochanges: int,
    min_ratio: float,
) -> tuple[dict[str, Any], dict[str, Any], float, list[dict[str, Any]]]:
    """Compute raw_churn, source_churn, hotspot_percentile, and temporal_coupling."""
    target_set = set(target_files)
    repo_file_set = set(repo_files)

    raw_commits: dict[str, int] = defaultdict(int)
    raw_ins: dict[str, int] = defaultdict(int)
    raw_del: dict[str, int] = defaultdict(int)
    src_commits: dict[str, int] = defaultdict(int)
    src_ins: dict[str, int] = defaultdict(int)
    src_del: dict[str, int] = defaultdict(int)

    target_raw_commit_count = 0
    target_raw_ins = 0
    target_raw_del = 0
    target_src_commit_count = 0
    target_src_ins = 0
    target_src_del = 0

    nonbulk_target_commits: dict[str, int] = defaultdict(int)
    cochange_counts: dict[tuple[str, str], int] = defaultdict(int)

    for _sha, _ts, file_entries in commits:
        touched_paths = {fp for fp, _, _ in file_entries}
        hit_raw = False
        hit_src = False

        for fp, added, deleted in file_entries:
            raw_commits[fp] += 1
            raw_ins[fp] += added
            raw_del[fp] += deleted
            is_src = _is_source_churn_file(fp)
            if is_src:
                src_commits[fp] += 1
                src_ins[fp] += added
                src_del[fp] += deleted
            if fp in target_set:
                hit_raw = True
                target_raw_ins += added
                target_raw_del += deleted
                if is_src:
                    hit_src = True
                    target_src_ins += added
                    target_src_del += deleted

        if hit_raw:
            target_raw_commit_count += 1
        if hit_src:
            target_src_commit_count += 1

        # Temporal coupling skips bulk sweeps (>50 files).
        if len(touched_paths) <= 50:
            hit_targets = touched_paths & target_set
            if hit_targets:
                partners = (touched_paths - target_set) & repo_file_set
                for t in hit_targets:
                    nonbulk_target_commits[t] += 1
                    for partner in partners:
                        cochange_counts[(t, partner)] += 1

    raw_churn_obj: dict[str, Any] = {
        "commits": target_raw_commit_count,
        "insertions": target_raw_ins,
        "deletions": target_raw_del,
        "per_target": {t: raw_commits.get(t, 0) for t in target_files},
    }
    source_churn_obj: dict[str, Any] = {
        "commits": target_src_commit_count,
        "insertions": target_src_ins,
        "deletions": target_src_del,
        "per_target": {t: src_commits.get(t, 0) for t in target_files if _is_source_churn_file(t)},
    }

    # Repo hotspot percentile across all tracked/historical source files.
    source_population = {f for f in repo_files if _is_source_churn_file(f)} | set(src_commits.keys())
    target_src_files = [t for t in target_files if _is_source_churn_file(t)]
    if not source_population or not target_src_files:
        hotspot_percentile = 0.0
    else:
        max_target_src = max(src_commits.get(t, 0) for t in target_src_files)
        below = sum(1 for f in source_population if src_commits.get(f, 0) < max_target_src)
        equal = sum(1 for f in source_population if src_commits.get(f, 0) == max_target_src)
        hotspot_percentile = round(((below + 0.5 * equal) / len(source_population)) * 100.0, 2)

    best_partner: dict[str, tuple[int, float]] = {}
    for (t, partner), count in cochange_counts.items():
        denom = nonbulk_target_commits.get(t, 0)
        if denom <= 0:
            continue
        ratio = min(1.0, count / denom)
        if count >= min_cochanges and ratio >= min_ratio:
            prev = best_partner.get(partner)
            if prev is None or (ratio, count) > (prev[1], prev[0]):
                best_partner[partner] = (count, ratio)

    temporal_coupling = [
        {
            "path": partner,
            "cochanges": count,
            "ratio": round(ratio, 4),
        }
        for partner, (count, ratio) in sorted(
            best_partner.items(),
            key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]),
        )
    ]
    return raw_churn_obj, source_churn_obj, hotspot_percentile, temporal_coupling


def _collect_manifest_dirs(repo_files: list[str]) -> set[str]:
    """Return set of non-root repo-relative directories containing a package manifest."""
    manifest_names = frozenset(_PKG_MANIFESTS)
    dirs: set[str] = set()
    for rel in repo_files:
        slash = rel.rfind("/")
        if slash == -1:
            continue
        if rel[slash + 1 :] in manifest_names:
            dirs.add(rel[:slash])
    return dirs


def _find_package_root(
    root: Path,
    relpath: str,
    *,
    manifest_dirs: set[str] | None = None,
    pkg_cache: dict[str, str] | None = None,
) -> str:
    """Resolve the enclosing package root for a repo-relative path."""
    norm = _normalize_rel(relpath)
    posix = PurePosixPath(norm)

    if manifest_dirs is not None:
        start_dir = posix.parent
        dir_key = start_dir.as_posix()
        if pkg_cache is not None and dir_key in pkg_cache:
            return pkg_cache[dir_key]
        cur = start_dir
        while True:
            cur_s = cur.as_posix()
            if cur_s in ("", "."):
                break
            if cur_s in manifest_dirs:
                if pkg_cache is not None:
                    pkg_cache[dir_key] = cur_s
                return cur_s
            cur = cur.parent
        result = _fallback_package_root(posix.parts)
        if pkg_cache is not None:
            pkg_cache[dir_key] = result
        return result

    # Walk upward from file's directory (excluding repo root first) for explicit package manifests.
    start_dir = posix if (root / norm).is_dir() else posix.parent
    cur = start_dir
    while str(cur) not in ("", "."):
        for manifest in _PKG_MANIFESTS:
            if (root / cur / manifest).is_file():
                return cur.as_posix()
        cur = cur.parent

    return _fallback_package_root(posix.parts)


def _fallback_package_root(parts: tuple[str, ...]) -> str:
    """Monorepo convention fallback: packages/<grp>/<pkg> or packages/<pkg> or apps/<app>."""
    if parts and parts[0] == "packages":
        if len(parts) >= 4 and parts[2] not in _GENERIC_LAYOUT_DIRS:
            return f"{parts[0]}/{parts[1]}/{parts[2]}"
        if len(parts) >= 3:
            return f"{parts[0]}/{parts[1]}"
    if parts and parts[0] == "apps" and len(parts) >= 3:
        return f"{parts[0]}/{parts[1]}"
    return "."


def _read_package_metadata(
    root: Path,
    pkg_roots: set[str],
    *,
    entrypoint_pkgs: set[str] | None = None,
    repo_file_set: set[str] | None = None,
) -> tuple[dict[str, str], dict[str, set[str]]]:
    """Return (pkg_name_to_root, pkg_root_to_entrypoints) from manifests and standard entry files."""
    name_to_root: dict[str, str] = {}
    entrypoints: dict[str, set[str]] = defaultdict(set)

    def _has_file(rel: str) -> bool:
        if repo_file_set is not None:
            return rel in repo_file_set
        return (root / rel).is_file()

    for pkg_root in sorted(pkg_roots):
        pkg_dir = root if pkg_root == "." else (root / pkg_root)
        prefix = "" if pkg_root == "." else f"{pkg_root}/"
        want_eps = entrypoint_pkgs is None or pkg_root in entrypoint_pkgs

        if want_eps:
            # Standard entrypoint filenames.
            for candidate in (
                "index.ts",
                "index.tsx",
                "index.js",
                "index.mjs",
                "src/index.ts",
                "src/index.tsx",
                "src/index.js",
                "src/index.mjs",
                "__init__.py",
                "src/__init__.py",
                "mod.rs",
                "lib.rs",
                "src/lib.rs",
            ):
                rel_cand = f"{prefix}{candidate}"
                if _has_file(rel_cand):
                    entrypoints[pkg_root].add(rel_cand)

        pkg_json_rel = f"{prefix}package.json"
        if _has_file(pkg_json_rel):
            pkg_json = pkg_dir / "package.json"
            try:
                data = json.loads(pkg_json.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                data = {}
            if isinstance(data, dict):
                pkg_name = data.get("name")
                if isinstance(pkg_name, str) and pkg_name:
                    name_to_root[pkg_name] = pkg_root
                if want_eps:
                    for key in ("main", "module", "types"):
                        val = data.get(key)
                        if isinstance(val, str):
                            _register_js_entrypoint(root, pkg_root, val, entrypoints[pkg_root])
                    _collect_exports_targets(root, pkg_root, data.get("exports"), entrypoints[pkg_root])

        pyproject_rel = f"{prefix}pyproject.toml"
        if _has_file(pyproject_rel):
            pyproject = pkg_dir / "pyproject.toml"
            try:
                text = pyproject.read_text(encoding="utf-8", errors="replace")
                match = re.search(r'(?m)^\s*name\s*=\s*["\']([^"\']+)["\']', text)
                if match:
                    name_to_root[match.group(1).replace("-", "_")] = pkg_root
            except OSError:
                pass

    return name_to_root, entrypoints


def _register_js_entrypoint(root: Path, pkg_root: str, raw_target: str, out: set[str]) -> None:
    cleaned = _normalize_rel(raw_target)
    if not cleaned:
        return
    prefix = "" if pkg_root == "." else f"{pkg_root}/"
    candidate = f"{prefix}{cleaned}"
    if (root / candidate).is_file():
        out.add(candidate)
    # Map common dist/foo.js -> src/foo.ts(x)
    if cleaned.startswith("dist/"):
        stem = cleaned[len("dist/") :]
        for ext_old, ext_new in ((".js", ".ts"), (".mjs", ".ts"), (".cjs", ".ts"), (".d.ts", ".ts")):
            if stem.endswith(ext_old):
                src_cand = f"{prefix}src/{stem[:-len(ext_old)]}{ext_new}"
                if (root / src_cand).is_file():
                    out.add(src_cand)


def _collect_exports_targets(root: Path, pkg_root: str, node: Any, out: set[str]) -> None:
    if isinstance(node, str):
        _register_js_entrypoint(root, pkg_root, node, out)
    elif isinstance(node, list):
        for item in node:
            _collect_exports_targets(root, pkg_root, item, out)
    elif isinstance(node, dict):
        for val in node.values():
            _collect_exports_targets(root, pkg_root, val, out)


def _resolve_ts_relative(root: Path | None, importer_rel: str, spec: str, repo_file_set: set[str]) -> str | None:
    base_dir = PurePosixPath(importer_rel).parent
    joined = PurePosixPath(os.path.normpath((base_dir / spec).as_posix())).as_posix()
    if joined.startswith("../") or joined == "..":
        return None
    joined = _normalize_rel(joined)
    candidates = [joined]
    if joined.endswith((".js", ".mjs", ".cjs")):
        stem = joined.rsplit(".", 1)[0]
        candidates.extend([f"{stem}.ts", f"{stem}.tsx", f"{stem}.mts", f"{stem}.cts"])
    for ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        candidates.append(f"{joined}{ext}")
    for idx in ("index.ts", "index.tsx", "index.js", "index.jsx", "index.mjs"):
        candidates.append(f"{joined}/{idx}")
    for cand in candidates:
        if cand in repo_file_set or (root is not None and (root / cand).is_file()):
            return cand
    return None


def _resolve_py_module(
    mod_name: str,
    pkg_roots: set[str],
    repo_file_set: set[str],
) -> str | None:
    mod_path = mod_name.replace(".", "/")
    prefixes = [""]
    for pkg in sorted(pkg_roots):
        if pkg != ".":
            prefixes.append(f"{pkg}/")
            prefixes.append(f"{pkg}/src/")
    prefixes.append("src/")
    for pref in prefixes:
        for cand in (f"{pref}{mod_path}.py", f"{pref}{mod_path}/__init__.py"):
            if cand in repo_file_set:
                return cand
    return None


def _extract_file_imports(
    root: Path,
    relpath: str,
    file_pkg: dict[str, str],
    name_to_root: dict[str, str],
    pkg_entrypoints: dict[str, set[str]],
    repo_file_set: set[str],
) -> list[tuple[str, str, str | None]]:
    """Return list of (specifier, target_pkg, resolved_target_file_or_none)."""
    fpath = root / relpath
    if PurePosixPath(relpath).suffix in c_source.SUFFIXES:
        try:
            if (not fpath.resolve().is_relative_to(root.resolve()) or fpath.is_symlink()
                    or not fpath.is_file() or fpath.stat().st_size > 1024 * 1024):
                return []
            unit = c_source.parse(fpath.read_text(encoding="utf-8"), includes_only=True)
        except (OSError, RuntimeError, UnicodeError):
            return []
        return [(spec, file_pkg[dest], dest) for spec, _ in unit.includes
                if (dest := c_source.local_header(relpath, spec)) in file_pkg]
    if not fpath.is_file():
        return []
    suffix = PurePosixPath(relpath).suffix.lower()
    results: list[tuple[str, str, str | None]] = []
    pkg_roots = set(file_pkg.values())

    if suffix in _PY_EXTS:
        try:
            source = fpath.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=relpath)
        except (OSError, SyntaxError):
            return []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    spec = alias.name
                    resolved = _resolve_py_module(spec, pkg_roots, repo_file_set)
                    if resolved:
                        results.append((spec, file_pkg.get(resolved, _find_package_root(root, resolved)), resolved))
                    else:
                        top = spec.split(".", 1)[0]
                        if top in name_to_root:
                            t_pkg = name_to_root[top]
                            eps = sorted(pkg_entrypoints.get(t_pkg, ()))
                            results.append((spec, t_pkg, eps[0] if eps else None))
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    cur = PurePosixPath(relpath).parent
                    for _ in range(node.level - 1):
                        cur = cur.parent
                    rel_mod = (cur / (node.module or "").replace(".", "/")).as_posix()
                    resolved = None
                    for cand in (f"{rel_mod}.py", f"{rel_mod}/__init__.py"):
                        norm_c = _normalize_rel(cand)
                        if norm_c in repo_file_set:
                            resolved = norm_c
                            break
                    if resolved:
                        results.append(
                            (
                                f"{'.' * node.level}{node.module or ''}",
                                file_pkg.get(resolved, _find_package_root(root, resolved)),
                                resolved,
                            )
                        )
                elif node.module:
                    spec = node.module
                    resolved = _resolve_py_module(spec, pkg_roots, repo_file_set)
                    if resolved is None and node.names:
                        matched_any = False
                        for alias in node.names:
                            cand_mod = f"{spec}.{alias.name}"
                            sub_resolved = _resolve_py_module(cand_mod, pkg_roots, repo_file_set)
                            if sub_resolved:
                                matched_any = True
                                results.append(
                                    (
                                        cand_mod,
                                        file_pkg.get(sub_resolved, _find_package_root(root, sub_resolved)),
                                        sub_resolved,
                                    )
                                )
                        if matched_any:
                            continue
                    if resolved:
                        results.append((spec, file_pkg.get(resolved, _find_package_root(root, resolved)), resolved))
                    else:
                        top = spec.split(".", 1)[0]
                        if top in name_to_root:
                            t_pkg = name_to_root[top]
                            sub_parts = spec.split(".")[1:]
                            sub_resolved = None
                            if sub_parts:
                                prefix = "" if t_pkg == "." else f"{t_pkg}/"
                                rel_sub = "/".join(sub_parts)
                                for cand in (f"{prefix}{rel_sub}.py", f"{prefix}{rel_sub}/__init__.py"):
                                    if cand in repo_file_set:
                                        sub_resolved = cand
                                        break
                            eps = sorted(pkg_entrypoints.get(t_pkg, ()))
                            results.append((spec, t_pkg, sub_resolved or (eps[0] if eps else None)))

    elif suffix in _TS_JS_EXTS:
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        stripped = _TS_COMMENT_BLOCK_RE.sub(" ", text)
        stripped = _TS_COMMENT_LINE_RE.sub("", stripped)
        for match in _TS_IMPORT_RE.finditer(stripped):
            spec = match.group(1) or match.group(2)
            if not spec:
                continue
            if spec.startswith("."):
                resolved = _resolve_ts_relative(root, relpath, spec, repo_file_set)
                if resolved:
                    results.append((spec, file_pkg.get(resolved, _find_package_root(root, resolved)), resolved))
            else:
                # Match bare package name or subpath import against package.json names in O(1).
                matched_pkg: str | None = name_to_root.get(spec)
                if matched_pkg is None:
                    if spec.startswith("@"):
                        slash1 = spec.find("/")
                        if slash1 != -1:
                            slash2 = spec.find("/", slash1 + 1)
                            base_pkg = spec[:slash2] if slash2 != -1 else spec
                            matched_pkg = name_to_root.get(base_pkg)
                    else:
                        slash1 = spec.find("/")
                        if slash1 != -1:
                            matched_pkg = name_to_root.get(spec[:slash1])
                if matched_pkg is not None:
                    eps = sorted(pkg_entrypoints.get(matched_pkg, ()))
                    target_file = eps[0] if eps else None
                    if target_file is None:
                        # Pick any matching file inside package if no standard entrypoint.
                        sub_spec = spec.split("/", 1)[1] if "/" in spec else ""
                        if sub_spec:
                            prefix = "" if matched_pkg == "." else f"{matched_pkg}/"
                            for cand in (f"{prefix}{sub_spec}.ts", f"{prefix}src/{sub_spec}.ts"):
                                if cand in repo_file_set:
                                    target_file = cand
                                    break
                    results.append((spec, matched_pkg, target_file))

    return results


def _resolve_ts_specifier(
    root: Path,
    relpath: str,
    spec: str,
    file_pkg: dict[str, str],
    name_to_root: dict[str, str],
    pkg_entrypoints: dict[str, set[str]],
    repo_file_set: set[str],
) -> tuple[str, str, str | None] | None:
    """Resolve a single TS/JS import specifier to (spec, dst_pkg, dst_file) or None."""
    if spec.startswith("."):
        resolved = _resolve_ts_relative(root, relpath, spec, repo_file_set)
        if resolved:
            return (spec, file_pkg.get(resolved, _find_package_root(root, resolved)), resolved)
        return None
    matched_pkg: str | None = name_to_root.get(spec)
    if matched_pkg is None:
        if spec.startswith("@"):
            slash1 = spec.find("/")
            if slash1 != -1:
                slash2 = spec.find("/", slash1 + 1)
                base_pkg = spec[:slash2] if slash2 != -1 else spec
                matched_pkg = name_to_root.get(base_pkg)
        else:
            slash1 = spec.find("/")
            if slash1 != -1:
                matched_pkg = name_to_root.get(spec[:slash1])
    if matched_pkg is None:
        return None
    eps = sorted(pkg_entrypoints.get(matched_pkg, ()))
    target_file = eps[0] if eps else None
    if target_file is None:
        sub_spec = spec.split("/", 1)[1] if "/" in spec else ""
        if sub_spec:
            prefix = "" if matched_pkg == "." else f"{matched_pkg}/"
            for cand in (f"{prefix}{sub_spec}.ts", f"{prefix}src/{sub_spec}.ts"):
                if cand in repo_file_set:
                    target_file = cand
                    break
    return (spec, matched_pkg, target_file)


def _extract_ts_imports_from_lines(
    root: Path,
    relpath: str,
    lines: list[str],
    file_pkg: dict[str, str],
    name_to_root: dict[str, str],
    pkg_entrypoints: dict[str, set[str]],
    repo_file_set: set[str],
) -> list[tuple[str, str, str | None]]:
    """Extract TS/JS imports directly from git-grep matching lines without reading full files."""
    results: list[tuple[str, str, str | None]] = []
    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("//", "*", "/*")):
            continue
        comment_idx = line.find("//")
        for match in _TS_LINE_IMPORT_RE.finditer(line):
            if comment_idx != -1 and comment_idx < match.start():
                break
            spec = match.group(1)
            if not spec:
                continue
            item = _resolve_ts_specifier(
                root, relpath, spec, file_pkg, name_to_root, pkg_entrypoints, repo_file_set
            )
            if item is not None:
                results.append(item)
    return results


def _collect_import_grep_patterns(
    target_files: list[str],
    file_pkg: dict[str, str],
    name_to_root: dict[str, str],
    pkg_entrypoints: dict[str, set[str]],
) -> list[str]:
    """Build fixed-string grep patterns that any file importing a target or target entrypoint must match."""
    patterns: list[str] = []
    seen: set[str] = set()

    def _add(pat: str) -> None:
        if pat and pat not in seen:
            seen.add(pat)
            patterns.append(pat)

    root_to_names: dict[str, list[str]] = defaultdict(list)
    for pkg_name, pkg_root in name_to_root.items():
        root_to_names[pkg_root].append(pkg_name)

    for t in target_files:
        t_pkg = file_pkg.get(t, ".")
        posix = PurePosixPath(t)
        stem = posix.stem
        suffix = posix.suffix.lower()
        is_ep = t in pkg_entrypoints.get(t_pkg, set())
        if posix.suffix in c_source.SUFFIXES:
            _add(posix.name)
            continue

        if is_ep:
            for pkg_name in root_to_names.get(t_pkg, ()):
                _add(pkg_name)

        if suffix in _PY_EXTS:
            if stem == "__init__":
                if posix.parent.name:
                    _add(posix.parent.name)
            else:
                _add(stem)
            for pkg_name in root_to_names.get(t_pkg, ()):
                _add(pkg_name)
        else:
            if stem in ("index", "mod", "lib"):
                if t_pkg != ".":
                    pkg_leaf = PurePosixPath(t_pkg).name
                    if pkg_leaf:
                        _add(f"/{pkg_leaf}")
                else:
                    if posix.parent.name:
                        _add(f"/{posix.parent.name}")
                    _add(f"/{stem}")
            else:
                _add(f"/{stem}")
                if suffix in _TS_JS_EXTS and t_pkg != ".":
                    for pkg_name in root_to_names.get(t_pkg, ()):
                        _add(f"{pkg_name}/{stem}")

    return patterns


def _analyze_packages_and_imports(
    root: Path,
    target_files: list[str],
    repo_files: list[str],
    *,
    untracked_files: list[str] | None = None,
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    """Compute packages, cross-package imports, and entrypoint external fan-in."""
    repo_file_set = set(repo_files)
    manifest_dirs = _collect_manifest_dirs(repo_files)
    pkg_cache: dict[str, str] = {}

    code_exts = _PY_EXTS | _TS_JS_EXTS
    code_files = [f for f in repo_files if PurePosixPath(f).suffix.lower() in code_exts
                  or PurePosixPath(f).suffix in c_source.SUFFIXES]
    code_file_set = set(code_files)

    file_pkg: dict[str, str] = {}
    for f in target_files:
        file_pkg[f] = _find_package_root(root, f, manifest_dirs=manifest_dirs, pkg_cache=pkg_cache)
    for f in code_files:
        if f not in file_pkg:
            file_pkg[f] = _find_package_root(root, f, manifest_dirs=manifest_dirs, pkg_cache=pkg_cache)

    pkg_roots = set(file_pkg.values()) | manifest_dirs
    target_set = set(target_files)
    target_packages = sorted({file_pkg[t] for t in target_files if t in file_pkg})
    target_pkg_set = set(target_packages)

    name_to_root, pkg_entrypoints = _read_package_metadata(
        root,
        pkg_roots,
        entrypoint_pkgs=target_pkg_set,
        repo_file_set=repo_file_set,
    )

    grep_patterns = _collect_import_grep_patterns(target_files, file_pkg, name_to_root, pkg_entrypoints)
    grep_lines = _git_grep_matching_lines(root, grep_patterns)

    cross_package_imports: list[dict[str, Any]] = []
    # Track distinct external packages importing each file OR importing a package entrypoint.
    ext_importers_by_file: dict[str, set[str]] = defaultdict(set)
    ext_importers_by_pkg: dict[str, set[str]] = defaultdict(set)

    # Same-package importers of a target (non-test files): the single-package public seam (P11.U2).
    internal_importers: dict[str, set[str]] = defaultdict(set)

    def _record_imports(src_file: str, src_pkg: str, imports: list[tuple[str, str, str | None]]) -> None:
        for spec, dst_pkg, dst_file in imports:
            if dst_pkg == src_pkg:
                if dst_file in target_set and dst_file != src_file and not is_test_path(src_file):
                    internal_importers[dst_file].add(src_file)
                continue
            if src_file in target_set or (dst_file is not None and dst_file in target_set):
                cross_package_imports.append(
                    {
                        "source": src_file,
                        "source_package": src_pkg,
                        "target": dst_file or dst_pkg,
                        "target_package": dst_pkg,
                        "specifier": spec,
                    }
                )
            if dst_pkg in target_pkg_set:
                ext_importers_by_pkg[dst_pkg].add(src_pkg)
            if dst_file is not None and dst_file in target_set:
                ext_importers_by_file[dst_file].add(src_pkg)

    if grep_lines is None:
        # No `git grep`: parse every code file (tracked and untracked). Same-package non-target files are
        # parsed too: they are the only source of `internal_importers`, so skipping them would keep
        # `max_internal_importers` at 0 and mute the single-package fan-in seam (FOLLOWUPS 252).
        for src_file in code_files:
            src_pkg = file_pkg[src_file]
            _record_imports(
                src_file,
                src_pkg,
                _extract_file_imports(root, src_file, file_pkg, name_to_root, pkg_entrypoints, repo_file_set),
            )
    else:
        full_parse_files: set[str] = {t for t in target_files if t in code_file_set}
        if untracked_files:
            full_parse_files |= {f for f in untracked_files if f in code_file_set}

        # `git grep` cannot see untracked files, so targets and untracked code files are parsed whole;
        # an untracked same-package importer is an internal importer like a tracked one (FOLLOWUPS 252).
        for src_file in sorted(full_parse_files):
            src_pkg = file_pkg[src_file]
            _record_imports(
                src_file,
                src_pkg,
                _extract_file_imports(root, src_file, file_pkg, name_to_root, pkg_entrypoints, repo_file_set),
            )

        for src_file, matched_lines in sorted(grep_lines.items()):
            if src_file in full_parse_files or src_file not in code_file_set:
                continue
            src_pkg = file_pkg[src_file]
            suffix = PurePosixPath(src_file).suffix.lower()
            if suffix in _TS_JS_EXTS:
                imports = _extract_ts_imports_from_lines(
                    root, src_file, matched_lines, file_pkg, name_to_root, pkg_entrypoints, repo_file_set
                )
            else:
                imports = _extract_file_imports(
                    root, src_file, file_pkg, name_to_root, pkg_entrypoints, repo_file_set
                )
            _record_imports(src_file, src_pkg, imports)

    entrypoint_details: dict[str, dict[str, Any]] = {}
    max_external_packages = 0
    max_internal_importers = 0
    all_external_pkgs: set[str] = set()

    for t in target_files:
        t_pkg = file_pkg.get(t, _find_package_root(root, t, manifest_dirs=manifest_dirs, pkg_cache=pkg_cache))
        is_declared_ep = t in pkg_entrypoints.get(t_pkg, set())
        direct_ext = set(ext_importers_by_file.get(t, set()))
        if is_declared_ep:
            direct_ext |= ext_importers_by_pkg.get(t_pkg, set())
        direct_ext.discard(t_pkg)
        internal = sorted(internal_importers.get(t, set()))
        max_internal_importers = max(max_internal_importers, len(internal))
        internal_seam = len(internal) >= INTERNAL_FAN_IN_SEAM_MIN
        if is_declared_ep or direct_ext or internal_seam:
            sorted_ext = sorted(direct_ext)
            entrypoint_details[t] = {
                "is_entrypoint": is_declared_ep or len(direct_ext) > 0 or internal_seam,
                "external_packages": sorted_ext,
                "external_package_count": len(sorted_ext),
            }
            if internal_seam:
                entrypoint_details[t]["internal_importers"] = internal
                entrypoint_details[t]["internal_importer_count"] = len(internal)
            max_external_packages = max(max_external_packages, len(sorted_ext))
            all_external_pkgs |= direct_ext

    fan_in_summary: dict[str, Any] = {
        "max_external_packages": max_external_packages,
        "max_internal_importers": max_internal_importers,
        "external_packages": sorted(all_external_pkgs),
        "per_target": entrypoint_details,
    }
    return target_packages, cross_package_imports, fan_in_summary


def _is_migration_path(relpath: str) -> bool:
    norm = _normalize_rel(relpath).lower()
    parts = PurePosixPath(norm).parts
    if norm.endswith(".sql"):
        return True
    if "migrations" in parts or "alembic" in parts:
        return True
    if "prisma/migrations" in norm:
        return True
    return False


def _estimate_states_count(root: Path, target_files: list[str]) -> int:
    """Estimate coupled state/branch variables across target source files."""
    count = 0
    for rel in target_files:
        if is_test_path(rel) or not _is_source_churn_file(rel):
            continue
        fpath = root / rel
        if not fpath.is_file():
            continue
        suffix = PurePosixPath(rel).suffix.lower()
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if suffix in _PY_EXTS:
            try:
                tree = ast.parse(text, filename=rel)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.If, ast.While, ast.Try)):
                    count += 1
                elif hasattr(ast, "Match") and isinstance(node, ast.Match):
                    count += len(node.cases)
                elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                    if isinstance(node.value.value, bool):
                        count += 1
        elif suffix in _TS_JS_EXTS:
            stripped = _TS_COMMENT_BLOCK_RE.sub(" ", text)
            stripped = _TS_COMMENT_LINE_RE.sub("", stripped)
            count += len(_TS_BRANCH_RE.findall(stripped))
        else:
            count += len(re.findall(r"\b(?:if|elif|switch|case)\b", text))
    return count


def _discover_matching_tests(
    root: Path,
    target_files: list[str],
    repo_files: list[str],
    locked_patterns: list[str],
    *,
    untracked_files: list[str] | None = None,
) -> list[str]:
    """Discover existing test files matching targets or locked_tests patterns."""
    matched: set[str] = set()
    test_files = [f for f in repo_files if is_test_path(f)]
    test_file_set = set(test_files)

    for tf in target_files:
        if is_test_path(tf):
            matched.add(tf)

    for pat in locked_patterns:
        for f in repo_files:
            if _matches_glob(f, pat) and (root / f).is_file():
                matched.add(f)

    if matched:
        return sorted(matched)

    stems: list[str] = []
    for tf in target_files:
        posix = PurePosixPath(tf)
        stem = posix.stem.lower()
        if stem in ("index", "__init__", "mod", "lib") and posix.parent.name:
            stem = posix.parent.name.lower()
        if not stem or stem == ".":
            continue
        stems.append(stem)
        candidate_patterns = (
            f"test_{stem}.*",
            f"test_{stem}_*",
            f"{stem}_test.*",
            f"{stem}.spec.*",
            f"{stem}.test.*",
        )
        for cand in test_files:
            cname = PurePosixPath(cand).name.lower()
            if any(fnmatch(cname, pat) for pat in candidate_patterns):
                matched.add(cand)

    content_stems = [s for s in dict.fromkeys(stems) if len(s) >= 3]
    if content_stems and test_files:
        grep_hits = _git_grep_files(
            root,
            content_stems,
            word_regexp=True,
            pathspecs=["*spec*", "*test*"],
        )
        if grep_hits is not None:
            matched |= grep_hits & test_file_set
            untracked_tests = [f for f in (untracked_files or []) if f in test_file_set and f not in matched]
            for cand in untracked_tests:
                if (root / cand).is_file():
                    try:
                        content = (root / cand).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    if any(re.search(rf"\b{re.escape(s)}\b", content) for s in content_stems):
                        matched.add(cand)
        else:
            for cand in test_files:
                if cand in matched or not (root / cand).is_file():
                    continue
                try:
                    content = (root / cand).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if any(re.search(rf"\b{re.escape(s)}\b", content) for s in content_stems):
                    matched.add(cand)

    return sorted(matched)


def _require_policy_matches_head(root: Path, scope_base_ref: str) -> None:
    """Refuse a scope whose base_ref carries a different committed policy than HEAD.

    Hooks read the policy from the scope's base_ref, so an agent must not pick a base_ref that drops
    or loosens the policy committed at HEAD.
    """
    from .policy import POLICY_PATH, read_policy_at  # local import: policy imports this module

    if scope_base_ref == "HEAD":
        return
    if read_policy_at(root, scope_base_ref) != read_policy_at(root, "HEAD"):
        raise LcbError(
            f"--base-ref {scope_base_ref} has a different {POLICY_PATH} than HEAD; hooks read the policy "
            "from the scope's base_ref. Use a base_ref with the same committed policy as HEAD.",
            EXIT_POLICY_FAIL,
            code="policy_ref_mismatch",
            details={"base_ref": scope_base_ref},
        )


SCOPE_REL = ".lcb/scope.json"
DEFAULT_MAX_NONTEST_FILES = 10
PLAN_LANE_MIN_FILES = 2
PLAN_LANE_MAX_FILES = 3
# Distinct non-test modules of the same package importing a target that make it a public seam (P11.U2).
INTERNAL_FAN_IN_SEAM_MIN = 5
# Lanes whose active scope may be narrowed or released on a clean tree; any other lane value is locked.
RELEASABLE_LANES = frozenset({"direct", "plan", "wave"})
_GLOB_CHARS = "*?["


def _lane_guidance(
    lane: str, *, verification_cmd: str | None, root: Path | None = None, stopped_off_head: bool = False
) -> tuple[bool, list[str]]:
    """Return `(plan_required, next_steps)` defining the operational contract for `lane`.

    `stopped_off_head` marks a `stop_for_human` scope whose base_ref is a commit other than HEAD: no triage
    approval can lift it (the request id binds that base_ref), so the last step says so (U6).
    """
    from .sandbox import name_lcb_commands, set_hint_root  # local import: sandbox imports this module

    if root is not None:
        set_hint_root(root)
    verify_hint = verification_cmd or "<verification_cmd>"
    if lane == "plan":
        steps = [
            "Write a short single-package edit plan in the reply (impacted files, edit order, and "
            "verification oracle) before editing source files (no multi-wave slicing; plan_required is "
            "advisory and not enforced by guard.py).",
            "Keep edits inside .lcb/scope.json (allowed_paths) and pin characterization tests with "
            "`lcb.py scope lock-tests` if refactoring shared behavior across the planned files.",
            f"Run `lcb.py verify -- {verify_hint}` and `lcb.py guard --mode cli`, then release on a "
            "clean tree with `lcb.py scope release`.",
        ]
        return True, [name_lcb_commands(step) for step in steps]
    if lane == "wave":
        steps = [
            "Split changes into bounded waves (<=10 non-test files per wave; wave_id=1) and pin "
            "characterization tests with `lcb.py scope lock-tests` before refactoring.",
            f"Run `lcb.py verify -- {verify_hint}` and `lcb.py guard --mode cli` before advancing or "
            "releasing on a clean tree with `lcb.py scope release`.",
        ]
        return False, [name_lcb_commands(step) for step in steps]
    if lane == "stop_for_human":
        steps = [
            "Do not edit any files (.lcb/scope.json allowed_paths is empty).",
            "Report the triggered stop criteria and approval_request.message for human signing (`lcb-approve <id>`).",
        ]
        if stopped_off_head:
            steps.append(
                "This stop is based on a commit other than HEAD, so `lcb.py triage --approval <tag>` cannot lift "
                "it; the human releases it with `lcb.py scope release --approval <tag>` on a clean tree and signs "
                "a fresh request at HEAD."
            )
        else:
            steps.append(
                "Re-run `lcb.py triage --approval <tag>` to lift the stop or `lcb.py scope release --approval "
                "<tag>` on a clean tree."
            )
        return False, [name_lcb_commands(step) for step in steps]
    steps = [
        "Edit directly within .lcb/scope.json (allowed_paths).",
        f"Run `lcb.py verify -- {verify_hint}` and `lcb.py guard --mode cli`, then release on a "
        "clean tree with `lcb.py scope release`.",
    ]
    return False, [name_lcb_commands(step) for step in steps]


RECORD_FILE = "scope.json"  # inside `git_state_dir(root)`, i.e. `<git-dir>/lcb/scope.json`
# Legacy scopes have no record directory. Keep the Stop block directly in the Git directory.
LEGACY_STOP_BLOCK = "lcb-stop-block.json"


@dataclass(frozen=True)
class ScopeState:
    """The active scope as checks must see it.

    `recorded`: a writing triage left a copy of the scope under `<git-dir>/lcb/`.
    `tampered`: why `.lcb/scope.json` no longer matches that copy (missing, unreadable, a symlink,
    replaced), or why the record itself is unusable; None when it matches or nothing is recorded.
    `scope`: the raw scope (`{}` when present but unreadable, None when absent); when tampered, a
    `stop_for_human` copy of the recorded scope carrying `tampered` (see `_stopped_copy`).
    `malformed`: why `.lcb/scope.json` (with no record) is a readable regular file whose bytes are not a
    JSON object (a parse error, or JSON of another type); the scope is then still `{}`, so every lane
    refuses as before. None in every other case.
    """

    scope: dict[str, Any] | None
    recorded: bool
    tampered: str | None
    malformed: str | None = None


def _parse_scope_bytes(data: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_legacy_scope(root: Path) -> tuple[dict[str, Any] | None, str | None]:
    """(`.lcb/scope.json` with no record, why its bytes are not a JSON object). The scope is None when
    absent or a sandbox or host placeholder and `{}` when present but not a readable regular file (a
    device, FIFO, socket or dangling symlink is never opened); the problem is set only for a readable
    regular file whose bytes do not parse as JSON or parse as something other than an object (CU-20/L157:
    the scope is then still `{}`, so every lane refuses as before, but the guard can name the JSON
    problem)."""
    if is_sandbox_placeholder(root, SCOPE_REL):
        return None, None
    try:
        (root / SCOPE_REL).lstat()
    except FileNotFoundError:
        return None, None  # no entry at all: truly absent
    except OSError:
        return {}, None
    scope_file = realpath_in_repo(root, SCOPE_REL)
    try:
        if not stat.S_ISREG(scope_file.stat().st_mode):
            return {}, None
    except (FileNotFoundError, NotADirectoryError):
        # The entry exists (lstat above), so the resolved target is missing or below a file: a dangling
        # symlink is present but unreadable, like a FIFO, not an absent scope (CU-06, FOLLOWUPS L167).
        return {}, None
    except OSError:
        return {}, None
    try:
        fd = os.open(scope_file, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return {}, None  # swapped for a non-file after the check above
            data = handle.read()
            if not data:
                # Check the lexical path after the read, while the descriptor still pins the inode.
                current = (root / SCOPE_REL).lstat()
                if (stat.S_ISREG(current.st_mode) and current.st_nlink == 1 and current.st_size == 0
                        and os.path.samestat(current, os.fstat(handle.fileno()))):
                    return None, None
            try:
                parsed = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                return {}, f"malformed JSON at {scope_file}: {exc}"
            if not isinstance(parsed, dict):
                return {}, f"expected a JSON object at {scope_file}"
            return parsed, None
    except OSError:
        return {}, None


# Kept in `<git-dir>/lcb/` beside the scope record, and not part of it.
_NOT_SCOPE_RECORD = frozenset({WORKTREE_RECORDS, "stop_block.json"})


def _read_record(record_dir: Path) -> tuple[bool, bytes | None, str | None]:
    """(recorded, record bytes, problem). An existing record directory without its file is a missing
    record (tampered); only `clear_scope_record` removes the directory itself. A directory that holds only
    `lcb worktree create`'s worktree records (and the Claude Stop record) has no scope recorded. A sandbox
    placeholder (`is_sandbox_placeholder`) stands for a missing directory; any other non-directory is unusable."""
    if is_sandbox_placeholder(record_dir.parent, record_dir.name):
        return False, None, None
    try:
        st = record_dir.lstat()
    except FileNotFoundError:
        return False, None, None
    except OSError as exc:
        return True, None, f"the scope record {record_dir} cannot be read ({exc})"
    if is_empty_mount_point(st):
        return False, None, None
    if not stat.S_ISDIR(st.st_mode):
        return True, None, f"the scope record directory {record_dir} is a symlink or not a directory"
    record_file = record_dir / RECORD_FILE
    try:
        entries = set(os.listdir(record_dir))
    except OSError as exc:
        return True, None, f"the scope record {record_dir} cannot be read ({exc})"
    if WORKTREE_RECORDS in entries and entries <= _NOT_SCOPE_RECORD:
        return False, None, None
    try:
        return True, read_regular_file(record_file), None
    except FileNotFoundError:
        return True, None, f"the scope record {record_file} is missing"
    except OSError as exc:
        return True, None, f"the scope record {record_file} is not a regular single-link file ({exc})"


def _current_scope_problem(root: Path, recorded: bytes) -> str | None:
    """Why `.lcb/scope.json` does not match the recorded bytes; None when it does."""
    lcb_dir = root / ".lcb"
    try:
        mode = lcb_dir.lstat().st_mode
    except FileNotFoundError:
        return ".lcb/ is missing"
    except OSError as exc:
        return f".lcb/ cannot be read ({exc})"
    if not stat.S_ISDIR(mode):
        return ".lcb is a symlink or not a directory"
    scope_file = root / SCOPE_REL
    if scope_file.is_symlink():
        return f"{SCOPE_REL} is a symlink"
    try:
        current = read_regular_file(scope_file)
    except FileNotFoundError:
        return f"{SCOPE_REL} is missing"
    except OSError as exc:
        return f"{SCOPE_REL} is not a readable regular single-link file ({exc})"
    if current != recorded:
        return f"{SCOPE_REL} differs from the copy triage recorded"
    return None


def _stopped_copy(root: Path, recorded: dict[str, Any] | None, why: str) -> dict[str, Any]:
    """A `stop_for_human` scope built from the recorded copy: it allows nothing and keeps the
    recorded base_ref, targets and stop criteria, so a release approval is computed from what triage
    recorded."""
    scope = dict(recorded or {})
    scope.pop("approval", None)
    locked = scope.get("locked_test_paths")
    cap = scope.get("max_nontest_files")
    base = scope.get("base_ref")
    scope.update(
        {
            "lane": "stop_for_human",
            "allowed_paths": [],
            "locked_test_paths": locked if isinstance(locked, list) and all(isinstance(p, str) for p in locked) else [],
            "max_nontest_files": cap if isinstance(cap, int) and not isinstance(cap, bool) else 0,
            "base_ref": base if isinstance(base, str) and base.strip() else (head_sha(root) or "HEAD"),
            "tampered": why,
        }
    )
    return scope


def scope_state(root: Path) -> ScopeState:
    """The active scope, checked against the record a writing triage left under `<git-dir>/lcb/`.

    Without a record `.lcb/scope.json` is read as before. With one, a missing, unreadable, symlinked or
    replaced scope file (or `.lcb` that is not a real directory), and an unusable record, fail closed.
    A sandbox placeholder at `<git-dir>/lcb` is no record, and at `.lcb/scope.json` with no record no scope.
    """
    recorded, record_bytes, problem = _read_record(git_state_dir(root))
    if not recorded:
        scope, malformed = _read_legacy_scope(root)
        return ScopeState(scope, False, None, malformed)
    if problem is None and record_bytes is not None:
        problem = _current_scope_problem(root, record_bytes)
    if problem is None and record_bytes is not None:
        return ScopeState(_parse_scope_bytes(record_bytes), True, None)
    recorded_scope = _parse_scope_bytes(record_bytes) if record_bytes is not None else None
    return ScopeState(_stopped_copy(root, recorded_scope, str(problem)), True, str(problem))


def tamper_next_step(scope: dict[str, Any]) -> str:
    """The way out of a tampered (`stop_for_human`) scope: a human-approved `scope release`.

    The approval id is computed from the recorded copy's base_ref, targets and stop criteria.
    """
    from .approval import scope_request_id  # local import: approval imports this module

    request_id = scope_request_id(scope)
    if request_id:
        return (
            "stop editing and ask a human: they check what changed .lcb/, sign the recorded scope's request "
            f"(`git tag -s -m \"lcb-approve {request_id}\" <tag>`), then run "
            "`lcb.py scope release --approval <tag>`."
        )
    return (
        "stop editing and ask a human: the record under <git-dir>/lcb/ is unusable, so "
        "`lcb.py scope release --approval <tag>` has no request to approve; they inspect it, remove "
        "<git-dir>/lcb/ and .lcb/ by hand, and run `triage` again."
    )


def read_active_scope(root: Path) -> dict[str, Any] | None:
    """The active scope (`scope_state`): `{}` when present but unreadable, None when absent."""
    return scope_state(root).scope


def _reserve_scope_record_dir(record_dir: Path, command: str = "triage") -> bool:
    """Reserve the directory before publishing the scope. Return whether we created it.

    `command` names the lcb command the recovery hint tells the operator to re-run
    (CU-20/L160: `scope lock-tests` publishes through here too)."""
    while True:
        recheck_git_dirs()
        try:
            record_dir.mkdir()
            return True
        except FileExistsError:
            try:
                st = record_dir.lstat()
            except FileNotFoundError:
                continue  # The sandbox released the mount point. Try to reserve the path again.
        if stat.S_ISDIR(st.st_mode):
            return False
        if is_empty_mount_point(st):
            raise LcbError(
                f"The sandbox has a mount point at {record_dir}. "
                f"Next: run the same {command} again after the sandboxed command ends.",
                EXIT_POLICY_FAIL,
                code="scope_record_placeholder",
            )
        raise LcbError(f"Not a real record directory: {record_dir}", EXIT_POLICY_FAIL, code="invalid_path")


def write_scope(root: Path, text: str, *, record: bool, command: str = "triage") -> Path:
    """Write `.lcb/scope.json` (never through a symlink) and, when `record`, the copy under `<git-dir>/lcb/`.

    Without `record` a stale record is cleared, so it cannot stop the scope just written. `command` names
    the originating lcb command for the sandbox-placeholder recovery hint (CU-20/L160).
    """
    if not record:
        path = write_state_file(root, SCOPE_REL, text)
        clear_scope_record(root)
        return path

    record_dir = git_state_dir(root)
    created = _reserve_scope_record_dir(record_dir, command)
    try:
        path = write_state_file(root, SCOPE_REL, text)
    except BaseException:
        if created:
            # An empty record directory would make a failed first publication look like tampering.
            try:
                record_dir.rmdir()
            except OSError:
                pass  # Keep state published by a concurrent writer.
        raise
    write_state_file(record_dir.parent, f"{record_dir.name}/{RECORD_FILE}", text)
    return path


def clear_scope_record(root: Path) -> None:
    """Remove the scope record in `<git-dir>/lcb/` (a symlink there is unlinked, never followed).

    `lcb worktree create`'s worktree records stay; the directory goes when nothing else is left in it.
    A legacy policy-free Stop block (`<git-dir>/lcb-stop-block.json`) is removed with it, so an ordinary
    release/retriage leaves no stale budget behind.
    """
    recheck_git_dirs()  # never lift a scope on git reads a planted `commondir` redirected
    record_dir = git_state_dir(root)
    with suppress(OSError):
        (record_dir.parent / LEGACY_STOP_BLOCK).unlink()
    try:
        st = record_dir.lstat()
    except FileNotFoundError:
        return
    if is_empty_mount_point(st):
        return
    if not stat.S_ISDIR(st.st_mode):
        record_dir.unlink()
        return
    for entry in os.scandir(record_dir):
        if entry.name == WORKTREE_RECORDS and entry.is_dir(follow_symlinks=False):
            continue
        if entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        else:
            os.unlink(entry.path)
    if not os.listdir(record_dir):
        record_dir.rmdir()


def _guarded_active_scope(root: Path, *, approval_given: bool = False) -> dict[str, Any] | None:
    """The active scope a writing triage must not lift or widen (`scope_rules.guarded_active_scope`)."""
    from .scope_rules import guarded_active_scope  # local import: scope_rules reads triage's helpers

    return guarded_active_scope(root, approval_given=approval_given)


def _widening_patterns(
    root: Path,
    current: list[str],
    new: list[str],
    targets: list[str],
    current_literal: list[str] | None = None,
    new_literal: list[str] | None = None,
) -> list[str]:
    """Patterns in `new` not covered by `current`.

    A new pattern is covered when it equals a current pattern, or when it has no glob characters,
    names an existing file or one of `targets`, and a current pattern matches it. Any other glob
    (even one matching nothing today) and any directory counts as widening.

    A literal pattern `X` also matches everything under `X/` (`_matches_glob`), so the covering
    current pattern must match that whole subtree too: it must itself be a literal or end in `**`
    (the only patterns whose match is closed under appending `/...`). Otherwise `src/*` would admit
    a planned target `src/newdir` and with it `src/newdir/**`.

    Reusing a P13.U9 literal entry as a glob (including via `--allowed-paths`) is widening.
    A P13.U15 file name without glob characters has identical matching semantics in both
    representations. A new literal entry counts as a file name for the coverage rule above.
    """
    from .scope_rules import allowed_by_scope  # local import: scope_rules reads triage's helpers

    cur = {_normalize_rel(p) for p in current}
    cur_literal = {_normalize_rel(p) for p in (current_literal or [])}
    new_literal_set = {_normalize_rel(p) for p in (new_literal or [])}
    subtree_closed = [c for c in cur if c.endswith("**") or not any(ch in c for ch in _GLOB_CHARS)]
    target_set = {_normalize_rel(t) for t in targets}
    widening: list[str] = []
    for raw in new:
        pat = _normalize_rel(raw)
        if pat in cur:
            if pat not in cur_literal or pat in new_literal_set or not any(c in pat for c in _GLOB_CHARS):
                continue
            widening.append(pat)
            continue
        literal = pat in new_literal_set or not any(ch in pat for ch in _GLOB_CHARS)
        names_file = literal and (pat in target_set or (root / pat).is_file())
        covered = allowed_by_scope(pat, {"allowed_paths": subtree_closed, "literal_paths": sorted(cur_literal)})
        if names_file and covered:
            continue
        widening.append(pat)
    return widening


def _carry_over_scope_fields(args: argparse.Namespace, active_scope: dict[str, Any] | None) -> dict[str, Any]:
    """Scope fields for this triage: command-line values, else the active scope's, else defaults.

    Only a guarded active scope (policy present, releasable lane, or a stopped scope being replaced
    under `--approval`) is carried over; without one, omitted fields take their defaults as before.
    """
    prior = active_scope or {}
    locked = args.locked_tests
    if locked is None and isinstance(prior.get("locked_test_paths"), list):
        locked = [str(p) for p in prior["locked_test_paths"]]
    cap = args.max_nontest_files
    if cap is None:
        prior_cap = prior.get("max_nontest_files")
        cap = prior_cap if isinstance(prior_cap, int) and not isinstance(prior_cap, bool) else DEFAULT_MAX_NONTEST_FILES
    cmd = args.verification_cmd
    if cmd is None and isinstance(prior.get("verification_cmd"), str):
        cmd = prior["verification_cmd"]
    return {"locked_tests": locked, "max_nontest_files": cap, "verification_cmd": cmd}


def _loosened_fields(
    active_scope: dict[str, Any], locked_tests: list[str], cap: int, verification_cmd: str | None
) -> list[str]:
    """Ways the new scope fields loosen the active scope; empty when they keep or tighten it."""
    loosened: list[str] = []
    prior_locked = active_scope.get("locked_test_paths")
    prior_locked = [_normalize_rel(str(p)) for p in prior_locked] if isinstance(prior_locked, list) else []
    dropped = [p for p in prior_locked if p and p not in locked_tests]
    if dropped:
        loosened.append(f"drops locked_test_paths {dropped}")
    prior_cap = active_scope.get("max_nontest_files")
    if not isinstance(prior_cap, int) or isinstance(prior_cap, bool):
        prior_cap = DEFAULT_MAX_NONTEST_FILES
    if cap > min(prior_cap, 10):
        loosened.append(f"raises max_nontest_files from {prior_cap} to {cap}")
    # The effective command: a missing or blank value is the null mode, not a set command (F9), so
    # leaving null (either direction) is a change and blocked like any other.
    prior_cmd = active_scope.get("verification_cmd")
    prior_cmd = prior_cmd.strip() if isinstance(prior_cmd, str) and prior_cmd.strip() else None
    if verification_cmd != prior_cmd:
        loosened.append(f"changes verification_cmd from {prior_cmd!r} to {verification_cmd!r}")
    return loosened


def _require_current_request(
    root: Path, tag: str, request_id: str, scope_base_ref: str, stopped_scope: dict[str, Any] | None
) -> None:
    """Raise `approval_invalid` unless `request_id` is the current request: based on HEAD and, when a
    `stop_for_human` scope is being replaced, equal to that scope's own request (its base_ref, targets
    and stop criteria).

    Stops a tag signed for an older base or another target set from lifting an unrelated stop.
    """
    from .approval import scope_request_id  # local import: approval imports this module

    current = head_sha(root)
    stopped_base = stopped_scope.get("base_ref") if stopped_scope is not None else None
    stopped_off_head = isinstance(stopped_base, str) and stopped_base not in ("", "HEAD", current)
    why = None
    if stopped_off_head:
        # The stopped scope is based on a commit other than HEAD: the request id binds that base_ref, so no
        # triage approval can lift it whatever --base-ref this call passes (repeating the base fails the HEAD
        # check; omitting it fails the request check below). Only `scope release --approval` frees it (U6).
        why = ("the stopped scope is based on a commit other than the current HEAD, so no triage approval "
               "can lift it; the human releases it with `scope release --approval <tag>` and signs a fresh "
               "request at HEAD")
    elif scope_base_ref != current:
        why = "an approval applies only to a triage based on the current HEAD (omit --base-ref)"
    elif stopped_scope is not None and scope_request_id(stopped_scope) != request_id:
        why = ("it is not for the stopped scope's request; run `triage --targets <targets>` with the targets the "
               "stop recorded, under the same stop criteria")
    if why is not None:
        raise LcbError(
            f"Approval tag {tag!r} is not valid: {why}.",
            EXIT_POLICY_FAIL,
            code="approval_invalid",
            details={"tag": tag, "reason": why},
        )


def _handle_triage(args: argparse.Namespace) -> int:
    if not args.targets and not args.literal_targets:
        raise LcbError("Specify --targets or --literal-targets", EXIT_CLI_ERROR, code="invalid_target")
    if args.literal_targets and args.allowed_paths is not None:
        raise LcbError("--literal-targets cannot be combined with --allowed-paths",
                       EXIT_CLI_ERROR, code="invalid_target")
    if set(args.targets or ()).intersection(args.literal_targets or ()):
        raise LcbError("Same path in --targets and --literal-targets", EXIT_CLI_ERROR, code="invalid_target")
    root = repo_root(args.repo)
    if args.since_commits < 1:
        raise LcbError("--since-commits must be >= 1", EXIT_CLI_ERROR, code="invalid_argument")
    if args.coupling_min_cochanges < 1:
        raise LcbError("--coupling-min-cochanges must be >= 1", EXIT_CLI_ERROR, code="invalid_argument")
    if not (0.0 <= args.coupling_min_ratio <= 1.0):
        raise LcbError("--coupling-min-ratio must be in [0.0, 1.0]", EXIT_CLI_ERROR, code="invalid_argument")
    if args.max_nontest_files is not None and args.max_nontest_files < 0:
        raise LcbError("--max-nontest-files must be >= 0", EXIT_CLI_ERROR, code="invalid_argument")

    active_scope = None if args.dry_run else _guarded_active_scope(root, approval_given=args.approval is not None)
    carried = _carry_over_scope_fields(args, active_scope)
    current_head = head_sha(root)
    scope_base_ref, resolved_base = _resolve_base_ref(root, args.base_ref)
    if not args.dry_run:
        _require_policy_matches_head(root, scope_base_ref)
    raw_cmd = carried["verification_cmd"]
    verification_cmd = raw_cmd.strip() if isinstance(raw_cmd, str) and raw_cmd.strip() else None
    if verification_cmd is not None:
        from .policy import read_policy_at, require_verify_command  # local import: policy imports this module

        # The new scope's base_ref and HEAD (equal policies unless --dry-run skipped the match check).
        for ref in dict.fromkeys([scope_base_ref, "HEAD"]):
            require_verify_command(verification_cmd, read_policy_at(root, ref), ref)
    repo_files, untracked_files = _list_repo_and_untracked_files(
        root, resolved_base, current_head=current_head
    )
    target_files, auto_allowed_globs, warnings, planned_targets, literal_file_paths = _resolve_targets(
        root, args.targets or [], repo_files, literal_targets=args.literal_targets
    )

    from .approval import approval_request, verify_approval  # local import: approval imports this module
    from .policy import read_policy_at as _read_policy_at  # local import: policy imports this module
    from .scope_rules import allowed_by_scope, nontest_base_ref, resolve_audit_base

    # Equal to HEAD's policy unless --dry-run skipped the match check; either one turns legacy mode off.
    policy = _read_policy_at(root, scope_base_ref) or _read_policy_at(root, "HEAD")
    replacing_stop = active_scope is not None and active_scope.get("lane") == "stop_for_human"
    allow_public_api = bool(args.allow_public_api) and policy is None
    if args.allow_public_api and policy is not None:
        warnings.append(
            "--allow-public-api is ignored: .lcb-policy.json is committed, so only a signed approval "
            "(--approval <tag>) lifts a stop."
        )

    commits = _parse_git_log_commits(root, resolved_base, args.since_commits, target_files=target_files)
    raw_churn, source_churn, hotspot_percentile, temporal_coupling = _compute_churn_and_coupling(
        commits,
        target_files,
        repo_files,
        args.coupling_min_cochanges,
        args.coupling_min_ratio,
    )

    packages, cross_pkg_imports, fan_in = _analyze_packages_and_imports(
        root, target_files, repo_files, untracked_files=untracked_files
    )

    manifest_dirs = _collect_manifest_dirs(repo_files)
    pkg_cache: dict[str, str] = {}
    target_details = [
        {
            "path": t,
            "exists": t not in planned_targets,
            "package": _find_package_root(root, t, manifest_dirs=manifest_dirs, pkg_cache=pkg_cache),
        }
        for t in target_files
    ]

    locked_tests = [_normalize_rel(p) for p in (carried["locked_tests"] or []) if _normalize_rel(p)]
    for lt in locked_tests:
        problem = _glob_syntax_problem(lt)
        if problem is not None:
            raise LcbError(
                f"Locked-test glob {lt!r} is not a valid glob: {problem}",
                EXIT_CLI_ERROR,
                code="invalid_target",
                details={"target": lt, "problem": problem},
            )
        prefix = lt.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
        if prefix:
            realpath_in_repo(root, prefix)

    matched_tests = _discover_matching_tests(
        root, target_files, repo_files, locked_tests, untracked_files=untracked_files
    )

    # Evaluate ALL 5 stop-criteria + --pre-pmf.
    stop_criteria: list[str] = []
    hard_stop = False

    # 1. non_hotspot (advisory stop-criterion)
    target_src_commits = int(source_churn["commits"])
    if target_src_commits < 3 and hotspot_percentile < 60.0:
        stop_criteria.append("non_hotspot")
        warnings.append(
            f"non_hotspot: target source churn is {target_src_commits} (<3 commits) at {hotspot_percentile}th percentile."
        )

    # 2. lt_3_states (advisory stop-criterion)
    states_count = args.states_count if args.states_count is not None else _estimate_states_count(root, target_files)
    if states_count < 3:
        stop_criteria.append("lt_3_states")
        warnings.append(f"lt_3_states: detected {states_count} (<3) coupled state/branch indicators.")

    # 3. missing_oracle (hard stop -> exit 4)
    if verification_cmd is None and not matched_tests:
        stop_criteria.append("missing_oracle")
        hard_stop = True

    # 4. mixed_tidy_and_fix (hard stop -> exit 4)
    dirty_paths = _dirty_status_paths(root, literal_names=True)
    if args.intent == "mixed" or dirty_paths:
        if args.intent == "mixed":
            warnings.append("mixed_tidy_and_fix triggered by --intent mixed.")
        if dirty_paths:
            warnings.append(_dirty_warning(dirty_paths))
        stop_criteria.append("mixed_tidy_and_fix")
        hard_stop = True

    # 5. public_api_or_migration_seam (hard stop -> exit 4 unless --allow-public-api)
    touches_migration = any(_is_migration_path(t) for t in target_files)
    high_fan_in = (
        int(fan_in["max_external_packages"]) >= 2
        or (len(packages) == 1 and int(fan_in.get("max_internal_importers", 0)) >= INTERNAL_FAN_IN_SEAM_MIN)
    )
    # One-way door: a public seam or migration needs Expand -> Migrate -> Contract, approved or not.
    door_kind = "one_way" if (touches_migration or high_fan_in) else "two_way"
    if (touches_migration or high_fan_in) and not allow_public_api:
        stop_criteria.append("public_api_or_migration_seam")
        hard_stop = True

    # 6. --pre-pmf (hard stop -> exit 4)
    if args.pre_pmf:
        stop_criteria.append("pre_pmf")
        hard_stop = True

    # The request binds the triggered stop criteria, so a signature approves exactly the stop shown.
    request = approval_request(scope_base_ref, target_files, stop_criteria)
    approval = None
    if args.approval is not None:
        _require_current_request(root, args.approval, request["id"], scope_base_ref, active_scope if replacing_stop else None)
        approval = verify_approval(root, policy, args.approval, request["id"])

    # Compute impacted non-test files (targets + temporal coupling non-test partners).
    impacted_nontest: list[str] = []
    seen_nt: set[str] = set()
    for path in [*target_files, *(item["path"] for item in temporal_coupling)]:
        if not is_test_path(path) and path not in seen_nt:
            seen_nt.add(path)
            impacted_nontest.append(path)

    requested_cap = int(carried["max_nontest_files"])
    effective_cap = min(requested_cap, 10)
    if requested_cap > 10:
        warnings.append(f"Requested --max-nontest-files={requested_cap} capped at 10 per wave.")
    if len(impacted_nontest) > effective_cap and not hard_stop:
        warnings.append(
            f"Impacted non-test files ({len(impacted_nontest)}) exceed wave cap ({effective_cap}); split into waves."
        )

    # Select lane. A verified human approval for exactly these targets at this base lifts the stop.
    if hard_stop and approval is None:
        lane = "stop_for_human"
    elif len(packages) >= 2 or len(impacted_nontest) > PLAN_LANE_MAX_FILES:
        lane = "wave"
    elif PLAN_LANE_MIN_FILES <= len(impacted_nontest) <= PLAN_LANE_MAX_FILES:
        lane = "plan"
    else:
        lane = "direct"
    # A stop based on a commit other than HEAD (an explicit `--base-ref X`, or "HEAD" only while HEAD is
    # unborn): no triage approval can lift it, so its last step says so.
    plan_required, next_steps = _lane_guidance(
        lane, verification_cmd=verification_cmd, root=root,
        stopped_off_head=lane == "stop_for_human" and scope_base_ref not in ("HEAD",)
        and scope_base_ref != current_head,
    )
    if door_kind == "one_way":
        next_steps.append(
            "One-way door (public seam or migration): change it in three releasable steps, Expand (add the new "
            "shape beside the old), Migrate (move every caller and the data), then Contract (remove the old shape)."
        )

    # Build allowed_paths for scope.json. `literal_paths` (P13.U9) marks the file paths triage itself
    # added: an entry there matches only its own path, never its glob class. A human-written
    # `--allowed-paths` value never lands there (P11.U2's reading stands).
    literal_paths: list[str] = []
    if lane == "stop_for_human":
        allowed_paths: list[str] = []
    elif args.allowed_paths is not None:
        allowed_paths = []
        for pat in args.allowed_paths:
            norm_pat = _normalize_rel(pat)
            if not norm_pat:
                continue
            problem = _glob_syntax_problem(norm_pat)
            if problem is not None:
                raise LcbError(
                    f"--allowed-paths value {pat!r} is not a valid glob: {problem}",
                    EXIT_CLI_ERROR,
                    code="invalid_target",
                    details={"target": pat, "problem": problem},
                )
            prefix = norm_pat.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
            if prefix:
                realpath_in_repo(root, prefix)
            if norm_pat not in allowed_paths:
                allowed_paths.append(norm_pat)
    else:
        allowed_paths = list(auto_allowed_globs)
        literal_paths = set(literal_file_paths)

        def _covered(path: str) -> bool:
            # The same matcher guard uses, so a `literal_paths` entry covers only its own path.
            return allowed_by_scope(path, {"allowed_paths": allowed_paths, "literal_paths": sorted(literal_paths)})

        for item in temporal_coupling:
            p = item["path"]
            if not _covered(p):
                allowed_paths.append(p)
                if any(ch in p for ch in _GLOB_CHARS):
                    literal_paths.add(p)
        for mt in matched_tests:
            if any(_matches_glob(mt, lt) for lt in locked_tests):
                continue
            if not _covered(mt):
                allowed_paths.append(mt)
                if any(ch in mt for ch in _GLOB_CHARS):
                    literal_paths.add(mt)
        literal_paths = sorted(p for p in literal_paths if p in allowed_paths)

    locked_tests_base_ref = resolved_base if (locked_tests and resolved_base) else None
    if active_scope is not None and active_scope.get("locked_test_paths"):
        # Keep the pinned base: re-pinning would hide edits already committed to locked tests.
        locked_tests_base_ref = active_scope.get("locked_tests_base_ref") or active_scope.get("base_ref")
    scope_payload: dict[str, Any] = {
        "schema_version": "1.0",
        "allowed_paths": allowed_paths,
        "locked_test_paths": locked_tests,
        "locked_tests_base_ref": locked_tests_base_ref,
        "max_nontest_files": effective_cap,
        "lane": lane,
        "base_ref": scope_base_ref,
        "verification_cmd": verification_cmd,
        "created_at": _utc_now_iso(),
        "stop_criteria_triggered": stop_criteria,
        "wave_id": 1 if lane == "wave" else None,
        "targets": target_files,
    }
    if literal_paths:
        scope_payload["literal_paths"] = literal_paths
    if approval is not None:
        scope_payload["approval"] = {**approval, "targets": target_files}

    if active_scope is not None:
        loosened = _loosened_fields(active_scope, locked_tests, effective_cap, verification_cmd)
        if loosened:
            raise LcbError(
                "Re-running triage would loosen the active scope (" + "; ".join(loosened) + "). It may only "
                "add locked tests or lower max_nontest_files; verification_cmd is fixed for the scope's "
                "lifetime (a missing or blank one is the null mode). Release the scope on a clean tree with "
                "`scope release`, then run `triage` again with the command you need.",
                EXIT_POLICY_FAIL,
                code="scope_widening_blocked",
                details={"loosened": loosened},
            )
        # A stopped scope allows nothing; the approval of its request (checked above) defines the new paths.
        widening = [] if replacing_stop else _widening_patterns(
            root,
            active_scope["allowed_paths"],
            allowed_paths,
            target_files,
            current_literal=active_scope.get("literal_paths"),
            new_literal=literal_paths,
        )
        if widening:
            raise LcbError(
                f"allowed_paths {widening} widen the active scope {active_scope['allowed_paths']}; "
                "re-running triage may only keep or narrow it. Release the scope on a clean tree with "
                "`scope release`, then run `triage` again.",
                EXIT_POLICY_FAIL,
                code="scope_widening_blocked",
                details={"widening": widening, "current_allowed_paths": active_scope["allowed_paths"]},
            )

        # Policy, approvals and test inventory follow the new base. Non-test work still
        # belongs to this scope until release, even after several successive re-triages.
        pin = nontest_base_ref(root, active_scope)
        if pin is None and active_scope.get("base_ref") != scope_base_ref:
            old = active_scope.get("base_ref")
            if not isinstance(old, str) or not old.strip():
                raise LcbError("Invalid previous scope base_ref", EXIT_CLI_ERROR, code="invalid_base_ref")
            _, pin = resolve_audit_base(root, old)
        if pin is not None and pin != scope_base_ref:
            scope_payload["nontest_base_ref"] = pin

    scope_path_rel: str | None = None
    if not args.dry_run:
        # Under a policy the scope is also recorded under <git-dir>/lcb/, so deleting or replacing
        # .lcb/scope.json stops instead of lifting the lock (`scope_state`).
        write_scope(root, json.dumps(scope_payload, indent=2) + "\n", record=policy is not None)
        scope_path_rel = SCOPE_REL

    exit_code = EXIT_STOP_FOR_HUMAN if lane == "stop_for_human" else EXIT_OK
    result: dict[str, Any] = {
        "schema_version": "1.0",
        "ok": exit_code == EXIT_OK,
        "exit_code": exit_code,
        "targets": target_files,
        "target_details": target_details,
        "planned_targets": sorted(planned_targets),
        "base_ref": scope_base_ref,
        "lane": lane,
        "door_kind": door_kind,
        "plan_required": plan_required,
        "next_steps": next_steps,
        "raw_churn": raw_churn,
        "source_churn": source_churn,
        "hotspot_percentile": hotspot_percentile,
        "temporal_coupling": temporal_coupling,
        "packages": packages,
        "cross_package_imports": cross_pkg_imports,
        "entrypoint_fan_in": fan_in,
        "impacted_nontest_files": impacted_nontest,
        "discovered_tests": matched_tests,
        "stop_criteria_triggered": stop_criteria,
        "warnings": warnings,
        "scope_path": scope_path_rel,
        "scope": scope_payload,
        "dry_run": bool(args.dry_run),
    }
    if lane == "stop_for_human":
        result["approval_request"] = request
    if approval is not None:
        result["approval"] = approval
    json_emit(result, pretty=bool(getattr(args, "pretty", False)))
    return exit_code


def register_subparsers(subparsers: Any) -> None:
    """Register the `triage` subcommand parser."""
    parser = subparsers.add_parser(
        "triage",
        help="Assess git churn, temporal coupling, package boundaries, stop-criteria, and write .lcb/scope.json",
    )
    parser.add_argument("--targets", nargs="+", help="Target file or directory paths")
    parser.add_argument("--literal-targets", nargs="+", action="extend",
                        help="Individual existing or planned file paths, treating brackets literally")
    parser.add_argument("--base-ref", default="HEAD", help="Git base ref (default: HEAD)")
    parser.add_argument("--since-commits", type=int, default=500, help="Commit window for churn/coupling")
    parser.add_argument("--coupling-min-cochanges", type=int, default=3, help="Minimum co-change count")
    parser.add_argument("--coupling-min-ratio", type=float, default=0.35, help="Minimum co-change ratio")
    parser.add_argument(
        "--max-nontest-files",
        type=int,
        default=None,
        help=f"Maximum non-test files per wave (default {DEFAULT_MAX_NONTEST_FILES}, or the active scope's)",
    )
    parser.add_argument("--verification-cmd", default=None, help="Verification command oracle")
    parser.add_argument("--allowed-paths", nargs="*", default=None, help="Explicit allowed path globs")
    parser.add_argument("--locked-tests", nargs="*", default=None, help="Characterization/repro test globs to lock")
    parser.add_argument("--states-count", type=int, default=None, help="Explicit coupled state/branch variable count")
    parser.add_argument("--intent", choices=["fix", "tidy", "mixed"], default="fix", help="Change intent (default: fix)")
    parser.add_argument(
        "--allow-public-api",
        action="store_true",
        help="Permit public API / migration seam changes (legacy repos only; ignored with a committed policy)",
    )
    parser.add_argument(
        "--approval",
        default=None,
        metavar="TAG",
        help="Signed annotated tag `lcb-approve <id>` from a policy approver; lifts stop_for_human",
    )
    parser.add_argument("--pre-pmf", action="store_true", help="Trigger pre-PMF hard stop")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate triage without writing .lcb/scope.json")
    parser.set_defaults(func=_handle_triage)
