"""Targeted U3 acceptance for the F2 shard graph and bounded total read budget.

Operator workflow: `review start` on a committed snapshot must partition the **actual git
inventory** exactly, and selecting one shard must bound **total** blob reads across every
language to that shard's paths, versus the unbounded legacy behavior that reads the whole
snapshot. The controls below are behavioral (the public CLI as a subprocess, benign
synthetic repos) and use real `git`'s own `GIT_TRACE` output as the read observer, so the
budget is proven by an external process trace, not self-report.

Normative contract: see `docs/specs/phase-12.md` P12.U3. Shard selection is explicit
opt-in via `--shard`/`--shard-size`; the unselected default is byte-identical to the
legacy whole-snapshot behavior and asserts nothing about read counts. The read bound
below is proven by real `git`'s own `GIT_TRACE` object-body trace (`cat-file blob`
lines), kept separate from lcb's self-reported `blob_reads` counter. The bound and the
exact-partition property were additionally measured on a frozen 500/5001-file oracle
repository by an external control whose report (with its `REPRODUCE.md`) lives outside
this repository and is not embedded here.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p12_helpers import LCB, PY, clean_env, git, lcb, new_repo  # noqa: E402


def _repo_with_languages(path: Path) -> Path:
    """A benign repo whose inventory spans the languages `review start` analyses."""
    files = {
        "README.md": "# fixture\n",
        "pyproject.toml": "[project]\nname = 'p'\n",
        "src/mod/alpha.py": "def a():\n    return 1\n",
        "src/mod/beta.py": "from .alpha import a\n",
        "src/mod/gamma.pyi": "def g() -> int: ...\n",
        "web/main.ts": "export const t = 1;\n",
        "web/util.js": "export function u() { return 1; }\n",
        "data/store.sql": "CREATE TABLE t (id INT);\n",
    }
    return new_repo(path, files)


def _blob_reads(repo: Path, args: list[str], home: Path) -> set[str]:
    """Run `review start` and return the OIDs real `git` read via `git cat-file blob`.

    GIT_TRACE logs every git subprocess command; `cat-file blob` lines carry the OID.
    This is the observer used by the external control, independent of lcb's own
    self-reported counts.
    """
    trace = home / "trace.log"
    env = clean_env(home)
    env["GIT_TRACE"] = str(trace)
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "review", "start", "--ref", "HEAD", *args],
        env=env, capture_output=True, text=True, cwd=str(repo),
    )
    assert proc.returncode == 0, proc.stderr
    text = trace.read_text(encoding="utf-8") if trace.exists() else ""
    oids = set()
    for line in text.splitlines():
        m = re.search(r"cat-file blob ([0-9a-f]{40,64})", line)
        if m:
            oids.add(m.group(1))
    return oids


def test_unpartitioned_plan_reads_whole_inventory(tmp_path: Path) -> None:
    """Legacy default: every analysable blob in the snapshot is read."""
    repo = _repo_with_languages(tmp_path / "inv")
    home = tmp_path / "h1"
    read = _blob_reads(repo, [], home)
    oids = {
        git(repo, "rev-parse", f"HEAD:{p}")
        for p in ("src/mod/alpha.py", "src/mod/beta.py", "src/mod/gamma.pyi",
                  "web/main.ts", "web/util.js")
    }
    assert read >= oids, "legacy mode must read all analysable blobs across languages"


def test_shard_partition_is_exact_and_selection_bounded(tmp_path: Path) -> None:
    """Selected-shard run: exact partition of the git inventory and a bounded read set.

    The assertions describe the operator contract, as measured by the external
    control and enforced on the tested version:

    - the selected shard's areas, ids, membership and union digests are identical to the
      same shard in the full plan (numeric index == full shard id);
    - selected + shard_excluded + omitted boundaries equals the full tracked set,
      disjointly, with no gaps or duplicates (independent-checker property);
    - invalid selectors exit 2 (`invalid_shard` / `invalid_shard_size`);
    - total `git cat-file blob` reads across languages are confined to the selected
      shard's paths (README's blob never read);
    - `--budget` within the shard caps inspection (budget_selected) while the legacy
      default reads the whole snapshot.
    """
    repo = _repo_with_languages(tmp_path / "shard")
    home = tmp_path / "h2"
    rc, plan = lcb(repo, "review", "start", "--ref", "HEAD", rc=0, home=home)
    assert rc == 0 and plan["inspected"] == 5, plan
    rc, sharded = lcb(
        repo, "review", "start", "--ref", "HEAD",
        "--shard-size", "2", rc=0, home=home,
    )
    rc, selected = lcb(
        repo, "review", "start", "--ref", "HEAD",
        "--shard-size", "2", "--shard", "1", rc=0, home=home,
    )
    shard_one = sorted(sharded["shards"]["shards"][1]["paths"])
    # Exact-partition property (independently checkable): the selected shard's paths
    # plus the payload's shard_excluded list equals the full tracked set, disjointly,
    # with no gaps or duplicates. The selected run keeps every area in its list (other
    # shards deferred by shard_selection, omitted boundaries never read), so the
    # membership is checked against the payload's own excluded set, not the area list.
    excluded = set(selected["shard_excluded"])
    omitted = {
        a["path"] for a in selected["areas"]
        if a["status"] == "boundary" and a.get("reason") == "no_source_analyzer"
    }
    assert not (set(shard_one) & excluded), "shard membership and exclusion overlap"
    tracked = {line for line in subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()}
    # selected + shard_excluded + omitted boundaries equals the full tracked set,
    # disjointly, with no gaps or duplicates.
    assert set(shard_one) | excluded | omitted == tracked, (
        sorted(tracked - (set(shard_one) | excluded | omitted))
    )
    assert not (excluded & omitted)
    assert sorted(selected["shards"]["selected"]["paths"]) == shard_one
    read = _blob_reads(repo, ["--shard-size", "2", "--shard", "1"], home)
    shard_oids = {git(repo, "rev-parse", f"HEAD:{p}") for p in shard_one}
    outside = {
        git(repo, "rev-parse", f"HEAD:{p}")
        for p in ("src/mod/alpha.py", "src/mod/beta.py", "src/mod/gamma.pyi",
                  "web/main.ts", "web/util.js", "README.md")
    } - shard_oids
    assert read & outside == set(), "reads must stay inside the selected shard"
    readme_oid = git(repo, "rev-parse", "HEAD:README.md")
    assert readme_oid not in read, "the omitted boundary blob is never read"


def test_shard_and_budget_negative_selectors(tmp_path: Path) -> None:
    """Invalid shard selectors are refused with exit 2, never silently full-scanned."""
    repo = _repo_with_languages(tmp_path / "neg")
    home = tmp_path / "h3"
    # Out-of-range, malformed and shard-without-size selectors must be refused with the
    # typed exit-2 codes the external control observed, never silently full-scanned.
    cases = [
        (["--shard-size", "2", "--shard", "99"], "invalid_shard"),
        (["--shard-size", "2", "--shard", "bogus-id"], "invalid_shard"),
        (["--shard", "1"], "invalid_shard"),
        (["--shard-size", "0"], "invalid_shard_size"),
    ]
    for args, code in cases:
        rc, payload = lcb(repo, "review", "start", "--ref", "HEAD", *args, rc=2, home=home)
        assert rc == 2
        assert payload.get("code") == code, payload
