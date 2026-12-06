"""P8.U4: without a scope, `guard --mode ci` caps non-test files per lcb wave, not per pull request.

Every case runs the real CLI on a temporary repository: a base commit, then commits on a branch, then
`guard --mode ci`, with `--base-ref <base>` unless the case is about its absence (no `--run-verify`: the cap is
evaluated before any oracle). A wave is
a commit with an `LCB-Wave: <token>` trailer, as `run resume` asks for it (scripts/lib/run.py:268) and
`project build` writes it (scripts/lib/build.py:225). See docs/specs/phase-8.md.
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

SENTENCE = (
    "Without a scope, `guard --mode ci` caps non-test files per wave. A wave is a commit between the base "
    "and `HEAD` with at most one parent and exactly one `LCB-Wave` trailer, whose token is 32 lowercase "
    "hex digits and is the only `LCB-Wave` value of no other commit there; commits that share a token "
    "this way are not waves. Each path left in the final change counts against the cap of 10 of every "
    "wave whose commit changed it, and against one shared cap of 10 when a commit with at most one parent "
    "that is not a wave changed it, when it has an uncommitted change, or when no commit with at most one "
    "parent changed it; anyone can write the trailer, so this bounds each wave's share of the final "
    "change, not the pull request."
)
REST = {"token": None, "commit": None}
KEYS = {
    "schema_version", "ok", "mode", "violations", "nontest_count", "test_count", "nontest_files", "test_files",
    "changed_files", "verify_fresh", "tree_hash", "scope_path", "receipt_path", "policy_ref", "waves",
}
REASONS = {
    "token_format": "the token is not 32 lowercase hex digits",
    "several_trailers": "more than one LCB-Wave trailer",
    "merge_commit": "a merge commit",
}


def token(n: int) -> str:
    """A token in lcb's format (`uuid.uuid4().hex`, run.schema.json `$defs/token`)."""
    return hashlib.sha256(f"wave-{n}".encode()).hexdigest()[:32]


T1, T2, T3, T4 = token(1), token(2), token(3), token(4)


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


def wave(tok: str | None, sha: str | None, paths: list[str]) -> dict[str, Any]:
    return {"token": tok, "commit": sha, "nontest_count": len(paths), "nontest_files": sorted(paths)}


def rest(paths: list[str]) -> dict[str, Any]:
    return wave(None, None, paths)


def wave_cap(tok: str, sha: str, n: int) -> dict[str, Any]:
    return {
        "code": "nontest_file_cap_exceeded",
        "message": f"LCB-Wave {tok} (commit {sha}) modified {n} non-test files, exceeding cap 10",
        "path": None,
        "wave": tok,
        "commit": sha,
    }


def rest_cap(n: int, *, waves: bool) -> dict[str, Any]:
    where = " outside LCB waves" if waves else ""
    return {
        "code": "nontest_file_cap_exceeded",
        "message": f"Modified {n} non-test files{where}, exceeding cap 10",
        "path": None,
    }


def invalid(sha: str, reason: str) -> dict[str, Any]:
    return {
        "code": "invalid_wave_trailer",
        "message": f"Commit {sha} has an LCB-Wave trailer lcb does not write ({REASONS[reason]}); its files count "
        "with the commits without a trailer",
        "path": None,
        "commit": sha,
        "reason": reason,
    }


def reused(tok: str, shas: list[str]) -> dict[str, Any]:
    return {
        "code": "wave_token_reused",
        "message": f"LCB-Wave {tok} is on {len(shas)} commits, and lcb writes each token on one commit; their files "
        "count with the commits without a trailer",
        "path": None,
        "wave": tok,
        "commits": shas,
    }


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


# --- Waves get a cap each ---------------------------------------------------------------------------------


def test_three_waves_of_six_pass(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    c2 = commit(repo, files("b", 6), T2)
    c3 = commit(repo, files("c", 6), T3)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["ok"] is True and out["violations"] == [], out
    assert out["nontest_count"] == 18
    assert out["waves"] == [
        wave(T1, c1, files("a", 6)), wave(T2, c2, files("b", 6)), wave(T3, c3, files("c", 6)), rest([]),
    ]


def test_one_wave_of_twelve_is_blocked(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 12), T1)
    rc, out = ci(repo, sha)
    assert rc == 3 and out["ok"] is False, out
    assert out["violations"] == [wave_cap(T1, c1, 12)]
    assert out["waves"] == [wave(T1, c1, files("a", 12)), rest([])]


def test_ten_files_in_one_wave_pass(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 10), T1)
    c2 = commit(repo, files("b", 10), T2)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["waves"] == [wave(T1, c1, files("a", 10)), wave(T2, c2, files("b", 10)), rest([])]


def test_six_files_without_a_trailer_and_a_wave_of_six_pass(base: tuple[Path, str]) -> None:
    repo, sha = base
    commit(repo, files("plain", 6), message="by hand")
    c2 = commit(repo, files("a", 6), T1)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["waves"] == [wave(T1, c2, files("a", 6)), rest(files("plain", 6))]


def test_test_files_do_not_count(base: tuple[Path, str]) -> None:
    repo, sha = base
    tests = [f"tests/test_w{i}.py" for i in range(8)]
    c1 = commit(repo, files("a", 6) + tests, T1)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["test_count"] == 8
    assert out["waves"] == [wave(T1, c1, files("a", 6)), rest([])]


def test_a_wave_with_only_test_files_has_its_own_entry(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, ["tests/test_only.py"], T1)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["waves"] == [wave(T1, c1, []), rest([])]


def test_a_file_two_waves_change_counts_in_both(base: tuple[Path, str]) -> None:
    repo, sha = base
    shared = "src/shared.py"
    c1 = commit(repo, [shared, *files("a", 5)], T1, message="first")
    c2 = commit(repo, [shared, *files("b", 5)], T2, message="second")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["nontest_count"] == 11
    assert out["waves"] == [
        wave(T1, c1, [shared, *files("a", 5)]), wave(T2, c2, [shared, *files("b", 5)]), rest([]),
    ]


def test_a_file_a_later_commit_reverts_does_not_count(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 11), T1)
    git(repo, "rm", "-q", files("a", 11)[-1])
    git(repo, "commit", "-q", "-m", "drop one")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["waves"] == [wave(T1, c1, files("a", 10)), rest([])]


# --- Everything else shares one cap -------------------------------------------------------------------------


def test_eleven_files_without_a_trailer_are_blocked_as_today(base: tuple[Path, str]) -> None:
    repo, sha = base
    commit(repo, files("plain", 6), message="one")
    commit(repo, files("more", 5), message="two")
    rc, out = ci(repo, sha)
    assert rc == 3 and out["ok"] is False, out
    assert out["violations"] == [rest_cap(11, waves=False)]
    assert out["nontest_count"] == 11


def test_eleven_files_without_a_trailer_in_waves(base: tuple[Path, str]) -> None:
    repo, sha = base
    commit(repo, files("plain", 6), message="one")
    commit(repo, files("more", 5), message="two")
    _rc, out = ci(repo, sha)
    assert out["waves"] == [rest(files("more", 5) + files("plain", 6))]


def test_eleven_files_without_a_trailer_beside_a_wave_are_blocked(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    commit(repo, files("plain", 11), message="by hand")
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [rest_cap(11, waves=True)]
    assert out["waves"] == [wave(T1, c1, files("a", 6)), rest(files("plain", 11))]


def test_a_file_a_wave_and_a_plain_commit_change_counts_in_both(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    commit(repo, files("a", 1) + files("plain", 4), message="fixup")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["waves"] == [wave(T1, c1, files("a", 6)), rest(files("a", 1) + files("plain", 4))]


def test_uncommitted_changes_count_outside_the_waves(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    for rel in files("loose", 4):
        write(repo, rel, "x = 1\n")
    write(repo, files("a", 1)[0], "changed = True\n")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    assert out["waves"] == [wave(T1, c1, files("a", 6)), rest(files("a", 1) + files("loose", 4))]
    for rel in files("loose", 11)[4:]:
        write(repo, rel, "x = 1\n")
    rc, out = ci(repo, sha)
    assert rc == 3 and out["violations"] == [rest_cap(12, waves=True)], out


# --- Trailers lcb does not write are refused -----------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        T1.upper(),
        T1[:31],
        T1 + "0",
        "g" * 32,
        f"{T1[:8]}-{T1[8:12]}-{T1[12:16]}-{T1[16:20]}-{T1[20:]}",
        f"{T1} extra",
    ],
    ids=["upper", "short", "long", "not-hex", "dashed-uuid", "trailing-word"],
)
def test_a_token_lcb_does_not_write_is_refused(base: tuple[Path, str], value: str) -> None:
    repo, sha = base
    bad = commit(repo, files("bad", 6), value)
    c2 = commit(repo, files("a", 6), T2)
    rc, out = ci(repo, sha)
    assert rc == 3 and out["ok"] is False, out
    assert out["violations"] == [invalid(bad, "token_format")]
    assert out["waves"] == [wave(T2, c2, files("a", 6)), rest(files("bad", 6))]


def test_a_refused_trailer_gives_no_cap_of_its_own(base: tuple[Path, str]) -> None:
    repo, sha = base
    bad = commit(repo, files("bad", 11), "not-a-token")
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [invalid(bad, "token_format"), rest_cap(11, waves=False)]


@pytest.mark.parametrize("second", [T2, T1], ids=["two-tokens", "same-token-twice"])
def test_two_trailers_on_one_commit_are_refused(base: tuple[Path, str], second: str) -> None:
    repo, sha = base
    split = commit(repo, files("a", 12), T1, second)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [invalid(split, "several_trailers"), rest_cap(12, waves=False)]
    assert out["waves"] == [rest(files("a", 12))]


def test_trailer_key_is_matched_as_git_matches_it(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, "src/x.py", "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "task", "-m", f"LCB-Wave: {T1}\nlcb-wave: {T2}")
    split = head(repo)
    rc, out = ci(repo, sha)
    assert rc == 3 and out["violations"] == [invalid(split, "several_trailers")], out


def test_a_token_on_two_adjacent_commits_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    c2 = commit(repo, files("b", 6), T1)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [reused(T1, [c1, c2]), rest_cap(12, waves=False)]
    assert out["waves"] == [rest(files("a", 6) + files("b", 6))]


def test_a_token_on_two_non_adjacent_commits_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 3), T1)
    c2 = commit(repo, files("b", 6), T2)
    c3 = commit(repo, files("c", 3), T1)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [reused(T1, [c1, c3])]
    assert out["waves"] == [wave(T2, c2, files("b", 6)), rest(files("a", 3) + files("c", 3))]


def test_an_empty_value_is_a_token_format_refusal(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, "src/x.py", "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "task", "-m", "LCB-Wave:")
    empty = head(repo)
    rc, out = ci(repo, sha)
    assert rc == 3 and out["violations"] == [invalid(empty, "token_format")], out
    assert out["waves"] == [rest(["src/x.py"])]


def test_a_token_on_a_merge_commit_and_a_wave_is_both_refusals(base: tuple[Path, str]) -> None:
    """Reuse counts every commit that yields exactly one well-formed token, merge commits included."""
    repo, sha = base
    side = _side_branch(repo, sha, files("b", 6), T2)
    git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "-m", f"LCB-Wave: {T2}", "side")
    merge = head(repo)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [invalid(merge, "merge_commit"), reused(T2, [side, merge])]
    assert out["waves"] == [rest(files("b", 6))]


def test_a_malformed_trailer_does_not_count_as_a_reuse(base: tuple[Path, str]) -> None:
    repo, sha = base
    split = commit(repo, files("a", 2), T1, T1)
    c2 = commit(repo, files("b", 6), T1)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [invalid(split, "several_trailers")]
    assert out["waves"] == [wave(T1, c2, files("b", 6)), rest(files("a", 2))]


def test_every_refusal_is_reported_in_commit_order(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 2), T1)
    bad = commit(repo, files("b", 2), "nope")
    c3 = commit(repo, files("c", 2), T1)
    split = commit(repo, files("d", 2), T3, T4)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [
        invalid(bad, "token_format"), invalid(split, "several_trailers"), reused(T1, [c1, c3]),
    ]


# --- Merge commits -------------------------------------------------------------------------------------------


def range_order(repo: Path, base_sha: str) -> list[str]:
    """The commits of `<base>..HEAD` in the order the contract gives (`git log --reverse --topo-order`)."""
    return git(repo, "log", "--reverse", "--topo-order", "--format=%H", f"{base_sha}..HEAD").stdout.split()


def in_range_order(repo: Path, base_sha: str, waves: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = range_order(repo, base_sha)
    return sorted(waves, key=lambda w: order.index(w["commit"]))


def _side_branch(repo: Path, base_sha: str, paths: list[str], *trailers: str) -> str:
    git(repo, "checkout", "-q", "-b", "side", base_sha)
    sha = commit(repo, paths, *trailers, message="side")
    git(repo, "checkout", "-q", "change")
    return sha


def test_a_merge_of_two_waves_passes(base: tuple[Path, str]) -> None:
    repo, sha = base
    side = _side_branch(repo, sha, files("b", 6), T2)
    c1 = commit(repo, files("a", 6), T1)
    git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    expected = [wave(T1, c1, files("a", 6)), wave(T2, side, files("b", 6))]
    assert out["waves"][:-1] == in_range_order(repo, sha, expected)
    assert out["waves"][-1] == rest([])


def test_a_trailer_on_a_merge_commit_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    side = _side_branch(repo, sha, files("b", 6), T2)
    c1 = commit(repo, files("a", 6), T1)
    git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "-m", f"LCB-Wave: {T3}", "side")
    merge = head(repo)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [invalid(merge, "merge_commit")]
    expected = [wave(T1, c1, files("a", 6)), wave(T2, side, files("b", 6))]
    assert out["waves"][:-1] == in_range_order(repo, sha, expected)


def test_changes_only_a_merge_makes_count_outside_the_waves(base: tuple[Path, str]) -> None:
    repo, sha = base
    side = _side_branch(repo, sha, files("b", 6), T2)
    c1 = commit(repo, files("a", 6), T1)
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
    for rel in files("evil", 11):
        write(repo, rel, "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "merge side")
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert out["violations"] == [rest_cap(11, waves=True)]
    expected = [wave(T1, c1, files("a", 6)), wave(T2, side, files("b", 6))]
    assert out["waves"][:-1] == in_range_order(repo, sha, expected)
    assert out["waves"][-1] == rest(files("evil", 11))


def test_a_path_a_wave_and_its_merge_both_change_counts_in_the_wave_only(base: tuple[Path, str]) -> None:
    repo, sha = base
    side = _side_branch(repo, sha, files("b", 6), T2)
    c1 = commit(repo, files("a", 6), T1)
    git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
    write(repo, files("b", 1)[0], "changed_in_the_merge = True\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "merge side")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    expected = [wave(T1, c1, files("a", 6)), wave(T2, side, files("b", 6))]
    assert out["waves"] == [*in_range_order(repo, sha, expected), rest([])]


def test_a_root_wave_in_the_range_is_a_wave(base: tuple[Path, str]) -> None:
    """The first wave of an unborn run is a root commit (run.py:235-238); here a merge brings one in."""
    repo, sha = base
    git(repo, "checkout", "-q", "--orphan", "born")
    git(repo, "rm", "-rq", "--cached", ".")
    for rel in git(repo, "ls-files", "--others", "--exclude-standard").stdout.split():
        (repo / rel).unlink()
    root = commit(repo, files("root", 6), T2, message="first wave")
    assert git(repo, "log", "-1", "--format=%P").stdout.strip() == ""
    git(repo, "checkout", "-q", "change")
    c1 = commit(repo, files("a", 6), T1)
    git(repo, "merge", "-q", "--no-ff", "--allow-unrelated-histories", "-m", "merge born", "born")
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [], out
    expected = [wave(T1, c1, files("a", 6)), wave(T2, root, files("root", 6))]
    assert out["waves"] == [*in_range_order(repo, sha, expected), rest([])]


def test_a_single_root_commit_without_a_base_has_an_empty_range(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.com")
    git(repo, "config", "commit.gpgsign", "false")
    commit(repo, files("a", 12), T1)
    rc, out = ci(repo, None)
    assert rc == 0 and out["violations"] == [] and out["nontest_count"] == 0, out
    assert out["waves"] == [rest([])]


# --- A history lcb cannot read -------------------------------------------------------------------------------

UNREADABLE_END = "so lcb cannot attribute files to waves; the whole change gets one cap of 10"


def _drop_object(repo: Path, oid: str) -> None:
    git_dir = Path(git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    (git_dir / "objects" / oid[:2] / oid[2:]).unlink()


def test_a_missing_commit_in_the_range_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, files("a", 6), T1)
    commit(repo, files("b", 6), T2)
    _drop_object(repo, c1)
    rc, out = ci(repo, sha)
    assert rc == 3, out
    first, *others = out["violations"]
    assert set(first) == {"code", "message", "path", "commit"}, first
    assert first["code"] == "wave_history_unreadable" and first["path"] is None and first["commit"] is None
    assert first["message"].startswith(f"Cannot read the commits after {sha} (") and first["message"].endswith(
        UNREADABLE_END), first
    # ci_guard's ancestry check cannot walk the history either.
    assert others[0] == rest_cap(12, waves=False) and [v["code"] for v in others[1:]] == ["base_ref_not_ancestor"]
    assert out["waves"] == [rest(files("a", 6) + files("b", 6))]


def test_a_commit_whose_diff_cannot_be_read_is_refused(base: tuple[Path, str]) -> None:
    repo, sha = base
    c1 = commit(repo, [*files("a", 3), "gone/x.py"], T1)
    git(repo, "rm", "-rq", "gone")
    git(repo, "commit", "-q", "-m", "drop gone", "-m", f"LCB-Wave: {T2}")
    _drop_object(repo, git(repo, "rev-parse", f"{c1}^{{tree}}").stdout.strip())
    rc, out = ci(repo, sha)
    assert rc == 3, out
    assert len(out["violations"]) == 1, out
    [only] = out["violations"]
    assert only["code"] == "wave_history_unreadable" and only["path"] is None and only["commit"] == c1, only
    assert only["message"].startswith(f"Cannot read the diff of commit {c1} (") and only["message"].endswith(
        UNREADABLE_END), only
    assert out["waves"] == [rest(files("a", 3))]


# --- Base, policy and scope ----------------------------------------------------------------------------------


def test_without_base_ref_only_the_last_commit_is_read(base: tuple[Path, str]) -> None:
    repo, _sha = base
    commit(repo, files("a", 6), T1)
    c2 = commit(repo, files("b", 12), T2)
    rc, out = ci(repo, None)
    assert rc == 3 and out["violations"] == [wave_cap(T2, c2, 12)], out
    assert out["waves"] == [wave(T2, c2, files("b", 12)), rest([])]


def test_without_base_ref_twelve_files_without_a_trailer_are_blocked_as_today(base: tuple[Path, str]) -> None:
    repo, _sha = base
    commit(repo, files("plain", 12), message="by hand")
    rc, out = ci(repo, None)
    assert rc == 3 and out["violations"] == [rest_cap(12, waves=False)], out


def test_a_base_that_is_not_an_ancestor_counts_its_side_outside_the_waves(base: tuple[Path, str]) -> None:
    repo, sha = base
    other = _side_branch(repo, sha, files("theirs", 6))
    c1 = commit(repo, files("a", 6), T1)
    c2 = commit(repo, files("b", 6), T2)
    rc, out = ci(repo, other)
    assert rc == 3, out
    assert violation_codes(out) == {"base_ref_not_ancestor"}
    assert out["waves"] == [wave(T1, c1, files("a", 6)), wave(T2, c2, files("b", 6)), rest(files("theirs", 6))]


def test_with_a_policy_the_waves_and_the_policy_both_apply(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    sha = head(repo)
    git(repo, "checkout", "-q", "-b", "change")
    c1 = commit(repo, files("a", 6), T1)
    c2 = commit(repo, files("b", 6), T2)
    rc, out = ci(repo, sha)
    assert rc == 0 and out["violations"] == [] and out["policy_ref"] == sha, out
    assert out["waves"] == [wave(T1, c1, files("a", 6)), wave(T2, c2, files("b", 6)), rest([])]
    c3 = commit(repo, ["migrations/002.sql"], T3)
    rc, out = ci(repo, sha)
    assert rc == 3 and violation_codes(out) == {"protected_path_modified"}, out
    assert out["waves"][-1] == rest([]) and out["waves"][2]["commit"] == c3, out
    out.pop("_stderr")
    # The policy brings its approval keys and P8.U3 `test_audit`; this unit adds only `waves`.
    assert KEYS <= set(out) and set(out) - KEYS <= {"approval_request", "approval", "approval_rejected", "test_audit"}


def test_a_scope_keeps_one_cap_for_the_whole_diff(base: tuple[Path, str]) -> None:
    repo, sha = base
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD,
                  "--allowed-paths", "**")
    assert rc == 0, out
    commit(repo, files("a", 6), T1)
    commit(repo, files("b", 6), T2)
    rc, out = ci(repo, sha, "--no-require-verify")
    assert rc == 3, out
    caps = [v for v in out["violations"] if v["code"] == "nontest_file_cap_exceeded"]
    assert caps == [{"code": "nontest_file_cap_exceeded", "message": "Modified 12 non-test files, exceeding cap 10",
                     "path": None}], out
    assert "waves" not in out


@pytest.mark.parametrize("mode", ["pre-commit", "pre-push", "cli"])
def test_other_modes_have_no_waves(base: tuple[Path, str], mode: str) -> None:
    repo, sha = base
    commit(repo, files("a", 6), T1)
    _rc, out = lcb(repo, "guard", "--mode", mode, "--base-ref", sha)
    assert "waves" not in out, out


# --- Shape and docs ------------------------------------------------------------------------------------------


def test_result_keys_and_schema(base: tuple[Path, str]) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    repo, sha = base
    commit(repo, files("a", 6), T1)
    commit(repo, files("plain", 2), "bad token")
    _rc, out = ci(repo, sha)
    out.pop("_stderr")
    # P8.U3 adds `test_audit` to every CI result with a base; nothing else may join.
    assert KEYS <= set(out) and set(out) - KEYS <= {"test_audit"}, sorted(out)
    schema = json.loads((LCB_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(out, schema)
    waves_schema = schema["properties"]["waves"]
    count_schema = waves_schema["items"]["properties"]["nontest_count"]
    assert count_schema.get("minimum") == 0 and not {"maximum", "exclusiveMaximum"} & set(count_schema), count_schema
    for broken in ([{"token": "x", "commit": None, "nontest_count": 0, "nontest_files": []}],
                   [{"token": None, "commit": None, "nontest_count": -1, "nontest_files": []}],
                   [{"token": None, "commit": None, "nontest_files": []}]):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(broken, waves_schema)


@pytest.mark.parametrize("n", [11, 12])
@pytest.mark.parametrize("trailer", [T1, None], ids=["wave", "shared"])
def test_over_cap_results_validate(base: tuple[Path, str], trailer: str | None, n: int) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    repo, sha = base
    commit(repo, files("a", n), *([trailer] if trailer else []))
    rc, out = ci(repo, sha)
    assert rc == 3 and [w["nontest_count"] for w in out["waves"]] == ([n, 0] if trailer else [n]), out
    out.pop("_stderr")
    schema = json.loads((LCB_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(out, schema)


def test_docs_sentence() -> None:
    text = (LCB_ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8")
    assert SENTENCE in text
