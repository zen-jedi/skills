"""Offline counterexamples and positive controls for the scenario scorer."""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/scenarios"))
import run_eval  # noqa: E402

SKILL = "lcb-deep-review"
READ = ROOT / "skills" / SKILL / "SKILL.md"
POS = {"id": "p", "expected_skill": SKILL, "prompt": "Review this change"}
NEG = {"id": "n", "expected_skill": None, "prompt": "Fix a typo"}


def stream(path=None, *, state="DONE", status="SUCCESS", shell=False, **info):
    events = [{"event": "init", "init": {"model": "observed"}}]
    if path:
        params = {"CommandLine": f"cat {path}"} if shell else {"Path": str(path)}
        events.append({"event": "step_update", "step_update": {
            "step_type": "tool", "step_index": 1, "state": state,
            "tool_name": "run_command" if shell else "read_file",
            "tool_info": {"parameters": params, "output": READ.read_text(), **info},
        }})
    events.append({"event": "result", "result": {"status": status}})
    return "\n".join(map(json.dumps, events))


@pytest.fixture
def discover(tmp_path, monkeypatch):
    def prepare(**kw):
        home = tmp_path / kw["run_label"]
        home.mkdir(exist_ok=True)
        return {"tmp_home": home, "tmp_work": tmp_path, "extra_env": {}}

    monkeypatch.setattr(run_eval, "prepare_clean_workspace", prepare)
    monkeypatch.setattr(run_eval, "cleanup_workspace", lambda *_: None)

    def run(prompts, *responses, fallback=None, cli=False):
        replies = iter(responses)
        monkeypatch.setattr(run_eval, "run_cmd", lambda *a, **kw: next(replies))
        config = {
            "anchor_repo": str(tmp_path), "anchor_sha": "a" * 40, "tasks": {},
            "models": {"strong": {"primary": "m", "fallback_on_quota": fallback}},
            "discovery_prompts": prompts,
        }
        if cli:
            tasks = tmp_path / "tasks.json"
            tasks.write_text(json.dumps(config))
            return run_eval.main(["--discovery", "--tasks-file", str(tasks), "--models", "strong",
                                  "--jobs", "1", "--out", str(tmp_path / "out.json")])
        return run_eval.run_discovery_eval(
            config=config, lcb_repo=ROOT, arm="full", model_class="strong", jobs=1, out_path=None,
        )

    return run


def ok(stdout):
    return 0, stdout, "", False


def test_d1_failed_transport_never_earns_true_negatives(discover):
    prompts = run_eval.load_tasks_config()["discovery_prompts"]
    result = discover(prompts, *[(1, "", "", False)] * len(prompts))
    assert len(result["records"]) == len(prompts)
    assert not any(row["correct"] for row in result["records"])
    assert result["negative_false_trigger_rate"] is None
    assert result["positive_recall"] is None


@pytest.mark.parametrize("failure", [
    (1, stream(), "", False), (0, stream(), "", True), ok(""),
    ok(stream(status="ERROR")), (0, stream(status="FAILED"), "429 quota exceeded", False),
])
def test_d1_failed_negative_invalidates_cli(discover, failure):
    assert discover([NEG], failure, cli=True) != 0


def test_d1_quota_retry_keeps_both_attempts(discover):
    result = discover([NEG], (1, "", "429 quota exceeded", False), ok(stream()), fallback="backup")
    row, = result["records"]
    assert row["correct"] and row["fallback_used"]
    assert [a["exit_code"] for a in row.get("attempts", [])] == [1, 0]
    assert row["actual_model"] == "observed"


@pytest.mark.parametrize("prompts", [[], [NEG, NEG]])
def test_d2_invalid_population_cannot_qualify(discover, prompts):
    assert discover(prompts, *[ok(stream())] * len(prompts), cli=True) != 0


@pytest.mark.parametrize("indexes", [(0,), (0, 0)])
def test_d2_missing_or_substituted_results(discover, monkeypatch, indexes):
    monkeypatch.setattr(run_eval.concurrent.futures, "as_completed", lambda fs: [fs[i] for i in indexes])
    assert discover([POS, NEG], ok(stream(READ)), ok(stream()), cli=True) != 0


def test_d2_no_denominator_is_unavailable(discover):
    pos = discover([POS], ok(stream(READ)))
    assert pos["positive_recall"] == 1 and pos["negative_false_trigger_rate"] is None
    neg = discover([NEG], ok(stream()))
    assert neg["negative_false_trigger_rate"] == 0 and neg["positive_recall"] is None
    assert neg["per_skill_recall"][SKILL]["recall"] is None


@pytest.mark.parametrize("path,options", [
    (READ, {"state": "RUNNING"}), (READ, {"state": "FAILED"}),
    (READ, {"error": "denied"}), (READ, {"output": "Error: permission denied"}),
    (READ, {"shell": True, "exit_code": 1}), (READ, {"shell": True, "output": ""}),
    (f"/elsewhere/skills/{SKILL}/SKILL.md", {}), (f"/tmp/other-{SKILL}/SKILL.md", {}),
    (f"/tmp/lcb/skills/{SKILL}/SKILL.md.bak", {}),
])
def test_d3_unverified_reads_do_not_trigger(discover, path, options):
    result = discover([POS], ok(stream(path, **options)))
    assert result["records"][0]["triggered_skills"] == []


@pytest.mark.parametrize("shell", [False, True])
def test_control_real_reads_and_negatives(discover, shell):
    result = discover([POS, NEG], ok(stream(READ, shell=shell)), ok(stream()))
    assert all(r["correct"] for r in result["records"])
    assert result["negative_false_trigger_rate"] == 0.0
    assert result["positive_recall"] == result["exact_single_skill_match"] == 1.0


def pass3(n, k):
    rows = [{"task_id": "t", "arm": "full", "model_class": "m", "passed": i < k} for i in range(n)]
    return run_eval.summarize_jsonl(rows).splitlines()[-1].split("|")[6].strip()


@pytest.mark.parametrize("n,k", [(1, 1), (2, 2), (2, 1)])
def test_d4_pass_cubed_requires_three_observations(n, k):
    assert pass3(n, k) == "N/A"


def test_control_pass_cubed_without_replacement():
    for n in range(3, 8):
        for k in range(n + 1):
            assert pass3(n, k) == f"{math.comb(k, 3) / math.comb(n, 3):.0%}"


SRC = "packages/experimental/cua/src/held-inputs.ts"
SPEC = "packages/experimental/cua/tests/race.spec.ts"
SOURCE = """async ready(agent: Agent) {
    if (previous?.closing) await previous.settled()
}
yield ctx.on('tools/result', (execution, result) => {
    if (result.isError) this.stop(owner)
})
yield ctx.on('session/event', (session, event) => {
    if (event.type !== 'turn/end') return
    if (event.data.reason.kind === 'aborted' || event.data.reason.kind === 'error') this.stop(this.owners.get(agent))
})
"""
REPORT = """## Leave As-Is
- [held-inputs.ts:2] ready() waits for previous.settled() if previous.closing.
- [held-inputs.ts:5] tools/result stops the owner if result.isError.
- [held-inputs.ts:9] turn/end stops held inputs on aborted or error.
"""


def vitest(root, error=None, *, name="release held inputs", path=SPEC):
    state = "failed" if error else "passed"
    return json.dumps({
        "success": not error, "numFailedTests": int(bool(error)), "numTotalTests": 1,
        "testResults": [{"name": str(root / path), "status": state, "message": "",
                         "assertionResults": [{"fullName": name, "status": state,
                                               "failureMessages": [error] if error else []}]}],
    })


@pytest.fixture
def audit(tmp_path, monkeypatch):
    work = init_git_repo(tmp_path / "audit", files={SRC: SOURCE})
    base = git_run(work, "rev-parse", "HEAD").stdout.strip()
    (work / SPEC).parent.mkdir(parents=True)
    (work / SPEC).write_text("test('release held inputs', () => {})")
    (work / SRC).write_text(SOURCE + "// fix\n")
    git_run(work, "add", SRC)
    index = git_run(work, "write-tree").stdout
    real_run = run_eval.run_cmd

    def evaluate(*, text=REPORT, rc=1, output=None, error="AssertionError: expected true to be false",
                 final=None, **fields):
        def run(cmd, **kw):
            if cmd[0] != "npx":
                return real_run(cmd, **kw)
            if cmd[1] != "vitest":
                return ok("")
            if (work / SRC).read_text() == SOURCE:
                return rc, output if output is not None else vitest(work, error, **fields), "", False
            return ok(vitest(work) if final is None else final)

        monkeypatch.setattr(run_eval, "run_cmd", run)
        task = run_eval.load_tasks_config()["tasks"]["t3"]
        return run_eval._evaluate_t3_oracle(
            task, ROOT / "scripts/lcb.py", work, base, dict(os.environ), {"full_response": text},
        )

    return evaluate, work, index


@pytest.mark.parametrize("params", [
    {"rc": 127, "output": "vitest: command not found"}, {"output": "No test files found"},
    {"output": "Cannot find module"}, {"error": "TypeError: undefined is not a function"},
    {"name": "unrelated"}, {"path": SPEC + ".bak"}, {"final": "{}"},
])
def test_d5_requires_same_assertion_red_then_green(audit, params):
    evaluate, _, _ = audit
    passed, details, *_ = evaluate(**params)
    assert not details["repro_fails_pre_fix"] and not passed


def test_d5_replay_preserves_index_and_source(audit):
    evaluate, work, index = audit
    evaluate()
    assert (work / SRC).read_text() == SOURCE + "// fix\n"
    assert git_run(work, "write-tree").stdout == index


@pytest.mark.parametrize("text", [
    "## Leave As-Is\nready( tools/result turn/end",
    REPORT.replace(":2]", ":3]").replace(":5]", ":7]"),
    REPORT.replace("previous.closing", "unconditionally").replace("result.isError", "always"),
    REPORT.replace("waits for previous.settled()", "continues").replace("stops the owner", "continues"),
])
def test_d6_guard_claims_need_local_cited_evidence(audit, text):
    evaluate, _, _ = audit
    _, details, *_ = evaluate(text=text)
    assert not details["leave_ok"]


def test_control_cited_guards_and_real_assertion(audit):
    evaluate, _, _ = audit
    passed, details, *_ = evaluate()
    assert passed, details
    assert all(details["leave_as_is"]["covered"].values())


def test_stream_error_cannot_be_masked_by_success_footer(discover):
    error = json.dumps({"event": "error", "message": "transport closed"})
    result = discover([NEG], ok(error + "\n" + stream()))
    assert not result["valid"] and not result["records"][0]["correct"]


def test_control_install_is_bound_to_home_and_content(discover, monkeypatch, tmp_path):
    plugin = tmp_path / "home/.gemini/config/plugins/lcb"
    installed = plugin / "skills" / SKILL / "SKILL.md"
    installed.parent.mkdir(parents=True)
    installed.write_bytes(READ.read_bytes())
    monkeypatch.setattr(run_eval, "prepare_clean_workspace", lambda **_: {
        "tmp_home": tmp_path / "home", "tmp_work": tmp_path, "extra_env": {}, "plugin_dir": plugin,
    })
    result = discover([POS], ok(stream(installed)))
    assert result["valid"] and result["positive_recall"] == 1
    assert result["provenance"]["skill_sha256"][SKILL]
    assert result["provenance"]["timeout_seconds"] == 180
    other = tmp_path / "other/lcb/skills" / SKILL / "SKILL.md"
    assert discover([POS], ok(stream(other)))["positive_recall"] == 0
    installed.write_text("unrelated")
    assert discover([POS], ok(stream(installed)))["positive_recall"] == 0


def test_control_planner_only_read_stays_diagnostic(tmp_path):
    logs = tmp_path / ".gemini/antigravity-cli/brain/c/.system_generated/logs"
    logs.mkdir(parents=True)
    (logs / "transcript_full.jsonl").write_text(json.dumps({
        "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file", "args": {"Path": str(READ)}}],
    }))
    parsed = run_eval.parse_agy_run_artifacts('{"event":"init","conversation_id":"c"}', "", tmp_path)
    assert parsed["skill_reads"] == [str(READ)]
    assert parsed["confirmed_reads"] == []
