"""Rules an active scope imposes whether or not `.lcb-policy.json` is committed (P11.U1, owner decision D1).

- `validate_scope`: the keys guard needs, typed, with `lane` in the schema enum and `max_nontest_files >= 0`.
- `commands_match`: one matcher for a receipt's command and `scope.verification_cmd`, shared by `guard` and
  `worktree land-check` (a `bash -c` / `sh -c` wrapper of the exact command matches).
- `oracle_problem`: why a passing receipt does not count under the scope; without a `verification_cmd` the
  receipt must show executed tests, every locked test file among them and every locked test CI's static
  inventory lists (`executed_node_ids`, P13.U8).
- `guarded_active_scope`: the active scope a writing `triage` must not lift, loosen or widen.
- `resolve_audit_base`: the immutable commit (or unborn answer) a guard run diffs and audits against,
  shared by every mode that reads the scope's `base_ref` (ranges keep their antecedent explicit).
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any

from .ci_guard import (  # CI's own rules, imported, not edited (P13.U8: the static inventory)
    _module_disables_collection,  # the CI rule for a base copy that disables collection
    _static_tests,
)
from .git_ops import EXIT_CLI_ERROR, EXIT_POLICY_FAIL, LcbError, head_sha, is_test_path, run_git
from .junit import (
    PYTEST_COLLECT_DEFAULTS,
    PytestConfigError,
    base_pytest_patterns,
    node_id_for,
    node_id_is,
    pytest_file_matches,
    report_args,
)

REQUIRED_SCOPE_KEYS = ("lane", "allowed_paths", "locked_test_paths", "max_nontest_files", "base_ref")
SCOPE_LANES = ("direct", "plan", "wave", "stop_for_human")
# A locked non-`.py` file is a test by its NAME alone (`locked_files`), in any language: `is_test_path(name)`
# or one of these, matched case-sensitively. The CamelCase forms need `Test`/`Tests`/`Spec` right before a
# dot (`FooTest.java`, `FooTests.cs`, `FooSpec.scala`), so `TestCase.php` and `TestUtils.java` do not match.
_TEST_NAME_PATTERNS = (
    "*_spec.*", "*.spec.*", "*_test.*", "*.test.*", "test_*.*",  # user_spec.rb, format.spec.ts, store_test.go
    "*Test.*", "*Tests.*", "*Spec.*",  # FooTest.java, FooTests.cs, FooSpec.scala
    "*.t", "*.t.sol", "*.Tests.ps1", "*.feature",  # Perl t/basic.t, Foundry, Pester, Cucumber
)
# A glob-free lock names a file someone runs, unless its suffix is data (`tests/data/fixture.json`).
_DATA_SUFFIXES = frozenset(
    ".json .jsonc .json5 .ndjson .jsonl .yaml .yml .toml .ini .cfg .conf .properties .env .txt .csv .tsv .xml "
    ".html .htm .md .markdown .rst .adoc .snap .lock .log .sql .dump .db .sqlite .sqlite3 .dat .bin .pem .crt "
    ".key .pub .png .jpg .jpeg .gif .bmp .ico .svg .webp .tif .tiff .pdf .mp3 .mp4 .wav .ogg .woff .woff2 .ttf "
    ".otf .eot .zip .gz .tgz .tar .bz2 .xz .7z .jar .map .pyi .pyc .gitkeep .keep .gitignore .gitattributes".split()
)

def _invalid(message: str, **details: Any) -> LcbError:
    return LcbError(f"Invalid scope.json: {message}", EXIT_CLI_ERROR, code="invalid_scope", details=details or None)


def nontest_base_ref(root: Path, scope: dict[str, Any]) -> str | None:
    """An existing accounting pin must name that exact commit, never a movable ref or a tag."""
    if "nontest_base_ref" not in scope:
        return None
    pin = scope["nontest_base_ref"]
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", pin):
        raise _invalid("nontest_base_ref must be a full commit ID", field="nontest_base_ref")
    if _resolve_commit(root, pin) != pin:
        raise LcbError(
            f"Cannot resolve nontest_base_ref '{pin}' to its original commit. Restore the missing history "
            "or release the scope on a clean tree and run triage again.",
            EXIT_CLI_ERROR, code="invalid_base_ref", details={"nontest_base_ref": pin},
        )
    return pin


def validate_scope(scope: dict[str, Any]) -> dict[str, Any]:
    """Return `scope` when guard can enforce it, else raise exit 2 `invalid_scope`.

    Enforceable includes compilable globs: an `allowed_paths` or `locked_test_paths` pattern the matcher
    cannot compile (a reversed bracket range such as `[z-a]`) is refused here, at load, instead of a
    runtime `re.error` on every later match.
    """
    from .triage import _glob_syntax_problem  # local import: triage imports this module

    missing = [k for k in REQUIRED_SCOPE_KEYS if k not in scope]
    if missing:
        raise LcbError(
            f"Invalid scope.json missing required keys: {', '.join(missing)}",
            EXIT_CLI_ERROR,
            code="invalid_scope",
            details={"missing": missing},
        )
    if not isinstance(scope["allowed_paths"], list) or not isinstance(scope["locked_test_paths"], list):
        raise _invalid("allowed_paths and locked_test_paths must be lists")
    literal_paths = scope.get("literal_paths")
    if literal_paths is not None and (
        not isinstance(literal_paths, list) or not all(isinstance(p, str) for p in literal_paths)
    ):
        raise _invalid("literal_paths must be a list of strings", field="literal_paths")
    for field in ("allowed_paths", "locked_test_paths"):
        for pattern in scope[field]:
            problem = _glob_syntax_problem(str(pattern))
            if problem is not None:
                raise _invalid(
                    f"{field} pattern {pattern!r} is not a valid glob ({problem})",
                    field=field,
                    pattern=str(pattern),
                )
    cap = scope["max_nontest_files"]
    if not isinstance(cap, int) or isinstance(cap, bool):
        raise _invalid("max_nontest_files must be an integer", field="max_nontest_files")
    if cap < 0:
        raise _invalid(f"max_nontest_files must be >= 0, not {cap}", field="max_nontest_files", value=cap)
    if scope["lane"] not in SCOPE_LANES:
        lane = scope["lane"]
        raise _invalid(f"lane must be one of {list(SCOPE_LANES)}, not {lane!r}", field="lane", value=lane)
    return scope


def allowed_by_scope(relpath: str, scope: dict[str, Any]) -> bool:
    """True when an `allowed_paths` entry of `scope` admits `relpath` (P13.U9).

    An entry also listed in `literal_paths` (a file path triage itself wrote into the scope) matches
    only its own normalized text and paths below it, like any glob-free pattern, without consulting
    `_glob_to_regex` or the legacy class translation. Every other entry matches through
    `_matches_glob`, unchanged (P11.U2's literal-or-class reading for human-written globs).
    """
    from .triage import _matches_glob, _normalize_rel  # local import: triage imports this module

    norm = _normalize_rel(relpath)
    literal = scope.get("literal_paths") or []
    for pat in scope["allowed_paths"]:
        pat = str(pat)
        if pat in literal:
            if norm == pat or norm.startswith(f"{pat}/"):
                return True
        elif _matches_glob(relpath, pat):
            return True
    return False


def _unwrap_shell_c(argv: list[str]) -> str | None:
    if len(argv) == 3 and argv[0] in ("sh", "bash") and argv[1] == "-c":
        return argv[2].strip()
    return None


def commands_match(receipt_cmd: Any, scope_cmd: str | None) -> bool:
    """True when the receipt ran `scope_cmd`: a string receipt by its text, a list receipt by `shlex` tokens
    (never its space-joined text: `["pytest", "-k", "a b"]` is not `pytest -k a b`) or `sh|bash -c <scope_cmd>`."""
    if not scope_cmd or not scope_cmd.strip():
        return True
    expected = scope_cmd.strip()
    if isinstance(receipt_cmd, str):
        return receipt_cmd.strip() == expected
    if not isinstance(receipt_cmd, list):
        return False
    argv = [str(x) for x in receipt_cmd]
    if _unwrap_shell_c(argv) == expected:
        return True
    try:
        return argv == shlex.split(expected)
    except ValueError:
        return False


def verify_report_args(report: Path, root: Path) -> list[str]:
    """`verify`'s pytest flags: the report plus the naming options CI forces (`junit.ci_report_args`, no probe).

    Placed after the command's own options and `addopts` (`with_pytest_flags`), so neither a `--junit-prefix`
    nor `junit_family` in the command, `PYTEST_ADDOPTS` or pytest config can rename a case: `xunit1` writes
    the `file` attribute and node ids, `file` and classname are relative to the repository.
    """
    return [*report_args(report), "-o", "junit_family=xunit1", "--junit-prefix=", f"--rootdir={root}"]


def executed_test_files(root: Path, cases: set[tuple[str, str, str]]) -> list[str]:
    """Repo-relative `.py` files of executed JUnit cases (`verify_report_args`): a case's `file` attribute, an
    existing path in the repository, and only when its classname is that file's module or a class in it.

    Never from a classname alone: `tests.test_app.d.test_y` is `tests/test_app.d/test_y.py`, not
    `tests/test_app.py`. A test whose code is defined in another file (imported, inherited) counts for none.
    """
    files: set[str] = set()
    for file, classname, _name in cases:
        parts = file.split("/")
        if not file.endswith(".py") or file.startswith("/") or "" in parts or ".." in parts:
            continue
        module = file[: -len(".py")].replace("/", ".")
        if (classname == module or classname.startswith(module + ".")) and (root / file).is_file():
            files.add(file)
    return sorted(files)


def executed_node_ids(root: Path, cases: set[tuple[str, str, str]]) -> list[str]:
    """Sorted pytest node ids of the executed JUnit cases `executed_test_files` accepts.

    The same corroboration and the same acceptance rule as `executed_test_files`: only a case whose `file`
    attribute is an existing repository `.py` file and whose `classname` is that file's module or a class in
    it counts, so a classname the run controls cannot add a node id for a file it did not run. Node id
    `<file>::<classes>::<name>`: `<classes>` is the classname without the `<module>.` prefix, `.` replaced
    by `::` (empty, and its `::` omitted, for a module-level test); `<name>` keeps its parameters.
    """
    ids: set[str] = set()
    for file, classname, name in cases:
        parts = file.split("/")
        if not file.endswith(".py") or file.startswith("/") or "" in parts or ".." in parts:
            continue
        module = file[: -len(".py")].replace("/", ".")
        if not (classname == module or classname.startswith(module + ".")) or not (root / file).is_file():
            continue
        classes = "" if classname == module else classname[len(module) + 1:]
        ids.add("::".join(part for part in (file, *classes.split("."), name) if part))
    return sorted(ids)


def is_locked_non_python_test(rel: str, named: set[str]) -> bool:
    """Whether the locked non-`.py` file `rel` is a required test: its name reads as one in any language
    (`is_test_path(name)`, the rule before P11.U1's hotfix, or `_TEST_NAME_PATTERNS`: `spec/models/user_spec.rb`,
    `src/test/java/FooTest.java`, `tests/Foo.Tests.ps1`), or a glob-free lock names it (`named`: `t/basic.t`,
    `integration/login_check.js`) and its suffix is not data. So the required set only grows from that rule."""
    name = PurePosixPath(rel).name
    if is_test_path(name) or any(fnmatchcase(name, pattern) for pattern in _TEST_NAME_PATTERNS):
        return True
    return rel in named and (PurePosixPath(rel).suffix or name).lower() not in _DATA_SUFFIXES


def locked_files(root: Path, scope: dict[str, Any]) -> list[str]:
    """Locked test files a receipt must have executed: tracked, present in the working tree, matching a
    `locked_test_paths` pattern, and a test file. A `.py` file is one when a glob-free pattern names it
    exactly (not `conftest.py`/`__init__.py`; pytest runs a named file), when its name matches pytest's
    default `python_files`, or when it matches the root-config `python_files` (`junit.base_pytest_patterns`)
    at the scope's `base_ref` or at its `locked_tests_base_ref`. The
    union only adds, so a module the root config at `locked_tests_base_ref` collects stays required whatever
    config is committed later and wherever a re-triage moves `base_ref`; that no longer holds once `scope
    lock-tests` moves `locked_tests_base_ref` past the config change, and a subdirectory config is not read
    (docs/FOLLOWUPS.md). A `.py` module whose copy at `locked_tests_base_ref` (else `base_ref`; never the
    working tree) sets module-level `__test__ = False` is not required either — pytest collects nothing from
    it, exactly the case CI skips via `ci_guard._module_disables_collection`; a base copy that cannot be read
    or parsed keeps the file required (fail closed). `__init__.py`, `conftest.py`, helpers and data under a
    `tests/**` lock are not required. A non-`.py` file is required by name only (`is_locked_non_python_test`); its directories neither
    add nor remove. No pytest run executes it, so it still refuses (only `verification_cmd` covers it). Raises
    `PytestConfigError` when either base's configuration cannot be read, or when a configured
    `locked_tests_base_ref` no longer resolves to a commit (the caller refuses: fail-closed, never a silent
    coverage drop; a scope with no locked test paths has nothing to waive and returns `[]` before any base
    is read).
    """
    from .triage import _matches_glob, _normalize_rel  # local import: triage imports this module

    patterns = [str(p) for p in scope.get("locked_test_paths") or []]
    if not patterns:
        return []
    named = {_normalize_rel(p) for p in patterns if not any(ch in p for ch in "*?[")}
    base = scope.get("base_ref")
    unborn = base == "HEAD" or head_sha(root) is None
    python_files = PYTEST_COLLECT_DEFAULTS["python_files"]
    base_sha = ""
    pinned_sha = ""
    if not unborn:
        base_sha = str(base)
        python_files += base_pytest_patterns(root, base_sha)["python_files"]
    pinned = scope.get("locked_tests_base_ref")
    if pinned and pinned != base:
        resolved = run_git(root, ["rev-parse", "--verify", "--quiet", f"{pinned}^{{commit}}"])
        pinned_sha = resolved.stdout.strip() if resolved.returncode == 0 else ""
        if pinned_sha:
            python_files += base_pytest_patterns(root, pinned_sha)["python_files"]
        else:
            # Fail closed the way an unreadable configuration does: a pinned base that no longer resolves
            # must not read as "no pinned coverage" (the guard's own diff against it already refuses).
            raise PytestConfigError(
                f"locked_tests_base_ref {pinned!r} does not resolve to a commit in this repository"
            )
    # The bases a locked module's own copy is read from: the pinned base first (it decides the lock's
    # coverage), else the scope's base_ref; never the working tree, which the change under review edits.
    blob_bases = [sha for sha in (pinned_sha, base_sha) if sha]

    def is_test(rel: str) -> bool:
        if not rel.endswith(".py"):
            return is_locked_non_python_test(rel, named)
        if rel in named and PurePosixPath(rel).name not in ("conftest.py", "__init__.py"):
            return not _base_disables_collection(rel)
        return not _base_disables_collection(rel) and pytest_file_matches(
            root.resolve() / rel, python_files
        )

    def _base_disables_collection(rel: str) -> bool:
        """True when the module's base copy sets module-level `__test__ = False` (CI's own rule).

        pytest then collects nothing from it, so it can never appear in `executed_test_files`; requiring it
        would block every change until a human edits the scope. Only the base blob is read: a blob that
        cannot be read or parsed keeps the file required (fail closed), and a helper-only module without
        `__test__ = False` stays required, exactly as CI keeps it.
        """
        for sha in blob_bases:
            blob = run_git(root, ["cat-file", "blob", f"{sha}:{rel}"])
            if blob.returncode == 0:
                return _module_disables_collection(blob.stdout)
        return False

    listed = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-z"], check=True).stdout.split("\0")
    return sorted(
        rel
        for rel in listed
        if rel and (root / rel).is_file() and any(_matches_glob(rel, p) for p in patterns) and is_test(rel)
    )


def oracle_problem(root: Path, receipt: dict[str, Any], scope: dict[str, Any]) -> str | None:
    """Why this passing receipt does not verify the active scope, or None."""
    scope_cmd = scope.get("verification_cmd")
    if isinstance(scope_cmd, str) and scope_cmd.strip():
        if commands_match(receipt.get("cmd"), scope_cmd):
            return None
        return f"Verification receipt cmd {receipt.get('cmd')!r} does not match scope.verification_cmd {scope_cmd!r}"
    executed = receipt.get("tests_executed")
    if not isinstance(executed, int) or isinstance(executed, bool) or executed < 1:
        return (
            f"Verification receipt executed no test lcb can count (tests_executed={executed!r}); under an active "
            "scope without verification_cmd the oracle must be a pytest or unittest run. Next: run `verify` with "
            "the test command; a command cannot be set for the active scope, so release it on a clean tree "
            "(`scope release`) and triage again with `--verification-cmd` if you need one."
        )
    ran = receipt.get("executed_test_files")
    try:
        required = locked_files(root, scope)
    except PytestConfigError as exc:
        return _pytest_config_problem(exc)
    missing = [rel for rel in required if not isinstance(ran, list) or rel not in ran]
    if missing:
        problem = (
            f"Verification receipt did not execute the locked test file(s) {missing} (executed: {ran!r}); a "
            "passing run beside the locked tests proves nothing about them. Next: "
        )
        other = [rel for rel in missing if not rel.endswith(".py")]
        if not other:
            return problem + (
                "run `verify` with a command that runs every locked test, without -k/--deselect/--ignore."
            )
        return problem + (
            f"{other} never appear in a receipt's executed_test_files (only pytest's .py files do), so release "
            "the scope (commit or stash the change including untracked files (`git stash -u`) first, then "
            "`scope release`) and triage again with `--verification-cmd '<the command that runs every locked "
            "test>'` (same targets and options), then run `verify` with that command."
        )
    try:
        unlisted = _unlisted_locked_tests(root, scope, required, receipt.get("executed_tests"))
    except PytestConfigError as exc:  # the per-test inventory reads B's configuration too: fail closed
        return _pytest_config_problem(exc)
    if unlisted:
        shown, rest = unlisted[:5], len(unlisted) - 5
        more = f" and {rest} more" if rest > 0 else ""
        return (
            f"Verification receipt did not execute the locked test(s) {', '.join(shown)}{more}; a passing run "
            "beside them proves nothing about them. Next: run `verify` with a command that runs every locked "
            "test, without -k/--deselect/--ignore."
        )
    return None


def _pytest_config_problem(exc: PytestConfigError) -> str:
    """The fail-closed refusal for a base pytest configuration lcb cannot read (P11.U1, unchanged text)."""
    return (
        f"Cannot read the pytest configuration at the scope's base_ref or locked_tests_base_ref ({exc}), so "
        "lcb cannot tell which locked files are test files (python_files). Next: a human fixes it in a "
        "reviewed commit, or releases the scope on a clean tree (`scope release`) and triages again with "
        "--verification-cmd."
    )


def _unlisted_locked_tests(
    root: Path, scope: dict[str, Any], required: list[str], executed: Any
) -> list[str]:
    """Locked tests CI's static inventory lists that the receipt's `executed_tests` does not cover, sorted.

    A receipt without the key (written before P13.U8) counts as having executed none. Every listed
    `(classes, func)` of a locked `.py` file that is a regular blob at the locked base (`B`: the scope's
    `locked_tests_base_ref`, else `base_ref`) needs an executed id matching `junit.node_id_for` (any
    parametrized instance counts, as in CI's static check). A base copy `_module_disables_collection`
    exempts lists nothing, so it keeps the per-file rule only; a blob that cannot be read lists nothing
    either (the per-file rule already required the file).
    """
    if not required:
        return []
    executed_ids = executed if isinstance(executed, list) and all(isinstance(i, str) for i in executed) else []
    base = scope.get("locked_tests_base_ref") or scope.get("base_ref")
    base_sha = _resolve_commit(root, str(base)) if base is not None else None
    if base_sha is None:
        return []
    patterns = base_pytest_patterns(root, base_sha)
    missing: set[str] = set()
    for rel in required:
        if not rel.endswith(".py"):
            continue
        blob = run_git(root, ["cat-file", "blob", f"{base_sha}:{rel}"])
        if blob.returncode != 0 or _module_disables_collection(blob.stdout):
            continue
        for classes, func in _static_tests(blob.stdout, patterns["python_classes"], patterns["python_functions"]):
            node_id = node_id_for(rel, classes, func)
            if not any(node_id_is(i, node_id) for i in executed_ids):
                missing.add(node_id)
    return sorted(missing)


def guarded_active_scope(root: Path, *, approval_given: bool = False) -> dict[str, Any] | None:
    """The active scope a writing triage must not lift, loosen or widen, or None when no scope is active.

    Holds with or without a committed policy (D1). A well-formed `stop_for_human` scope is returned (not
    locked) only to a triage that carries `--approval`; the caller verifies the approval is for its request.
    """
    from .policy import policy_ref, read_policy_at  # local import: policy imports triage
    from .triage import RELEASABLE_LANES, SCOPE_REL, read_active_scope, tamper_next_step

    scope = read_active_scope(root)
    if scope is None:
        return None
    lane = scope.get("lane")
    allowed, locked = scope.get("allowed_paths"), scope.get("locked_test_paths")
    cap, cmd = scope.get("max_nontest_files"), scope.get("verification_cmd")
    well_formed = (
        isinstance(allowed, list)
        and all(isinstance(p, str) for p in allowed)
        and isinstance(locked, list)
        and all(isinstance(p, str) for p in locked)
        and isinstance(cap, int)
        and not isinstance(cap, bool)
        and cap >= 0
        and (cmd is None or isinstance(cmd, str))
    )
    if approval_given and lane == "stop_for_human" and well_formed:
        return scope
    if lane in RELEASABLE_LANES and well_formed:
        return scope
    tampered = scope.get("tampered")
    if isinstance(tampered, str):
        raise LcbError(
            f"The active scope is locked: {tampered}, so it stopped for a human; re-running triage cannot "
            f"lift it. Next: {tamper_next_step(scope)}",
            EXIT_POLICY_FAIL,
            code="scope_locked",
            details={"lane": lane, "scope_path": SCOPE_REL, "tampered": tampered},
        )
    if read_policy_at(root, policy_ref(scope)) is None:
        how = (
            "no .lcb-policy.json is committed, so no approver can sign the request: a human reviews the "
            f"stop and deletes {SCOPE_REL} (or commits a policy with approvers and signs the approval_request "
            "from `scope show`)"
        )
    else:
        how = (
            "a human signs the approval_request from `scope show` (`git tag -s -m \"lcb-approve <id>\" <tag>`), "
            "then run `triage --approval <tag>` with the same targets and options, so the same stop criteria fire"
        )
    raise LcbError(
        f"The active scope ({SCOPE_REL}, lane {lane!r}) is locked; re-running triage cannot lift it. Next: {how}.",
        EXIT_POLICY_FAIL,
        code="scope_locked",
        details={"lane": lane, "scope_path": SCOPE_REL},
    )


def _resolve_commit(root: Path, ref: str) -> str | None:
    res = run_git(root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    sha = res.stdout.strip() if res.returncode == 0 else ""
    return sha or None


def resolve_audit_base(root: Path, ref: str | None, *, explicit: bool = False) -> tuple[str, str | None]:
    """Return `(diff_spec, audit_sha)` for the base a guard run compares against.

    `diff_spec` is the git range the committed diff and the path checks use; `audit_sha` is the immutable
    commit the weakened-test audit compares to, or `None` when there is no committed history to compare
    (an unborn repository). A plain ref resolves to its commit and diffs `sha..HEAD`. An explicit
    `--base-ref HEAD` (`explicit`) is that: the commit HEAD names now, however far the history has grown.
    A scope-stored literal `HEAD` is different: `triage` writes `HEAD` only before the first commit
    (`_resolve_base_ref`), so once history exists that legacy scope pins its baseline to the unique root
    commit (the initial work stays legitimate; later commits and edits are audited against it) and never
    follows a moving HEAD; a history with several roots has no such baseline and is refused. `A..B` keeps
    its explicit antecedent `A` (the audit base and the left side of the diff); `A...B` uses the merge base
    of `A` and `B` when `git merge-base --all` names exactly one, and is refused when it names none or
    several (no silent pick among bases). The right endpoint of a range is immutable history: the changed
    paths come from it, while each mode still vouches for its own snapshot copy (the index, pushed HEAD or
    working tree), which `test_audit.snapshot` names even when `B` is not `HEAD`. Ambiguous or unresolvable
    input raises `invalid_base_ref` instead of silently skipping the audit.
    """
    if not ref:
        return "", None
    if ".." in ref:
        if "..." in ref:
            left, _, right = ref.partition("...")
            kind = "..."
        else:
            left, _, right = ref.partition("..")
            kind = ".."
        if not left.strip() or not right.strip():
            raise LcbError(
                f"Invalid base_ref '{ref}': a range needs a ref on both sides of '{kind}'",
                EXIT_CLI_ERROR,
                code="invalid_base_ref",
                details={"base_ref": ref},
            )
        left_sha, right_sha = _resolve_commit(root, left), _resolve_commit(root, right)
        if left_sha is None or right_sha is None:
            raise LcbError(
                f"Invalid base_ref '{ref}': cannot resolve {left!r} or {right!r} to a commit",
                EXIT_CLI_ERROR,
                code="invalid_base_ref",
                details={"base_ref": ref},
            )
        if kind == "..":
            return ref, left_sha
        merge = run_git(root, ["merge-base", "--all", left_sha, right_sha])
        bases = [line.strip() for line in merge.stdout.splitlines() if line.strip()]
        if merge.returncode != 0 or not bases:
            raise LcbError(
                f"Invalid base_ref '{ref}': {left!r} and {right!r} have no merge base, so there is no "
                "commit to audit against",
                EXIT_CLI_ERROR,
                code="invalid_base_ref",
                details={"base_ref": ref},
            )
        if len(bases) > 1:
            raise LcbError(
                f"Invalid base_ref '{ref}': {left!r} and {right!r} have {len(bases)} merge bases, so the "
                "three-dot baseline is ambiguous. Next: pass a two-dot range `A..B` or a single ref.",
                EXIT_CLI_ERROR,
                code="invalid_base_ref",
                details={"base_ref": ref, "merge_bases": bases},
            )
        return ref, bases[0]
    if ref.strip() == "HEAD" and head_sha(root) is None:
        return "", None  # an unborn repository: initial work, no committed baseline
    sha = _resolve_commit(root, ref)
    if sha is None:
        raise LcbError(
            f"Cannot resolve base_ref '{ref}' in repository",
            EXIT_CLI_ERROR,
            code="invalid_base_ref",
            details={"base_ref": ref},
        )
    if ref.strip() == "HEAD" and not explicit:
        roots = run_git(root, ["rev-list", "--max-parents=0", "HEAD"])
        found = [line for line in roots.stdout.splitlines() if line.strip()] if roots.returncode == 0 else []
        if len(found) == 1:
            # A scope created before the first commit: the baseline is that commit, not the moving HEAD.
            return f"{found[0]}..HEAD", found[0]
        if len(found) > 1:
            raise LcbError(
                "Invalid base_ref 'HEAD': the scope predates the first commit and this history has "
                f"{len(found)} root commits, so the initial-work baseline is ambiguous. Next: release the "
                "scope and run `triage` again now that HEAD resolves, or edit the scope's base_ref to the "
                "commit to compare against.",
                EXIT_CLI_ERROR,
                code="invalid_base_ref",
                details={"base_ref": ref, "roots": found},
            )
    return f"{sha}..HEAD", sha


def _pytest_config_widening_between(
    root: Path, old_sha: str, new_sha: str, locked_paths: list[str]
) -> list[str]:
    """Root pytest configuration a `scope lock-tests` move would narrow, as `key: pattern` strings.

    A locked test file the configuration at `old_sha` collected and the one at `new_sha` does not would
    stop being required and collected, so the move must be refused. `python_files` is checked exactly,
    against the locked `.py` files themselves (`junit.pytest_file_matches`); `python_classes` and
    `python_functions` are compared per pattern, an old pattern counting as dropped unless a new one
    provably selects every name it did (`_name_pattern_covers`). An unreadable configuration at either
    side raises, so the caller fails closed rather than reading the drop as "no change".
    """
    old_patterns = base_pytest_patterns(root, old_sha)
    new_patterns = base_pytest_patterns(root, new_sha)
    dropped: list[str] = []
    for key, old_values in old_patterns.items():
        new_values = new_patterns[key]
        for value in old_values:
            if value in new_values:
                continue
            if key == "python_files":
                if any(
                    pytest_file_matches(root.resolve() / rel, (value,))
                    and not pytest_file_matches(root.resolve() / rel, new_values)
                    for rel in locked_paths
                    if rel.endswith(".py")
                ):
                    dropped.append(f"{key}: {value}")
            elif not any(_name_pattern_covers(new_opt, value) for new_opt in new_values):
                dropped.append(f"{key}: {value}")
    return dropped


def locked_files_changed_between(
    root: Path, old_sha: str | None, new_sha: str, scope: dict[str, Any]
) -> list[str] | None:
    """Currently locked files whose content differs between the scope's locked base and `new_sha`.

    The locked base is `locked_tests_base_ref`, else `base_ref` (what the guard diffs against).
    Returns None when that base cannot be resolved or diffed, so the caller fails closed.
    """
    from .triage import _normalize_rel

    patterns = [str(p) for p in scope["locked_test_paths"]]
    if not patterns:
        return []
    if old_sha is None:
        return None
    if old_sha == new_sha:
        return []
    res = run_git(
        root, ["-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", "-z", old_sha, new_sha, "--"]
    )
    if res.returncode != 0:
        return None
    changed = {_normalize_rel(raw) for raw in res.stdout.split("\0") if raw}
    return locked_or_reached(root, old_sha, patterns, changed)  # a locked symlink also locks its target


def _dropped_pytest_patterns(
    root: Path, old_sha: str | None, new_sha: str, scope: dict[str, Any]
) -> list[str]:
    """Root pytest patterns a `scope lock-tests` move to `new_sha` would stop collecting (debt-w4).

    Empty when there is no earlier locked base to compare with, when the move does not change the
    commit, or when the scope locks no test paths; otherwise the patterns the configuration at
    `old_sha` used to collect locked test files and the one at `new_sha` no longer does.
    """
    if not old_sha or old_sha == new_sha or not scope["locked_test_paths"]:
        return []
    return _pytest_config_widening_between(root, old_sha, new_sha, _locked_paths_at(root, old_sha, scope))


def _locked_paths_at(root: Path, sha: str, scope: dict[str, Any]) -> list[str]:
    """Tracked files at `sha` matching the scope's `locked_test_paths` patterns, normalized."""
    from .triage import _matches_glob, _normalize_rel  # local import: triage imports this module

    res = run_git(root, ["-c", "core.quotePath=false", "ls-tree", "-r", "-z", "--name-only", sha])
    if res.returncode != 0:
        raise PytestConfigError(f"git ls-tree failed: {res.stderr.strip()}")
    patterns = [str(p) for p in scope["locked_test_paths"]]
    return [
        _normalize_rel(raw)
        for raw in res.stdout.split("\0")
        if raw and any(_matches_glob(_normalize_rel(raw), pat) for pat in patterns)
    ]

def _name_pattern_covers(pattern: str, other: str) -> bool:
    """True when every name `other` selects, `pattern` selects too (`python_classes`/`python_functions`).

    `junit.pytest_name_matches` reads an option as a name prefix, or as a glob when it holds a wildcard,
    so a plain option's names are exactly the glob `option + "*"`; normalizing both sides that way turns
    the question into one glob covering another (`_glob_covers`).
    """

    def as_glob(option: str) -> str:
        return option if any(ch in option for ch in "*?[") else f"{option}*"

    return _glob_covers(as_glob(pattern), as_glob(other))

def _glob_covers(pattern: str, other: str) -> bool:
    """True when every name `other` matches, `pattern` matches too (a pure widening check).

    Sound and complete for star-only globs: every name `other` matches starts with its first literal and
    ends with its last, so `pattern` can cover it only when its own first literal is a prefix of that and
    its last a suffix of it; its middle literals must then appear in order inside `other`'s single
    literals (never spanning one of `other`'s stars, which can grow to separate them), after `pattern`'s
    prefix and before its suffix. A literal covers only the same literal; `?`/`[...]` in either pattern is
    not provable, so it counts as not covered (the caller refuses: fail closed).
    """
    if pattern == other:
        return True
    if any(ch in pattern or ch in other for ch in "?["):
        return False
    pat = pattern.split("*")
    oth = other.split("*")
    if len(pat) == 1:  # a literal covers only the same literal
        return pat == oth
    if not oth[0].startswith(pat[0]) or not oth[-1].endswith(pat[-1]):
        return False
    if len(oth) == 1 and len(pat[0]) + len(pat[-1]) > len(oth[0]):
        return False  # `other` is one literal too short to hold both anchors
    return _literals_in_order(pat[1:-1], oth, len(pat[0]), len(pat[-1]))

def _literals_in_order(middles: list[str], oth: list[str], prefix_len: int, suffix_len: int) -> bool:
    """Can `pattern`'s middle literals be found in order inside `other`'s literals, left to right?

    Greedy earliest placement: each literal is placed at its first occurrence at or after the previous
    one, from the segment the previous one landed in onward, after `prefix_len` characters of the first
    literal and ending before the last `suffix_len` characters of the last one.
    """
    seg = 0
    pos = 0
    for middle in middles:
        placed = False
        for j in range(seg, len(oth)):
            start = max(pos if j == seg else 0, prefix_len if j == 0 else 0)
            limit = len(oth[j]) - (suffix_len if j == len(oth) - 1 else 0)
            idx = oth[j].find(middle, start)
            if idx != -1 and idx + len(middle) <= limit:
                seg, pos, placed = j, idx + len(middle), True
                break
        if not placed:
            return False
    return True


# Linux's MAXSYMLINKS: the OS resolves a chain of 40 links and fails with ELOOP on the 41st.
_MAX_LINK_CHAIN = 40


def _tree_entries(root: Path, sha: str) -> dict[str, tuple[str, str]]:
    """`path -> (mode, blob sha)` for every entry of `sha`'s tree; no link text is read here (lazy, batched)."""
    res = run_git(root, ["-c", "core.quotePath=false", "ls-tree", "-r", "-z", sha])
    if res.returncode != 0:
        raise LcbError(
            f"git ls-tree failed: {res.stderr.strip()}",
            EXIT_CLI_ERROR,
            code="git_error",
            details={"args": ["ls-tree", "-r", sha]},
        )
    entries: dict[str, tuple[str, str]] = {}
    for raw in res.stdout.split("\0"):
        if not raw:
            continue
        meta, _, path = raw.partition("\t")
        mode, _type, blob = meta.split(" ", 2)
        entries[path] = (mode, blob)
    return entries


def _link_texts(root: Path, blobs: list[str]) -> dict[str, str]:
    """`blob sha -> link text` for every requested symlink blob, from ONE `git cat-file --batch` call.

    Requests go by the blob SHA `ls-tree -r -z` already gave (never `<commit>:<path>`: a path with a
    newline would split a request, and a non-UTF-8 path decoded with U+FFFD names the wrong object),
    so the replies come back in request order. Fail closed on anything but a well-formed reply: a
    non-zero exit, a truncated reply, or a header that is not `<40|64 hex> blob <int>` raises
    `git_error`; only a well-formed `<sha> missing` means the text is unknown (a dangling link).
    """
    request = "".join(f"{blob}\n" for blob in blobs)
    res = run_git(root, ["cat-file", "--batch"], stdin=request, binary_output=True)
    if res.returncode != 0:
        raise _batch_error("git cat-file --batch failed", res.stderr)
    texts: dict[str, str] = {}
    out = res.stdout
    for blob in blobs:
        header, _, out = out.partition(b"\n")
        fields = header.split(b" ")
        if len(fields) == 3 and fields[1] == b"blob" and fields[0].isascii() and fields[0].isalnum():
            try:
                size = int(fields[2])
            except ValueError:
                raise _batch_error(f"cat-file --batch gave a bad size for {blob}", header) from None
            if len(out) < size + 1:
                raise _batch_error(f"cat-file --batch reply for {blob} is truncated", header)
            texts[blob] = out[:size].decode("utf-8", "replace")
            out = out[size + 1:]
        elif len(fields) == 2 and fields[1] == b"missing" and fields[0].isascii() and fields[0].isalnum():
            continue  # the object is not in the object database: the link dangles
        else:
            raise _batch_error(f"cat-file --batch gave a malformed header for {blob}", header)
    return texts


def _batch_error(message: str, detail: bytes) -> LcbError:
    """The `git_error` for a bad `cat-file --batch` reply (fail closed)."""
    return LcbError(
        f"{message}: {detail.decode('utf-8', 'replace').strip()[:200]}",
        EXIT_CLI_ERROR,
        code="git_error",
        details={"args": ["cat-file", "--batch"]},
    )


def locked_link_closure(
    root: Path, sha: str | None, patterns: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """The link closure of `patterns` at commit `sha`: `(closure, unresolved)`.

    `closure` maps every in-repository path reached through a locked symlink (each intermediate link
    entry and the final target; a directory target covers every path below it) to the locked link that
    reaches it. `unresolved` maps a locked link whose chain cannot be resolved to why: `dangling`,
    `outside_repo`, `loop`, `too_many_links` or `submodule`. Links are resolved the way the OS would
    resolve them in a checkout of `sha`: relative to the link's directory, `..` and `.` handled
    lexically, every symlink met on the way followed through `sha`'s tree, at most 40 links per chain
    (ELOOP beyond, like Linux). Only `sha`'s tree is read, never the working tree, so the change under
    review cannot shrink the closure. An unborn `sha` (no tree) has an empty closure.
    """
    from .triage import _matches_glob  # local import: triage imports this module

    if not patterns or sha is None:
        return {}, {}
    try:
        entries = _tree_entries(root, sha)
    except LcbError as exc:
        if exc.code == "git_error" and _resolve_commit(root, sha) is None:
            return {}, {}  # an unborn base: no tree, so nothing to resolve
        raise
    symlinks = {path: blob for path, (mode, blob) in entries.items() if mode == "120000"}
    locked = [path for path in symlinks if any(_matches_glob(path, pat) for pat in patterns)]
    texts = _link_texts(root, sorted(set(symlinks.values()))) if locked else {}
    closure: dict[str, str] = {}
    unresolved: dict[str, str] = {}
    for path in locked:
        reason = _resolve_chain(entries, texts, path, closure)
        if reason is not None:
            unresolved[path] = reason
    return closure, unresolved


# `locked_test_link_unresolved` is reported by CI and, locally, only by `cli` and the stop-hook modes;
# pretool hooks deny only direct matches and fully resolved chains, so they never report it.
UNRESOLVED_LINK_MODES = (
    "cli",
    "ci",
    "hook-stop",
    "hook-claude-stop",
    "hook-codex-stop",
    "hook-zcode-stop",
    "hook-opencode-stop",
    "hook-gemini-stop",
)


def closure_violation(rel: str, via: str) -> dict[str, Any]:
    """The local `locked_test_modified` violation for a path reached through the locked symlink `via`."""
    return {
        "code": "locked_test_modified",
        "message": f"Locked characterization/repro test modified through the locked symlink '{via}': '{rel}'",
        "path": rel,
        "via": via,
    }


def unresolved_link_violations(unresolved: dict[str, str]) -> list[dict[str, Any]]:
    """One `locked_test_link_unresolved` violation per locked link whose chain could not be resolved."""
    return [
        {
            "code": "locked_test_link_unresolved",
            "message": f"Locked symlink '{link}' cannot be resolved in the base's tree ({reason}); "
            "its target cannot be locked",
            "path": link,
            "details": {"reason": reason},
        }
        for link, reason in sorted(unresolved.items())
    ]


def _matches_glob_any(rel: str, patterns: list[str]) -> bool:
    from .triage import _matches_glob  # local import: triage imports this module

    return any(_matches_glob(rel, pat) for pat in patterns)


def pretool_link_lookup(root: Path, scope: dict[str, Any] | None) -> Callable[[str], str | None]:
    """A hook-local lookup. Read-only tools and direct matches never need the locked tree."""
    @cache
    def resolved() -> dict[str, str]:
        return pretool_closure(root, scope)

    return lambda rel: _in_closure(rel, resolved())


def pretool_closure(root: Path, scope: dict[str, Any] | None) -> dict[str, str]:
    """Only completed locked chains can deny a proposed write. Keep partial chains local to each walk."""
    if not scope or not scope.get("locked_test_paths"):
        return {}
    patterns = [str(p) for p in scope["locked_test_paths"]]
    base = scope.get("locked_tests_base_ref") or scope.get("base_ref")
    try:
        _, sha = resolve_audit_base(root, str(base) if base else None)
    except LcbError as exc:
        if exc.code != "invalid_base_ref" or base == scope.get("base_ref"):
            raise
        # As in link_closure_violations, fall back to the scope audit base if the locked pin vanished.
        _, sha = resolve_audit_base(root, scope.get("base_ref"))
    if sha is None:
        return {}
    entries = _tree_entries(root, sha)
    links = {path: blob for path, (mode, blob) in entries.items() if mode == "120000"}
    locked = [path for path in links if _matches_glob_any(path, patterns)]
    if not locked:
        return {}
    texts = _link_texts(root, sorted(set(links.values())))
    closure: dict[str, str] = {}
    for link in locked:
        # The audit map keeps partial paths too. Filtering it afterwards would lose a resolved
        # path overwritten by a later dangling chain, so merge only successful walks here.
        chain: dict[str, str] = {}
        if _resolve_chain(entries, texts, link, chain) is None:
            closure.update(chain)
    return closure


def link_closure_violations(
    root: Path, scope: dict[str, Any], locked_scope_changed: list[str], mode: str, fallback_sha: str | None
) -> list[dict[str, Any]]:
    """Locked-link violations for `_evaluate_guard`: closure paths, then unresolved links.

    The closure is computed at the scope's own locked base — `locked_tests_base_ref`, else `base_ref`
    resolved through `resolve_audit_base` (a range keeps its antecedent; a legacy literal `HEAD` scope
    pins its initial-work baseline), never a `--base-ref` override — and read from that commit's tree
    only, so the change under review cannot shrink it; an unborn base has no tree and an empty closure.
    A path that directly matches `locked_test_paths` (already reported by the caller as
    `locked_test_modified` without `via`) is not reported again. Nothing locked means nothing to
    resolve: `[]` before the base is even looked at, so a repository with no locked tests keeps its
    exact old behaviour whatever its base (a multi-root history, an unresolvable range side).

    A scope base that no longer resolves (a deleted branch, a lost SHA, an unresolvable range side)
    falls back to `fallback_sha`, the audit base the caller already holds: the guard's own read of the
    base on that path is refused earlier, so this only restores origin/main's result instead of a new
    exit 2. Hook runs pass no override, so there the effective base is the scope base and the guard
    already refuses it before this is reached, exactly as on origin/main.
    """
    patterns = [str(p) for p in scope["locked_test_paths"]]
    if not patterns:
        return []  # the same check locked_link_closure makes: no locked pattern, no closure
    base = scope.get("locked_tests_base_ref") or scope.get("base_ref")
    # `resolve_audit_base` resolves the base the way the guard diffs against it: a range `A..B` /
    # `A...B` keeps its antecedent, a legacy literal `HEAD` scope pins its initial-work baseline.
    try:
        _, audit_sha = resolve_audit_base(root, str(base) if base else None)
    except LcbError as exc:
        if exc.code != "invalid_base_ref":
            raise
        audit_sha = fallback_sha  # the scope base is gone; the caller's audit base is the best basis left
    closure, unresolved = locked_link_closure(root, audit_sha, patterns)
    violations = []
    for rel in locked_scope_changed:
        if _matches_glob_any(rel, patterns):
            continue
        via = _in_closure(rel, closure)
        if via is not None:
            violations.append(closure_violation(rel, via))
    if unresolved and mode in UNRESOLVED_LINK_MODES:
        violations.extend(unresolved_link_violations(unresolved))
    return violations


def locked_or_reached(root: Path, old_sha: str, patterns: list[str], changed: set[str]) -> list[str]:
    """Sorted paths in `changed` that are locked directly or reached through a locked link at `old_sha`."""
    closure, _ = locked_link_closure(root, old_sha, patterns)
    return sorted(rel for rel in changed if _in_closure(rel, closure) or _matches_glob_any(rel, patterns))


def _in_closure(rel: str, closure: dict[str, str]) -> str | None:
    """The locked link that reaches `rel` through `closure`, if any: the path itself or a parent directory."""
    if "" in closure:
        return closure[""]  # a link whose target is the repository root reaches everything
    if rel in closure:
        return closure[rel]
    prefix = rel
    while "/" in prefix:
        prefix = prefix.rsplit("/", 1)[0]
        via = closure.get(prefix)
        if via is not None:
            return via
    return None


def _resolve_chain(
    entries: dict[str, tuple[str, str]], texts: dict[str, str], link: str, closure: dict[str, str]
) -> str | None:
    """Walk one locked link's chain, mapping every path met to `link` in `closure`; the unresolved reason.

    Components are resolved the way the OS would in a checkout: `..` and `.` lexically, a symlink met
    on the way (final component or directory component) expanded relative to its own directory, a
    directory target recognized by the entries below it (`git ls-tree -r` lists no trees). Absolute
    link text at any hop leaves the repository; 40 links resolve and the 41st is `too_many_links`
    (Linux MAXSYMLINKS); a chain that revisits the same (link, remaining path) state is a true `loop`.
    """
    followed = 0
    acc = link.rsplit("/", 1)[0].split("/") if "/" in link else []
    rest: list[str] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()

    def expand(text: str) -> str | None:
        """Splice a link's text into the walk; None when it cannot be resolved here."""
        nonlocal followed, rest
        if not text:
            return "dangling"
        if text.startswith("/"):
            return "outside_repo"  # absolute text at any hop leaves the repository
        followed += 1
        if followed > _MAX_LINK_CHAIN:
            return "too_many_links"
        rest = text.split("/") + rest
        return None

    start_err = expand(texts.get(entries[link][1], ""))
    if start_err is not None:
        return start_err
    while rest:
        part = rest.pop(0)
        if part in ("", "."):
            if not rest:
                return _end_at_directory(acc, closure, link)
            continue
        if part == "..":
            if not acc:
                return "outside_repo"
            acc.pop()
            if not rest:
                return _end_at_directory(acc, closure, link)
            continue
        candidate = "/".join([*acc, part])
        mode, _blob = entries.get(candidate, ("", ""))
        if mode == "120000":
            closure[candidate] = link
            state = (candidate, tuple(rest))
            if state in seen:
                return "loop"  # the same link with the same remaining path: a true cycle
            seen.add(state)
            acc = candidate.rsplit("/", 1)[0].split("/") if "/" in candidate else []
            err = expand(texts.get(entries[candidate][1], ""))
            if err is not None:
                return err
        elif mode == "160000":
            closure[candidate] = link
            return "submodule"
        elif mode:
            closure[candidate] = link
            if rest:
                return "dangling"  # a file where a directory component is needed (ENOTDIR)
            return None
        elif any(p.startswith(candidate + "/") for p in entries):
            if not rest:
                closure[candidate] = link  # the final target is this directory: everything below it is locked
            acc.append(part)
        else:
            return "dangling"
    return None


def _end_at_directory(acc: list[str], closure: dict[str, str], link: str) -> str | None:
    """A chain that ends at a directory (or the repository root) locks it and everything below it."""
    target = "/".join(acc)
    closure[target or ""] = link  # "" is the repository root: every path is below it
    return None
