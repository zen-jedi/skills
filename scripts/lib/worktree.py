"""LCB worktree subsystem: isolated creation, status inspection, landing verification, and safe removal."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

from . import prove_test
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    compute_tree_hash,
    forget_worktree,
    git_dirs,
    head_sha,
    json_emit,
    read_regular_file,
    record_worktree,
    repo_root,
    run_git,
    untracked_placeholder_test,
    worktree_index_dir,
)
from .scope_rules import commands_match
from .triage import read_active_scope


def _resolve_git_dir_pair(wt_path: Path) -> tuple[Path, Path]:
    """Return resolved (git_dir, git_common_dir) for ``wt_path``."""
    res = run_git(wt_path, ["rev-parse", "--git-dir", "--git-common-dir"], check=True)
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise LcbError(
            f"Unable to inspect git directories for worktree: {wt_path}",
            EXIT_CLI_ERROR,
            code="invalid_worktree",
        )
    gdir = Path(lines[0])
    gcommon = Path(lines[1])
    if not gdir.is_absolute():
        gdir = wt_path / gdir
    if not gcommon.is_absolute():
        gcommon = wt_path / gcommon
    return gdir.resolve(strict=False), gcommon.resolve(strict=False)


def _is_main_worktree(wt_path: Path) -> bool:
    """Return True when ``wt_path`` is the repository's primary worktree."""
    gdir, gcommon = _resolve_git_dir_pair(wt_path)
    return gdir == gcommon


def _parse_worktree_porcelain(root: Path) -> list[dict[str, Any]]:
    """Parse ``git worktree list --porcelain`` into structured entries."""
    res = run_git(root, ["worktree", "list", "--porcelain"], check=True)
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] = {}

    def _flush() -> None:
        if not current:
            return
        raw_path = current.get("path", "")
        resolved = Path(raw_path).resolve(strict=False) if raw_path else Path()
        current["path"] = str(resolved)
        current.setdefault("head_sha", None)
        current.setdefault("branch", None)
        current.setdefault("bare", False)
        current.setdefault("detached", False)
        current.setdefault("prunable", False)
        current.setdefault("locked", False)
        entries.append(current.copy())

    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            _flush()
            current = {}
            continue
        if line.startswith("worktree "):
            current["path"] = line[len("worktree ") :].strip()
        elif line.startswith("HEAD "):
            sha = line[len("HEAD ") :].strip()
            current["head_sha"] = None if sha == "(null)" or not sha else sha
        elif line.startswith("branch "):
            ref = line[len("branch ") :].strip()
            if ref.startswith("refs/heads/"):
                ref = ref[len("refs/heads/") :]
            current["branch"] = ref
        elif line == "bare":
            current["bare"] = True
        elif line == "detached":
            current["detached"] = True
        elif line.startswith("prunable"):
            current["prunable"] = True
        elif line.startswith("locked"):
            current["locked"] = True

    _flush()
    return entries


def _main_worktree_root(any_repo_path: Path) -> Path:
    """Resolve the physical path of the primary (main) worktree."""
    entries = _parse_worktree_porcelain(any_repo_path)
    if entries:
        return Path(entries[0]["path"]).resolve(strict=False)
    _, gcommon = _resolve_git_dir_pair(any_repo_path)
    return gcommon.parent.resolve(strict=False)


def _is_lcb_relpath(rel: str) -> bool:
    norm = rel.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    stripped = norm.rstrip("/")
    return stripped == ".lcb" or norm.startswith(".lcb/")


def _count_dirty_excluding_lcb(wt_path: Path) -> int:
    """Count dirty working-tree/index entries in ``wt_path`` ignoring ``.lcb/**``."""
    res = run_git(wt_path, ["status", "--porcelain", "-z", "--untracked-files=all"], check=True)
    tokens = res.stdout.split("\0")
    is_placeholder = untracked_placeholder_test(wt_path)
    count = 0
    idx = 0
    while idx < len(tokens):
        rec = tokens[idx]
        idx += 1
        if not rec:
            continue
        if len(rec) < 4:
            continue
        status = rec[:2]
        path_a = rec[3:]
        path_b: str | None = None
        if status[0] in ("R", "C") or status[1] in ("R", "C"):
            if idx < len(tokens):
                path_b = tokens[idx]
                idx += 1
        if _is_lcb_relpath(path_a) and (path_b is None or _is_lcb_relpath(path_b)):
            continue
        if status == "??" and is_placeholder(path_a):
            continue
        count += 1
    return count


def _ahead_behind(git_cwd: Path, base_sha: str | None, target_sha: str | None) -> tuple[int, int]:
    """Return ``(ahead, behind)`` of ``target_sha`` relative to ``base_sha``."""
    if not base_sha or not target_sha:
        return 0, 0
    res = run_git(git_cwd, ["rev-list", "--left-right", "--count", f"{base_sha}...{target_sha}"])
    if res.returncode != 0:
        return 0, 0
    parts = res.stdout.strip().split()
    if len(parts) != 2:
        return 0, 0
    try:
        behind = int(parts[0])
        ahead = int(parts[1])
    except ValueError:
        return 0, 0
    return ahead, behind


def _verify_worktree_receipt(wt_path: Path) -> tuple[bool, bool, str | None]:
    """Check `.lcb/scope.json` and `.lcb/verify_receipt.json` freshness inside ``wt_path``.

    Returns ``(scope_present, verify_fresh, failure_reason)``.
    """
    scope_data = read_active_scope(wt_path)
    if scope_data is None:
        return False, True, None
    if not scope_data:
        return True, False, "invalid_scope_json"
    if scope_data.get("lane") == "stop_for_human":
        return True, False, "scope_stop_for_human"

    receipt_path = wt_path / ".lcb" / "verify_receipt.json"
    if not receipt_path.is_file():
        return True, False, "missing_verify_receipt"

    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return True, False, f"invalid_verify_receipt: {exc}"
    if not isinstance(receipt, dict):
        return True, False, "invalid_verify_receipt"

    if receipt.get("passed") is not True or receipt.get("exit_code") != 0:
        return True, False, "verify_receipt_failed"

    receipt_cwd = receipt.get("cwd")
    if isinstance(receipt_cwd, str) and receipt_cwd:
        if Path(receipt_cwd).resolve(strict=False) != wt_path.resolve(strict=False):
            return True, False, "verify_receipt_cwd_mismatch"

    scope_cmd = scope_data.get("verification_cmd")
    if isinstance(scope_cmd, str) and scope_cmd.strip():
        if not commands_match(receipt.get("cmd"), scope_cmd):
            return True, False, "verify_receipt_cmd_mismatch"

    current_tree = compute_tree_hash(wt_path, exclude_lcb=True)
    if receipt.get("tree_hash") != current_tree:
        return True, False, "stale_verify_receipt"

    return True, True, None


def _resolve_target_worktree(repo: Path, raw_path: str) -> tuple[Path, dict[str, Any], Path]:
    """Validate and resolve a registered worktree path against ``repo``."""
    candidate = Path(raw_path)
    if not candidate.exists():
        raise LcbError(
            f"Worktree path does not exist: {raw_path}",
            EXIT_CLI_ERROR,
            code="worktree_not_found",
            details={"path": raw_path},
        )
    wt_path = candidate.resolve(strict=False)
    main_root = _main_worktree_root(repo)
    entries = _parse_worktree_porcelain(main_root)
    for entry in entries:
        if Path(entry["path"]).resolve(strict=False) == wt_path:
            return wt_path, entry, main_root

    raise LcbError(
        f"Path is not a registered git worktree of {main_root}: {raw_path}",
        EXIT_CLI_ERROR,
        code="not_a_worktree",
        details={"path": raw_path, "resolved": str(wt_path)},
    )


def _resolve_into_commit(caller_repo: Path, main_root: Path, wt_path: Path, into_ref: str) -> tuple[str, str]:
    """Resolve ``--into`` ref against ``caller_repo`` (or ``main_root`` if default HEAD on self)."""
    lookup_repo = caller_repo
    if into_ref == "HEAD" and caller_repo == wt_path:
        lookup_repo = main_root
    res = run_git(lookup_repo, ["rev-parse", "--verify", f"{into_ref}^{{commit}}"])
    if res.returncode != 0 or not res.stdout.strip():
        raise LcbError(
            f"Invalid --into ref: {into_ref}",
            EXIT_CLI_ERROR,
            code="invalid_into_ref",
            details={"into": into_ref, "stderr": res.stderr.strip()},
        )
    return into_ref, res.stdout.strip()


def _evaluate_land_check(caller_repo: Path, raw_path: str, into_ref: str) -> dict[str, Any]:
    wt_path, entry, main_root = _resolve_target_worktree(caller_repo, raw_path)
    is_main = _is_main_worktree(wt_path)
    wt_head = entry.get("head_sha") or head_sha(wt_path)
    into_display, into_sha = _resolve_into_commit(caller_repo, main_root, wt_path, into_ref)

    dirty_count = _count_dirty_excluding_lcb(wt_path)
    reasons: list[str] = []
    if dirty_count > 0:
        reasons.append("dirty_worktree")

    if wt_head is None:
        merged = False
        ahead = 0
        reasons.append("unborn_worktree_head")
    else:
        anc = run_git(main_root, ["merge-base", "--is-ancestor", wt_head, into_sha])
        merged = anc.returncode == 0
        ahead, _ = _ahead_behind(main_root, into_sha, wt_head)
        if not merged or ahead > 0:
            merged = False
            reasons.append("unmerged_commits")

    scope_present, verify_fresh, verify_reason = _verify_worktree_receipt(wt_path)
    if scope_present and not verify_fresh:
        reasons.append(verify_reason or "unverified_worktree")

    ok = (dirty_count == 0) and merged and (not scope_present or verify_fresh)
    return {
        "schema_version": "1.0",
        "ok": ok,
        "action": "land-check",
        "path": str(wt_path),
        "branch": entry.get("branch"),
        "head_sha": wt_head,
        "into_ref": into_display,
        "into_sha": into_sha,
        "dirty_count": dirty_count,
        "merged": merged,
        "ahead": ahead,
        "scope_present": scope_present,
        "verify_fresh": verify_fresh,
        "is_main": is_main,
        "reasons": reasons,
    }


def _common_git_dir(main_root: Path) -> Path:
    dirs = git_dirs(main_root)
    if dirs is None:
        raise LcbError(f"Not a git repository: {main_root}", EXIT_CLI_ERROR, code="not_a_git_repo")
    return dirs[2]


def _record_new_worktree(main_root: Path, wt_path: Path) -> None:
    """Record the worktree `git worktree add` just made, so lcb can find its git dir without reading its `.git`.

    Its admin dir is the one under `<common>/worktrees/` whose `gitdir` git has just written as `<wt>/.git`.
    """
    common, top = _common_git_dir(main_root), wt_path.resolve()
    admins = []
    for admin in sorted((common / "worktrees").iterdir()) if (common / "worktrees").is_dir() else []:
        try:
            backlink = Path(read_regular_file(admin / "gitdir").decode("utf-8").strip())
        except (OSError, UnicodeDecodeError):
            continue
        if backlink.is_absolute() and backlink.resolve() == top / ".git":
            admins.append(admin.resolve())
    if len(admins) != 1:
        raise LcbError(
            f"Cannot tell which git dir under {common / 'worktrees'} belongs to the new worktree {top} "
            f"({len(admins)} name it); it is not recorded, so lcb refuses it. Next: ask a human to check "
            f"{common / 'worktrees'}, run `git worktree remove {top}`, and create it again.",
            EXIT_POLICY_FAIL,
            code="worktree_record_failed",
            details={"path": str(top), "candidates": [str(a) for a in admins]},
        )
    record_worktree(top, admins[0], common)


def _undo_create(main_root: Path, wt_path: Path, branch: str, exc: Exception) -> None:
    """Remove a worktree that could not be recorded (lcb would refuse it), and its new branch; then fail."""
    removed = run_git(main_root, ["worktree", "remove", str(wt_path)]).returncode == 0
    removed = removed and run_git(main_root, ["branch", "-D", branch]).returncode == 0
    why = exc.message if isinstance(exc, LcbError) else f"{type(exc).__name__}: {exc}"
    hint = (
        "fix the cause and run `lcb.py worktree create` again"
        if removed
        else f"ask a human to run `git worktree remove {wt_path}` and `git branch -D {branch}`, then create it again"
    )
    raise LcbError(
        f"Could not record the new worktree {wt_path} ({why}); lcb refuses an unrecorded worktree, so "
        f"{'it was removed again' if removed else 'it is unusable'}. Next: {hint}.",
        EXIT_POLICY_FAIL,
        code="worktree_record_failed",
        details={"path": str(wt_path), "branch": branch, "rolled_back": removed},
    ) from exc


def handle_worktree_create(args: argparse.Namespace) -> int:
    """Create an isolated worktree on branch ``lcb/<slug>``."""
    caller_repo = repo_root(getattr(args, "repo", "."))
    pretty = bool(getattr(args, "pretty", False))
    pos_name: str | None = getattr(args, "name", None)
    opt_name: str | None = getattr(args, "name_opt", None)
    base_ref: str = getattr(args, "base", "HEAD") or "HEAD"
    raw_path: str | None = getattr(args, "path", None)

    if pos_name and opt_name and pos_name != opt_name:
        raise LcbError(
            f"Conflicting worktree names provided: {pos_name!r} vs {opt_name!r}",
            EXIT_CLI_ERROR,
            code="conflicting_names",
        )
    raw_slug = (pos_name or opt_name or "").strip()
    if not raw_slug:
        raise LcbError(
            "Worktree name is required (positional <name> or --name)",
            EXIT_CLI_ERROR,
            code="missing_name",
        )

    slug = raw_slug[4:] if raw_slug.startswith("lcb/") else raw_slug
    if not slug or ".." in slug or slug.startswith("/") or slug.endswith("/"):
        raise LcbError(
            f"Invalid worktree slug: {raw_slug}",
            EXIT_CLI_ERROR,
            code="invalid_slug",
            details={"name": raw_slug},
        )
    branch = f"lcb/{slug}"
    chk = run_git(caller_repo, ["check-ref-format", "--branch", branch])
    if chk.returncode != 0:
        raise LcbError(
            f"Invalid git branch name derived from slug: {branch}",
            EXIT_CLI_ERROR,
            code="invalid_branch_name",
            details={"branch": branch},
        )

    base_res = run_git(caller_repo, ["rev-parse", "--verify", f"{base_ref}^{{commit}}"])
    if base_res.returncode != 0 or not base_res.stdout.strip():
        raise LcbError(
            f"Invalid base ref (or unborn repository): {base_ref}",
            EXIT_POLICY_FAIL,
            code="invalid_base_ref",
            details={"base": base_ref, "stderr": base_res.stderr.strip()},
        )
    base_sha = base_res.stdout.strip()

    main_root = _main_worktree_root(caller_repo)
    if raw_path is not None:
        cand = Path(raw_path)
        wt_path = (cand if cand.is_absolute() else (Path.cwd() / cand)).resolve(strict=False)
    else:
        dir_slug = slug.replace("/", "-")
        wt_path = (main_root.parent / ".lcb-worktrees" / f"{main_root.name}-{dir_slug}").resolve(strict=False)

    branch_exists = run_git(main_root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    if branch_exists:
        raise LcbError(
            f"Branch already exists: {branch}",
            EXIT_POLICY_FAIL,
            code="branch_exists",
            details={"branch": branch},
        )

    registered_paths = {Path(e["path"]).resolve(strict=False) for e in _parse_worktree_porcelain(main_root)}
    if wt_path.exists() or wt_path.is_symlink() or wt_path in registered_paths:
        raise LcbError(
            f"Worktree path already exists: {wt_path}",
            EXIT_POLICY_FAIL,
            code="worktree_exists",
            details={"path": str(wt_path)},
        )

    if worktree_index_dir() is None:  # before anything is made: an unrecorded worktree is refused everywhere
        raise LcbError(
            "HOME is not an absolute path, so lcb cannot record a worktree. Next: run it with HOME set.",
            EXIT_CLI_ERROR,
            code="no_worktree_index",
        )
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    add_res = run_git(main_root, ["worktree", "add", "-b", branch, str(wt_path), base_sha])
    if add_res.returncode != 0:
        raise LcbError(
            f"git worktree add failed: {add_res.stderr.strip()}",
            EXIT_POLICY_FAIL,
            code="worktree_create_failed",
            details={"branch": branch, "path": str(wt_path), "stderr": add_res.stderr.strip()},
        )

    try:
        _record_new_worktree(main_root, wt_path)
    except (LcbError, OSError) as exc:
        _undo_create(main_root, wt_path, branch, exc)

    payload = {
        "schema_version": "1.0",
        "ok": True,
        "action": "create",
        "name": slug,
        "branch": branch,
        "base_ref": base_sha,
        "path": str(wt_path.resolve()),
        "repo_root": str(main_root),
    }
    json_emit(payload, pretty=pretty)
    return EXIT_OK


def handle_worktree_status(args: argparse.Namespace) -> int:
    """Inspect registered worktrees via ``git worktree list --porcelain``."""
    caller_repo = repo_root(getattr(args, "repo", "."))
    pretty = bool(getattr(args, "pretty", False))
    filter_raw: str | None = getattr(args, "path", None)

    main_root = _main_worktree_root(caller_repo)
    main_head = head_sha(main_root)
    entries = _parse_worktree_porcelain(main_root)

    filter_target = Path(filter_raw).resolve(strict=False) if filter_raw is not None else None
    worktrees_out: list[dict[str, Any]] = []

    for idx, entry in enumerate(entries):
        wt_path = Path(entry["path"]).resolve(strict=False)
        if filter_target is not None and wt_path != filter_target:
            continue

        exists = wt_path.is_dir()
        is_main = (idx == 0) or (exists and _is_main_worktree(wt_path))
        dirty_count = _count_dirty_excluding_lcb(wt_path) if exists and not entry.get("bare") else 0
        wt_head = entry.get("head_sha")

        if is_main:
            ahead, behind = 0, 0
            if exists and not entry.get("bare"):
                up = run_git(wt_path, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
                if up.returncode == 0 and up.stdout.strip():
                    ahead, behind = _ahead_behind(wt_path, up.stdout.strip(), wt_head)
        else:
            ahead, behind = _ahead_behind(main_root, main_head, wt_head)

        worktrees_out.append({
            "path": str(wt_path),
            "branch": entry.get("branch"),
            "head_sha": wt_head,
            "dirty_count": dirty_count,
            "ahead": ahead,
            "behind": behind,
            "is_main": is_main,
            "prunable": bool(entry.get("prunable") or not exists),
        })

    if filter_target is not None and not worktrees_out:
        raise LcbError(
            f"Worktree not found: {filter_raw}",
            EXIT_CLI_ERROR,
            code="worktree_not_found",
            details={"path": filter_raw},
        )

    json_emit({"schema_version": "1.0", "ok": True, "worktrees": worktrees_out}, pretty=pretty)
    return EXIT_OK


def handle_worktree_land_check(args: argparse.Namespace) -> int:
    """Verify worktree cleanliness, ancestry merge status, and verification receipt freshness."""
    caller_repo = repo_root(getattr(args, "repo", "."))
    pretty = bool(getattr(args, "pretty", False))
    result = _evaluate_land_check(caller_repo, args.path, getattr(args, "into", "HEAD") or "HEAD")
    json_emit(result, pretty=pretty)
    return EXIT_OK if result["ok"] else EXIT_POLICY_FAIL


def handle_worktree_remove(args: argparse.Namespace) -> int:
    """Safely remove a linked worktree only after land-check passes (never ``--force``)."""
    caller_repo = repo_root(getattr(args, "repo", "."))
    pretty = bool(getattr(args, "pretty", False))
    into_ref = getattr(args, "into", "HEAD") or "HEAD"

    wt_path, _, main_root = _resolve_target_worktree(caller_repo, args.path)
    if _is_main_worktree(wt_path) or wt_path == main_root:
        json_emit(
            {
                "schema_version": "1.0",
                "ok": False,
                "action": "remove",
                "path": str(wt_path),
                "is_main": True,
                "removed": False,
                "reasons": ["cannot_remove_main_worktree"],
            },
            pretty=pretty,
        )
        return EXIT_POLICY_FAIL

    land_result = _evaluate_land_check(caller_repo, str(wt_path), into_ref)
    if not land_result["ok"]:
        json_emit(
            {
                "schema_version": "1.0",
                "ok": False,
                "action": "remove",
                "path": str(wt_path),
                "is_main": False,
                "removed": False,
                "reasons": land_result["reasons"],
                "land_check": land_result,
            },
            pretty=pretty,
        )
        return EXIT_POLICY_FAIL

    # land-check omits sandbox mount points. Git's removal still sees them.
    remaining = run_git(
        wt_path, ["status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=none",
                  "--", ":(top,exclude).lcb"], check=True,
    )
    if remaining.stdout:
        json_emit(
            {"schema_version": "1.0", "ok": False, "action": "remove", "path": str(wt_path),
             "is_main": False, "removed": False, "lcb_cleaned": False,
             "reasons": ["worktree_not_clean_for_removal"]},
            pretty=pretty,
        )
        return EXIT_POLICY_FAIL

    # Remove .lcb/ ONLY after land-check passes so `git worktree remove` succeeds without `--force`.
    lcb_dir = wt_path / ".lcb"
    lcb_cleaned = False
    if lcb_dir.is_symlink():
        lcb_dir.unlink()
        lcb_cleaned = True
    elif lcb_dir.exists():
        resolved_lcb = lcb_dir.resolve(strict=False)
        if not resolved_lcb.is_relative_to(wt_path):
            raise LcbError(
                f".lcb directory escapes worktree root: {lcb_dir}",
                EXIT_POLICY_FAIL,
                code="path_escapes_worktree",
            )
        shutil.rmtree(lcb_dir)
        lcb_cleaned = True

    common = _common_git_dir(main_root)
    rm_res = run_git(main_root, ["worktree", "remove", str(wt_path)])
    if rm_res.returncode == 0:
        forget_worktree(wt_path.resolve(), common)
    if rm_res.returncode != 0:
        json_emit(
            {
                "schema_version": "1.0",
                "ok": False,
                "action": "remove",
                "path": str(wt_path),
                "is_main": False,
                "removed": False,
                "lcb_cleaned": lcb_cleaned,
                "reasons": ["git_worktree_remove_failed"],
                "stderr": rm_res.stderr.strip(),
            },
            pretty=pretty,
        )
        return EXIT_POLICY_FAIL

    json_emit(
        {
            "schema_version": "1.0",
            "ok": True,
            "action": "remove",
            "path": str(wt_path),
            "branch": land_result["branch"],
            "into_ref": land_result["into_ref"],
            "into_sha": land_result["into_sha"],
            "removed": True,
            "lcb_cleaned": lcb_cleaned,
        },
        pretty=pretty,
    )
    return EXIT_OK


def register_subparsers(subparsers: Any) -> None:
    """Register the `worktree` subcommand parser and its nested actions."""
    parser = subparsers.add_parser(
        "worktree",
        help="Safely create, inspect, verify landing readiness, and remove git worktrees",
    )
    wt_sub = parser.add_subparsers(dest="worktree_command", metavar="<action>")

    create_p = wt_sub.add_parser("create", help="Create an isolated git worktree on branch lcb/<slug>")
    create_p.add_argument("name", nargs="?", default=None, help="Worktree slug name")
    create_p.add_argument("--name", dest="name_opt", default=None, help="Worktree slug name (flag alias)")
    create_p.add_argument("--base", default="HEAD", help="Base ref for new branch (default: HEAD)")
    create_p.add_argument("--path", default=None, help="Explicit directory path for the worktree")
    create_p.set_defaults(func=handle_worktree_create)

    status_p = wt_sub.add_parser("status", help="Inspect worktree branch, dirty count, and ahead/behind state")
    status_p.add_argument("--path", default=None, help="Worktree path (defaults to all or --repo)")
    status_p.set_defaults(func=handle_worktree_status)

    land_p = wt_sub.add_parser("land-check", help="Check whether a worktree is clean and merged before cleanup")
    land_p.add_argument("--path", required=True, help="Worktree path to verify")
    land_p.add_argument("--into", default="HEAD", help="Target branch/ref worktree commits must be merged into")
    land_p.set_defaults(func=handle_worktree_land_check)

    remove_p = wt_sub.add_parser("remove", help="Remove a worktree only after land-check passes (never --force)")
    remove_p.add_argument("--path", required=True, help="Worktree path to remove")
    remove_p.add_argument("--into", default="HEAD", help="Target branch/ref worktree commits must be merged into")
    remove_p.set_defaults(func=handle_worktree_remove)

    # `prove-test` runs the change's tests in temporary snapshots; registered here so `scripts/lcb.py` keeps
    # its module list (AST discovery reads this literal).
    prove_p = subparsers.add_parser(
        "prove-test",
        help="Prove a test fails on the base code and passes on the change; write .lcb/prove_receipt.json",
    )
    prove_test.add_arguments(prove_p)
    prove_p.set_defaults(func=prove_test.handle)
