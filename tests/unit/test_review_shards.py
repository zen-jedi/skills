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

from conftest import LCB_ENTRYPOINT, REPO_ROOT, SCRIPTS_DIR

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


def test_map_consumers_work_without_review_cli(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    # Block the CLI in a fresh interpreter, including the deferred import in goldfish pack.
    pack = """
import sys
from argparse import Namespace

sys.modules["lib.review"] = None
from lib import discovery, findings, goldfish, review_packet

raise SystemExit(goldfish._handle_goldfish_pack(Namespace(repo=sys.argv[1], ref="HEAD", pretty=False)))
"""
    result = subprocess.check_output([sys.executable, "-c", pack, str(repo)], cwd=SCRIPTS_DIR)
    assert json.loads(result) == _start(repo)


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


def _start_raw(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "review", "start", "--ref", "HEAD", *args],
        capture_output=True,
        text=True,
    )


def test_shard_selection_reads_only_the_selected_shard(tmp_path: Path) -> None:
    # real selected files: every inspected area is a member of the selected shard, and the
    # instrumented read list proves only that shard's blobs were fetched.
    files = {f"src/file{i:02}.py": f"def f{i}():\n    pass\n" for i in range(12)}
    repo = _repo(tmp_path, files)
    out = _start(repo, "--shard-size", "4", "--shard", "2")
    plan = out["shards"]
    selected = plan["shards"][2]
    assert plan["selected"]["shard_id"] == selected["shard_id"]
    assert plan["selected"]["index"] == 2
    assert plan["selected"]["paths"] == selected["paths"]
    sel = set(selected["paths"])
    inspected = {a["path"] for a in out["areas"] if a["status"] in ("mapped", "limited")}
    assert inspected == sel  # exactly the selected shard's analysable files
    assert set(out["blob_reads"]) == inspected  # bounded: no blob outside the shard was read
    excluded = {a["path"] for a in out["areas"] if a.get("reason") == "shard_selection"}
    assert excluded == set().union(*(set(s["paths"]) for s in plan["shards"])) - sel
    assert not (excluded & sel)  # disjoint
    # cross-shard edges stay unknown: no evidence or consumers fabricated for deferred files
    for a in out["areas"]:
        if a["path"] in excluded:
            assert a["evidence"] == [] and a["consumers"] == []


def test_shard_selection_by_stable_id_and_plan_stability(tmp_path: Path) -> None:
    files = {f"src/file{i:02}.py": f"def f{i}():\n    pass\n" for i in range(8)}
    repo = _repo(tmp_path, files)
    plan = _start(repo, "--shard-size", "3")["shards"]
    shard_id = plan["shards"][1]["shard_id"]
    by_id = _start(repo, "--shard-size", "3", "--shard", shard_id)
    assert by_id["shards"]["selected"]["shard_id"] == shard_id
    # plan identity (sha, universe digest, membership, ids/digests) is stable across runs;
    # coverage classes legitimately reflect this run's inspection, so they are compared
    # through the selection invariants instead (below and in the read-bounds test).
    def identity(p):
        return dict(
            sha=p["sha"],
            shard_size=p["shard_size"],
            file_count=p["file_count"],
            universe_digest=p["universe_digest"],
            shard_count=p["shard_count"],
            union=p["union"],
            shards=[
                {k: s[k] for k in ("shard_id", "index", "count", "digest", "paths")}
                for s in p["shards"]
            ],
        )

    assert identity(by_id["shards"]) == identity(plan)
    # a second selection run is byte-stable
    assert _start(repo, "--shard-size", "3", "--shard", "1") == _start(repo, "--shard-size", "3", "--shard", "1")


def test_shard_selection_rejects_bad_ids_explicitly(tmp_path: Path) -> None:
    repo = _repo(tmp_path, FILES)
    proc = _start_raw(repo, "--shard-size", "2", "--shard", "99")
    assert proc.returncode != 0
    assert "invalid_shard" in proc.stdout
    assert "No shard 99" in json.loads(proc.stdout)["error"]
    proc = _start_raw(repo, "--shard-size", "2", "--shard", "not-an-id")
    assert proc.returncode != 0
    assert "invalid_shard" in proc.stdout
    proc = _start_raw(repo, "--shard", "1")  # selector without a plan
    assert proc.returncode != 0
    assert "invalid_shard" in proc.stdout


def test_shard_selection_supports_empty_shard_and_budget(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a.py": "def a():\n    pass\n"})  # one file, one shard
    out = _start(repo, "--shard-size", "5", "--shard", "0")
    assert out["shards"]["selected"]["paths"] == ["a.py"]
    assert out["blob_reads"] == ["a.py"]
    (tmp_path / "e").mkdir()
    empty = _repo(tmp_path / "e", {"notes.md": "# nothing analysable\n"})
    out = _start(empty, "--shard-size", "5", "--shard", "0")
    # the single shard exists and is selectable, but holds no analysable file: zero reads
    assert out["shards"]["selected"]["paths"] == ["notes.md"]
    assert out["blob_reads"] == []
    # budget interacts: caps inspected areas within the shard; as in the default mode the
    # static pass still reads the shard's analysable blobs, and never reads outside it
    (tmp_path / "m").mkdir()
    multi = _repo(tmp_path / "m", {f"src/f{i:02}.py": f"def f{i}():\n    pass\n" for i in range(6)})
    out = _start(multi, "--shard-size", "3", "--shard", "0", "--budget", "2")
    sel = set(out["shards"]["selected"]["paths"])
    assert set(out["blob_reads"]) <= sel  # bounded to the selected shard
    assert out["inspected"] == 2 and set(out["remaining"]) <= sel
    assert set(out["shards"]["budget_deferred"]) == set(out["remaining"])
    plain_budget = _start(multi, "--budget", "2")
    assert plain_budget["inspected"] == out["inspected"]  # budget behaviour unchanged
    poly = _start(multi, "--shard-size", "3", "--shard", "1", "--polyglot")
    assert set(poly["blob_reads"]) == set(poly["shards"]["selected"]["paths"])


def test_shard_selection_ignores_dirty_tree_and_untracked_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"a.py": "def a():\n    pass\n", "b.py": "def b():\n    pass\n"})
    committed = _start(repo, "--shard-size", "1", "--shard", "0")
    (repo / "a.py").write_text("def dirty():\n    pass\n", encoding="utf-8")
    (repo / "untracked.py").write_text("def new():\n    pass\n", encoding="utf-8")
    assert _start(repo, "--shard-size", "1", "--shard", "0") == committed


def test_shard_selection_with_polyglot_and_budget_bounds_reads_to_their_intersection(tmp_path: Path) -> None:
    # The intersection of all three scopes: the shard bounds which paths are candidates,
    # the polyglot budget bounds how many of the shard's polyglot blobs are read, and no
    # read may escape either bound. Unselected shard files keep the honest
    # polyglot_unbudgeted boundary; other shards' files stay shard_selection deferred
    # with no evidence, never mislabelled as unbudgeted.
    files = {
        "f0.go": "package m0\n\nfunc F0() int { return 0 }\n",
        "f1.go": "package m1\n\nfunc caller() int { return F1() }\nfunc F1() int { return 1 }\n",
        "f2.go": "package m2\n\nfunc F2() int { return 2 }\n",
        "f3.go": "package m3\n\nfunc F3() int { return 3 }\n",
        "e.py": "def run():\n    pass\n",
    }
    repo = _repo(tmp_path, files)
    out = _start(repo, "--shard-size", "2", "--shard", "1", "--polyglot", "--budget", "1")
    selected = set(out["shards"]["selected"]["paths"])
    assert selected == {"f1.go", "f2.go"}
    # exactly one blob read TOTAL across languages (the selected-shard budget), and
    # it stays inside the selected shard
    assert out["blob_reads"] == ["f1.go"]
    assert out["blob_reads"] == sorted(p for p in out["blob_reads"] if p in selected)
    # f2.go was skipped by the total budget, not by a polyglot-only scope: it is
    # deferred unread (bounded-incomplete) rather than mislabelled polyglot-unbudgeted
    assert out["polyglot_pending"] == []
    unbudgeted = next(a for a in out["areas"] if a["path"] == "f2.go")
    assert unbudgeted["status"] == "deferred" and unbudgeted["reason"] == "budget_exhausted"
    assert unbudgeted["evidence"] == []
    # every other-shard file is shard_selection deferred with no evidence or consumers
    excluded = {a["path"] for a in out["areas"] if a.get("reason") == "shard_selection"}
    assert excluded == {"f0.go", "f3.go", "e.py"}
    by_path = {a["path"]: a for a in out["areas"]}
    for path in excluded:
        assert by_path[path]["evidence"] == [] and by_path[path]["consumers"] == []
    # no edge or evidence survives for any path outside the selected shard
    assert all(edge["path"] in selected for edge in out["edges"])
    assert ("f1.go", 3, "f1.go::F1") in {(e["path"], e["line"], e["target"]) for e in out["edges"]}


# --- selected-shard total read budget: actual tracked source blob reads, all languages ---


def test_selected_shard_budget_caps_total_reads_across_languages(tmp_path: Path) -> None:
    # Positive regression: `--budget B` in the selected-shard mode grants at most B
    # actual tracked *source* blob reads TOTAL across languages, Python included.
    # Before the fix the static pass read every analysable file of the shard
    # (50 reads for budget 17 on the frozen 500-file fixture) and the tree listing
    # itself opened every tracked blob through `ls-tree -l`.
    files = {f"s/f{i:02}.py": f"def f{i}():\n    pass\n" for i in range(10)}
    files["s/a.go"] = "package s\n\nfunc G() int { return 1 }\n"
    repo = _repo(tmp_path, files)
    for budget in (0, 1, 3, 11):
        out = _start(repo, "--shard-size", "11", "--shard", "0", "--polyglot", "--budget", str(budget))
        sel = set(out["shards"]["selected"]["paths"])
        reads = set(out["blob_reads"])
        assert len(reads) == min(budget, len(sel)), (budget, out["blob_reads"])
        assert reads <= sel  # no duplicate reads, none outside the shard
        assert out["inspected"] == len(reads)
        # omitted files are disclosed as deferred, never claimed inspected
        deferred = {a["path"] for a in out["areas"] if a.get("reason") == "budget_exhausted"}
        assert deferred == sel - reads  # every non-read shard analysable file disclosed
        assert set(out["shards"]["budget_selected"]) == reads
        assert set(out["shards"]["budget_deferred"]) == deferred


def test_selected_shard_budget_selection_basis_is_disclosed_and_deterministic(tmp_path: Path) -> None:
    # The pre-read selection is metadata-only and deterministic: the path-sorted
    # prefix of the shard's analysable files (the basis `budget_selected` discloses).
    files = {f"s/f{i:02}.py": f"def f{i}():\n    pass\n" for i in range(5)}
    repo = _repo(tmp_path, files)
    a = _start(repo, "--shard-size", "5", "--shard", "0", "--budget", "2")
    b = _start(repo, "--shard-size", "5", "--shard", "0", "--budget", "2")
    assert a == b
    assert a["shards"]["budget_selected"] == ["s/f00.py", "s/f01.py"]  # path-sorted prefix
    assert a["shards"]["budget_deferred"] == ["s/f02.py", "s/f03.py", "s/f04.py"]
    for area in a["areas"]:
        if area["path"] in a["shards"]["budget_deferred"]:
            assert area["status"] == "deferred" and area["evidence"] == []
    # without a budget the whole shard is still read (selection only applies to budgets)
    full = _start(repo, "--shard-size", "5", "--shard", "0")
    assert set(full["blob_reads"]) == {"s/f00.py", "s/f01.py", "s/f02.py", "s/f03.py", "s/f04.py"}
    assert full["inspected"] == 5 and full["remaining"] == []


def test_selected_shard_budget_never_reads_unselected_bodies(tmp_path: Path) -> None:
    # Negative regression: with a Python-heavy shard and budget 1, exactly one source
    # blob body is read; no unselected shard file, no other-shard file and no
    # non-analysable file is ever fetched (the map's blob_reads is the counted
    # instrument, cross-checkable externally against git object opens).
    files = {f"s/f{i:02}.py": f"def f{i}():\n    pass\n" for i in range(6)}
    files["other/g.py"] = "package other\n\nfunc H() int { return 2 }\n"
    repo = _repo(tmp_path, files)
    out = _start(repo, "--shard-size", "5", "--shard", "1", "--polyglot", "--budget", "1")
    # path-sorted inventory: [other/g.py, s/f00..f05.py]; shard 1 = s/f04.py, s/f05.py
    sel = set(out["shards"]["selected"]["paths"])
    assert sel == {"s/f04.py", "s/f05.py"}
    assert out["blob_reads"] == ["s/f04.py"]  # one read total, a Python file
    assert out["inspected"] == 1
    assert out["remaining"] == ["s/f05.py"]  # disclosed bounded-incomplete omission
    excluded = {a["path"] for a in out["areas"] if a.get("reason") == "shard_selection"}
    assert excluded == {"other/g.py", "s/f00.py", "s/f01.py", "s/f02.py", "s/f03.py"}
    # nothing read outside the counted instrument: every deferred area has no evidence
    for area in out["areas"]:
        if area["path"] != "s/f01.py" and area["status"] == "deferred":
            assert area["evidence"] == []
