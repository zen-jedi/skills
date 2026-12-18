"""CI-mode policy evaluation for `guard --mode ci` (Python 3 stdlib only).

`_evaluate_ci_policy` checks a change against the policy committed at the base commit: changed paths
(policy file, `locked_tests`, `protected_paths`, approvals), then optionally runs every `ci_commands`
entry and checks that each locked test file's tests reached pytest and executed. It also holds the
oracle-run helpers `verify` shares (`_fresh_pycache`, `_pycache_argv`, `_sourceless_bytecode`,
`_PYTEST_ENV_OVERRIDES`) and `_resolve_commit_sha`. guard.py imports from here; this module never
imports guard.py.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

from .approval import apply_ci_approval
from .ci_install import ci_install_violations
from .git_ops import (
    EXIT_CLI_ERROR,
    LcbError,
    _ignored,
    _venv_skippable,
    head_sha,
    run_git,
    sourceless_violations,
    unstorable_error,
    without_crash_hook,
    without_graft_env,
)
from .junit import (
    PYTEST_COLLECT_DEFAULTS,
    JUnitReportError,
    Probe,
    PytestConfigError,
    base_pytest_patterns,
    case_is_test,
    ci_report_args,
    executed_cases,
    executed_tests,
    fresh_report_path,
    is_pytest_command,
    is_unittest_command,
    node_id_for,
    node_id_is,
    pytest_file_matches,
    pytest_name_matches,
    pytest_runner,
    read_probe,
    split_node_id,
    unittest_tests_ran,
    with_pytest_flags,
    write_probe,
)
from .policy import POLICY_PATH, read_policy_at
from .triage import _matches_glob, _normalize_rel
from .weakened_tests import audit_change


def _resolve_commit_sha(root: Path, ref: str) -> str | None:
    res = run_git(root, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    if res.returncode != 0:
        return None
    sha = res.stdout.strip()
    return sha or None


# Environment that changes what pytest runs without showing in argv; set empty under a policy. Empty,
# not removed: `uv run` fills unset variables from `--env-file`/`UV_ENV_FILE` (`.env` in the tree) but
# keeps set ones, and pytest ignores both when empty.
_PYTEST_ENV_OVERRIDES = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")


# Environment variable -> mkdtemp prefix for every cache directory `_fresh_pycache` sets. The tools'
# own caches would otherwise be read from (and written into) the tree: a planted `.ruff_cache` or
# `.mypy_cache` entry can suppress a finding. Each variable beats the tool's config-file setting;
# only a `--cache-dir` in the argv (a reviewed `verify_commands`/`ci_commands` entry) wins over it.
_FRESH_CACHE_DIRS = (
    ("PYTHONPYCACHEPREFIX", "lcb-pycache-"),
    ("RUFF_CACHE_DIR", "lcb-ruff-cache-"),
    ("MYPY_CACHE_DIR", "lcb-mypy-cache-"),
)


@contextmanager
def _fresh_pycache(root: Path, env: dict[str, str]) -> Iterator[str]:
    """Point `PYTHONPYCACHEPREFIX`, `RUFF_CACHE_DIR` and `MYPY_CACHE_DIR` in `env` (overriding any
    inherited value) at new empty directories outside `root`, removed afterwards; yield the bytecode one.

    Python then reads and writes bytecode only there, so a stale `.pyc` in the tree can never
    stand in for its source, and ruff and mypy never read a cache from the tree or write one into it.
    The argv is not inspected, so wrapped runners (`uv run ruff ...`) get them too. `-E`/`-I` ignore
    `PYTHONPYCACHEPREFIX`, so `_pycache_argv` also passes that directory as `-X pycache_prefix`.
    """
    made: list[Path] = []
    try:
        resolved_root = root.resolve()
        for key, prefix in _FRESH_CACHE_DIRS:
            tmp = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
            made.append(tmp)
            if tmp == resolved_root or resolved_root in tmp.parents:
                raise LcbError(
                    f"Temporary directory {tmp} is inside the repository; bytecode and tool caches must be "
                    "written outside it. Next: set TMPDIR to a directory outside the repository and rerun.",
                    EXIT_CLI_ERROR,
                    code="invalid_tmpdir",
                    details={"tmpdir": str(tmp)},
                )
            env[key] = str(tmp)
        yield str(made[0])
    finally:
        for tmp in made:
            shutil.rmtree(tmp, ignore_errors=True)


def _pycache_argv(argv: list[str], prefix: str) -> list[str]:
    """`<python> ...` (also under `uv run`) gets `-X pycache_prefix=<prefix>` right after the executable;
    `-X` options hold under `-E`/`-I`."""
    python = pytest_runner(argv)[0]
    if python is None:
        return argv
    return [*argv[: python + 1], "-X", f"pycache_prefix={prefix}", *argv[python + 1 :]]


def _sourceless_bytecode(root: Path) -> list[str]:
    """`.pyc` files outside `__pycache__`: Python imports them without any source (`pkg/__init__.pyc`
    shadows `pkg.py`), whatever the cache prefix. `.git` and virtualenvs (`pyvenv.cfg`) are skipped.

    Directory symlinks are followed (`followlinks=True`) so bytecode reached through a link inside the
    tree is found; a visited-realpath set stops loops and double visits. A symlink that resolves outside
    the repository root is never walked (it could be an unbounded foreign tree): the link itself is
    reported instead, as the diff would show it. `root` is compared as a resolved path, so a repository
    reached through a symlink still works."""
    resolved_root = root.resolve()
    found: list[str] = []
    unreadable: list[str] = []
    visited: set[str] = set()

    def unreadable_dir(err: OSError) -> None:
        """A directory the walk cannot read (mode 000) fails closed: git cannot list what is inside it, so a
        planted FIFO there would run past every check. Git-ignored directories keep their exemption."""
        try:
            rel = Path(err.filename).relative_to(root).as_posix()
        except (TypeError, ValueError):
            return  # not under the root: nothing lcb can name
        unreadable.append(rel)

    for dirpath, dirnames, filenames in os.walk(root, followlinks=True, onerror=unreadable_dir):
        keep: list[str] = []
        for d in dirnames:
            if d == ".git":
                continue
            link = Path(dirpath, d)
            try:
                target = link.resolve()
            except OSError:
                keep.append(d)  # unreadable link: let os.walk report it through onerror-less skipping
                continue
            if target != resolved_root and resolved_root not in target.parents:
                # The link leaves the repository: report it instead of walking the foreign tree, unless
                # it is a virtualenv (a `pyvenv.cfg` at its top), which no walk descends into (P13.U10).
                if not os.path.isfile(Path(dirpath, d, "pyvenv.cfg")):
                    found.append(link.relative_to(root).as_posix())
                continue
            if link.is_symlink():
                key = str(target)
                if key in visited:
                    continue  # a loop or a second link to the same directory: already walked
                visited.add(key)
                # A virtualenv reached through a link is never walked (P13.U10): the walk does not
                # descend into a link, so the venv behind it keeps its exemption however it is named.
                if os.path.isfile(Path(dirpath, d, "pyvenv.cfg")):  # os.path swallows OSError (EACCES)
                    continue
                keep.append(d)
                continue
            if os.path.isfile(Path(dirpath, d, "pyvenv.cfg")) and _venv_skippable(
                root, Path(dirpath, d).relative_to(root).as_posix()
            ):
                continue  # a skippable virtualenv: not walked
            keep.append(d)
        dirnames[:] = keep
        if Path(dirpath).name != "__pycache__":
            found += [Path(dirpath, f).relative_to(root).as_posix() for f in filenames if f.lower().endswith(".pyc")]
    if unreadable and (left := [rel for rel in unreadable if rel not in _ignored(root, unreadable)]):
        raise unstorable_error(left, root)
    return sorted(found)  # raw names: the reports classify them raw and render them with `_display_path`


# Locked tests named in one violation message before it says "and N more".
_MISSING_SHOWN = 5


def _git_z_list(root: Path, args: list[str], what: str) -> list[str]:
    """NUL-separated paths from a git plumbing command; any git failure is an error (fail closed)."""
    res = run_git(root, ["-c", "core.quotePath=false", *args])
    if res.returncode != 0:
        raise LcbError(
            f"git failed while listing {what}: {res.stderr.strip()}",
            EXIT_CLI_ERROR,
            code="git_error",
            details={"args": args},
        )
    return [_normalize_rel(raw) for raw in res.stdout.split("\0") if raw]


def _ci_changed_paths(root: Path, base_sha: str | None) -> list[str]:
    """Every path whose tree entry differs between `base_sha` and HEAD, plus uncommitted tracked changes.

    Plumbing `diff-tree` ignores `diff.*` config, and `--no-renames` lists both sides of a move, so a
    rename, deletion, mode-only change or file-to-symlink swap each name the path they touch.
    Tracked working-tree edits count (an install step may rewrite a checked-out file before the
    oracle runs); untracked files such as build leftovers are not part of the change.
    """
    changed = _ci_uncommitted_paths(root)
    cur = head_sha(root)
    if base_sha and cur and base_sha != cur:
        changed.update(
            _git_z_list(root, ["diff-tree", "-r", "-z", "--no-renames", "--name-only", base_sha, cur], "changed paths")
        )
    return sorted(changed)


def _ci_uncommitted_paths(root: Path) -> set[str]:
    """Tracked paths whose index or working-tree copy differs from HEAD."""
    changed: set[str] = set()
    if head_sha(root) is None:
        return changed
    for args in (["diff-index", "--cached", "--name-only", "-z", "HEAD"], ["diff-files", "--name-only", "-z"]):
        changed.update(_git_z_list(root, args, "uncommitted changes"))
    return changed


def _ci_policy_violations(
    changed: list[str],
    policy: dict[str, Any],
    ref_label: str,
    base_sha: str | None,
    root: Path,
) -> list[dict[str, Any]]:
    """Policy violations for `changed`; `base_sha`/`root` resolve the base policy's locked link closure."""
    from .scope_rules import (  # local: scope_rules imports this module
        _in_closure,
        locked_link_closure,
        unresolved_link_violations,
    )

    violations: list[dict[str, Any]] = []
    closure, unresolved = locked_link_closure(root, base_sha, [str(p) for p in policy["locked_tests"]])
    for rel in changed:
        if rel == POLICY_PATH:
            violations.append(
                {
                    "code": "policy_modified",
                    "message": f"'{POLICY_PATH}' changed since {ref_label}; CI keeps enforcing the base policy. "
                    "Next: keep the policy change out of this change and let a human make it.",
                    "path": rel,
                }
            )
        locked = next((pat for pat in policy["locked_tests"] if _matches_glob(rel, pat)), None)
        if locked is not None:
            violations.append(
                {
                    "code": "locked_test_modified",
                    "message": f"Locked test '{rel}' changed since {ref_label} (policy locked_tests: '{locked}'). "
                    "Next: restore it from the base commit (git checkout <base> -- <path>) and fix the code instead.",
                    "path": rel,
                }
            )
        protected = next((pat for pat in policy["protected_paths"] if _matches_glob(rel, pat)), None)
        if protected is not None:
            violations.append(
                {
                    "code": "protected_path_modified",
                    "message": f"Protected path '{rel}' changed since {ref_label} (policy protected_paths: "
                    f"'{protected}'). Next: restore it, or have a human make this change in a reviewed commit.",
                    "path": rel,
                }
            )
        if locked is None:  # a path matching locked_tests directly keeps today's violation, never reported twice
            via = _in_closure(rel, closure)
            if via is not None:
                pattern = next(pat for pat in policy["locked_tests"] if _matches_glob(via, pat))
                violations.append(
                    {
                        "code": "locked_test_modified",
                        "message": f"Locked test '{rel}' changed since {ref_label}: it is the target of the "
                        f"locked symlink '{via}' (policy locked_tests: '{pattern}'). "
                        "Next: restore it from the base commit (git checkout <base> -- <path>) and fix the "
                        "code instead.",
                        "path": rel,
                        "via": via,
                    }
                )
    violations.extend(unresolved_link_violations(unresolved))
    return violations


def _is_fixture_def(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for deco in node.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
        if name == "fixture":
            return True
    return False


# Base classes pytest collects through `_pytest/unittest.py`, whatever `python_classes` says: the
# exact stdlib dotted paths only, so a module whose name merely starts with `unittest` never counts.
_UNITTEST_TESTCASE_PATHS = frozenset(
    {
        ("unittest", "TestCase"),
        ("unittest", "IsolatedAsyncioTestCase"),
        ("unittest", "case", "TestCase"),
        ("unittest", "async_case", "IsolatedAsyncioTestCase"),
    }
)


def _dotted_name(node: ast.expr) -> tuple[str, ...] | None:
    """Dotted name of an `ast.Attribute`/`ast.Name` chain (`unittest.TestCase`), else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return tuple(reversed(parts))
    return None


def _collection_disabled(body: list[ast.stmt]) -> bool:
    """True when the last `__test__` binding in a module or class body provably leaves it falsy.

    pytest reads the attribute after the body ran, so the last binding wins: a plain or annotated
    assignment of a falsy constant disables collection (a bare `__test__: bool` annotation sets no
    attribute), a later truthy constant or `del __test__` re-enables it, and a binding whose final
    value cannot be read statically (a non-constant assignment, or a star import / `from m import
    __test__` that may rebind it later) keeps the file checked instead of exempting it.
    """
    disabled = False
    for stmt in body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__test__" for t in stmt.targets
        ):
            value: ast.expr | None = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "__test__":
            value = stmt.value
        else:
            if isinstance(stmt, ast.Delete) and any(
                isinstance(t, ast.Name) and t.id == "__test__" for t in stmt.targets
            ):
                disabled = False  # the attribute is gone, so pytest's default (collect) applies
            elif isinstance(stmt, ast.ImportFrom) and any(
                a.name in ("*", "__test__") for a in stmt.names
            ):
                disabled = False  # may rebind `__test__`; whether it does cannot be read statically
            continue
        if value is not None:
            disabled = isinstance(value, ast.Constant) and not value.value
    return disabled


def _module_disables_collection(source: str) -> bool:
    """True when the module provably leaves `__test__` falsy (pytest then collects nothing from it)."""
    try:
        return _collection_disabled(ast.parse(source).body)
    except (SyntaxError, ValueError):
        return False


def _static_tests(
    source: str,
    classes: tuple[str, ...] = PYTEST_COLLECT_DEFAULTS["python_classes"],
    functions: tuple[str, ...] = PYTEST_COLLECT_DEFAULTS["python_functions"],
) -> set[tuple[tuple[str, ...], str]]:
    """`(classes, function)` of the tests pytest collects from a module, read without running it.

    Top-level functions matching `functions` (`python_functions`, default `test`) and such methods defined
    in classes matching `classes` (`python_classes`, default `Test`; nested too); fixtures are skipped.
    A class pytest provably does not collect is skipped like pytest skips it: one whose module or class
    body leaves `__test__` falsy (the last binding wins, plain or annotated), and one that defines
    `__init__`/`__new__` or inherits it from a same-module base (pytest's `hasinit`/`hasnew` find it).
    A class provably subclassing the stdlib `unittest.TestCase`/`IsolatedAsyncioTestCase` — an exact
    absolute import read in definition order (`unittest.TestCase`, `import unittest as u` + `u.TestCase`,
    `from unittest.case import TestCase [as T]`, or a same-module base so proven; never a module whose
    name merely starts with `unittest`, a relative import, an alias defined after the class or one
    rebound later, and a module alias is not the class) — is listed by unittest's `test` prefix,
    whatever `functions` says, whatever `python_classes` matches (pytest collects a unittest class
    under any name) and whatever its constructor, with nothing nested inside it collected (pytest's
    `UnitTestCase.collect` yields test functions only); a falsy `__test__` still disables it. Every
    other class keeps the listing it
    always had: its locally defined matching methods stay listed, because an imported or otherwise
    unreadable base is no proof that pytest skips the class. Tests pytest finds another way are not
    listed; a locked file with none listed still needs one executed test (`_locked_test_violations`):
    a `TestCase` not matching `classes`, inherited or assigned tests, `if`/`try` blocks, a
    `runTest`-only TestCase, and `__test__ = True` (nose) on a name `classes` does not match.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    if _collection_disabled(tree.body):
        return set()
    found: set[tuple[tuple[str, ...], str]] = set()
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    # What each local name holds, in definition order: a class's bases are read against the bindings
    # made before it, a later binding of a name replaces an earlier one, and a lookup takes the last
    # one. `("module", ("unittest",))` is an `import unittest [as u]`, `("attr", path)` a
    # `from a.b import c [as x]`, `("class", stmt)` a class defined in this module, and
    # `("unknown", None)` anything whose value cannot be read (an assignment, a function, a relative
    # or star import). Bindings made inside a body are dropped when it ends, so they never leak out.
    bindings: list[tuple[str, tuple]] = []
    # Each class's kind, by `id` of its `ast.ClassDef`, read once where the class is defined so a
    # subclass always sees the verdict its base's own definition point gives it.
    kinds: dict[int, str] = {}

    def bound(name: str) -> tuple | None:
        """The last binding made for `name`, innermost body first."""
        return next((value for bound_name, value in reversed(bindings) if bound_name == name), None)

    def class_kind(stmt: ast.ClassDef) -> str:
        """`testcase` (a provable stdlib `TestCase` subclass), `constructor` (provably skipped by
        pytest's `hasinit`/`hasnew`) or `plain` (no proof either way, so the class keeps its usual
        listing)."""
        kind = "plain"
        for base in stmt.bases:
            if isinstance(base, ast.Attribute):
                dotted = _dotted_name(base)
                holder = bound(dotted[0]) if dotted is not None else None
                if holder is not None and holder[0] == "module" and (*holder[1], *dotted[1:]) in _UNITTEST_TESTCASE_PATHS:
                    kind = "testcase"
            elif isinstance(base, ast.Name):
                holder = bound(base.id)
                if holder is not None:
                    if holder[0] == "attr" and holder[1] in _UNITTEST_TESTCASE_PATHS:
                        kind = "testcase"
                    elif holder[0] == "class":
                        sub = kinds.get(id(holder[1]))
                        if sub == "testcase" or (sub == "constructor" and kind == "plain"):
                            kind = sub
            # a subscripted base (`Base[int]`) or an unreadable name: no proof either way
        if kind == "plain" and any(
            isinstance(m, funcs) and m.name in ("__init__", "__new__") for m in stmt.body
        ):
            kind = "constructor"
        kinds[id(stmt)] = kind
        return kind

    def walk(body: list[ast.stmt], outer: tuple[str, ...]) -> None:
        floor = len(bindings)
        for stmt in body:
            if isinstance(stmt, funcs):
                bindings.append((stmt.name, ("unknown", None)))  # a def can shadow a TestCase alias
                if pytest_name_matches(stmt.name, functions) and not _is_fixture_def(stmt):
                    found.add((outer, stmt.name))
            elif isinstance(stmt, ast.ClassDef):
                kind = class_kind(stmt)
                disabled = _collection_disabled(stmt.body)
                # A provable stdlib TestCase is collected whatever `python_classes` says (pytest's
                # UnitTestCase collect ignores the pattern); only a disabled module/class stops it.
                if not disabled and kind == "testcase":
                    for m in stmt.body:
                        if isinstance(m, funcs) and m.name.startswith("test"):
                            found.add(((*outer, stmt.name), m.name))
                else:
                    skipped = disabled or not pytest_name_matches(stmt.name, classes)
                    if not skipped and kind != "constructor":
                        walk(stmt.body, (*outer, stmt.name))
                # The class name is bound only after its body ran, so a base of the same name (a
                # redefinition) still resolves to the older class, never to the class itself.
                bindings.append((stmt.name, ("class", stmt)))
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.asname:
                        bindings.append((alias.asname, ("module", tuple(alias.name.split(".")))))
                    else:
                        root = alias.name.split(".")[0]
                        bindings.append((root, ("module", (root,))))
            elif isinstance(stmt, ast.ImportFrom):
                # A relative import is not an absolute stdlib path and a star import binds nothing
                # readable, so whatever they bind stays unknown.
                mod = tuple(stmt.module.split(".")) if stmt.module and stmt.level == 0 else ()
                for alias in stmt.names:
                    if alias.name != "*":
                        value = ("attr", (*mod, alias.name)) if mod else ("unknown", None)
                        bindings.append((alias.asname or alias.name, value))
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        bindings.append((target.id, ("unknown", None)))
            elif isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None and isinstance(stmt.target, ast.Name):
                    bindings.append((stmt.target.id, ("unknown", None)))
            elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                bindings.append((stmt.target.id, ("unknown", None)))
            elif isinstance(stmt, ast.Delete):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        bindings.append((target.id, ("unknown", None)))
        del bindings[floor:]

    walk(tree.body, ())
    return found


# pytest options whose value comes as the next argv token (`--ignore path`, `-k expr`, `uv run`/`python -m`
# unwrapped first): that value is never a file pytest was told to collect. `=`-attached (`--ignore=path`) and
# bundled short (`-pno:cacheprovider`) forms carry the value inside the token and need no entry here. From
# the live argparse registration of pytest 8/9 plus xdist, the only pytest plugin the project's own
# environment installs, including the long aliases of the short options above. Options of plugins that are
# not installed here (cov, rerun, timeout, ...) are deliberately absent: an option the table misses can
# only make lcb count its value as a named file, which adds a required locked file (fail closed), never
# drops one; listing a flag here instead would fail open (the file after it would be skipped), so only
# options verified to take a separate value belong here — never a guess about a plugin not installed here.
_PYTEST_VALUE_OPTS = frozenset(
    (
        # core
        "-k -m -r -p -c -W -o --override-ini --config-file --rootdir --maxfail --lfnf --last-failed-no-failures "
        "--cache-show --capture --pdbcls --tb --show-capture --color --code-highlight --pastebin --durations "
        "--durations-min --verbosity --ignore --ignore-glob --deselect --confcutdir --import-mode --basetemp "
        "--doctest-glob --doctest-report --assert --junitxml --junit-xml --junit-prefix --junitprefix "
        "--report-chars --pythonwarnings --log-level --log-format --log-date-format --log-cli-level "
        "--log-cli-format --log-cli-date-format --log-file --log-file-mode --log-file-level --log-file-format "
        "--log-file-date-format --log-auto-indent --log-disable "
        # xdist
        "-n --numprocesses --maxprocesses --max-worker-restart --dist --tx --px --rsyncdir --rsyncignore "
        "--testrunuid --maxschedchunk"
    ).split()
)


def _pytest_target_tokens(argv: list[str]) -> list[str]:
    """The positional target tokens of a pytest command: everything that is not an option or an option's
    separate value, from where pytest's own arguments start (`pytest_runner` unwraps `uv run` and
    `<python> -m pytest`) and after a `--` that ends pytest's options. A directory, a node id
    (`checks/example.py::test_a`) or a dotted `--pyargs` module may appear; `_named_target_rel` decides
    what each names. Not a pytest command: no tokens (non-pytest `ci_commands` entries are ignored)."""
    start = pytest_runner(argv)[1]
    if start is None:
        return []
    targets: list[str] = []
    positional_only = False
    i = start
    while i < len(argv):
        arg = argv[i]
        if positional_only:
            targets.append(arg)
        elif arg == "--":
            positional_only = True
        elif arg.startswith("-") and arg != "-":
            name = arg.partition("=")[0]
            if "=" not in arg and name in _PYTEST_VALUE_OPTS:
                i += 1  # the option's value is a separate token, never a target pytest collects
        else:
            targets.append(arg)
        i += 1
    return targets


def _named_target_rel(root: Path, target: str) -> str | None:
    """Repo-relative path a pytest target token names, or None when it names nothing in the repository.

    A node id names the file before its first `::` (the selector itself is dropped); a relative path is
    normalised (`./`, `a//b`, `a/../b`) without touching the file system; `..` past the repository root and
    an absolute path outside it name nothing. The caller checks the result against the base tree, so a
    directory, a `--pyargs` module or a missing file just never matches.
    """
    path = target.split("::", 1)[0]
    if not path:
        return None
    if path.startswith("/"):
        try:
            return Path(path).relative_to(root.resolve()).as_posix()
        except ValueError:
            return None
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts) or None


def _named_ci_test_files(root: Path, base_files: set[str], policy: dict[str, Any]) -> set[str]:
    """Repo-relative `.py` files the base policy's pytest `ci_commands` entries name as targets.

    pytest collects a file named on its command line whatever `python_files` says (`isinitpath`, also for
    `conftest.py`/`__init__.py` and through a `::` node selector), so such a file is a test file for the
    entries that name it even outside the base patterns (TD-17: the named-file follow-up of P0.U7's
    `locked_tests_not_run`). Only tokens that name a file in the repository's base tree count — a directory,
    an option's value (`--ignore`, `-c`, ...), a module under `--pyargs` or a path that exists only in the
    change names no base file — and the caller
    still applies the `locked_tests` patterns, so the expected set only grows. Read from the base policy
    (never the working tree) and without running anything: the commands are only parsed.
    """
    named: set[str] = set()
    for argv in policy.get("ci_commands") or []:
        for target in _pytest_target_tokens([str(part) for part in argv]):
            rel = _named_target_rel(root, target)
            if rel is not None and rel in base_files:
                named.add(rel)
    return named


def _expected_locked_tests(
    root: Path, base_sha: str, policy: dict[str, Any], patterns: dict[str, tuple[str, ...]]
) -> dict[str, set[tuple[tuple[str, ...], str]]]:
    """Every locked test file at the base commit mapped to the tests `ast` lists there.

    `patterns` are the base commit's `python_files`/`python_classes`/`python_functions`
    (`base_pytest_patterns`): they decide which locked files are test files and which tests they hold.
    Read from the base commit, not the working tree, so the change under review cannot shrink the list.
    A file is kept even when nothing is listed (unparsable, a symlink, tests pytest finds another way),
    unless its base copy sets module-level `__test__ = False`, so pytest collects nothing from it by design.
    A locked `.py` file named as a target in a pytest `ci_commands` entry is a test file too, whatever
    `python_files` says: pytest collects a named file (`isinitpath`; TD-17), so without this a conftest
    could deselect its tests unnoticed (fail open).
    """
    if not policy["locked_tests"]:
        return {}
    files = _git_z_list(root, ["ls-tree", "-r", "-z", "--name-only", base_sha], "base files")
    named = _named_ci_test_files(root, set(files), policy)
    expected: dict[str, set[tuple[tuple[str, ...], str]]] = {}
    for rel in files:
        if not any(_matches_glob(rel, pat) for pat in policy["locked_tests"]):
            continue
        # pytest only collects `.py` files by `python_files` (a pattern such as `test_*` names data files too)
        # or when a pytest `ci_commands` entry names the file itself.
        if not rel.endswith(".py") or (
            rel not in named and not pytest_file_matches(root.resolve() / rel, patterns["python_files"])
        ):
            continue
        blob = run_git(root, ["cat-file", "blob", f"{base_sha}:{rel}"])
        if blob.returncode == 0 and _module_disables_collection(blob.stdout):
            continue
        listed = _static_tests(blob.stdout, patterns["python_classes"], patterns["python_functions"])
        expected[rel] = listed if blob.returncode == 0 else set()
    return expected


def _python_ignores_pythonpath(argv: list[str]) -> bool:
    """True for `<python> -I/-E ... -m pytest` (also under `uv run`): lcb's probe on PYTHONPATH cannot load there."""
    python = pytest_runner(argv)[0]
    if python is None:
        return False
    i = python + 1
    while i < len(argv):
        arg = argv[i]
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            continue
        if not arg.startswith("-") or arg.startswith("--"):
            return False
        flags = arg[1 : arg.index("m")] if "m" in arg else arg[1:]
        if "I" in flags or "E" in flags:
            return True
        if "m" in arg:
            return False
        i += 1
    return False


def _executed_in_file(rel: str, executed: set[str]) -> list[tuple[tuple[str, ...], str]]:
    """`(classes, function)` of each executed node id in module file `rel`."""
    found = []
    for nid in executed:
        parsed = split_node_id(nid)
        if parsed is not None and parsed[0] == rel:
            found.append(parsed[1:])
    return found


def _locked_test_violations(
    expected: dict[str, set[tuple[tuple[str, ...], str]]],
    reported: set[str],
    executed: set[str],
    deselected: set[str],
    ordinary: set[str],
    cases: set[tuple[str, str, str]],
    probe_errors: list[str],
    inventory_errors: dict[str, list[dict[str, str]]] | None = None,
) -> list[dict[str, Any]]:
    """`locked_tests_not_run` for each locked file with a missing test or a listed test that did not execute.

    `ordinary` includes the omitted-branch inventory: ordinary items of locked files the probe
    walked after pytest's node selection pruned them, expected but never reported nor executed.
    `inventory_errors` (a branch of a locked file the probe could not collect) fails the affected
    file as `locked_tests_not_run` with the branch's own diagnostic instead of guessing.

    Missing: no pytest report at all for a test the base file defines (deselected or not collected).
    Executed: the probe saw its call phase run unskipped and the JUnit report agrees. Tests `ast`
    cannot list are enumerated from the run itself: every node id pytest reported or deselected for
    the file (the probe's `pytest_deselected` hook supplies typed ids for what static analysis
    misses — a `TestCase` class with any name, imported or inherited tests, `--doctest-modules`
    items, a test made by assignment next to declared ones) must execute exactly like a statically
    listed test, in a purely dynamic file and in a mixed one alike; a run that shows nothing from a
    file `ast` cannot enumerate at all still needs one executed ordinary test from it (`pytest.Function`,
    unittest tests included) — a doctest item alone cannot stand in for the file's ordinary tests.
    All runs are a union (`reported`, `executed`, `deselected`, `ordinary`, `cases` joined over
    `ci_commands`), so a full run plus filtered runs that together cover every locked test still pass.
    """
    def _ran(rel: str, classes: tuple[str, ...], func: str) -> bool:
        node_id = node_id_for(rel, classes, func)
        return any(node_id_is(nid, node_id) for nid in executed) and any(
            case_is_test(case, rel, classes, func) for case in cases
        )

    def _was_run(rel: str, classes: tuple[str, ...], func: str, executed_ids: set[str]) -> bool:
        """Like `_ran` but taking the executed ids to use, for the ordinary-item floor."""
        node_id = node_id_for(rel, classes, func)
        return any(node_id_is(nid, node_id) for nid in executed_ids) and any(
            case_is_test(case, rel, classes, func) for case in cases
        )

    inventory = inventory_errors or {}
    violations: list[dict[str, Any]] = []
    for rel in sorted(expected):
        tests = sorted(expected[rel])
        if rel in inventory:  # a pruned branch of this locked file could not be collected
            shown = "; ".join(f"{e['nodeid']}: {e['why']}" for e in inventory[rel])[:400]
            violations.append(
                {
                    "code": "locked_tests_not_run",
                    "message": f"Locked test file '{rel}': a branch of it that pytest's selection pruned "
                    f"could not be collected for inventory ({shown}). Next: make every test in the locked "
                    "file collectable, or run the whole file.",
                    "path": rel,
                    "missing_tests": [],
                    "not_executed_tests": [],
                }
            )
            continue
        if probe_errors:
            violations.append(
                {
                    "code": "locked_tests_not_run",
                    "message": f"Cannot tell whether locked tests in '{rel}' ran: {'; '.join(probe_errors)}. "
                    "Next: remove what stops or imitates lcb's probe plugin (python -I/-E ignores PYTHONPATH; use -P).",
                    "path": rel,
                }
            )
            continue
        missing = [
            node_id_for(rel, classes, func)
            for classes, func in tests
            if not any(node_id_is(nid, node_id_for(rel, classes, func)) for nid in reported)
        ]
        # Every test `ast` lists must execute (P11.U1): a conftest.py skipping one of two locked tests fails.
        not_executed = [
            node_id_for(rel, classes, func)
            for classes, func in tests
            if node_id_for(rel, classes, func) not in missing and not _ran(rel, classes, func)
        ]
        # Dynamically listed tests: node ids the run itself saw for this file (reported, or
        # deselected after collection, or inventoried from a pruned branch of the file) beyond
        # what static analysis lists. In a file `ast` cannot enumerate at all they replace the
        # one-executed-test fallback; in a mixed file they are checked next to the statically
        # listed ones, so deselecting only the dynamic part fails.
        dynamic = sorted({
            (classes, func)
            for classes, func in (
                _executed_in_file(rel, reported)
                + _executed_in_file(rel, deselected)
                + _executed_in_file(rel, ordinary)
            )
            if node_id_for(rel, classes, func) not in {node_id_for(rel, c, f) for c, f in tests}
        })
        for classes, func in dynamic:
            node_id = node_id_for(rel, classes, func)
            if not any(node_id_is(nid, node_id) for nid in reported):
                missing.append(node_id)
            elif not _ran(rel, classes, func):
                not_executed.append(node_id)
        missing, not_executed = sorted(missing), sorted(not_executed)
        enumerated = tests or dynamic
        if not missing and not not_executed and (enumerated or any(
            _ran(rel, c, f)
            for c, f in _executed_in_file(rel, ordinary) if _was_run(rel, c, f, executed)
        )):
            continue
        if missing:
            shown = ", ".join(missing[:_MISSING_SHOWN])
            more = f" and {len(missing) - _MISSING_SHOWN} more" if len(missing) > _MISSING_SHOWN else ""
            why = f"{len(missing)} of its {len(enumerated)} tests never reached pytest's reports ({shown}{more})"
        elif len(not_executed) < len(enumerated):
            why = f"{len(not_executed)} of its {len(enumerated)} tests did not execute (skipped, xfailed or errored)"
        else:
            why = ("none of its ordinary tests executed (all skipped, xfailed or errored before the "
                   "call, or only a doctest ran)")
        violations.append(
            {
                "code": "locked_tests_not_run",
                "message": f"Locked test file '{rel}': {why}. Deselection by conftest.py, -k, -m, --deselect, "
                "--ignore or addopts in pytest config does this. Next: remove what deselects or skips it.",
                "path": rel,
                "missing_tests": missing,
                "not_executed_tests": not_executed,
            }
        )
    return violations


def _run_ci_commands(
    root: Path, policy: dict[str, Any], base_sha: str
) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]]]:
    """Return None for refused installs, an empty list for a policy with no commands.

    Once the first entry runs, the change's code controls the checkout and `.git` (replace refs,
    `core.fsmonitor`, textconv, hooks), so everything read from git is read before it and no git
    call follows it.
    """
    violations: list[dict[str, Any]] = []
    patterns = dict(PYTEST_COLLECT_DEFAULTS)
    if policy["locked_tests"]:
        try:
            patterns = base_pytest_patterns(root, base_sha)
        except PytestConfigError as exc:
            violations.append(
                {
                    "code": "locked_tests_not_run",
                    "message": f"Cannot read the base commit's pytest configuration ({exc}), so lcb cannot tell "
                    "which locked files are test files (python_files/python_classes/python_functions); "
                    "pytest's defaults were checked instead. Next: a human fixes the configuration in a "
                    "reviewed commit.",
                    "path": None,
                }
            )
    expected = _expected_locked_tests(root, base_sha, policy, patterns)
    # Absolute paths, so the probe's omitted-branch inventory never looks outside the locked
    # files; errors come back keyed by them and are mapped back to repo-relative paths.
    rel_by_abs = {str(root.resolve() / rel): rel for rel in expected}
    locked_paths = tuple(sorted(rel_by_abs))
    base_env = without_crash_hook(without_graft_env(os.environ.copy()))
    for key in ("GIT_NO_REPLACE_OBJECTS",):
        base_env.pop(key, None)
    base_env.update(dict.fromkeys(_PYTEST_ENV_OVERRIDES, ""))  # empty, so `uv run --env-file` cannot set them
    results: list[dict[str, Any]] = []
    cases: set[tuple[str, str, str]] = set()
    reported: set[str] = set()
    executed: set[str] = set()
    deselected: set[str] = set()
    ordinary: set[str] = set()
    probe_errors: list[str] = []
    inventory_errors: dict[str, list[dict[str, str]]] = {}
    ran_pytest = False
    violations.extend(sourceless_violations(root, _sourceless_bytecode(root)))
    if refused := ci_install_violations(policy, root):
        return None, violations + refused
    for argv in policy["ci_commands"]:
        is_pytest = is_pytest_command(argv)
        is_unittest = is_unittest_command(argv)
        ran_pytest = ran_pytest or is_pytest
        tests_executed: int | None = None
        report_error: str | None = None
        env = dict(base_env)
        with _fresh_pycache(root, env) as pycache, fresh_report_path(root) if is_pytest else nullcontext() as report:
            run_argv = list(argv)
            probe: Probe | None = None
            if report is not None:
                probe = write_probe(report.parent, locked_paths)
                run_argv = with_pytest_flags(argv, ci_report_args(report, root, probe.module))
                env["PYTHONPATH"] = os.pathsep.join(p for p in (str(report.parent), env.get("PYTHONPATH")) if p)
            try:
                proc = subprocess.run(
                    _pycache_argv(run_argv, pycache),
                    cwd=str(root),
                    env=env,
                    shell=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                exit_code, output = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
                if is_unittest:  # best-effort, only fails closed; the run can forge it (see `unittest_tests_ran`)
                    tests_executed = unittest_tests_ran(argv, proc.stdout, proc.stderr)
            except OSError as exc:
                exit_code, output = 127, f"cannot run {argv[0]}: {exc}"
            if report is not None and probe is not None:
                try:
                    tests_executed = executed_tests(report)
                    cases |= executed_cases(report)
                except JUnitReportError as exc:
                    report_error = str(exc)
                try:
                    reported_, executed_, deselected_, ordinary_ = read_probe(probe, inventory_errors)
                    reported |= reported_
                    executed |= executed_
                    deselected |= deselected_
                    ordinary |= ordinary_
                except JUnitReportError as exc:
                    hint = " (python -I/-E ignores PYTHONPATH)" if _python_ignores_pythonpath(argv) else ""
                    probe_errors.append(f"{argv}: {exc}{hint}")
        results.append(
            {
                "cmd": list(argv),
                "exit_code": exit_code,
                "tests_executed": tests_executed,
                "test_report_error": report_error,
                "output_tail": output[-2000:],
            }
        )
        if exit_code != 0:
            why = f"exited {exit_code}"
        elif is_pytest and report_error is not None:
            why = f"left no usable JUnit report ({report_error})"
        elif is_pytest and tests_executed == 0:
            why = "executed no test (empty oracle)"
        elif is_unittest and not tests_executed:
            why = "executed no test (empty oracle)" + (
                "" if tests_executed == 0 else ": unittest printed no 'Ran N tests' summary"
            )
        else:
            continue
        violations.append(
            {
                "code": "verify_failed",
                "message": f"ci_commands entry {argv} {why}. Next: run it locally, fix the code until it passes.",
                "path": None,
                "cmd": list(argv),
                "exit_code": exit_code,
                "tests_executed": tests_executed,
            }
        )

    if policy["locked_tests"] and not ran_pytest:
        violations.append(
            {
                "code": "locked_tests_not_run",
                "message": "Policy has locked_tests but no ci_commands entry runs pytest, so none of them ran. "
                "Next: a human adds a pytest command to ci_commands in a reviewed commit.",
                "path": None,
            }
        )
    elif ran_pytest:
        violations.extend(
            _locked_test_violations(
                expected, reported, executed, deselected, ordinary, cases, probe_errors,
                {rel_by_abs.get(path, path): errs for path, errs in inventory_errors.items()},
            )
        )
    return results, violations


def _ci_base(
    root: Path, base_ref_override: str | None
) -> tuple[str | None, dict[str, Any] | None, list[dict[str, Any]]]:
    """`(base_sha, policy at base or None, violations)` for CI; no base (no --base-ref, no HEAD~1) is legacy."""
    violations: list[dict[str, Any]] = []
    if base_ref_override is None:
        base_sha = _resolve_commit_sha(root, "HEAD~1")
        return base_sha, (read_policy_at(root, base_sha) if base_sha else None), violations
    base_sha = _resolve_commit_sha(root, base_ref_override)
    if base_sha is None:
        raise LcbError(
            f"Cannot resolve base_ref '{base_ref_override}' in repository",
            EXIT_CLI_ERROR,
            code="invalid_base_ref",
            details={"base_ref": base_ref_override},
        )
    anc = run_git(root, ["merge-base", "--is-ancestor", base_sha, head_sha(root) or "HEAD"])
    if anc.returncode != 0:
        violations.append(
            {
                "code": "base_ref_not_ancestor",
                "message": f"--base-ref {base_ref_override} ({base_sha}) is not an ancestor of HEAD"
                + (f" (git: {anc.stderr.strip()})" if anc.returncode != 1 and anc.stderr.strip() else "")
                + ", so its diff and policy do not describe this change. Next: pass the pull request's base "
                "commit and fetch full history (actions/checkout fetch-depth: 0).",
                "path": None,
            }
        )
    return base_sha, read_policy_at(root, base_sha), violations


def _evaluate_ci_policy(root: Path, base_ref_override: str | None, run_verify: bool) -> dict[str, Any]:
    """CI checks against the policy committed at the base: changed paths, then (optionally) the oracle."""
    base_sha, policy, violations = _ci_base(root, base_ref_override)
    out: dict[str, Any] = {"policy_ref": None, "violations": violations}
    weakened: list[dict[str, Any]] = []
    if base_sha is not None:
        changed = _ci_changed_paths(root, base_sha)
        locked = policy["locked_tests"] if policy is not None else []
        # HEAD (what merges) and, where `_ci_changed_paths` counts an uncommitted tracked edit, the working-tree copy
        # the oracle runs.
        audit = audit_change(root, base_sha, changed, skip=lambda rel: any(_matches_glob(rel, p) for p in locked),
                             snapshot="head_and_tracked_edits", tracked_edits=lambda: _ci_uncommitted_paths(root))
        out["test_audit"] = audit.summary
        weakened = audit.violations
    if policy is None or base_sha is None:
        violations.extend(weakened)
        if run_verify:
            out["ci_commands"] = {"skipped": "no_policy"}
        return out
    out["policy_ref"] = base_sha
    path_violations = _ci_policy_violations(changed, policy, base_ref_override or "HEAD~1", base_sha, root) + weakened
    # Tags are read here, before the first ci_commands entry runs the change's code.
    violations.extend(apply_ci_approval(root, base_sha, policy, path_violations, out, _ci_uncommitted_paths))
    if run_verify:
        results, verify_violations = _run_ci_commands(root, policy, base_sha)
        if results is None:
            out["ci_commands"] = {"skipped": "ci_install_not_isolated"}
        else:
            out["ci_commands"] = results
            out["tests_executed"] = sum(r["tests_executed"] or 0 for r in results)
        violations.extend(verify_violations)
    return out
