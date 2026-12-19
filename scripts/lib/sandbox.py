"""`sandbox-profile`: Claude Code sandbox settings that turn the policy into OS-level write denials.

The commands named in `excludedCommands` run outside the sandbox, so they must be this exact, non-editable
`lcb.py`. Every hint that tells the agent to run an lcb command names it with the same prefix
(`name_lcb_commands`), so the agent never guesses among installed copies.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import os
import re
import shlex
import stat
from pathlib import Path
from typing import Any

from . import interpreter_check
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    git_dirs,
    git_state_dir,
    is_empty_mount_point,
    json_emit,
    repo_root,
    require_files_ref_storage,
    run_git,
    worktree_index_dir,
)
from .policy import POLICY_PATH, read_policy_at
from .triage import SCOPE_REL, _matches_glob, _normalize_rel

# Subcommands that write the state the profile denies; they run outside the sandbox. `run drive` is not one: it
# runs the plan's verifiers, agent-written code. Nor is `project`: `project build` runs from a host shell.
EXCLUDED_SUBCOMMANDS = ("triage", "scope", "run start", "run resume")
# lcb's refs, per worktree and never packed by git: the profile creates these directories under the git dir and
# denies the last two (its journals and the project base ref).
REF_DIRS = ("refs", "refs/worktree", "refs/worktree/lcb-runs", "refs/worktree/lcb-project")
DENIED_REF_DIRS = REF_DIRS[2:]
# Repository-level git config keys that cannot make git run a program (git lowercases section and key names).
# Beyond the spec's minimum: `branch.*.vscode-merge-base`, a ref name VS Code writes into every repo it opens.
# `core.hookspath` is safe only because every git call forces `-c core.hooksPath=/dev/null`.
_SAFE_GIT_KEYS = frozenset({
    "core.repositoryformatversion", "core.filemode", "core.bare", "core.logallrefupdates", "core.ignorecase",
    "core.precomposeunicode", "core.symlinks", "core.autocrlf", "core.eol", "core.hookspath",
    "commit.gpgsign", "tag.gpgsign", "gpg.format", "init.defaultbranch", "pull.rebase",
})
_SAFE_GIT_KEY_RE = re.compile(
    r"^(?:user\.[^.]+|extensions\.[^.]+|remote\..+\.(?:url|pushurl|fetch)|branch\..+\.(?:remote|merge|rebase|vscode-merge-base))$"
)
# Commands that refuse git config outside the allowlist before any other git call (hook modes: `guard.py`): the
# excluded ones and `project`, whose `build` writes the journal from a host shell.
SAFE_CONFIG_COMMANDS = ("triage", "scope", "run", "project")
# Commands that must see the repository's own git dir: those, and the profile that names their paths.
OWN_GIT_DIR_COMMANDS = (*SAFE_CONFIG_COMMANDS, "sandbox-profile")
# Characters an lcb path may contain: anything else would need shell quoting (and then never match the
# excluded prefix) or is a wildcard in the `excludedCommands` pattern itself.
_SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9_./@+,:=%-]+$")
_SUBCOMMANDS = "triage|scope|verify|guard|hook|goldfish|ground|worktree|pack|validate|sandbox-profile|run|project|review"
# A backticked lcb command: `lcb.py [--repo X] ...`, `<python> <path>/lcb.py [--repo X] ...`, or a bare
# `<subcommand> ...`.
_LCB_CMD_RE = re.compile(
    rf"`(?:(?:python3?\s+)?(?:\S*/)?lcb\.py(?=[\s`])\s*(?:--repo(?:=|\s+)\S+\s*)?|(?=(?:{_SUBCOMMANDS})[\s`]))"
)
# Every spelling argparse accepts for `--repo` (it expands unambiguous prefixes), with or without `=value`.
_REPO_OPTION_RE = re.compile(r"^--r(?:e(?:p(?:o)?)?)?(?:=.*)?$", re.DOTALL)
# The repository this process works on, once known; hints name it after `--repo`.
_hint_root: Path | None = None


def lcb_script() -> Path:
    """Absolute physical path of the `lcb.py` this process runs."""
    return (Path(__file__).resolve().parents[1] / "lcb.py").resolve()


def set_hint_root(root: Path | None) -> None:
    """Record the repository root hints name (`--repo <root>`); the first one recorded wins."""
    global _hint_root
    if _hint_root is None and root is not None:
        _hint_root = root


def lcb_prefix(root: Path | None = None) -> str:
    """The prefix of every hint and `excludedCommands` entry: `python3 <abs lcb.py> --repo <abs root>`.

    Without a known root (not in a repository) it is `python3 <abs lcb.py>`. Each path is shell-quoted
    (CU-20/L152), so a hint pasted into a shell still runs one command when the install path or the
    repository has characters that need quoting; `shlex.quote` reproduces a path that needs none byte for
    byte, so the `excludedCommands` patterns (only ever built from `_SAFE_PATH_RE` paths) do not change.
    """
    root = root or _hint_root
    return f"python3 {shlex.quote(str(lcb_script()))}" + (
        f" --repo {shlex.quote(str(root))}" if root is not None else ""
    )


def name_lcb_commands(text: str) -> str:
    """Rewrite every backticked lcb command in `text` to start with `lcb_prefix()` (idempotent)."""
    prefix = lcb_prefix()
    return _LCB_CMD_RE.sub(lambda _m: f"`{prefix} ", text).replace(f"`{prefix} `", f"`{prefix}`")


def _lcb_options(argv: list[str]) -> list[str]:
    """argv up to `verify`'s `--`, after which its own command follows; all of it for every other command.

    A `--` elsewhere (`scope -- release --repo X`) is not an end of options: Python 3.13+ argparse strips it
    in front of a nested subcommand and still parses what follows.
    """
    if "--" in argv:
        cut = argv.index("--")
        if "verify" in argv[:cut]:
            return argv[:cut]
    return argv


def _first_repo_value(argv: list[str]) -> str | None:
    """The value of the first repository option in lcb's own options, or None when there is none."""
    argv = _lcb_options(argv)
    for i, arg in enumerate(argv):
        if _REPO_OPTION_RE.match(arg):
            if "=" in arg:
                return arg.split("=", 1)[1]
            return argv[i + 1] if i + 1 < len(argv) else None
    return None


def require_parsed_repo(argv: list[str], parsed_repo: str) -> None:
    """Exit 3 `ambiguous_repo` unless argparse ended up with the first `--repo` of argv (or the default).

    Counting tokens is not enough: since Python 3.13 argparse strips a `--` in front of a nested subcommand,
    so `scope -- release --repo X` reaches the `release` parser with `--repo X`.
    """
    first = _first_repo_value(argv)
    if parsed_repo != (first if first is not None else "."):
        raise _refuse(
            f"The repository resolved to {parsed_repo!r}, not the first --repo ({first!r}); lcb takes exactly one "
            "--repo. Next: copy the lcb command from the hint as written and add no --repo of your own.",
            "ambiguous_repo",
            repo_options=[a for a in argv if _REPO_OPTION_RE.match(a)],
        )


def require_single_repo(argv: list[str]) -> None:
    """Exit 3 `ambiguous_repo` when lcb's own options name the repository more than once.

    The excluded commands pin `--repo <root>` before the subcommand; argparse keeps the last `--repo`, so a
    second one appended after the pattern's `*` would move an unsandboxed run to another repository.
    """
    repos = [a for a in _lcb_options(argv) if _REPO_OPTION_RE.match(a)]
    if len(repos) > 1:
        raise _refuse(
            f"The repository is named {len(repos)} times ({', '.join(repos)}); lcb takes exactly one --repo. "
            "Next: copy the lcb command from the hint as written and add no --repo of your own.",
            "ambiguous_repo",
            repo_options=repos,
        )


def _refuse(message: str, code: str, **details: Any) -> LcbError:
    return LcbError(message, EXIT_POLICY_FAIL, code=code, details=details)


def _cannot_read_config(directory: str | Path, stderr: str) -> LcbError:
    """The exit 3 `unsafe_git_config` refusal for git failing to read a repository's config."""
    return _refuse(
        f"git cannot read the git config of {directory} ({stderr}); lcb runs git outside the "
        "sandbox and only after checking that config. Next: stop and ask a human to fix the config "
        "(`git config --list --show-origin` shows the error).",
        "unsafe_git_config",
        keys=[],
        origins=[],
        reason=f"git cannot read the git config of {directory} ({stderr})",
        next="stop and ask a human to fix the config (`git config --list --show-origin` shows the error)",
    )


def _unreadable_own_config(repo: str | Path, refused: LcbError) -> LcbError | None:
    """An `unsafe_git_config` refusal when git could not discover the repository because its own config
    cannot be read (CU-06/L169); None when the `not_a_git_repo` refusal stands.

    Git reads config before discovery, so an unreadable `<git-dir>/config` surfaces as `not_a_git_repo`.
    The repository is located with `git_dirs` (lstat only: no file the agent can write is read for the
    decision), and the config is judged from its own metadata, never opened (nothing can block on it):
    a regular file owned by this user that `os.access` cannot read is the real problem. Nothing runs and
    nothing proceeds either way — the command refuses — and a real non-repository keeps `not_a_git_repo`.
    """
    if refused.code != "not_a_git_repo":
        return None
    try:
        dirs = git_dirs(Path(repo))
    except (LcbError, OSError):
        return None
    if dirs is None:
        return None
    config = dirs[1] / "config"
    try:
        info = config.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        return None
    if os.access(config, os.R_OK, effective_ids=True):
        return None
    stderr = str((refused.details or {}).get("stderr", "")).strip()[:200]
    return _cannot_read_config(repo, stderr)


def require_own_git_dir(repo: str | Path) -> None:
    """Refuse a work tree whose git dir is not its own (`foreign_git_dir`).

    The excluded commands run unsandboxed and delete state in both the work tree and the git dir. A gitfile
    pointing at another repository's git dir, or a git dir whose `core.worktree` names another work tree,
    would let them act on state the sandbox denies. Allowed: `<top>/.git` is that directory, or `<top>/.git`
    is a gitfile for a linked worktree whose `gitdir` backlink names `<top>/.git`.
    """
    try:
        root = repo_root(repo)
    except LcbError as exc:
        unreadable = _unreadable_own_config(repo, exc)
        if unreadable is not None:
            raise unreadable from exc
        raise
    res = run_git(root, ["rev-parse", "--absolute-git-dir"])
    git_dir = Path(res.stdout.strip()).resolve() if res.returncode == 0 and res.stdout.strip() else None
    dot_git = root / ".git"
    if git_dir is not None and not dot_git.is_symlink():
        if dot_git.is_dir() and dot_git.resolve() == git_dir:
            return
        try:
            backlink = (git_dir / "gitdir").read_text(encoding="utf-8").strip()
        except OSError:
            backlink = ""
        if dot_git.is_file() and backlink and Path(backlink).resolve() == dot_git.resolve():
            return
    raise _refuse(
        f"The git dir of {root} ({git_dir}) is not that work tree's own .git. lcb's state commands run outside "
        "the sandbox, so they only act on a repository whose .git belongs to it. Next: run the command from "
        "the repository itself (or a linked worktree made with `git worktree add`), without --repo pointing "
        "elsewhere.",
        "foreign_git_dir",
        repo_root=str(root),
        git_dir=str(git_dir) if git_dir else None,
    )


def _repo_relative(directory: str | Path, origin: str) -> str:
    """A config file inside the work tree of `directory` as a path from its root (the hints run from there).

    Git names it absolutely since lcb passes an absolute `GIT_DIR` (`git_ops.git_dirs`)."""
    dirs = git_dirs(directory)
    if dirs is None or not os.path.isabs(origin) or not Path(origin).is_relative_to(dirs[0]):
        return origin
    return Path(origin).relative_to(dirs[0]).as_posix()


def unsafe_git_config(directory: str | Path) -> list[tuple[str, str]]:
    """(origin, key) of every local or worktree git config key outside the allowlist, includes followed.

    `include.path`/`includeIf.*.path` are themselves refused: an included file may sit where the sandboxed
    agent can write it after this check.
    """
    res = run_git(directory, ["config", "--list", "--show-scope", "--show-origin", "--includes", "-z"])
    if res.returncode != 0:
        raise _cannot_read_config(directory, res.stderr.strip()[:200])
    fields = res.stdout.split("\0")
    unsafe: list[tuple[str, str]] = []
    for i in range(0, len(fields) - 2, 3):
        scope, origin, entry = fields[i], fields[i + 1], fields[i + 2]
        if scope not in ("local", "worktree"):
            continue
        key = entry.split("\n", 1)[0]
        if key not in _SAFE_GIT_KEYS and not _SAFE_GIT_KEY_RE.match(key):
            unsafe.append((_repo_relative(directory, origin.removeprefix("file:")), key))
    return list(dict.fromkeys(unsafe))


def require_safe_git_config(directory: str | Path) -> None:
    """Exit 3 `unsafe_git_config` when the repository at `directory` has git config that can run a program.

    A missing `directory` has no config to check; the command then fails on the path itself. A path that
    exists but is not a directory cannot be a repository: it is refused here as exit 2 `invalid_repo_path`
    (CU-06/L169), not as a config problem, and no git call runs for it either way.
    """
    path = Path(directory)
    if not path.exists():
        return
    if not path.is_dir():
        raise LcbError(
            f"Repository path is not a directory: {directory}. Next: pass the repository's root directory "
            "with --repo.",
            EXIT_CLI_ERROR,
            code="invalid_repo_path",
            details={"path": str(directory)},
        )
    unsafe = unsafe_git_config(directory)
    if not unsafe:
        return
    keys = ", ".join(f"`{key}` ({origin})" for origin, key in unsafe)
    reason = (
        f"Git config of {directory} sets {keys}, which can make git run a program; lcb runs git outside the "
        "sandbox (hooks, triage and scope), so it refuses this repository"
    )
    fixes = "; ".join(f"`git config --file {shlex.quote(o)} --unset-all {shlex.quote(k)}`" for o, k in unsafe)
    hint = (
        f"stop and ask a human to check how {'they' if len(unsafe) > 1 else 'it'} got there and remove "
        f"{'them' if len(unsafe) > 1 else 'it'} from the repository root: {fixes}"
    )
    raise LcbError(
        f"{reason}. Next: {hint}.",
        EXIT_POLICY_FAIL,
        code="unsafe_git_config",
        details={"keys": [key for _o, key in unsafe], "origins": [o for o, _k in unsafe], "reason": reason,
                 "next": hint},
    )


# What marks a directory as the root of an lcb-managed repository, seen without running git.
_WORKTREE_MARKERS = (".lcb-policy.json", ".lcb")


def _has_record_marker(root: Path) -> bool:
    """Use the host-side P6.U7 rule without opening the record or invoking Git."""
    try:
        record = (root / ".git" / "lcb").lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True  # An unreadable record cannot establish absence.
    return not is_empty_mount_point(record)


def inside_an_lcb_worktree(path: Path) -> bool:
    """True when the work tree around `path` (the nearest directory above holding `.git`) uses lcb: it has
    `.lcb-policy.json` or `.lcb/` at its top, or triage's record in `.git/lcb`. Looked up without running git."""
    try:
        start = path.resolve()
    except OSError:
        return False
    top = next((d for d in (start, *start.parents) if (d / ".git").exists()), None)
    if top is None:
        return False
    return any((top / marker).exists() for marker in _WORKTREE_MARKERS) or _has_record_marker(top)


def project_not_a_repo(project_dir: str, cwd: Path, host: str = "Claude Code") -> LcbError:
    if os.path.lexists(Path(project_dir) / ".git"):
        reason = f"Git cannot open .git in {host}'s project directory ({project_dir})"
        hint = "the repository's git dir is unreadable; a human inspects and repairs .git"
    else:
        reason = (
            f"{host}'s project directory ({project_dir}) is not in a git repository, but the working directory "
            f"({cwd}) is; lcb guards only the project's repository and never runs git elsewhere"
        )
        hint = f"stop and ask a human to start {host} at the root of the repository you are working in"
    return LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="project_not_a_repo",
                    details={"reason": reason, "next": hint})


def invalid_project_root(project_root: str, problem: str, host: str = "the harness") -> LcbError:
    """A `--project-root` the trusted host invocation gave that cannot name a repository to guard."""
    reason = f"The project root passed by {host} with --project-root ({project_root}) {problem}"
    hint = "fix the harness's project-root setting to the absolute path of the repository's root directory and retry"
    return LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="invalid_project_root",
                    details={"reason": reason, "next": hint})


def lcb_root_above(project_dir: str) -> Path | None:
    """The nearest directory strictly above `project_dir` that holds an lcb marker (file system only)."""
    try:
        start = Path(project_dir).resolve()
    except (OSError, RuntimeError):
        return None
    for d in start.parents:
        if any(os.path.lexists(d / marker) for marker in _WORKTREE_MARKERS) or _has_record_marker(d):
            return d
    return None


def require_project_at_lcb_root(project_dir: str | None, host: str = "Claude Code") -> None:
    """The host's project directory below an lcb-managed root fails closed (`project_below_lcb_root`).

    Started in a subdirectory, the sandboxed agent can `git init` (or plant a `.git`) there, and the hooks
    would then run git in a repository the agent made. Only the file system is consulted, never git.
    """
    if not project_dir:
        return
    root = lcb_root_above(project_dir)
    if root is None:
        return
    reason = (
        f"{host} was started in {project_dir}, below the lcb-managed repository {root}; lcb guards a "
        "session only when it starts at the repository root, so every edit is denied"
    )
    hint = f"stop and ask a human to restart {host} in {root}"
    raise LcbError(f"{reason}. Next: {hint}.", EXIT_POLICY_FAIL, code="project_below_lcb_root",
                   details={"reason": reason, "next": hint, "root": str(root)})


def _lcb_code_dir(root: Path, script: Path) -> Path:
    """What the agent must not edit: the plugin bundle (hooks too) when the repo is outside it, else `scripts/`."""
    bundle = script.parent.parent
    if script.parent.name == "scripts" and bundle != Path(bundle.anchor) and not root.is_relative_to(bundle):
        return bundle
    return script.parent


def _edit_rule(root: Path, path: Path) -> str:
    """`Edit(./<rel>)` inside the repo, `Edit(//<abs>)` outside it."""
    if path.is_relative_to(root):
        return f"Edit(./{path.relative_to(root).as_posix()})"
    return f"Edit(/{path.as_posix()})"


def _worktree_config_enabled(root: Path) -> bool:
    # Git selects this extension from the shared repository config. A setting in
    # the user's global config or in config.worktree itself cannot turn it off.
    result = run_git(root, ["config", "--local", "--bool", "--get", "extensions.worktreeConfig"])
    if result.returncode == 1 and not result.stdout and not result.stderr:
        return False  # no such key
    value = result.stdout.strip()
    if result.returncode or value not in ("true", "false"):
        raise _cannot_read_config(root, result.stderr.strip()[:200] or "unknown extensions.worktreeConfig")
    return value == "true"


def _ensure_worktree_config(root: Path, directory: Path) -> None:
    """Prepare an empty file for a missing config without ever opening an existing one for writing."""
    name = "config.worktree"
    path = directory / name
    try:
        parent = _open_at(str(directory), _DIR_FLAGS | os.O_NOFOLLOW)
        try:
            try:
                fd = _open_at(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            except FileExistsError:
                original = _lstat_at(name, dir_fd=parent)
            else:
                try:
                    os.fchmod(fd, 0o600)  # the caller's umask may have masked owner read access
                    original = os.fstat(fd)
                finally:
                    os.close(fd)
            if not stat.S_ISREG(original.st_mode) or not os.path.samestat(original, path.lstat()):
                raise OSError("expected a stable regular file")
        finally:
            os.close(parent)
    except OSError as exc:
        raise _refuse(
            f"Cannot protect {path} ({exc}). Next: ask a human to check this Git config file "
            "and its parent directory, then run `sandbox-profile --harness claude` again.",
            "invalid_path", path=str(path), repo_root=str(root),
        ) from None


def _git_config_rules(root: Path, git_dir: Path) -> list[str]:
    """Deny the config and hooks of the work tree's git dir and, for a linked worktree, of the common dir."""
    res = run_git(root, ["rev-parse", "--git-common-dir"])
    raw = res.stdout.strip()
    common = (root / raw).resolve() if res.returncode == 0 and raw else git_dir
    rules: list[str] = []
    # Git runs hooks from the common dir: create a missing one empty, as `git init` does, so its deny stays and
    # the agent cannot plant a hook that a human's own git later runs outside the sandbox.
    if not os.path.lexists(common / "hooks"):
        (common / "hooks").mkdir(mode=0o755)
    # Only paths that exist now: Linux's sandbox blocks a missing denied path by planting an unreadable file
    # there, which breaks every git command inside it. lcb never needs a missing `commondir` or `gitdir`
    # denied, since it pins its git dirs through GIT_DIR/GIT_COMMON_DIR (`git_ops.git_dirs`).
    worktree_config = _worktree_config_enabled(root)
    for d in dict.fromkeys([git_dir, common]):
        if worktree_config:
            _ensure_worktree_config(root, d)
        for name in ("config", "config.worktree", "commondir", "gitdir"):
            if (worktree_config and name == "config.worktree") or os.path.lexists(d / name):
                rules.append(_edit_rule(root, d / name))
        if os.path.lexists(d / "hooks"):
            rules.append(_edit_tree_rule(root, d / "hooks"))
    if (root / ".git").is_file():  # a linked worktree's gitfile names its git dir
        rules.append(_edit_rule(root, root / ".git"))
        # Its git dir comes from `lcb worktree create`'s record and index (`git_ops.git_dirs`); both exist here.
        for record_dir in (common / "lcb", worktree_index_dir()):
            if record_dir is not None and os.path.lexists(record_dir):
                rules.append(_edit_tree_rule(root, record_dir))
    return rules


def _edit_tree_rule(root: Path, path: Path) -> str:
    """`Edit(./<rel>/**)` inside the repo, `Edit(//<abs>/**)` outside it (e.g. a linked worktree's git dir)."""
    if path.is_relative_to(root):
        return f"Edit(./{path.relative_to(root).as_posix()}/**)"
    return f"Edit(/{path.as_posix()}/**)"


def _policy_rules(pattern: str) -> list[str]:
    """Claude Code `Edit` rules matching what lcb's `_matches_glob(pattern)` matches (anchored at the repo)."""
    trailing = pattern.replace("\\", "/").endswith("/")
    norm = _normalize_rel(pattern).lstrip("/")
    if not norm:
        return ["Edit(./**)"]
    if trailing:
        return [f"Edit(./{norm}/**)"]
    if any(ch in norm for ch in "*?["):
        return [f"Edit(./{norm})"]
    return [f"Edit(./{norm})", f"Edit(./{norm}/**)"]  # a literal path also covers everything below it


_WILDCARDS = "*?["
# A tracked path with one of these gets no exact rule: Claude Code would read it as a pattern or misparse it.
# U+FFFD is not on the list: `_tracked_at_head` decodes UTF-8 exactly, so a name that genuinely contains it keeps
# its own spelling. A name that is not UTF-8 is kept out by its per-entry flag, not by a character class.
_UNSAFE_RULE_PATH_RE = re.compile(r"[*?\[\]()\\\x00-\x1f\x7f]")
GLOB_WARNING = "glob_not_enforced_by_sandbox"


def is_policy_glob(pattern: str) -> bool:
    """True for a glob entry; False for a directory pattern (`dir/`, `dir/**`, `**`) or an exact path."""
    norm = _normalize_rel(pattern).lstrip("/")
    if not any(ch in norm for ch in _WILDCARDS):
        return False
    if norm == "**":
        return False
    return not (norm.endswith("/**") and not any(ch in norm[:-3] for ch in _WILDCARDS))


def profile_denied_paths(root: Path) -> set[str]:
    """Exact work-tree paths denied at HEAD, including the policy file in a legacy repository."""
    paths = {POLICY_PATH}
    try:
        policy = read_policy_at(root, "HEAD")
    except (LcbError, OSError):
        return paths
    if policy is None:
        return paths
    for pattern in [*policy["protected_paths"], *policy["locked_tests"]]:
        if is_policy_glob(pattern):
            continue
        norm = _normalize_rel(pattern).lstrip("/")
        if norm and norm != "**":
            paths.add(norm.removesuffix("/**"))
    return paths


def _tracked_at_head(root: Path) -> list[tuple[str, bool]]:
    """Every path tracked at `HEAD` (`ls-tree -r`, symlinks included), never the working tree or the index.

    Raw bytes, so valid UTF-8 keeps its exact spelling (a genuine U+FFFD included) with `True`; a name that is
    not UTF-8 decodes lossily to U+FFFD, as git shows it, with `False` (CU-19: with the old `errors="replace"`
    decoding the two were indistinguishable, so no U+FFFD name could get an exact rule)."""
    res = run_git(root, ["-c", "core.quotePath=false", "ls-tree", "-r", "-z", "--name-only", "HEAD"],
                  binary_output=True)
    if res.returncode != 0:
        stderr = res.stderr.decode("utf-8", "replace").strip()[:200]
        raise _refuse(
            f"git ls-tree HEAD failed ({stderr}), so the policy's globs cannot be expanded. "
            "Next: stop and ask a human to check the repository with `git ls-tree -r HEAD`.",
            "git_failed",
        )
    tracked: list[tuple[str, bool]] = []
    for raw in res.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            tracked.append((raw.decode("utf-8"), True))
        except UnicodeDecodeError:
            tracked.append((raw.decode("utf-8", "replace"), False))
    return tracked


def _glob_warning(key: str, pattern: str, expanded: list[str], unexpanded: list[str]) -> dict[str, Any]:
    message = (
        f"The {key} entry '{pattern}' is a glob, which the OS sandbox does not enforce. The profile denies the "
        f"{len(expanded)} file(s) tracked at HEAD that it matches by exact path; a matching file created after "
        "this profile was printed, or not tracked at HEAD, is protected only by Claude Code's permission parser "
        "(Edit tools, literal redirects) and by CI, not by the OS sandbox. Reprint and merge the profile after "
        "such a file is committed."
    )
    if unexpanded:
        message += (
            f" These matching paths got no exact rule because Claude Code would read them as patterns, or "
            "their names are not valid UTF-8 (git shows such a name as U+FFFD, which is also how it is listed "
            "here; a tracked name that genuinely contains U+FFFD is valid UTF-8 and gets its exact rule unless "
            "a metacharacter also in it independently prevents one): "
            f"{', '.join(unexpanded)}."
        )
    if not expanded and not unexpanded:
        message += " Right now no tracked file at HEAD matches it, so the OS sandbox covers nothing for this entry."
    return {"code": GLOB_WARNING, "policy_key": key, "pattern": pattern, "expanded": expanded,
            "unexpanded": unexpanded, "message": message}


def _expand_globs(root: Path, policy: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Exact `Edit(./<path>)` rules for the files tracked at HEAD each policy glob matches, and one warning
    per (policy key, glob)."""
    globs = {(key, pattern) for key in ("protected_paths", "locked_tests") for pattern in policy[key]
             if is_policy_glob(pattern)}
    if not globs:
        return [], []
    tracked = _tracked_at_head(root)
    rules: list[str] = []
    warnings: list[dict[str, Any]] = []
    for key, pattern in sorted(globs):
        # the glob as written, as the hooks match it; a lossy (non-UTF-8) name matches under its U+FFFD spelling.
        # One `_matches_glob` pass per tracked path: a matched name goes to `expanded` unless it is not valid
        # UTF-8 or contains a metacharacter, so a genuine U+FFFD only stays unexpanded if another character
        # (a metacharacter) independently prevents an exact rule.
        expanded: list[str] = []
        unexpanded: list[str] = []
        for path, is_utf8 in tracked:
            if not _matches_glob(path, pattern):
                continue
            if not is_utf8 or _UNSAFE_RULE_PATH_RE.search(path):
                unexpanded.append(path)
            else:
                expanded.append(path)
        # Stable sort: two distinct encodings with the same display (a genuine U+FFFD and a lossy-decoded
        # name) keep git's ls-tree order, and the per-entry byte distinction decides which list each is in.
        expanded.sort()
        unexpanded.sort()
        rules.extend(f"Edit(./{p})" for p in expanded)
        warnings.append(_glob_warning(key, pattern, expanded, unexpanded))
    return rules, warnings


def _refuse_lcb_path(root: Path, lcb_dir: Path) -> LcbError:
    return _refuse(
        f"{lcb_dir} exists but is not a directory (a symlink or another file). lcb keeps its state in a real "
        "`.lcb/` directory and does not follow or replace what is there. Next: a human removes that path, then "
        "run `sandbox-profile --harness claude` again.",
        "invalid_path",
        path=".lcb",
        repo_root=str(root),
    )


def _remove_lcb_dir_made(lcb_dir: Path, made: os.stat_result) -> bool:
    """Remove the empty `.lcb` lcb just made, but only if it is still the same directory (same device and
    inode) and still empty: anything swapped in its place is someone else's and is never touched."""
    try:
        now = os.lstat(lcb_dir)
    except OSError:
        return False
    if (now.st_dev, now.st_ino) != (made.st_dev, made.st_ino):
        return False
    try:
        os.rmdir(lcb_dir)
    except OSError:
        return False  # not empty any more, or removed meanwhile: leave whatever is there
    return True


def _refuse_lcb_mode(root: Path, lcb_dir: Path, mode: int | None, made: os.stat_result | None = None) -> LcbError:
    shown = "unknown" if mode is None else f"{mode:04o}"
    if made is not None and _remove_lcb_dir_made(lcb_dir, made):
        # The directory lcb created is gone, so the next run starts from a clean slate instead of
        # accepting a non-0755 `.lcb` it finds already there.
        pass
    return _refuse(
        f"lcb created {lcb_dir} but could not give it mode 0755 (it is {shown}), so a sandboxed `verify` might "
        "not be able to use it. Next: a human checks the file system (ACLs, mount options), sets the directory "
        "to 0755 or removes it, then run `sandbox-profile --harness claude` again.",
        "invalid_path",
        path=".lcb",
        repo_root=str(root),
    )


def _mkdir_0755(lcb_dir: Path) -> None:
    """`os.mkdir(lcb_dir, 0o755)` under umask 022, so the owner can always open what it just created.

    `os.umask` is process-wide; it is restored at once, before anything else runs.
    """
    old = os.umask(0o022)
    try:
        os.mkdir(lcb_dir, 0o755)
    finally:
        os.umask(old)


def _ensure_lcb_dir(root: Path) -> None:
    """Create a missing `<repo>/.lcb` empty (0755); leave a real directory alone; refuse anything else.

    While `.lcb/` is missing, Claude Code's sandbox mounts an empty read-only directory there (its denied
    `.lcb/scope.json` lives under it), so a sandboxed `verify` could not write its receipt before `triage`.
    Checked with `lstat` only: a symlink is never followed. `os.mkdir` creates nothing through a planted link,
    and if something appears between the check and the mkdir it is checked again the same way. The new
    directory is created under umask 022 and set to 0755 through an `O_NOFOLLOW` descriptor, only when that
    descriptor is the directory the mkdir made (same device and inode, owned by us); a directory that cannot
    be made 0755 is refused. On a file system whose new directories are not owned by the effective uid
    (root-squash NFS, vfat), where the chmod is skipped, the directory lcb just made is mode-checked the
    same way (same dev/ino, anything else is never touched): 0755 passes, any other mode is refused.
    """
    lcb_dir = root / ".lcb"
    for _ in range(2):
        try:
            st = os.lstat(lcb_dir)
        except FileNotFoundError:
            try:
                _mkdir_0755(lcb_dir)
            except FileExistsError:
                continue  # raced: whatever is there now gets the same lstat check
            try:
                made = os.lstat(lcb_dir)
            except FileNotFoundError:
                continue  # removed right after the mkdir: check again
            if not stat.S_ISDIR(made.st_mode):
                continue  # replaced right after the mkdir: the lstat check decides, nothing is chmod-ed
            if made.st_uid != os.geteuid():
                # A file system whose new directories are not owned by the effective uid (root-squash
                # NFS, vfat) skips the chmod below, so the directory lcb just made must not be accepted
                # unchecked: when it is still the same one (same dev/ino), its mode decides.
                try:
                    now = os.lstat(lcb_dir)
                except FileNotFoundError:
                    continue
                if (now.st_dev, now.st_ino) != (made.st_dev, made.st_ino):
                    continue  # replaced: never chmod or refuse someone else's directory
                if stat.S_IMODE(now.st_mode) != 0o755:
                    raise _refuse_lcb_mode(root, lcb_dir, stat.S_IMODE(now.st_mode), made) from None
                return  # lcb's own directory, already 0755: nothing to chmod
            try:
                fd = os.open(lcb_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except OSError:
                try:
                    now = os.lstat(lcb_dir)
                except FileNotFoundError:
                    continue
                if (now.st_dev, now.st_ino) != (made.st_dev, made.st_ino):
                    continue  # replaced: check again
                raise _refuse_lcb_mode(root, lcb_dir, stat.S_IMODE(now.st_mode), made) from None
            try:
                opened = os.fstat(fd)
                if (opened.st_dev, opened.st_ino) != (made.st_dev, made.st_ino):
                    continue  # someone else's directory: never chmod it; the lstat check decides
                if stat.S_IMODE(opened.st_mode) != 0o755:
                    try:
                        os.fchmod(fd, 0o755)
                    except OSError:
                        pass
                    opened = os.fstat(fd)
                if stat.S_IMODE(opened.st_mode) != 0o755:
                    raise _refuse_lcb_mode(root, lcb_dir, stat.S_IMODE(opened.st_mode), made)
            finally:
                os.close(fd)
            return
        if stat.S_ISDIR(st.st_mode):
            return
        raise _refuse_lcb_path(root, lcb_dir)
    # The path vanished between the mkdir and the re-check (both loop passes): name the race, not a
    # permanent "not a directory" that a human would chase on the file system.
    raise _refuse(
        f"{lcb_dir} was removed or replaced during creation, so lcb cannot give it mode 0755. Next: run "
        "`sandbox-profile --harness claude` again; if it keeps happening, a human checks what is removing it.",
        "invalid_path",
        path=".lcb",
        repo_root=str(root),
    )


def _refuse_ref_dir(root: Path, path: Path, why: str) -> LcbError:
    return _refuse(
        f"{path} {why}. lcb keeps its refs in real directories there, which the profile denies, and does not "
        "follow or replace what is there. Next: stop and ask a human to check how it got there and remove it, "
        "then run `sandbox-profile --harness claude` again.",
        "invalid_path",
        path=str(path),
        repo_root=str(root),
    )


# The ref-dir walk's `dir_fd` calls, bound at import: it opens each component relative to its parent's descriptor,
# and needs these exact functions (unit tests replace `os.open`/`os.mkdir` with path-only fakes for `.lcb`).
_open_at = os.open
_mkdir_at = os.mkdir
_lstat_at = os.lstat
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC


def _mkdir_0755_at(name: str, parent_fd: int) -> None:
    """`mkdir(name, 0o755)` in the directory `parent_fd` holds, under umask 022 (restored at once)."""
    old = os.umask(0o022)
    try:
        _mkdir_at(name, 0o755, dir_fd=parent_fd)
    finally:
        os.umask(old)


def _open_or_make_dir(root: Path, path: Path, parent_fd: int) -> int:
    """An `O_NOFOLLOW` descriptor of the directory `path`, created 0755 (`_mkdir_0755_at`) when missing.

    Every step names only `path.name` relative to `parent_fd`, the held descriptor of its parent, so no component
    is ever resolved again by path: checked with `lstat` first and opened with `O_NOFOLLOW`, a symlink is never
    followed, here or above. A new directory is set to 0755 whatever the umask, only when the descriptor is the one
    the mkdir made; an existing one is left as it is. Anything else (a symlink, a file, a directory that cannot be
    made 0755) is refused, never replaced.
    """
    name = path.name
    for _ in range(2):
        made = None
        try:
            st = _lstat_at(name, dir_fd=parent_fd)
        except FileNotFoundError:
            try:
                _mkdir_0755_at(name, parent_fd)
                made = _lstat_at(name, dir_fd=parent_fd)
            except FileExistsError:
                continue  # raced: whatever is there now gets the same check
            except FileNotFoundError:
                continue  # removed right after the mkdir: check again
        else:
            if not stat.S_ISDIR(st.st_mode):
                raise _refuse_ref_dir(root, path, "exists but is not a directory (a symlink or another file)")
        try:
            fd = _open_at(name, _DIR_FLAGS | os.O_NOFOLLOW, dir_fd=parent_fd)
        except FileNotFoundError:
            continue
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise _refuse_ref_dir(root, path, "exists but is not a directory (a symlink or another file)") from None
            raise _refuse_ref_dir(root, path, f"cannot be opened ({exc.strerror})") from None
        try:
            opened = os.fstat(fd)
            if made is not None and (opened.st_dev, opened.st_ino) == (made.st_dev, made.st_ino):
                if stat.S_IMODE(opened.st_mode) != 0o755:
                    with contextlib.suppress(OSError):
                        os.fchmod(fd, 0o755)
                    opened = os.fstat(fd)
                if stat.S_IMODE(opened.st_mode) != 0o755:
                    mode = stat.S_IMODE(opened.st_mode)
                    raise _refuse_ref_dir(root, path, f"was created but cannot be given mode 0755 (it is {mode:04o})")
        except BaseException:
            os.close(fd)
            raise
        return fd
    raise _refuse_ref_dir(root, path, "keeps changing while lcb creates it")


def ensure_ref_dirs(root: Path, git_dir: Path) -> None:
    """Create each missing directory of `REF_DIRS` under `git_dir` (0755); refuse a symlink or a non-directory.

    Linux's sandbox plants a placeholder at a denied path that does not exist, which inside the ref store makes
    `git gc` fail and breaks later journal writes; the denied directories therefore exist before it starts. The
    walk starts from a held descriptor of `git_dir` and opens each component relative to its parent's descriptor
    (`_open_or_make_dir`), so a parent swapped for a symlink mid-walk is never followed and nothing is created
    where it points. Once all are open, each name must still be, in its parent, the directory its descriptor holds,
    so such a swap is refused too.
    """
    fds: dict[str, int] = {}
    try:
        try:
            fds[""] = _open_at(str(git_dir), _DIR_FLAGS)
        except OSError as exc:
            raise _refuse_ref_dir(root, git_dir, f"cannot be opened ({exc.strerror})") from None
        for rel in REF_DIRS:
            parent = rel.rpartition("/")[0]
            fds[rel] = _open_or_make_dir(root, git_dir / rel, fds[parent])
        for rel in REF_DIRS:
            parent, _, name = rel.rpartition("/")
            opened = os.fstat(fds[rel])
            try:
                now = _lstat_at(name, dir_fd=fds[parent])
            except OSError:
                now = None
            if now is None or (now.st_dev, now.st_ino) != (opened.st_dev, opened.st_ino):
                raise _refuse_ref_dir(root, git_dir / rel, "changed while lcb created lcb's ref directories")
    finally:
        for fd in fds.values():
            os.close(fd)


def build_profile(root: Path) -> dict[str, Any]:
    """The `settings` object for `.claude/settings.json`. Every deny path comes from the policy at HEAD."""
    return build_profile_and_warnings(root)[0]


def build_profile_and_warnings(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """`settings` plus the profile's `warnings` (one per policy glob, sorted by policy key and pattern)."""
    require_files_ref_storage(root)
    script = lcb_script()
    if script.is_relative_to(root):
        raise _refuse(
            f"The running lcb.py ({script}) is inside the repository {root}. Commands excluded from the sandbox "
            "would run a script the agent can edit. Next: install lcb outside the repository (for example the "
            "Claude Code plugin) and run sandbox-profile with that copy.",
            "lcb_inside_repo",
            lcb=str(script),
            repo_root=str(root),
        )
    if not _SAFE_PATH_RE.match(str(script)) or ".." in script.parts:
        raise _refuse(
            f"The path of the running lcb.py ({script}) has characters that need shell quoting or act as "
            "wildcards in excludedCommands. Next: install lcb under a path of letters, digits and `._-/`.",
            "unsafe_lcb_path",
            lcb=str(script),
        )
    if not _SAFE_PATH_RE.match(str(root)) or ".." in root.parts:
        raise _refuse(
            f"The repository path ({root}) has characters that need shell quoting or act as wildcards in "
            "excludedCommands. Next: move the repository under a path of letters, digits and `._-/`.",
            "unsafe_repo_path",
            repo_root=str(root),
        )
    policy = read_policy_at(root, "HEAD")
    if policy is None:
        raise _refuse(
            f"No {POLICY_PATH} is committed at HEAD, so there is nothing to deny. Next: a human commits a "
            f"{POLICY_PATH} in a reviewed commit, then run `sandbox-profile --harness claude` again.",
            "missing_policy",
        )
    finding = interpreter_check.check(root)
    if finding is not None:
        refusal = interpreter_check.refusal(finding)
        raise _refuse(refusal["message"], "interpreter_inside_repo", **refusal["details"])
    state_dir = git_state_dir(root)
    git_dir = state_dir.parent
    _ensure_lcb_dir(root)
    ensure_ref_dirs(root, git_dir)
    deny: list[str] = []
    for pattern in [*policy["protected_paths"], *policy["locked_tests"]]:
        deny.extend(_policy_rules(pattern))
    # The Linux sandbox enforces only directory and exact-path rules: add one per tracked file a glob matches.
    glob_rules, warnings = _expand_globs(root, policy)
    deny.extend(glob_rules)
    deny.extend([f"Edit(./{POLICY_PATH})", f"Edit(./{SCOPE_REL})", _edit_tree_rule(root, state_dir)])
    # lcb's refs: only `run start` and `run resume` (excluded) and host-side `run drive` and `project` write them.
    deny.extend(_edit_tree_rule(root, git_dir / rel) for rel in DENIED_REF_DIRS)
    # The hooks and the excluded commands run git outside the sandbox; its config must stay as the human left it.
    deny.extend(_git_config_rules(root, git_dir))
    # lcb's own code: the excluded commands (and the plugin's hooks) run it outside the sandbox.
    deny.append(_edit_tree_rule(root, _lcb_code_dir(root, script)))
    prefix = lcb_prefix(root)  # pins the repository: `ambiguous_repo` refuses a second --repo
    settings = {
        "sandbox": {
            "enabled": True,
            "allowUnsandboxedCommands": False,
            "failIfUnavailable": True,
            "excludedCommands": [f"{prefix} {sub} *" for sub in EXCLUDED_SUBCOMMANDS],
        },
        "permissions": {"deny": list(dict.fromkeys(deny))},
    }
    return settings, warnings


def _handle_sandbox_profile(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    settings, warnings = build_profile_and_warnings(root)
    json_emit({"ok": True, "settings": settings, "warnings": warnings}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def register_subparsers(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sandbox-profile",
        help="Print Claude Code sandbox settings that deny writes to the policy's protected and locked paths",
    )
    parser.add_argument("--harness", choices=["claude"], required=True, help="Harness to emit settings for")
    parser.set_defaults(func=_handle_sandbox_profile)
