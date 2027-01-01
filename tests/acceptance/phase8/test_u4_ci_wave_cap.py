"""P8.U4: `guard --mode ci` capped non-test files per lcb wave. The cap is gone (docs/adr/0004-what-stays.md).

What stays pinned here: the size of a change and its `LCB-Wave` trailers decide nothing in CI, and the base, the
policy and the result's shape hold for a change made of waves. Every case runs the real CLI on a temporary
repository: a base commit, then commits on a branch, then `guard --mode ci --base-ref <base>`.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase0"))

from p0_helpers import LCB_ROOT, PYTEST_CMD, git, lcb, make_repo, policy, violation_codes, write  # noqa: E402

KEYS = {
    "schema_version", "ok", "mode", "violations", "nontest_count", "test_count", "nontest_files", "test_files",
    "changed_files", "verify_fresh", "tree_hash", "scope_path", "receipt_path", "policy_ref",
}


def token(n: int) -> str:
    """A token in lcb's format (`uuid.uuid4().hex`, run.schema.json `$defs/token`)."""
    return hashlib.sha256(f"wave-{n}".encode()).hexdigest()[:32]


T1, T2, T3 = token(1), token(2), token(3)


def files(group: str, n: int) -> list[str]:
    return [f"src/{group}/m{i:02d}.py" for i in range(n)]


def commit(repo: Path, paths: list[str], *trailers: str, message: str = "task") -> str:
    """Write each path (fresh content) and commit them; each trailer is one `LCB-Wave: <value>` line."""
    for rel in paths:
        write(repo, rel, f"# {rel} {message}\nVALUE = {len(rel)}\n")
    git(repo, "add", "-A")
    args = ["commit", "-q", "--allow-empty", "-m", message]
    if trailers:
        args += ["-m", "\n".join(f"LCB-Wave: {value}" for value in trailers)]
    git(repo, *args)
    return head(repo)


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def base(tmp_path: Path) -> tuple[Path, str]:
    """A legacy repository (no policy), the base commit, and a branch for the change."""
    repo = make_repo(tmp_path)
    sha = head(repo)
    git(repo, "checkout", "-q", "-b", "change")
    return repo, sha


def ci(repo: Path, base_sha: str | None, *extra: str) -> tuple[int, dict[str, Any]]:
    args = ["guard", "--mode", "ci", *(["--base-ref", base_sha] if base_sha else []), *extra]
    rc, out = lcb(repo, *args)
    assert "Traceback" not in out.get("_stderr", ""), out
    return rc, out


def test_the_size_of_a_change_is_not_capped(base: tuple[Path, str]) -> None:
    repo, sha = base
    commit(repo, files("a", 12), T1)
    commit(repo, files("b", 12), T1, "not a token")
    commit(repo, files("plain", 12), message="by hand")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["nontest_files"] == files("a", 12) + files("b", 12) + files("plain", 12), out
    assert out["nontest_count"] == 36 and "waves" not in out, out


def test_a_missing_commit_in_the_range_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    commit(repo, files("b", 6), T2)
    git_dir = Path(git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    (git_dir / "objects" / c1[:2] / c1[2:]).unlink()
    rc, out = ci(repo, sha)
    # ci_guard's ancestry check cannot walk the history.
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["base_ref_not_ancestor"], out


def test_a_base_that_is_not_an_ancestor_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    git(repo, "checkout", "-q", "-b", "side", sha)
    other = commit(repo, files("theirs", 6))
    git(repo, "checkout", "-q", "change")
    commit(repo, files("a", 6), T1)
    commit(repo, files("b", 6), T2)
    rc, out = ci(repo, other)
    assert rc == 3, out
    assert violation_codes(out) == {"base_ref_not_ancestor"}


def test_with_a_policy_the_policy_applies_to_waves(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    sha = head(repo)
    git(repo, "checkout", "-q", "-b", "change")
    commit(repo, files("a", 6), T1)
    commit(repo, files("b", 6), T2)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [] and out["policy_ref"] == sha, out
    commit(repo, ["migrations/002.sql"], T3)
    rc, out = ci(repo, sha)
    assert rc == 3 and violation_codes(out) == {"protected_path_modified"}, out
    out.pop("_stderr")
    # The policy brings its approval keys; nothing else joins.
    assert KEYS <= set(out) and set(out) - KEYS <= {"approval_request", "approval", "approval_rejected"}


def test_a_scope_does_not_cap_the_diff(base: tuple[Path, str]) -> None:
    repo, sha = base
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD,
                  "--allowed-paths", "**")
    assert rc == 0, out
    commit(repo, files("a", 6), T1)
    commit(repo, files("b", 6), T2)
    rc, out = ci(repo, sha, "--no-require-verify")
    assert out["nontest_count"] >= 12 and "nontest_file_cap_exceeded" not in violation_codes(out), out


def test_result_keys_and_schema(base: tuple[Path, str]) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    repo, sha = base
    commit(repo, files("a", 6), T1)
    commit(repo, files("plain", 2), "bad token")
    _rc, out = ci(repo, sha)
    out.pop("_stderr")
    assert set(out) == KEYS, sorted(out)
    schema = json.loads((LCB_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(out, schema)
