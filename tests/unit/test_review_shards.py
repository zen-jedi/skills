"""`review start --shard-size N` (F2 shard milestone): deterministic inventory sharding.

Sharding is a pure partition of the commit-pinned review inventory: exact-once union,
stable ids/digests over the ordered path list, explicit coverage classes for inspected /
budget-deferred / omitted (non-reviewable) files, and no effect on what is inspected.
A shard never advertises an uninspected file as reviewed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def _commit(repo: Path, files: dict[str, str], message: str = "m") -> str:
    for rel, body in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", ".")
    _commit(repo, files)
    return repo


def _start(repo: Path, *args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "review", "start", "--ref", "HEAD", *args],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _digest(paths: list[str]) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


FILES = {
    "app.py": "def run():\n    pass\n",
    "lib.go": "package main\n\nfunc helper() {}\n",
    "data.bin": "\x00\x01",
    "notes.md": "# notes\n",
    "web.ts": "import './other';\n",
    "other.ts": "export const x = 1;\n",
}


def test_default_output_is_unchanged_without_the_flag(tmp_path: Path) -> None:
    out = _start(_repo(tmp_path, FILES))
    assert "shards" not in out


def test_membership_is_exact_once_and_disjoint_at_caps(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    for size in (1, 2, 3, len(FILES), len(FILES) + 5):  # at and past the cap
        out = _start(repo, "--shard-size", str(size))
        plan = out["shards"]
        assert plan["shard_size"] == size
        paths = [a["path"] for a in out["areas"]]
        assert plan["file_count"] == len(paths) == len(set(paths))
        shards = plan["shards"]
        assert all(s["count"] <= size for s in shards)
        assert shards[-1]["count"] > 0
        # every shard except the last is exactly full
        assert all(s["count"] == size for s in shards[:-1])
        flat = [p for s in shards for p in s["paths"]]
        assert flat == sorted(paths)  # ordered, exact-once union
        assert len(flat) == len(set(flat))
        assert plan["union"]["count"] == len(flat)
        assert plan["union"]["digest"] == _digest(flat) == plan["universe_digest"]
        assert plan["union"]["truncated"] is False
        for i, s in enumerate(shards):
            assert s["index"] == i
            assert s["digest"] == _digest(s["paths"])
            assert s["shard_id"] == f"{out['sha'][:12]}/{plan['universe_digest'][:12]}/{i:04d}"
        assert plan["coverage"] == {
            "inspected": 3,
            "deferred": 0,
            "omitted": 3,
        }  # .py/.ts inspected; .go/.bin/.md omitted
        assert sum(s["count"] for s in shards) == len(paths)


def test_shards_are_stable_and_deterministic(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    a = _start(repo, "--shard-size", "2")["shards"]
    b = _start(repo, "--shard-size", "2")["shards"]
    assert a == b


def test_coverage_is_explicit_for_omitted_and_budget_sets(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    out = _start(repo, "--shard-size", "2")
    plan = out["shards"]
    inspected = {a["path"] for a in out["areas"] if a["status"] in ("mapped", "limited")}
    omitted = {a["path"] for a in out["areas"] if a["status"] == "boundary"}
    assert plan["coverage"]["inspected"] == len(inspected)  # .py, .ts files read
    assert plan["coverage"]["omitted"] == len(omitted)  # .go (no analyzer), .bin
    assert set(plan["budget_selected"]) == inspected  # nothing deferred without a budget
    assert plan["budget_deferred"] == []
    for s in plan["shards"]:
        assert sum(s["coverage"].values()) == s["count"]
    # the omitted files are never listed as reviewed anywhere
    flat = [p for s in plan["shards"] for p in s["paths"]]
    assert set(flat) == inspected | omitted  # membership covers the whole inventory


def test_budget_deferred_files_are_never_claimed_inspected(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a.py": "def a():\n    pass\n", "b.py": "def b():\n    pass\n", "c.bin": "\x00"})
    out = _start(repo, "--shard-size", "1", "--budget", "1")
    plan = out["shards"]
    deferred = set(out["remaining"])
    assert deferred
    assert set(plan["budget_deferred"]) == deferred
    assert plan["coverage"]["deferred"] == len(deferred)
    assert not (deferred & set(plan["budget_selected"]))
    # per-shard coverage classes agree with the map
    classes = {}
    for s in plan["shards"]:
        for kind, n in s["coverage"].items():
            classes[kind] = classes.get(kind, 0) + n
    assert classes == plan["coverage"]
    # sharding does not change inspection: same areas as without the flag
    plain = _start(repo, "--budget", "1")
    assert plain["areas"] == out["areas"]
    assert plain["edges"] == out["edges"]


def test_dirty_working_tree_and_untracked_files_are_ignored(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    committed = _start(repo, "--shard-size", "2")
    (repo / "app.py").write_text("def dirty():\n    pass\n", encoding="utf-8")
    (repo / "untracked.py").write_text("def new():\n    pass\n", encoding="utf-8")
    assert _start(repo, "--shard-size", "2") == committed


def test_union_listing_truncates_explicitly_beyond_the_limit() -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from lib.review import SHARD_UNION_PATH_LIMIT, review_shards

    areas = [{"path": f"f{i:05}.py", "status": "mapped"} for i in range(SHARD_UNION_PATH_LIMIT + 3)]
    m = {"sha": "a" * 40, "areas": areas, "budget": None, "remaining": []}
    plan = review_shards(m, 10)
    u = plan["union"]
    assert u["truncated"] is True
    assert u["count"] == SHARD_UNION_PATH_LIMIT + 3
    assert len(u["paths"]) == SHARD_UNION_PATH_LIMIT
    assert str(3) in u["truncated_note"]
    # shards themselves are never truncated: the union is still exact-once
    flat = [p for s in plan["shards"] for p in s["paths"]]
    assert u["digest"] == _digest(flat) and u["count"] == len(flat) == len(set(flat))


def test_shard_size_must_be_a_positive_integer(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    for bad in ("0", "-3"):
        proc = subprocess.run(
            [
                sys.executable,
                str(LCB_ENTRYPOINT),
                "--repo",
                str(repo),
                "review",
                "start",
                "--ref",
                "HEAD",
                "--shard-size",
                bad,
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0
        assert "invalid_shard_size" in proc.stdout
        assert "shards" not in proc.stdout


def test_shard_plan_is_replayable_without_rescanning_bodies(tmp_path: Path) -> None:
    # each shard is self-describing: pinned sha + universe digest + index + full path list
    repo = _repo(tmp_path, FILES)
    out = _start(repo, "--shard-size", "3")
    plan = out["shards"]
    s = plan["shards"][1]
    assert s["paths"] and all(isinstance(p, str) for p in s["paths"])
    assert s["shard_id"].startswith(out["sha"][:12] + "/")
    # a downstream consumer can verify one shard against the pinned commit alone
    listing = _git(repo, "ls-tree", "-r", "--name-only", out["sha"]).split()
    assert listing == sorted(p for sh in plan["shards"] for p in sh["paths"])
