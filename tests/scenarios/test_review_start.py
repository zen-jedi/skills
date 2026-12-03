"""Exercise the shipped review command on the Stage A delivery fixture."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, git_run, init_git_repo

QUEUE = Path(__file__).parent / "phase_a" / "queue"


def snapshot(tmp_path):
    repo = init_git_repo(tmp_path / "project", initial_commit=False)
    for source in QUEUE.glob("*.py"):
        shutil.copyfile(source, repo / source.name)
    git_run(repo, "add", "--", "*.py")
    subprocess.run(
        ["git", "commit", "-qm", "Stage A delivery fixture"],
        cwd=repo,
        env=dict(os.environ, GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z"),
        check=True,
    )
    return repo, git_run(repo, "rev-parse", "HEAD").stdout.strip()


def review(repo, ref, *args, code=0):
    result = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "review", "start", "--repo", str(repo), "--ref", ref, *args],
        capture_output=True,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    return result.stdout


def checkout(repo):
    return {
        p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).digest()
        for p in repo.rglob("*")
        if p.is_file() and (".git" not in p.relative_to(repo).parts or p == repo / ".git/index")
    }


def test_queue_snapshot_is_reproducible_and_leaves_dirty_checkout_untouched(tmp_path):
    repo, sha = snapshot(tmp_path)
    before = checkout(repo)
    raw = review(repo, "HEAD")
    assert checkout(repo) == before
    (repo / "worker.py").write_text("raise RuntimeError('new worker')\n")
    git_run(repo, "commit", "-qam", "Change HEAD")
    (repo / "api.py").write_text("staged\n")
    git_run(repo, "add", "api.py")
    (repo / "api.py").write_text("unstaged\n")
    (repo / "extra.py").write_text("untracked\n")
    before = checkout(repo)
    assert review(repo, sha) == raw
    assert checkout(repo) == before
    result = json.loads(raw)
    assert result["sha"] == sha and result["status"] == "inventoried"
    areas = {a["path"]: a for a in result["areas"]}
    assert areas.keys() == {"api.py", "delivery.py", "worker.py"}
    assert areas["worker.py"]["consumers"] == ["api.py", "delivery.py"]
    assert all(area["status"] == "mapped" and area["history_touches"] == 1 for area in areas.values())
    by_kind = {e["kind"] for e in areas["api.py"]["evidence"]}
    assert {"entrypoint", "external_consumers_unknown"} <= by_kind
    edges = result["edges"]
    (handoff,) = [e for e in edges if e["kind"] == "queue_handoff_candidate"]
    assert (handoff["source"], handoff["target"], handoff["caller"], handoff["argument"]) == (
        "api.py::submit",
        "delivery.py::deliver",
        "api.py::replay",
        "queue",
    )
    assert [(e["source"], e["target"], e["line"]) for e in edges if e["kind"] == "dispatches"] == [
        ("delivery.py::deliver", "worker.py::HANDLERS", 8)
    ]
    assert {(e["source"], e["key"], e["target"]) for e in edges if e["kind"] == "registers"} == {
        ("worker.py::HANDLERS", "reads", "worker.py::record_read"),
        ("worker.py::HANDLERS", "stars", "worker.py::record_star"),
    }
    for topic, expected in (("reads", [1, 2]), ("stars", [1, 1])):
        trace = subprocess.check_output([sys.executable, "-B", "api.py", topic, "review-42", "2"], cwd=QUEUE)
        assert json.loads(trace) == expected


def test_map_tracks_changed_routes_and_distinct_queues(tmp_path):
    repo, sha = snapshot(tmp_path)
    api = repo / "api.py"
    api.write_text(api.read_text().replace("deliver(queue,", "deliver(other_queue,"))
    worker = repo / "worker.py"
    worker.write_text(worker.read_text().replace('"stars": record_star', '"favorites": record_star'))
    git_run(repo, "commit", "-qam", "Change queue argument and registry key")
    edges = json.loads(review(repo, "HEAD"))["edges"]
    assert not any(edge["kind"] == "queue_handoff_candidate" for edge in edges)
    assert {edge["key"] for edge in edges if edge["kind"] == "registers"} == {"reads", "favorites"}
    assert json.loads(review(repo, sha))["sha"] == sha


def test_limits_history_order_and_unobserved_boundaries(tmp_path):
    repo, _ = snapshot(tmp_path)
    (repo / "legacy.rs").write_text("fn main() {}")
    (repo / "client.py").write_text("import external_service\n")
    (repo / "bad.py").write_text("def incomplete(")
    (repo / "pyproject.toml").write_text("")
    (repo / "test_client.py").write_text("import client\n")
    (repo / "data.sql").write_text("SELECT 1")
    (repo / "link.py").symlink_to("/outside/project")
    git_run(repo, "add", ".")
    git_run(repo, "commit", "-qm", "Inventory boundaries")
    # Churn alone must not buy a scarce budget: client.py is the most-touched file but has no impact signals.
    for n in range(4):
        (repo / "client.py").write_text(f"import external_service\nVERSION = {n}\n")
        git_run(repo, "commit", "-qam", f"Touch client {n}")
    raw = json.loads(review(repo, "HEAD"))
    areas = {a["path"]: a for a in raw["areas"]}
    assert areas["client.py"]["evidence"][0]["kind"] == "unresolved_import"
    assert areas["client.py"]["consumers"] == ["test_client.py"]
    assert areas["legacy.rs"]["reason"] == "no_source_analyzer"
    assert areas["link.py"]["reason"] == "symlink"
    assert areas["bad.py"]["reason"] == "unparseable_python"
    assert areas["test_client.py"]["roles"] == ["test"]
    assert areas["data.sql"]["roles"] == ["storage"]
    assert areas["pyproject.toml"]["roles"] == ["manifest"]
    partial = json.loads(review(repo, "HEAD", "--budget", "1"))
    assert partial["status"] == "partial" and partial["inspected"] == 1
    assert set(partial["remaining"]) == {a["path"] for a in partial["areas"] if a["reason"] == "budget_exhausted"}
    assert len(partial["remaining"]) == 5 and len(partial["areas"]) == len(areas)
    # Priority comes from the full static pass: impact and linkage first, churn only as a tie-breaker.
    assert areas["client.py"]["history_touches"] == 5
    assert raw["areas"] == sorted(raw["areas"], key=lambda a: (-a["priority"], -a["history_touches"], a["path"]))
    assert [(a["path"], a["priority"]) for a in partial["areas"]] == [(a["path"], a["priority"]) for a in raw["areas"]]
    (read,) = [a["path"] for a in partial["areas"] if a["status"] == "mapped"]
    assert read == raw["areas"][0]["path"] and read in {"api.py", "delivery.py", "worker.py"}
    assert "client.py" in partial["remaining"]
    assert json.loads(review(repo, "missing", code=2))["code"] == "invalid_review_ref"
    assert json.loads(review(repo, "HEAD", "--budget", "-1", code=2))["code"] == "invalid_review_budget"


def test_js_imports_resolve_only_against_snapshot(tmp_path):
    repo = init_git_repo(
        tmp_path / "app",
        files={
            "packages/ui/package.json": "{}",
            "packages/ui/main.ts": '/* header\n */\nimport {run} from "./core.js";\nimport "./future.js";\n',
            "packages/ui/core.ts": "export const run = () => 0;",
        },
    )
    (repo / "packages/ui/future.js").touch()
    result = json.loads(review(repo, "HEAD"))
    assert result["packages"] == ["packages/ui"]
    assert [(e["target"], e["line"]) for e in result["edges"]] == [("packages/ui/core.ts", 3)]
    main = next(a for a in result["areas"] if a["path"].endswith("main.ts"))
    assert main["reason"] == "imports_only"
    assert main["evidence"][0]["detail"] == "./future.js"
