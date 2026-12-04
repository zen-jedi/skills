"""P5.U2: the tests of 0be12d3:tests/scenarios/test_review_discover.py and test_review_report.py."""

import json
import os
import shutil
import subprocess
import sys

import jsonschema
import pytest
from p5_helpers import FIXTURE, LCB_ENTRYPOINT, REPO_ROOT, checkout, git_run, init_git_repo

# From test_review_discover.py.
DOC = '''from warehouse.quantity import shipping

def quote(value):
    """Public invoice amount.

    >>> quote(9)
    10
    """
    return shipping(value)

def free():
    """Free tier.

    >>> free()
    0
    """
    return shipping(0)
'''


def discover(repo, ref, *args, rc=0):
    proc = subprocess.run(
        [sys.executable, "-B", LCB_ENTRYPOINT, "--repo", repo, "review", "discover", "--ref", ref, *map(str, args)],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == rc, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def test_blind_discovery_and_cache_invalidation(tmp_path):
    repo = init_git_repo(
        tmp_path / "stand",
        files={
            "sale/__init__.py": "",
            "sale/api.py": DOC,
            "warehouse/__init__.py": "",
            "warehouse/quantity.py": "def shipping(value):\n    return value\n",
            "ops/job.rs": "fn main() {}",
        },
    )
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    cache = ["--cache-dir", tmp_path / "cache"]
    before = checkout(repo)
    no_budget = discover(repo, base, "--budget", "0", *cache)
    assert no_budget["selected"] == [] and no_budget["findings"] == []
    assert {g["reason"] for g in no_budget["gaps"]} >= {"no_source_analyzer", "budget_exhausted"}
    assert discover(repo, base, "--cache-dir", repo / "cache", rc=2)["code"] == "invalid_cache_dir"
    assert checkout(repo) == before
    if (
        not shutil.which("bwrap")
        or subprocess.run(
            ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True
        ).returncode
    ):
        out = discover(repo, base, *cache)
        assert not out["findings"] and "isolation_unavailable" in {g["reason"] for g in out["gaps"]}
        pytest.skip("positive cross-package replay requires working namespaces")
    (repo / "warehouse/quantity.py").write_text("def shipping(value):\n    return value + bool(value)\n")
    before = checkout(repo)
    out = discover(repo, base, *cache)
    assert checkout(repo) == before
    assert [(f["expression"], f["status"], f["observed"]) for f in out["findings"]] == [
        ("free()", "guarded", "0"),
        ("quote(9)", "defect", "9"),
    ]
    assert all(f["edges"][0][::2] == ["sale/api.py", "warehouse/quantity.py"] for f in out["findings"])
    assert not out["inventory"]["parsed"]
    assert discover(repo, base, *cache) == out
    git_run(repo, "commit", "-qam", "Align shipping with documented invoice")
    fixed = discover(repo, "HEAD", *cache)
    assert fixed["inventory"]["parsed"] == ["warehouse/quantity.py"]
    assert fixed["replayed_dependencies"] == ["sale/api.py", "warehouse/quantity.py"]
    assert [f["status"] for f in fixed["findings"]] == ["guarded", "guarded"]
    assert fixed["sha"] != base
    assert discover(repo, base, *cache) == out


def test_public_api_keeps_replayed_local_mismatch_and_control(tmp_path):
    repo = init_git_repo(
        tmp_path / "one",
        files={
            "rates.py": '''def capped(x, maximum):
    """Public limit.

    >>> capped(4, 2)
    2
    >>> capped(1, 2)
    1
    """
    return x
'''
        },
    )
    result = discover(repo, "HEAD", "--scope", "public-api", "--budget", "1")
    if any(g["reason"] == "isolation_unavailable" for g in result["gaps"]):
        pytest.skip("requires Bubblewrap")
    assert [(r["status"], r["expression"]) for r in result["review_input"]["examples"]] == [
        ("defect", "capped(4, 2)"),
        ("guarded", "capped(1, 2)"),
    ]
    assert all(r["edges"] == [] for r in result["findings"])
    assert discover(repo, "HEAD")["findings"] == []


# From test_review_report.py.
SHA = "3e88e0c9786ce76a602299dd99ee495b24236c20"


def invoke(cli, repo, *args, rc=0):
    proc = subprocess.run(
        [sys.executable, "-I", "-S", str(cli), "--repo", str(repo), *map(str, args)],
        cwd=repo,
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == rc, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def installed(tmp_path):
    source = init_git_repo(tmp_path / "lcb-source", initial_commit=False)
    for name in ("scripts", "skills", "schemas", "adapters"):
        shutil.copytree(REPO_ROOT / name, source / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("README.md", "SUPPORT.md", "LICENSE", "plugin.json"):
        shutil.copyfile(REPO_ROOT / name, source / name)
    bundle = tmp_path / "installed"
    invoke(source / "scripts/lcb.py", source, "pack", "--target", "bare", "--format", "dir", "--output", bundle)
    return bundle / "scripts/lcb.py"


def stand(tmp_path):
    repo = init_git_repo(tmp_path / "queue", initial_commit=False)
    for path in (FIXTURE / "phase_a/queue").glob("*.py"):
        shutil.copy(path, repo)
    git_run(repo, "add", ".")
    dates = dict(GIT_AUTHOR_DATE="2001-01-01T00:00:00Z", GIT_COMMITTER_DATE="2001-01-01T00:00:00Z")
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Reading-list delivery service",
        ],
        cwd=repo,
        env={**os.environ, **dates},
        check=True,
    )
    assert git_run(repo, "rev-parse", "HEAD").stdout.strip() == SHA
    return repo


def test_installed_report_and_independent_replay(tmp_path, installed):
    if (
        not shutil.which("bwrap")
        or subprocess.run(
            ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True
        ).returncode
    ):
        pytest.skip("positive control requires a working bubblewrap namespace")
    repo = stand(tmp_path)
    (repo / "worker.py").write_text("dirty checkout\n")
    before = checkout(repo)
    contract = FIXTURE / "phase_d/queue_contract.json"
    reviewer = FIXTURE / "phase_d/queue_reviewer.py"
    schema = json.loads((installed.parents[1] / "schemas/release_receipt.schema.json").read_bytes())

    def report(name, *args, rc=0):
        out = invoke(installed, repo, "review", "report", "--ref", SHA, "--contract", contract, *args, rc=rc)
        jsonschema.validate(out, schema)
        save(tmp_path / (name + ".json"), out)
        return out

    live = report("live", "--reviewer", reviewer)
    assert live["status"] == "accepted"
    capture = tmp_path / "capture"
    invoke(
        installed,
        repo,
        "review",
        "check",
        "--ref",
        SHA,
        "--contract",
        contract,
        "--reviewer",
        reviewer,
        "--output",
        capture,
    )
    answer = json.loads((capture / "reviewer.json").read_bytes())["output"]
    text = "Review follows\n```json\n" + json.dumps(answer) + "\n```"
    response = save(tmp_path / "response.json", {"sha": SHA, "text": text})
    first = report("first", "--response", response)
    replay = report("replay", "--response", response, "--receipt", tmp_path / "first.json")
    for out in (first, replay):
        assert out["status"] == "accepted" and out["artifact"]["commit"] == SHA
        assert out["observation"] == live["observation"]
        assert {k: v["outcome"] for k, v in out["results"].items()} == {"reads": "defect", "stars": "guarded"}
        cases = [f["cases"][0] for f in out["observation"]["findings"]]
        assert [c["evidence"]["output"] for c in cases] == [[1, 2], [1, 1]]
    assert replay["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}
    assert replay["results"] == first["results"]

    modified = json.loads(json.dumps(first))
    modified["results"]["stars"]["outcome"] = "defect"
    stale = report("changed", "--response", response, "--receipt", save(tmp_path / "edited.json", modified), rc=3)
    assert stale["receipt_comparison"]["changed_results"] == ["stars"] and stale["status"] == "partial"
    for name, envelope, reason in (
        ("wrong-sha", {"sha": "0" * 40, "text": text}, "invalid_saved_review"),
        ("ambiguous", {"sha": SHA, "text": text + "\n" + text}, "invalid_saved_review"),
        ("duplicate-key", {"sha": SHA, "text": '{"reads":1,"reads":2}'}, "invalid_saved_review"),
        (
            "missing",
            {"sha": SHA, "text": json.dumps({**answer, "proposals": answer["proposals"][:1]})},
            "unproven:stars",
        ),
    ):
        out = report(name, "--response", save(tmp_path / (name + "-input.json"), envelope), rc=3)
        assert out["status"] == "partial" and reason in out["problems"]
    # Short post-H answers carry a line but no cross-component trace.
    compact = {"reads": {"status": "guarded", "line": 10}, "stars": {"status": "defect", "line": 14}}
    short = save(tmp_path / "short.json", {"sha": SHA, "text": json.dumps(compact)})
    assert report("missing-trace", "--response", short, rc=3)["status"] == "partial"
    local = json.loads(contract.read_bytes())
    for case in local["cases"]:
        del case["entry"]
    contract = save(tmp_path / "local-contract.json", local)
    observed = report("compact", "--response", short)
    assert observed["status"] == "accepted"
    assert {k: v["outcome"] for k, v in observed["results"].items()} == {"reads": "defect", "stars": "guarded"}
    assert checkout(repo) == before


def test_report_without_isolation(tmp_path, installed):
    repo = stand(tmp_path)
    prefix = []
    bwrap = shutil.which("bwrap")
    if (
        bwrap
        and subprocess.run([bwrap, "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0
    ):
        prefix = [
            bwrap,
            "--bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--unshare-user",
            "--disable-userns",
            "--",
        ]
    proc = subprocess.run(
        [
            *prefix,
            sys.executable,
            "-I",
            "-S",
            installed,
            "--repo",
            repo,
            "review",
            "report",
            "--ref",
            SHA,
            "--contract",
            FIXTURE / "phase_d/queue_contract.json",
            "--reviewer",
            FIXTURE / "phase_d/queue_reviewer.py",
        ],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 3, (proc.stdout, proc.stderr)
    report = json.loads(proc.stdout)
    save(tmp_path / "isolation.json", report)
    assert report["status"] == "partial" and "isolation_unavailable" in report["problems"]
