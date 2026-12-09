import json
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import jsonschema
import pytest
from test_review_start import checkout, snapshot

from conftest import LCB_ENTRYPOINT, REPO_ROOT, git_run

FIXTURE = Path(__file__).parent / "phase_d"
SCHEMA = json.loads((REPO_ROOT / "schemas/review_finding.schema.json").read_text())


def cli(repo, *args, rc=0):
    p = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), *map(str, args)], capture_output=True, timeout=45
    )
    assert p.returncode == rc, (p.stdout, p.stderr)
    return json.loads(p.stdout)


def check(repo, dest, contract=FIXTURE / "queue_contract.json", reviewer=FIXTURE / "queue_reviewer.py", *extra, rc=0):
    r = cli(
        repo,
        "review",
        "check",
        "--ref",
        "HEAD",
        "--contract",
        contract,
        "--reviewer",
        reviewer,
        "--output",
        dest,
        *extra,
        rc=rc,
    )
    assert r == json.loads((dest / "report.json").read_text())
    for finding in r["findings"]:
        jsonschema.validate(finding, SCHEMA)
    return r


@pytest.fixture
def sandbox():
    bwrap = shutil.which("bwrap")
    if (
        not bwrap
        or subprocess.run([bwrap, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True).returncode
    ):
        pytest.skip("This host cannot create a bubblewrap namespace")


def change_contract(dest, sha, mutate=lambda cases: None):
    data = json.loads((FIXTURE / "queue_contract.json").read_text())
    data["sha"] = sha
    mutate(data["cases"])
    dest.write_text(json.dumps(data))
    return dest


def test_independent_delivery_check_and_saved_failure(tmp_path, sandbox):
    repo, sha = snapshot(tmp_path)
    # The checked-out sources and the staged version deliberately disagree with the snapshot.
    (repo / "worker.py").write_text("raise RuntimeError('wrong tree')")
    git_run(repo, "add", "worker.py")
    (repo / "worker.py").write_text("dirty")
    before = checkout(repo)
    bundle = cli(repo, "goldfish", "pack", "--ref", sha)
    dest = tmp_path / "report"
    result = check(repo, dest, change_contract(tmp_path / "input.json", sha))
    assert result["sha"] == sha and result["status"] == "complete"
    assert bundle == json.loads((dest / "snapshot.json").read_text())
    reads, stars = [f["cases"][0] for f in result["findings"]]
    assert (reads["status"], reads["evidence"]["output"]) == ("defect", [1, 2])
    assert (stars["status"], stars["evidence"]["output"]) == ("guarded", [1, 1])
    for case, anchor in ((reads, 10), (stars, 14)):
        assert [(c["path"], c["line"]) for c in case["support"][0]["citations"]] == [
            ("api.py", 11),
            ("delivery.py", 8),
            ("worker.py", anchor),
        ]
    assert "output" not in json.loads((dest / "reviewer.json").read_text())["output"]["proposals"][0]
    replay = list(reads["evidence"]["replay"])
    replay[replay.index("contract.json")] = dest / "contract.json"
    assert cli(repo, *replay, rc=3)["evidence"]["output"] == [1, 2]
    assert checkout(repo) == before


def test_reversed_guards_flip_verdicts(tmp_path, sandbox):
    repo, _ = snapshot(tmp_path)
    worker = repo / "worker.py"
    text = worker.read_text().replace(
        "    if event_id in state.star_ids:",
        '    state.counts["stars"] += 1\n\n\ndef unused(state, event_id):\n    if event_id in state.star_ids:',
    )
    text = text.replace(
        '    state.counts["reads"] += 1',
        '    if event_id in state.star_ids:\n        return\n    state.star_ids.add(event_id)\n    state.counts["reads"] += 1',
    )
    worker.write_text(text)
    git_run(repo, "commit", "-qam", "Move duplicate guard")
    contract = change_contract(tmp_path / "input.json", git_run(repo, "rev-parse", "HEAD").stdout.strip())
    result = check(repo, tmp_path / "result", contract)
    assert [(f["status"], f["cases"][0]["evidence"]["output"]) for f in result["findings"]] == [
        ("guarded", [1, 1]),
        ("defect", [1, 2]),
    ]


def test_unavailable_or_stale_leaves_hypotheses(tmp_path):
    repo, sha = snapshot(tmp_path)
    path = change_contract(tmp_path / "input.json", sha)
    missing = check(repo, tmp_path / "unavailable", path, tmp_path / "missing", rc=3)
    assert "reviewer_unavailable" in missing["problems"]
    change_contract(path, "0" * 40)
    stale = check(repo, tmp_path / "stale", path, rc=3)
    assert "stale_contract" in stale["problems"]
    assert all(f["status"] == "hypothesis" for f in stale["findings"])


def test_timeout_missing_evidence_and_immutable_source(tmp_path, sandbox):
    repo, sha = snapshot(tmp_path)
    contract = change_contract(tmp_path / "input.json", sha)
    reviewer = tmp_path / "observer.py"
    reviewer.write_text("import time; time.sleep(5)")
    slow = check(repo, tmp_path / "slow", contract, reviewer, "--timeout", "0.5", rc=3)
    assert "timeout" in slow["problems"]
    reviewer.write_text("from pathlib import Path\nPath('worker.py').write_text('changed')\n")
    denied = check(repo, tmp_path / "denied", contract, reviewer, rc=3)
    assert "process_failed" in denied["problems"]
    assert "Read-only file system" in (tmp_path / "denied/reviewer.json").read_text()
    reviewer.write_text(
        'import json,sys\nr=json.load(sys.stdin);print(json.dumps({"sha":r["snapshot"]["sha"],"proposals":[{"case":"reads","citations":["worker.py:900"]}]}))'
    )
    empty = check(repo, tmp_path / "empty", contract, reviewer, rc=3)
    assert all(not f["cases"][0]["support"] for f in empty["findings"])


def test_architecture_requires_observed_dependency_and_combines_duplicates(tmp_path, sandbox):
    repo, sha = snapshot(tmp_path)
    edge = dict(kind="imports", source="delivery.py", target="worker.py")

    def architecture(cases):
        for case in cases:
            for key in ("argv", "expected", "counterexample", "entry"):
                del case[key]
            case.update(
                component="worker.py",
                contract="Delivery must depend only on the handler interface",
                cause="Direct import of concrete worker",
                claim="Delivery imports worker",
                forbid_edge=edge,
            )

    contract = change_contract(tmp_path / "input.json", sha, architecture)
    reviewer = tmp_path / "observer.py"
    reviewer.write_text(
        'import json,sys\nr=json.load(sys.stdin)\ne=next(e for e in r["snapshot"]["edges"] if e["kind"]=="imports" and e["source"]=="delivery.py")\nprint(json.dumps({"sha":r["snapshot"]["sha"],"proposals":[{"case":c["id"],"trace":[e],"citations":["delivery.py:3","worker.py:20"]} for c in r["cases"]]}))'
    )
    r = check(repo, tmp_path / "arch", contract, reviewer)
    (finding,) = r["findings"]
    assert len(finding["cases"]) == 2 and finding["status"] == "defect"
    proof = finding["cases"][0]["evidence"]
    assert proof["rule"] == finding["contract"] and proof["dependency"]["source"] == "delivery.py"


def test_report_on_statically_decided_cases_is_not_clean_room_replayed(tmp_path, sandbox):
    """A `forbid_edge` verdict comes from the snapshot's edge trace, not from a probe run in the namespace,
    so `review report` must not label it `clean_room_replayed` even when every case is proven."""
    repo, sha = snapshot(tmp_path)
    edge = dict(kind="imports", source="delivery.py", target="worker.py")

    def architecture(cases):
        for case in cases:
            for key in ("argv", "expected", "counterexample", "entry"):
                del case[key]
            case.update(
                component="worker.py",
                contract="Delivery must depend only on the handler interface",
                cause="Direct import of concrete worker",
                claim="Delivery imports worker",
                forbid_edge=edge,
            )

    contract = change_contract(tmp_path / "input.json", sha, architecture)
    reviewer = tmp_path / "observer.py"
    reviewer.write_text(
        'import json,sys\nr=json.load(sys.stdin)\ne=next(e for e in r["snapshot"]["edges"] if e["kind"]=="imports" and e["source"]=="delivery.py")\nprint(json.dumps({"sha":r["snapshot"]["sha"],"proposals":[{"case":c["id"],"trace":[e],"citations":["delivery.py:3","worker.py:20"]} for c in r["cases"]]}))'
    )
    out = cli(repo, "review", "report", "--ref", sha, "--contract", contract, "--reviewer", reviewer)
    assert out["status"] == "accepted" and out["problems"] == []
    assert {k: r["outcome"] for k, r in out["results"].items()} == {"reads": "defect", "stars": "defect"}
    assert out["epistemic_level"] == "source_inspected_only"


def test_unrecognized_output_and_failed_probe_are_inconclusive(tmp_path, sandbox):
    repo, sha = snapshot(tmp_path)

    def commands(cases):
        cases[0]["argv"] = ["python3", "-c", "print('[0, 0]')"]
        cases[1]["argv"] = ["python3", "-c", "print('[1, 1]'); raise SystemExit(1)"]

    contract = change_contract(tmp_path / "unexpected.json", sha, commands)
    result = check(repo, tmp_path / "partial", contract, rc=3)
    assert [f["status"] for f in result["findings"]] == ["hypothesis", "hypothesis"]
    assert result["findings"][0]["cases"][0]["evidence"]["output"] == [0, 0]
    assert result["findings"][1]["cases"][0]["evidence"]["error"] == "process_failed"


def test_named_symbol_must_be_located_for_support(tmp_path):
    from lib.findings import _support

    (tmp_path / "notes.md").write_text("# Notes\nbody\n")
    (tmp_path / "mod.py").write_text("def present():\n    return 1\n")
    files = {"notes.md", "mod.py"}
    for component, citation in (("notes.md::section", "notes.md:2"), ("mod.py::absent", "mod.py:2")):
        case = {"component": component}
        assert _support({"citations": [citation]}, case, tmp_path, files, defaultdict(list)) is None, component
    supported = _support({"citations": ["mod.py:2"]}, {"component": "mod.py::present"}, tmp_path, files, {})
    assert supported == {"citations": [{"path": "mod.py", "line": 2, "text": "    return 1"}], "trace": []}


@pytest.mark.parametrize(
    "change",
    [
        {"component": "worker.py::"},
        {"component": "::record_read"},
        {"component": "worker.py::record_read::inner"},
        {"entry": ""},
        {"entry": 7},
    ],
)
def test_component_and_entry_shapes_are_validated(tmp_path, change):
    repo, sha = snapshot(tmp_path)
    contract = change_contract(tmp_path / "input.json", sha, lambda cases: cases[0].update(change))
    dest = tmp_path / "out"
    refused = cli(
        repo,
        "review",
        "check",
        "--ref",
        "HEAD",
        "--contract",
        contract,
        "--reviewer",
        FIXTURE / "queue_reviewer.py",
        "--output",
        dest,
        rc=2,
    )
    assert refused["code"] == "invalid_review_contract" and not dest.exists()


def test_dangling_symlink_output_counts_as_existing(tmp_path):
    repo, sha = snapshot(tmp_path)
    contract = change_contract(tmp_path / "input.json", sha)
    target = tmp_path / "elsewhere"
    link = tmp_path / "out"
    link.symlink_to(target)
    refused = cli(
        repo,
        "review",
        "check",
        "--ref",
        "HEAD",
        "--contract",
        contract,
        "--reviewer",
        FIXTURE / "queue_reviewer.py",
        "--output",
        link,
        rc=2,
    )
    assert refused["code"] == "invalid_review_options"
    assert link.is_symlink() and not os.path.exists(target)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["input.json", "out", "project"]
    # Inside the checkout through a symlinked parent is still refused.
    (tmp_path / "alias").symlink_to(repo)
    inside = cli(
        repo,
        "review",
        "check",
        "--ref",
        "HEAD",
        "--contract",
        contract,
        "--reviewer",
        FIXTURE / "queue_reviewer.py",
        "--output",
        tmp_path / "alias/evidence",
        rc=2,
    )
    assert inside["code"] == "invalid_review_options" and not (repo / "evidence").exists()


def test_in_copy_links_accepted_under_symlinked_temp_dir(tmp_path):
    from lib.findings import _copy_snapshot

    repo, _ = snapshot(tmp_path)
    (repo / "alias.py").symlink_to("worker.py")
    git_run(repo, "add", "alias.py")
    git_run(repo, "commit", "-qm", "Link")
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "tmp-link").symlink_to(real)
    dest = tmp_path / "tmp-link" / "copy"
    dest.mkdir()
    assert _copy_snapshot(repo, sha, dest) is None
    assert (dest / "alias.py").read_bytes() == (repo / "worker.py").read_bytes()


def test_output_dot_dot_follows_the_symlink_like_the_kernel(tmp_path):
    repo, sha = snapshot(tmp_path)
    contract = change_contract(tmp_path / "input.json", "0" * 40)
    (tmp_path / "real" / "target").mkdir(parents=True)
    (tmp_path / "links").mkdir()
    (tmp_path / "links" / "link").symlink_to(tmp_path / "real" / "target")
    given = tmp_path / "links" / "link" / ".." / "out"
    stale = check(repo, given, contract, rc=3)
    assert "stale_contract" in stale["problems"]
    assert (tmp_path / "real" / "out" / "report.json").is_file()
    assert not (tmp_path / "links" / "out").exists() and not (tmp_path / "out").exists()
    # The existence check looks at the kernel path too: the partial result there is neither reused nor replaced.
    again = cli(
        repo,
        "review",
        "check",
        "--ref",
        "HEAD",
        "--contract",
        contract,
        "--reviewer",
        FIXTURE / "queue_reviewer.py",
        "--output",
        given,
        rc=2,
    )
    assert again["code"] == "invalid_review_options" and not (tmp_path / "out").exists()
    assert json.loads((tmp_path / "real" / "out" / "report.json").read_text()) == stale


@pytest.mark.parametrize("output", ["loop", "loop/out"])
def test_symlink_loop_output_is_refused(tmp_path, output):
    repo, sha = snapshot(tmp_path)
    contract = change_contract(tmp_path / "input.json", sha)
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    refused = cli(
        repo,
        "review",
        "check",
        "--ref",
        "HEAD",
        "--contract",
        contract,
        "--reviewer",
        FIXTURE / "queue_reviewer.py",
        "--output",
        tmp_path / output,
        rc=2,
    )
    assert refused["code"] == "invalid_review_options"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["input.json", "loop", "project"]
    assert (tmp_path / "loop").readlink() == tmp_path / "loop"
