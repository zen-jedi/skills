"""P3.U3: `review start --ref` maps one committed snapshot, reproducibly, without touching the checkout."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import p3_helpers as h


def _map(repo: Path, ref: str, *args: str, rc: int = 0) -> tuple[str, dict[str, Any]]:
    proc = h.lcb_raw(repo, "review", "start", "--ref", ref, *args)
    assert proc.returncode == rc, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    return proc.stdout, json.loads(proc.stdout)


def _areas(out: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {a["path"]: a for a in out["areas"]}


def _commit(repo: Path, message: str) -> str:
    return h.commit_all(repo, message)


def test_one_sha_gives_one_map_whatever_the_checkout_holds(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    before = h.checkout_state(repo)
    raw, first = _map(repo, "HEAD")
    assert h.checkout_state(repo) == before
    assert first["ok"] is True and first["sha"] == sha and first["status"] == "inventoried"
    assert first["schema_version"] == "1.0" and first["remaining"] == [] and first["budget"] is None

    # Move HEAD, stage one version, leave another unstaged, add an untracked file: the map of `sha` is unchanged.
    h.write(repo, "worker.py", "raise RuntimeError('new worker')\n")
    _commit(repo, "change HEAD")
    h.write(repo, "api.py", "staged\n")
    h.git(repo, "add", "api.py")
    h.write(repo, "api.py", "unstaged\n")
    h.write(repo, "extra.py", "import worker\n")
    before = h.checkout_state(repo)
    again, _ = _map(repo, sha)
    assert again == raw, "two runs on one SHA give the same map, byte for byte"
    assert h.checkout_state(repo) == before, "work tree, untracked files and index stay byte-identical"


def test_review_leaves_no_bytecode_even_when_lcb_lives_in_the_reviewed_repo(tmp_path: Path) -> None:
    repo, _ = h.queue_repo(tmp_path)
    shutil.copytree(h.LCB.parent, repo / "tools" / "lcb", ignore=shutil.ignore_patterns("__pycache__"))
    _commit(repo, "vendor lcb")
    status = h.git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all").stdout
    before = h.checkout_state(repo)
    proc = h.lcb_raw(repo, "review", "start", "--ref", "HEAD", lcb_py=repo / "tools" / "lcb" / "lcb.py",
                     bytecode=True)
    assert proc.returncode == 0, proc.stdout[-2000:]
    assert h.git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all").stdout == status
    assert h.checkout_state(repo) == before


def test_the_queue_route_and_both_handlers_are_mapped(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    _, out = _map(repo, sha)
    areas = _areas(out)
    assert set(areas) == {"api.py", "delivery.py", "worker.py"}
    for area in areas.values():
        assert area["status"] == "mapped" and area["reason"] is None and area["history_touches"] == 1
        assert area["blob"] == h.git(repo, "rev-parse", f"{sha}:{area['path']}").stdout.strip()
    assert areas["worker.py"]["consumers"] == ["api.py", "delivery.py"]
    api_kinds = {e["kind"] for e in areas["api.py"]["evidence"]}
    assert {"entrypoint", "external_consumers_unknown", "queue"} <= api_kinds
    defined = {e["detail"] for e in areas["worker.py"]["evidence"] if e["kind"] == "definition"}
    assert {"record_read", "record_star"} <= defined, "the guarded handler is in the map as well"

    edges = out["edges"]
    handoffs = [e for e in edges if e["kind"] == "queue_handoff_candidate"]
    assert [(e["source"], e["target"], e["caller"], e["argument"]) for e in handoffs] == [
        ("api.py::submit", "delivery.py::deliver", "api.py::replay", "queue")
    ]
    assert [(e["source"], e["target"], e["path"], e["line"]) for e in edges if e["kind"] == "dispatches"] == [
        ("delivery.py::deliver", "worker.py::HANDLERS", "delivery.py", 8)
    ]
    assert {(e["source"], e["key"], e["target"]) for e in edges if e["kind"] == "registers"} == {
        ("worker.py::HANDLERS", "reads", "worker.py::record_read"),
        ("worker.py::HANDLERS", "stars", "worker.py::record_star"),
    }
    assert out["edges"] == sorted(out["edges"], key=lambda e: (e["path"], e["line"], e["kind"], e["target"]))


def test_a_scarce_budget_reads_the_critical_chain_before_churn(tmp_path: Path) -> None:
    repo, _ = h.queue_repo(tmp_path)
    for n in range(8):
        h.write(repo, "notes.py", f"VERSION = {n}\n")
        _commit(repo, f"notes {n}")
    _, out = _map(repo, "HEAD")
    order = [a["path"] for a in out["areas"]]
    areas = _areas(out)
    assert areas["notes.py"]["history_touches"] == 8 and areas["worker.py"]["history_touches"] == 1
    assert order.index("worker.py") < order.index("notes.py"), order
    assert out["areas"] == sorted(out["areas"], key=lambda a: (-a["priority"], -a["history_touches"], a["path"]))

    # Impact and linkage decide what a scarce budget reads; churn only breaks ties.
    _, limited = _map(repo, "HEAD", "--budget", "3")
    assert limited["status"] == "partial" and limited["inspected"] == 3 and limited["budget"] == 3
    mapped = sorted(a["path"] for a in limited["areas"] if a["status"] == "mapped")
    assert mapped == ["api.py", "delivery.py", "worker.py"], "the API -> queue -> worker chain is read first"
    assert limited["remaining"] == ["notes.py"]
    assert _areas(limited)["notes.py"]["status"] == "deferred"
    assert _areas(limited)["notes.py"]["reason"] == "budget_exhausted"
    assert set(_areas(limited)) == set(areas), "the inventory still names every tracked path"
    assert not any(e["path"] in limited["remaining"] for e in limited["edges"])

    _, one = _map(repo, "HEAD", "--budget", "1")
    assert [a["path"] for a in one["areas"] if a["status"] == "mapped"] == [order[0]]
    assert order[0] in {"api.py", "delivery.py", "worker.py"}
    assert sorted(one["remaining"]) == sorted(p for p in order[1:] if p.endswith(".py"))


def test_the_map_follows_the_source_not_a_known_answer(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    api = (repo / "api.py").read_text(encoding="utf-8")
    h.write(repo, "api.py", api.replace("deliver(queue,", "deliver(other_queue,").replace(
        "    queue = []\n", "    queue = []\n    other_queue = []\n"))
    worker = (repo / "worker.py").read_text(encoding="utf-8")
    h.write(repo, "worker.py", worker.replace('"stars": record_star', '"favorites": record_star'))
    _commit(repo, "hand delivery another queue and rename a registry key")
    _, changed = _map(repo, "HEAD")
    assert not [e for e in changed["edges"] if e["kind"] == "queue_handoff_candidate"], "a different queue: no link"
    assert {e["key"] for e in changed["edges"] if e["kind"] == "registers"} == {"reads", "favorites"}
    _, original = _map(repo, sha)
    assert len([e for e in original["edges"] if e["kind"] == "queue_handoff_candidate"]) == 1
    assert {e["key"] for e in original["edges"] if e["kind"] == "registers"} == {"reads", "stars"}


def test_limits_of_the_survey_are_visible(tmp_path: Path) -> None:
    repo, _ = h.queue_repo(tmp_path)
    h.write(repo, "legacy.rs", "fn main() {}\n")
    h.write(repo, "client.py", "import external_service\n")
    h.write(repo, "bad.py", "def incomplete(\n")
    h.write(repo, "pyproject.toml", "")
    h.write(repo, "test_client.py", "import client\n")
    h.write(repo, "data.sql", "select 1;\n")
    os.symlink("/outside/project", repo / "link.py")
    _commit(repo, "boundaries")
    _, out = _map(repo, "HEAD")
    areas = _areas(out)
    assert (areas["legacy.rs"]["status"], areas["legacy.rs"]["reason"]) == ("boundary", "no_source_analyzer")
    assert (areas["link.py"]["status"], areas["link.py"]["reason"]) == ("boundary", "symlink")
    assert (areas["bad.py"]["status"], areas["bad.py"]["reason"]) == ("boundary", "unparseable_python")
    unresolved = [e for e in areas["client.py"]["evidence"] if e["kind"] == "unresolved_import"]
    assert [e["detail"] for e in unresolved] == ["external_service"], "an unknown external client is named"
    assert areas["client.py"]["consumers"] == ["test_client.py"]
    assert areas["test_client.py"]["roles"] == ["test"]
    assert areas["data.sql"]["roles"] == ["storage"]
    assert areas["pyproject.toml"]["roles"] == ["manifest"]


def test_js_imports_resolve_against_the_snapshot_only(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, extra_files={
        "packages/ui/package.json": "{}",
        "packages/ui/main.ts": '/* header\n */\nimport {run} from "./core.js";\nimport "./future.js";\n',
        "packages/ui/core.ts": "export const run = () => 0;\n",
    })
    h.write(repo, "packages/ui/future.js", "")  # untracked: not part of the snapshot
    _, out = _map(repo, "HEAD")
    assert "packages/ui" in out["packages"]
    ui = [(e["kind"], e["target"], e["line"]) for e in out["edges"] if e["path"] == "packages/ui/main.ts"]
    assert ui == [("imports", "packages/ui/core.ts", 3)]
    main = _areas(out)["packages/ui/main.ts"]
    assert (main["status"], main["reason"]) == ("limited", "imports_only")
    assert [e["detail"] for e in main["evidence"] if e["kind"] == "unresolved_import"] == ["./future.js"]


def test_bad_arguments(tmp_path: Path) -> None:
    repo, _ = h.queue_repo(tmp_path)
    assert _map(repo, "no-such-ref", rc=2)[1]["code"] == "invalid_review_ref"
    assert _map(repo, "HEAD", "--budget", "-1", rc=2)[1]["code"] == "invalid_review_budget"


# What lcb reads from git is what the SHA names (phase 0-2 rules).


def test_a_replace_ref_does_not_change_the_map(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    raw, _ = _map(repo, sha)
    worker = h.git(repo, "rev-parse", f"{sha}:worker.py").stdout.strip()
    # Two extra lines shift every line number in worker.py, so any read of the replacement shows in the map.
    patched = "import json\n\n" + (repo / "worker.py").read_text(encoding="utf-8")
    fake = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=patched,
                          capture_output=True, text=True, check=True).stdout.strip()
    h.git(repo, "replace", worker, fake)
    assert _map(repo, sha)[0] == raw


def test_a_planted_shallow_file_is_refused(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    (repo / ".git" / "shallow").write_text(sha + "\n", encoding="utf-8")
    proc = h.lcb_raw(repo, "review", "start", "--ref", "HEAD")
    assert proc.returncode == 3 and json.loads(proc.stdout)["code"] == "unexpected_shallow"
