"""P7.U2: an untracked listing reads the policy at HEAD for the profile's paths at most once.

P6.U8 made an empty single-link untracked file at an exact path lcb's profile denies a sandbox placeholder.
To tell, `git_ops.is_sandbox_placeholder` read the policy at HEAD (`sandbox.profile_denied_paths`: `rev-parse`,
`ls-tree`, `cat-file`) once for every such file not on Claude Code's list. A tree with many new empty files
(`__init__.py`) made every listing, and so every journal status, hook and `land-check`, cost three git calls per
file. Now each listing reads the policy at most once, and only when a path needs it.

Counted from git's own trace (`GIT_TRACE`, which `run_git` passes through): the number of `git ls-tree ... --
.lcb-policy.json` calls (`policy.read_policy_at`'s read of the policy), and for the readers whose other git
calls do not depend on the files, every git call.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))

import p4_helpers as h  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]

SENTENCE = "Each untracked listing reads the policy at `HEAD` for these paths at most once"
POLICY = {
    "protected_paths": ["migrations/**", "config/secret.json", "LICENSE", "deploy/", "vendor/**"],
    "locked_tests": ["tests/test_app.py", "tests/test_later.py"],
}
# The extra git calls one read of the policy at a born HEAD costs: `rev-parse`, `ls-tree` and, with a policy,
# `cat-file`.
READ_COST = {True: 3, False: 2}


def _repo(tmp_path: Path, *, with_policy: bool = True, run: bool = True) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy(**POLICY) if with_policy else None,
                       extra_files={"config/app.toml": "x = 1\n"})
    (repo / ".lcb").mkdir()
    if run:
        h.start_run(repo, tmp_path)
    return repo


def _files(repo: Path, n: int, kind: str = "empty_init") -> None:
    """`n` new untracked files: empty `pkg/mN/__init__.py` (each one a candidate that is not a placeholder),
    one-byte ones, or empty files at a Claude Code name (placeholders found without the policy)."""
    for i in range(n):
        name = ".vscode" if kind == "claude_name" else "__init__.py"
        path = repo / "pkg" / f"m{i}" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\n" if kind == "one_byte" else b"")


def _traced(repo: Path, *args: str, stdin: str | None = None, lcb_py: Path = h.LCB) -> tuple[int, dict[str, Any], int, int]:
    """(exit code, output, policy reads, all git calls) of one lcb process."""
    trace = repo.parent / f"git-trace-{len(list(repo.parent.glob('git-trace-*')))}"
    env = h.clean_env(repo.parent / "home")
    env["GIT_TRACE"] = str(trace)
    proc = subprocess.run([h.PY, str(lcb_py), "--repo", str(repo), *args], cwd=repo, env=env, input=stdin,
                          capture_output=True, text=True, check=False, timeout=300)
    lines = trace.read_text(encoding="utf-8", errors="replace").splitlines() if trace.exists() else []
    calls = [line for line in lines if "trace: built-in: git " in line]
    reads = [line for line in calls if " ls-tree " in line and line.endswith(" -- .lcb-policy.json")]
    try:
        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        out = {"_raw_stdout": proc.stdout}
    return proc.returncode, out, len(reads), len(calls)


def _scoped(repo: Path) -> None:
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0 and out.get("lane") == "direct", out


READERS: dict[str, tuple[str, ...]] = {
    "journal status": ("status",),
    "ground --diff": ("ground", "--diff", "HEAD"),
    "guard --mode cli": ("guard", "--mode", "cli"),
    "triage": ("triage", "--dry-run", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD),
}
# Readers whose other git calls do not grow with the number of new files (`ground` reads each changed source
# file, `guard` and `triage` classify each changed path).
FLAT = {"journal status"}


def _measure(tmp_path: Path, reader: str, n: int, *, with_policy: bool = True, kind: str = "empty_init"
             ) -> tuple[int, int, int]:
    """(exit code, policy reads, git calls) of `reader` over `n` new files in a fresh fixture."""
    base = tmp_path / f"{reader.replace(' ', '_')}-{n}-{kind}-{with_policy}"
    base.mkdir()
    repo = _repo(base, with_policy=with_policy)
    if reader == "guard --mode cli":
        _scoped(repo)
    _files(repo, n, kind)
    lcb_py = h.JOURNAL_CLI if reader == "journal status" else h.LCB
    rc, _out, reads, calls = _traced(repo, *READERS[reader], lcb_py=lcb_py)
    return rc, reads, calls


@pytest.mark.parametrize("with_policy", [True, False], ids=["policy", "no_policy"])
@pytest.mark.parametrize("reader", list(READERS))
def test_many_empty_files_cost_one_policy_read_per_listing(tmp_path: Path, reader: str, with_policy: bool) -> None:
    """0, 1 and 10 empty `__init__.py`: the second and third cost the same number of policy reads."""
    rc0, reads0, calls0 = _measure(tmp_path, reader, 0, with_policy=with_policy)
    rc1, reads1, calls1 = _measure(tmp_path, reader, 1, with_policy=with_policy)
    rc10, reads10, calls10 = _measure(tmp_path, reader, 10, with_policy=with_policy)
    assert rc1 == rc10, (rc1, rc10)
    assert reads10 == reads1, f"{reader}: {reads0}/{reads1}/{reads10} policy reads for 0/1/10 empty files"
    assert 1 <= reads1 - reads0 <= 3, f"{reader}: one read per listing ({reads0} -> {reads1})"
    if reader in FLAT:
        assert calls10 == calls1, f"{reader}: {calls0}/{calls1}/{calls10} git calls for 0/1/10 empty files"
        assert calls1 - calls0 == READ_COST[with_policy] * (reads1 - reads0), (calls0, calls1)


def test_fifty_empty_init_files_and_the_journal_status(tmp_path: Path) -> None:
    """The case from the P6.U8 review: 50 new empty `__init__.py`. They are changes (an empty file at a path
    nobody denies), so the run stops, after one policy read."""
    repo = _repo(tmp_path)
    rc, out, reads0, calls0 = _traced(repo, "status", lcb_py=h.JOURNAL_CLI)
    assert rc == 0 and out.get("next", {}).get("action") == "claim", out
    _files(repo, 50)
    rc, out, reads, calls = _traced(repo, "status", lcb_py=h.JOURNAL_CLI)
    assert rc == 4 and out.get("next") == {"action": "stop", "reason": "working_tree_changed"}, out
    assert (reads - reads0, calls - calls0) == (1, READ_COST[True]), (reads0, reads, calls0, calls)


@pytest.mark.parametrize("kind", ["one_byte", "claude_name"])
@pytest.mark.parametrize("reader", sorted(FLAT))
def test_a_file_that_needs_no_policy_costs_no_read(tmp_path: Path, reader: str, kind: str) -> None:
    """A one-byte file is never a placeholder and an empty file at a Claude Code name always is: neither
    needs the policy."""
    _rc0, reads0, calls0 = _measure(tmp_path, reader, 0)
    _rc, reads, calls = _measure(tmp_path, reader, 10, kind=kind)
    assert (reads, calls) == (reads0, calls0), (reader, kind, reads0, reads, calls0, calls)


def test_the_next_listing_sees_a_new_policy(tmp_path: Path) -> None:
    """Nothing is kept between listings: after a commit that adds `src/notice.py` to the protected paths, an
    empty `src/notice.py` is a mount point for the next command, as it was a change before."""
    repo = _repo(tmp_path, run=False)
    notice = repo / "src" / "notice.py"
    notice.touch()
    _rc, out, _reads, _calls = _traced(repo, "ground", "--diff", "HEAD")
    assert out["diff_drift"]["changed_source_files"] == ["src/notice.py"], out
    notice.unlink()
    data = h.policy(**{**POLICY, "protected_paths": [*POLICY["protected_paths"], "src/notice.py"]})
    h.write(repo, ".lcb-policy.json", json.dumps(data, indent=2) + "\n")
    h.commit_all(repo, "protect src/notice.py")
    notice.touch()
    rc, out, _reads, _calls = _traced(repo, "ground", "--diff", "HEAD")
    assert (rc, out.get("ok"), out["diff_drift"]["changed_source_files"]) == (0, True, []), out
    h.start_run(repo, tmp_path)
    rc, out, _reads, _calls = _traced(repo, "status", lcb_py=h.JOURNAL_CLI)
    assert rc == 0 and out.get("next", {}).get("action") == "claim", out


def test_the_selection_is_unchanged(tmp_path: Path) -> None:
    """Among many empty files, exactly the profile's paths are left out, as before."""
    repo = _repo(tmp_path, run=False)
    _files(repo, 10)
    for rel in ("tests/test_later.py", "config/secret.json", "LICENSE", "deploy"):
        os.close(os.open(repo / rel, os.O_CREAT | os.O_WRONLY, 0o444))
    _rc, out, _reads, _calls = _traced(repo, "ground", "--diff", "HEAD")
    assert out["diff_drift"]["changed_source_files"] == [f"pkg/m{i}/__init__.py" for i in range(10)], out


# --- Docs --------------------------------------------------------------------------------------------------------


def test_the_readme_says_so() -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
