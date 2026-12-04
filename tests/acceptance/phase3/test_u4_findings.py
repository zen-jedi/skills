"""P3.U4: findings are adjudicated independently of the reviewer, on an isolated copy of one pinned snapshot."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import signal
import subprocess
from pathlib import Path
from typing import Any

import jsonschema
import p3_helpers as h
import pytest
import yaml

ENTRY = "api.py::submit"
RULE = "Each distinct event ID changes its stream counter at most once"


def _case(topic: str) -> dict[str, Any]:
    return {
        "id": topic,
        "contract": RULE,
        "cause": f"A redelivered {topic} event reaches its handler again",
        "component": f"worker.py::record_{topic[:-1]}",
        "claim": f"Losing one acknowledgement counts a {topic[:-1]} twice",
        "impact": "The counter overstates distinct events",
        "argv": ["python3", "-B", "api.py", topic, "evt-7", "2"],
        "expected": [1, 1],
        "counterexample": [1, 2],
        "entry": ENTRY,
    }


def _contract(path: Path, sha: str, cases: list[dict[str, Any]] | None = None) -> Path:
    path.write_text(json.dumps({"sha": sha, "cases": cases or [_case("reads"), _case("stars")]}), encoding="utf-8")
    return path


# A reviewer adapter written for these tests: it follows the map's edges from each registered handler back to the
# enqueue, and cites the handler's duplicate guard when it has one, otherwise its counter update.
REVIEWER = r'''
import json, sys
from pathlib import Path

request = json.load(sys.stdin)
snap = request["snapshot"]
edges = snap["edges"]
areas = {a["path"]: a for a in snap["areas"]}


def handler_line(component):
    path, name = component.split("::")
    lines = Path(path).read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(f"def {name}("))
    body = []
    for i in range(start + 1, len(lines)):
        if lines[i] and not lines[i].startswith(" "):
            break
        body.append(i)
    guard = [i for i in body if lines[i].strip().startswith("if ") and " in " in lines[i]]
    update = [i for i in body if "+=" in lines[i]]
    return path, (guard or update)[0] + 1


proposals = []
for case in request["cases"]:
    reg = [e for e in edges if e["kind"] == "registers" and e["key"] == case["id"]]
    if not reg:
        continue
    disp = [e for e in edges if e["kind"] == "dispatches" and e["target"] == reg[0]["source"]]
    hand = [e for e in edges if e["kind"] == "queue_handoff_candidate" and disp and e["target"] == disp[0]["source"]]
    if not (disp and hand):
        continue
    producer = hand[0]["source"].split("::")[0]
    send = next(e for e in areas[producer]["evidence"] if e["owner"] == hand[0]["source"] and e.get("direction") == "send")
    path, line = handler_line(case["component"])
    proposals.append({
        "case": case["id"],
        "citations": [f"{producer}:{send['line']}", f"{disp[0]['path']}:{disp[0]['line']}", f"{path}:{line}"],
        "trace": [hand[0], disp[0], reg[0]],
    })
print(json.dumps({"sha": snap["sha"], "proposals": proposals}))
'''


@pytest.fixture
def isolation() -> None:
    if not h.bwrap_works():
        pytest.skip("review check needs a bubblewrap namespace, which this host cannot create")


def _reviewer(tmp_path: Path, source: str = REVIEWER) -> Path:
    path = tmp_path / "reviewer.py"
    path.write_text(source, encoding="utf-8")
    return path


def _check(repo: Path, dest: Path, contract: Path, reviewer: Path, *extra: str, rc: int = 0) -> dict[str, Any]:
    proc = h.lcb_raw(repo, "review", "check", "--ref", "HEAD", "--contract", str(contract), "--reviewer",
                     str(reviewer), "--output", str(dest), *extra)
    assert proc.returncode == rc, (proc.returncode, proc.stdout[-3000:], proc.stderr[-2000:])
    report = json.loads(proc.stdout)
    assert report == json.loads((dest / "report.json").read_text(encoding="utf-8")), "stdout is the saved report"
    finding_schema = h.schema("review_finding.schema.json")
    for finding in report["findings"]:
        jsonschema.validate(finding, finding_schema)
    return report


def _by_case(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {case["id"]: case for finding in report["findings"] for case in finding["cases"]}


def test_goldfish_packs_a_snapshot_without_a_scope(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    before = h.checkout_state(repo)
    packed = h.lcb_raw(repo, "goldfish", "pack", "--ref", sha)
    assert packed.returncode == 0, packed.stdout[-2000:]
    mapped = h.lcb_raw(repo, "review", "start", "--ref", sha)
    assert packed.stdout == mapped.stdout, "the fresh-context bundle is the snapshot map"
    assert h.checkout_state(repo) == before, "nothing is written, not even .lcb/"
    rc, out = h.lcb(repo, "goldfish", "pack")
    assert rc == 2 and out["code"] == "missing_scope", "without --ref the scope-bound bundle is unchanged"


def test_the_defect_is_confirmed_and_the_guarded_handler_is_cleared(tmp_path: Path, isolation: None) -> None:
    repo, sha = h.queue_repo(tmp_path)
    # The checkout disagrees with the snapshot on purpose: only the committed files count.
    h.write(repo, "worker.py", "raise RuntimeError('wrong tree')\n")
    h.git(repo, "add", "worker.py")
    h.write(repo, "worker.py", "dirty\n")
    before = h.checkout_state(repo)
    reviewer = _reviewer(tmp_path)
    dest = tmp_path / "evidence"
    report = _check(repo, dest, _contract(tmp_path / "contract.json", sha), reviewer)
    assert (report["sha"], report["status"], report["problems"]) == (sha, "complete", [])
    assert h.checkout_state(repo) == before

    cases = _by_case(report)
    reads, stars = cases["reads"], cases["stars"]
    assert (reads["status"], reads["evidence"]["output"]) == ("defect", [1, 2])
    assert (stars["status"], stars["evidence"]["output"]) == ("guarded", [1, 1]), "a similar hypothesis is refuted"
    for case, line in ((reads, 10), (stars, 14)):
        cites = case["support"][0]["citations"]
        assert [(c["path"], c["line"]) for c in cites] == [("api.py", 11), ("delivery.py", 8), ("worker.py", line)]
    assert {f["status"] for f in report["findings"]} == {"defect", "guarded"}

    assert sorted(p.name for p in dest.iterdir()) == ["contract.json", "report.json", "reviewer.json", "snapshot.json"]
    saved = json.loads((dest / "reviewer.json").read_text(encoding="utf-8"))
    assert saved["adapter_sha256"] == hashlib.sha256(reviewer.read_bytes()).hexdigest()
    assert json.loads((dest / "snapshot.json").read_text(encoding="utf-8"))["sha"] == sha

    replay = list(reads["evidence"]["replay"])
    assert replay[:2] == ["review", "replay"] and sha in replay
    replay[replay.index("contract.json")] = str(dest / "contract.json")
    proc = h.lcb_raw(repo, *replay)
    assert proc.returncode == 3, proc.stdout[-2000:]
    out = json.loads(proc.stdout)
    assert (out["status"], out["evidence"]["output"]) == ("defect", [1, 2]), "the failing example is saved"
    guarded = h.lcb_raw(repo, "review", "replay", "--ref", sha, "--contract", str(dest / "contract.json"),
                        "--case", "stars")
    assert guarded.returncode == 0 and json.loads(guarded.stdout)["status"] == "guarded"


def test_moving_the_guard_moves_the_verdicts(tmp_path: Path, isolation: None) -> None:
    repo, _ = h.queue_repo(tmp_path)
    text = (repo / "worker.py").read_text(encoding="utf-8")
    text = text.replace("    if event_id in state.star_ids:\n        return\n    state.star_ids.add(event_id)\n", "")
    text = text.replace('    state.counts["reads"] += 1',
                        '    if event_id in state.star_ids:\n        return\n    state.star_ids.add(event_id)\n'
                        '    state.counts["reads"] += 1')
    h.write(repo, "worker.py", text)
    sha = h.commit_all(repo, "move the duplicate guard")
    report = _check(repo, tmp_path / "evidence", _contract(tmp_path / "contract.json", sha), _reviewer(tmp_path))
    cases = _by_case(report)
    assert (cases["reads"]["status"], cases["stars"]["status"]) == ("guarded", "defect")


def test_an_unavailable_reviewer_or_a_stale_sha_gives_a_partial_review(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    contract = _contract(tmp_path / "contract.json", sha)
    missing = _check(repo, tmp_path / "missing", contract, tmp_path / "no-such-reviewer.py", rc=3)
    assert missing["status"] == "partial" and "reviewer_unavailable" in missing["problems"]
    assert all(f["status"] == "hypothesis" for f in missing["findings"])

    stale = _check(repo, tmp_path / "stale", _contract(tmp_path / "old.json", "0" * 40), _reviewer(tmp_path), rc=3)
    assert "stale_contract" in stale["problems"]
    assert all(f["status"] == "hypothesis" for f in stale["findings"]), "no verdict on a snapshot nobody pinned"


def test_without_grounded_support_a_finding_stays_a_hypothesis(tmp_path: Path, isolation: None) -> None:
    repo, sha = h.queue_repo(tmp_path)
    contract = _contract(tmp_path / "contract.json", sha)
    vague = _reviewer(tmp_path, 'import json, sys\nr = json.load(sys.stdin)\nprint(json.dumps({"sha": '
                                'r["snapshot"]["sha"], "proposals": [{"case": "reads", "citations": ["worker.py:900"]}]}))\n')
    report = _check(repo, tmp_path / "evidence", contract, vague, rc=3)
    for finding in report["findings"]:
        assert finding["status"] == "hypothesis" and finding["cases"][0]["support"] == []
    assert {"unresolved_case:reads", "unresolved_case:stars"} <= set(report["problems"])


def test_reviewer_timeout_and_a_read_only_snapshot(tmp_path: Path, isolation: None) -> None:
    repo, sha = h.queue_repo(tmp_path)
    contract = _contract(tmp_path / "contract.json", sha)
    slow = _check(repo, tmp_path / "slow", contract, _reviewer(tmp_path, "import time\ntime.sleep(10)\n"),
                  "--timeout", "0.5", rc=3)
    assert "timeout" in slow["problems"]
    writer = _reviewer(tmp_path, "from pathlib import Path\nPath('worker.py').write_text('changed')\n")
    denied = _check(repo, tmp_path / "denied", contract, writer, rc=3)
    assert "process_failed" in denied["problems"]
    assert "Read-only file system" in (tmp_path / "denied" / "reviewer.json").read_text(encoding="utf-8")


def test_an_architecture_finding_names_the_rule_and_both_sides_and_merges_duplicates(
    tmp_path: Path, isolation: None
) -> None:
    repo, sha = h.queue_repo(tmp_path)
    rule = {"kind": "imports", "source": "delivery.py", "target": "worker.py"}
    cases = []
    for topic in ("reads", "stars"):
        case = {k: v for k, v in _case(topic).items() if k not in {"argv", "expected", "counterexample", "entry"}}
        case.update(component="worker.py", contract="Delivery depends only on the handler interface",
                    cause="delivery.py imports the concrete worker module", forbid_edge=rule)
        cases.append(case)
    reviewer = _reviewer(tmp_path, (
        "import json, sys\nr = json.load(sys.stdin)\n"
        "e = next(e for e in r['snapshot']['edges'] if e['kind'] == 'imports' and e['source'] == 'delivery.py')\n"
        "print(json.dumps({'sha': r['snapshot']['sha'], 'proposals': [{'case': c['id'], 'trace': [e], "
        "'citations': ['delivery.py:3', 'worker.py:20']} for c in r['cases']]}))\n"))
    report = _check(repo, tmp_path / "evidence", _contract(tmp_path / "contract.json", sha, cases), reviewer)
    (finding,) = report["findings"]
    assert finding["status"] == "defect" and len(finding["cases"]) == 2, "one finding per contract and cause"
    proof = finding["cases"][0]["evidence"]
    assert proof["rule"] == finding["contract"]
    assert (proof["dependency"]["source"], proof["dependency"]["target"]) == ("delivery.py", "worker.py")


def test_an_unrecognised_observation_or_a_failed_probe_is_inconclusive(tmp_path: Path, isolation: None) -> None:
    repo, sha = h.queue_repo(tmp_path)
    reads, stars = _case("reads"), _case("stars")
    reads["argv"] = ["python3", "-c", "print('[0, 0]')"]
    stars["argv"] = ["python3", "-c", "print('[1, 1]'); raise SystemExit(1)"]
    report = _check(repo, tmp_path / "evidence", _contract(tmp_path / "contract.json", sha, [reads, stars]),
                    _reviewer(tmp_path), rc=3)
    cases = _by_case(report)
    assert cases["reads"]["status"] == "hypothesis" and cases["reads"]["evidence"]["output"] == [0, 0]
    assert cases["stars"]["status"] == "hypothesis" and cases["stars"]["evidence"]["error"] == "process_failed"


def test_bad_options_and_contracts_are_refused_before_anything_is_written(tmp_path: Path) -> None:
    repo, sha = h.queue_repo(tmp_path)
    contract = _contract(tmp_path / "contract.json", sha)
    reviewer = _reviewer(tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()

    def refused(dest: Path, *extra: str, contract_path: Path = contract) -> str:
        proc = h.lcb_raw(repo, "review", "check", "--ref", "HEAD", "--contract", str(contract_path),
                         "--reviewer", str(reviewer), "--output", str(dest), *extra)
        assert proc.returncode == 2, proc.stdout[-2000:]
        return str(json.loads(proc.stdout)["code"])

    before = h.checkout_state(repo)
    assert refused(repo / "evidence") == "invalid_review_options", "evidence never lands in the reviewed checkout"
    assert refused(existing) == "invalid_review_options"
    assert refused(tmp_path / "a", "--timeout", "0") == "invalid_review_options"
    assert refused(tmp_path / "b", "--timeout", "nan") == "invalid_review_options"
    same = _case("reads")
    same["counterexample"] = same["expected"]
    bad = _contract(tmp_path / "same.json", sha, [same])
    assert refused(tmp_path / "c", contract_path=bad) == "invalid_review_contract"
    dup = _contract(tmp_path / "dup.json", sha, [_case("reads"), copy.deepcopy(_case("reads"))])
    assert refused(tmp_path / "d", contract_path=dup) == "invalid_review_contract"
    assert h.checkout_state(repo) == before
    assert not any((tmp_path / n).exists() for n in "abcd") and list(existing.iterdir()) == []

    proc = h.lcb_raw(repo, "review", "replay", "--ref", sha, "--contract", str(contract), "--case", "nope")
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "invalid_replay"
    stale = h.lcb_raw(repo, "review", "replay", "--ref", sha, "--contract",
                      str(_contract(tmp_path / "old.json", "0" * 40)), "--case", "reads")
    assert stale.returncode == 4 and json.loads(stale.stdout)["evidence"]["error"] == "stale_contract"


def test_a_replace_ref_cannot_hide_the_defect(tmp_path: Path, isolation: None) -> None:
    repo, sha = h.queue_repo(tmp_path)
    worker = h.git(repo, "rev-parse", f"{sha}:worker.py").stdout.strip()
    guarded = (repo / "worker.py").read_text(encoding="utf-8").replace(
        '    state.counts["reads"] += 1',
        '    if event_id in state.star_ids:\n        return\n    state.star_ids.add(event_id)\n'
        '    state.counts["reads"] += 1')
    fake = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=guarded,
                          capture_output=True, text=True, check=True).stdout.strip()
    h.git(repo, "replace", worker, fake)
    report = _check(repo, tmp_path / "evidence", _contract(tmp_path / "contract.json", sha), _reviewer(tmp_path))
    assert _by_case(report)["reads"]["status"] == "defect", "the probe runs the blobs the SHA names"


def _bwrap_binaries() -> list[str]:
    return [p for p in ("/usr/bin/bwrap", "/usr/local/bin/bwrap") if os.access(p, os.X_OK)]


@pytest.mark.parametrize("failure", ["missing", "refused"])
def test_isolation_that_cannot_start_is_isolation_unavailable(tmp_path: Path, failure: str) -> None:
    """Both a missing bubblewrap and one that cannot create its namespace (as inside another sandbox that
    forbids nesting) give the single reason `isolation_unavailable`, never a verdict."""
    repo, sha = h.queue_repo(tmp_path)
    binaries = _bwrap_binaries()
    prefix: list[str] = []
    if failure == "missing":
        if binaries and not h.bwrap_works():
            pytest.skip("bubblewrap is installed but unusable here; the `refused` case covers this host")
        if binaries:  # hide every copy lcb could find
            prefix = [binaries[0], "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
            for path in binaries:
                prefix += ["--ro-bind", "/dev/null", path]
            prefix.append("--")
    else:
        if not binaries:
            pytest.skip("no bubblewrap on this host; the `missing` case covers it")
        if h.bwrap_works():  # forbid nested user namespaces, as an outer sandbox may
            prefix = [binaries[0], "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-user",
                      "--disable-userns", "--"]
    contract = _contract(tmp_path / "contract.json", sha)
    dest = tmp_path / "evidence"
    cmd = [h.PY, str(h.LCB), "--repo", str(repo), "review", "check", "--ref", "HEAD", "--contract", str(contract),
           "--reviewer", str(_reviewer(tmp_path)), "--output", str(dest)]
    proc = subprocess.run([*prefix, *cmd], cwd=repo, env=h.clean_env(repo.parent / "home"), capture_output=True,
                          text=True, timeout=120, check=False)
    assert proc.returncode == 3, (proc.stdout[-2000:], proc.stderr[-2000:])
    report = json.loads(proc.stdout)
    assert report["status"] == "partial" and "isolation_unavailable" in report["problems"], report["problems"]
    assert "process_failed" not in report["problems"]
    assert all(f["status"] == "hypothesis" for f in report["findings"])


def test_a_complete_published_result_is_reused_not_recomputed(tmp_path: Path, isolation: None) -> None:
    repo, sha = h.queue_repo(tmp_path)
    contract = _contract(tmp_path / "contract.json", sha)
    reviewer = _reviewer(tmp_path)
    dest = tmp_path / "evidence"
    first = _check(repo, dest, contract, reviewer)
    saved = {p.name: p.read_bytes() for p in dest.iterdir()}
    again = _check(repo, dest, contract, reviewer)  # same SHA, contract and reviewer: the saved result
    assert again == first
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == saved, "nothing is rewritten"

    other = _contract(tmp_path / "other.json", sha, [_case("reads")])
    proc = h.lcb_raw(repo, "review", "check", "--ref", "HEAD", "--contract", str(other), "--reviewer",
                     str(reviewer), "--output", str(dest))
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "invalid_review_options"
    reviewer.write_text(REVIEWER + "\n# changed\n", encoding="utf-8")
    proc = h.lcb_raw(repo, "review", "check", "--ref", "HEAD", "--contract", str(contract), "--reviewer",
                     str(reviewer), "--output", str(dest))
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "invalid_review_options"
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == saved


def test_a_saved_partial_result_is_neither_reused_nor_replaced(tmp_path: Path) -> None:
    repo, _ = h.queue_repo(tmp_path)
    stale = _contract(tmp_path / "old.json", "0" * 40)  # same inputs every time; the result is `partial`
    reviewer = _reviewer(tmp_path)
    dest = tmp_path / "evidence"
    first = _check(repo, dest, stale, reviewer, rc=3)
    assert first["status"] == "partial"
    saved = {p.name: p.read_bytes() for p in dest.iterdir()}
    proc = h.lcb_raw(repo, "review", "check", "--ref", "HEAD", "--contract", str(stale), "--reviewer",
                     str(reviewer), "--output", str(dest))
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "invalid_review_options", proc.stdout[-2000:]
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == saved, "a partial result is left as it was"


@pytest.mark.parametrize("command", ["check", "replay", "goldfish"])
def test_a_shallow_clone_is_not_reviewed(tmp_path: Path, command: str) -> None:
    """Review is not exempt from phase 2's shallow refusal: a truncated history would skew the map."""
    repo, sha = h.queue_repo(tmp_path)
    contract = _contract(tmp_path / "contract.json", sha)
    (repo / ".git" / "shallow").write_text(sha + "\n", encoding="utf-8")
    dest = tmp_path / "evidence"
    argv = {
        "check": ["review", "check", "--ref", sha, "--contract", str(contract), "--reviewer",
                  str(_reviewer(tmp_path)), "--output", str(dest)],
        "replay": ["review", "replay", "--ref", sha, "--contract", str(contract), "--case", "reads"],
        "goldfish": ["goldfish", "pack", "--ref", sha],
    }[command]
    before = h.checkout_state(repo)
    proc = h.lcb_raw(repo, *argv)
    assert proc.returncode == 3, (proc.stdout[-2000:], proc.stderr[-2000:])
    assert json.loads(proc.stdout)["code"] == "unexpected_shallow"
    assert not dest.exists() and h.checkout_state(repo) == before


def test_review_stays_sandboxed_and_the_profile_is_unchanged(tmp_path: Path) -> None:
    """`review check` never leaves the sandbox to get its isolation; nesting failures are `isolation_unavailable`.
    The excluded commands are the state writers only (P6.U1 adds `run start` and `run resume`)."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    excluded = out["settings"]["sandbox"]["excludedCommands"]
    prefix = f"python3 {h.LCB.resolve()} --repo {repo.resolve()} "
    assert all(e.startswith(prefix) and e.endswith(" *") for e in excluded), excluded
    commands = [e.removeprefix(prefix).removesuffix(" *") for e in excluded]
    assert commands == ["triage", "scope", "run start", "run resume"], excluded
    assert not any(c.startswith("review") for c in commands), excluded


def test_ci_installs_and_probes_bubblewrap_before_the_tests() -> None:
    workflow = yaml.safe_load((h.LCB_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["check"]["steps"]
    runs = [str(step.get("run", "")) for step in steps]
    names = [step.get("name") for step in steps]
    install = next(i for i, r in enumerate(runs) if "apt-get install" in r and "bubblewrap" in r)
    probe = next(i for i, r in enumerate(runs) if "if bwrap --unshare-all --ro-bind / / /bin/true" in r)
    test = names.index("Test")
    assert names.index("Validate") < install < probe < test, names
    assert "GITHUB_STEP_SUMMARY" in runs[probe] and "::warning::" in runs[probe], "a skip is reported, not hidden"
    assert not any("continue-on-error" in steps[i] for i in (install, probe))
    assert "pytest" in runs[test] and " -rs " in runs[test], "skipped cases and their reasons are printed"
    assert not any("sysctl" in r or "apparmor" in r.lower() for r in runs), "no kernel setting is changed"


def test_the_shipped_queue_contract_is_pinned_to_the_stage_a_stand() -> None:
    baseline = h.SCENARIOS / "results" / "phase_a_baseline.jsonl"
    stand = {json.loads(line)["fixture_commit"] for line in baseline.read_text(encoding="utf-8").splitlines()
             if line.strip() and json.loads(line)["task"] == "review"}
    shipped = json.loads((h.SCENARIOS / "phase_d" / "queue_contract.json").read_text(encoding="utf-8"))
    assert {shipped["sha"]} == stand, "the documented contract must name the Stage A stand's SHA"


def test_a_review_run_survives_a_crash_after_the_report_is_published(tmp_path: Path, isolation: None) -> None:
    """B -> C -> D: verify dies after `review check` published its result and before the receipt exists."""
    repo, _ = h.queue_repo(tmp_path)
    h.write(repo, "legacy.rs", "fn main() {}\n")  # an area no analyser examines: it must stay visible
    sha = h.commit_all(repo, "add an unexamined area")
    contract = _contract(tmp_path / "contract.json", sha)  # the owner's contract, pinned to this stand
    dest = tmp_path / "evidence"
    lcb = [h.PY, str(h.LCB), "--repo", str(repo)]
    survey = [*lcb, "review", "start", "--ref", sha]
    check = [*lcb, "review", "check", "--ref", sha, "--contract", str(contract), "--reviewer",
             str(_reviewer(tmp_path)), "--output", str(dest)]
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"goal": "Review the queue service", "mode": "review", "tasks": [
        {"id": "map", "verify": survey}, {"id": "check", "depends_on": ["map"], "verify": check}]}),
        encoding="utf-8")

    def run(*args: str, rc: int = 0) -> dict[str, Any]:
        code, out = h.lcb(repo, "run", *args)
        assert code == rc, (code, out)
        return out

    def verify(argv: list[str], **env: str) -> subprocess.CompletedProcess[str]:
        return h.lcb_raw(repo, "verify", "--", *argv, extra_env=env)

    run("start", "--plan", str(plan))
    assert run("resume", "--worker", "reviewer")["next"] == {"action": "verify", "task": "map", "argv": survey}
    assert verify(survey).returncode == 0
    assert run("resume")["event"] == "integrated"
    claimed = run("resume", "--worker", "reviewer")
    assert claimed["next"] == {"action": "verify", "task": "check", "argv": check}
    token = claimed["run"]["claim"]["token"]

    crashed = verify(check, LCB_CRASH_AT="verify-before-receipt", LCB_TEST_HOOKS="1")
    assert crashed.returncode == -signal.SIGKILL, crashed.stdout[-2000:]
    assert (dest / "report.json").is_file(), "review check had published its result"
    published = {p.name: p.read_bytes() for p in dest.iterdir()}

    restart = run("resume", "--worker", "reviewer")
    assert restart["next"] == {"action": "verify", "task": "check", "argv": check}, "one next step: the same argv"
    retried = verify(check)
    assert retried.returncode == 0, retried.stdout[-2000:]
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == published, "the published result is reused"
    done = run("resume")
    assert done["event"] == "integrated" and done["status"] == "accepted"
    ref = h.git(repo, "rev-parse", done["journal_ref"]).stdout
    assert run("resume", "--token", token)["event"] == "already_integrated"
    assert h.git(repo, "rev-parse", done["journal_ref"]).stdout == ref, "integrated exactly once"
    assert sorted(done["run"]["completed"]) == ["check", "map"]
    assert done["run"]["integrated_sha"] == sha == h.git(repo, "rev-parse", "HEAD").stdout.strip()

    report = json.loads((dest / "report.json").read_text(encoding="utf-8"))
    assert (report["sha"], report["status"]) == (sha, "complete")
    cases = _by_case(report)
    assert (cases["reads"]["status"], cases["reads"]["evidence"]["output"]) == ("defect", [1, 2])
    assert (cases["stars"]["status"], cases["stars"]["evidence"]["output"]) == ("guarded", [1, 1])
    survey_map = json.loads((dest / "snapshot.json").read_text(encoding="utf-8"))
    assert survey_map["sha"] == sha
    unexamined = {a["path"]: a["reason"] for a in survey_map["areas"] if a["status"] != "mapped"}
    assert unexamined == {"legacy.rs": "no_source_analyzer"}, "what was not examined is listed for this SHA"
