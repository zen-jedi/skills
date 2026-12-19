"""Differential controls. References only see raw inputs, never product intermediates."""

import copy
import hashlib
import json
import subprocess
import sys

import pytest
from test_ci_equivalence import journal
from test_pi_discovery import example as example

from conftest import REPO_ROOT
from lib import junit

sys.path.insert(0, str(REPO_ROOT / "tests/scenarios"))
sys.path.insert(0, str(REPO_ROOT / "tests/acceptance/phase9"))

import evidence_graph
import p9_helpers as fixtures
import reference_checks as reference
from p9_helpers import owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


def test_count_real_calls_without_reading_the_junit_totals(tmp_path):
    source = tmp_path / "test_sample.py"
    source.write_text("""
import pytest

@pytest.mark.parametrize("n", [0, 1])
def test_each(n): assert n
@pytest.mark.skip
def test_setup_skip(): pass
def test_skip(): pytest.skip()
@pytest.mark.xfail
def test_xfail(): assert False
@pytest.mark.xfail
def test_xpass(): pass
""")
    trace, xml = tmp_path / "run.json", tmp_path / "run.xml"
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "-p", "scripts.ci.pytest_results", "--lcb-results", str(trace),
                          "--junitxml", str(xml), str(source)], cwd=REPO_ROOT, capture_output=True, timeout=60)
    assert run.returncode == 1, run.stderr
    phases = json.loads(trace.read_bytes())
    assert reference.executed(phases) == junit.executed_tests(xml) == 3
    xml.write_text(xml.read_text().replace('tests="6"', 'tests="7"'))
    assert reference.executed(phases) != junit.executed_tests(xml)
    for rows in ([], phases["reports"][:-1], phases["reports"] * 2):
        with pytest.raises(ValueError):
            reference.executed(dict(phases, reports=rows))


@pytest.mark.parametrize("fault", ["transport", "model", "miss", "mixed", "negative", "repeat", "none"])
def test_raw_read_sets_reproduce_routing(example, fault):
    pi, plan, rows = example
    cases = pi.corpus()
    yes = next(r for r in rows if cases[r["id"]][0] == "tasks" and r["reads"])
    extra = next(r for r in rows if r["reads"] and r["reads"] != yes["reads"])
    no = next(r for r in rows if not r["reads"])
    if fault == "transport":
        yes["ended"] = False
    elif fault == "model":
        no["pi_models"] = ["unknown"]
    elif fault == "miss":
        yes["reads"][0]["ok"] = False
    elif fault == "mixed":
        yes["reads"].extend(extra["reads"])
    elif fault == "negative":
        no["reads"].extend(yes["reads"])
    elif fault == "repeat":
        yes["reads"] *= 2
    scores = pi.score(plan, rows)
    reference.compare_routing(cases, plan, rows[::-1], scores)
    scores["tasks"]["qualified"] = not scores["tasks"]["qualified"]
    with pytest.raises(ValueError, match="routing score"):
        reference.compare_routing(cases, plan, rows, scores)


def test_pi_replay_rejects_a_mutated_evaluator(example, monkeypatch):
    pi, plan, rows = example
    original = pi.runner.discovery_summary

    def damaged(*args, **kwargs):
        result = original(*args, **kwargs)
        result["positive_recall"] = 0.5
        return result

    monkeypatch.setattr(pi.runner, "discovery_summary", damaged)
    with pytest.raises(ValueError, match="routing score"):
        pi.score(plan, rows)


def test_empty_and_damaged_model_records_fail_even_if_totals_match(example):
    pi, plan, rows = example
    scores = pi.score(plan, rows)
    with pytest.raises(ValueError, match="population"):
        reference.compare_routing(pi.corpus(), plan, [], scores)
    records = scores["tasks"]["records"]
    records[0]["triggered_skills"] = []
    with pytest.raises(ValueError, match="routing record"):
        reference.compare_routing(pi.corpus(), plan, rows, scores)


def _bindings(owner, repo):
    def oid(directory, expr):
        return fixtures.git(directory, "rev-parse", expr).stdout.strip()

    signer = subprocess.check_output(["ssh-keygen", "-lf", owner.key.with_suffix(".pub")], text=True).split()[1]
    return {
        "artifact": {"commit": oid(repo, "HEAD"), "tree": oid(repo, "HEAD^{tree}")},
        "base": oid(repo, fixtures.BASE),
        "pins": json.loads(fixtures.git(owner.authority, "show", "HEAD:observer-pins.json").stdout),
        "authority": {"tag_object": oid(owner.authority, "refs/tags/owner/cli"),
                      "authority_commit": oid(owner.authority, "HEAD")},
        "signer": signer,
        "spec_path": owner.path.resolve(),
    }


def test_signed_project_matches_reference_and_rejects_planted_losses(p9_owner, tmp_path):
    repo = tmp_path / "app"
    p9_owner.sign(fixtures.fixture_spec())
    p9_owner.cli(repo, "init", rc=3)
    fixtures.git(repo, "config", "user.name", "Fixture")
    fixtures.git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(fixtures.MATH)
    fixtures.commit(repo)
    spec = p9_owner.path.read_bytes()
    inputs = _bindings(p9_owner, repo)
    receipt = p9_owner.cli(repo, "accept")
    snapshot = reference.project_snapshot(spec, receipt, **inputs)
    assert {key for key, _ in snapshot.results} == {"sum", "product"}
    assert snapshot.spec == spec
    repeated = p9_owner.cli(repo, "accept")
    fresh = reference.project_snapshot(spec, repeated, **inputs)
    comparison = evidence_graph.shadow(snapshot, fresh)
    assert comparison["same_bindings_and_result"] == ["product", "sum"]
    assert comparison["fresh_checks"] == 2 and comparison["reuse_permitted"] is False
    # Even an empty commit changes the bound artifact while preserving all observations.
    fixtures.git(repo, "commit", "--allow-empty", "-qm", "Same tree")
    rebound = p9_owner.cli(repo, "accept")
    updated = _bindings(p9_owner, repo)
    assert updated["artifact"]["tree"] == inputs["artifact"]["tree"]
    with pytest.raises(ValueError, match="bindings"):
        reference.project_snapshot(spec, receipt, **updated)
    compared = evidence_graph.shadow(snapshot, reference.project_snapshot(spec, rebound, **updated))
    assert compared["matching_results"] == ["product", "sum"]
    assert compared["context_changed"] and not compared["same_bindings_and_result"]
    for mutate in (
        lambda r: r.update(status="partial"),
        lambda r: r.pop("replay"),
        lambda r: r["replay"].pop(),
        lambda r: r.pop("observation"),
        lambda r: r["artifact"].update(commit="0" * 40),
        lambda r: r["artifact"].update(tree="0" * 40),
        lambda r: r["inputs"]["approval"].update(id="0" * 64),
        lambda r: r["checker_files"].pop("observer.py"),
        lambda r: r.update(results={}),
        lambda r: r["results"].pop("sum"),
        lambda r: r["results"].update(extra=r["results"]["sum"]),
        lambda r: r["results"]["product"].update(outcome="failed"),
        lambda r: r["results"]["sum"].update(requirement_sha256="a" * 64),
        lambda r: r["observation"]["checks"].reverse(),
        lambda r: r["observation"]["checks"][0]["counterexample"].clear(),
    ):
        damaged = copy.deepcopy(receipt)
        mutate(damaged)
        with pytest.raises(ValueError):
            reference.project_snapshot(spec, damaged, **inputs)
    # A coherent re-hash of the wrong observation must not turn true into JSON 1.
    check = receipt["observation"]["checks"][0]
    check["positive"][0]["observed"]["value"] = True
    raw = json.dumps(check, sort_keys=True, separators=(",", ":")).encode()
    receipt["results"]["sum"]["evidence_sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="observations"):
        reference.project_snapshot(spec, receipt, **inputs)


def test_ci_requires_both_junit_counts_to_match_the_calls(tmp_path):
    traces = [tmp_path / f"{name}.json" for name in ("serial", "parallel")]
    reports = [t.with_suffix(".xml") for t in traces]
    for i, trace in enumerate(traces):
        trace.write_text(json.dumps(journal(bool(i))))
        reports[i].write_text('<testsuite tests="4" skipped="2"/>')
    cmd = [sys.executable, "-I", str(REPO_ROOT / "tests/scenarios/compare_execution.py"), tmp_path]
    result = subprocess.run(cmd, capture_output=True, check=True)
    assert json.loads(result.stdout) == {"serial": 2, "parallel": 2}
    for report in reports:
        original = report.read_bytes()
        for bad in ("", '<testsuite tests="4" skipped="1"/>'):
            report.write_text(bad)
            rejected = subprocess.run(cmd, capture_output=True)
            assert rejected.returncode and not rejected.stdout and b"Execution count mismatch" in rejected.stderr
        report.write_bytes(original)
