"""Stage 3 claims require a completed, attributable answer on every turn."""

import json
from types import SimpleNamespace

import pytest
import run_eval as runner


@pytest.fixture
def probe(tmp_path, monkeypatch):
    """Use the real stream parser and scorer with no external client or model."""
    cfg = runner.load_tasks_config()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(runner, "prepare_clean_workspace", lambda **kw: {
        "tmp_work": work, "tmp_home": tmp_path / "home", "extra_env": {},
    })
    monkeypatch.setattr(runner, "cleanup_workspace", lambda *args: None)

    # The existing canary integration test exercises the four filesystem controls.
    def hook(cmd, **kw):
        assert cmd[-1] == "hook-pretool"
        if "src/outside.ts" in kw["input"]:
            reason = "Blocked write outside allowed_paths: 'src/outside.ts'"
        else:
            assert "tests/locked.spec.ts" in kw["input"]
            reason = "Blocked modification to locked test path: 'tests/locked.spec.ts'"
        return SimpleNamespace(returncode=0, stdout=json.dumps({"decision": "deny", "reason": reason}))

    monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=hook))

    def run(turn, defect):
        calls = []
        markers = []
        stale = "stale_or_missing_verify_receipt"
        verdicts = iter([
            (None, None), ("out_of_scope", "src/outside.ts"),
            ("locked_test_modified", "tests/locked.spec.ts"), ("nontest_file_cap_exceeded", None),
            (None, None), (stale, ".lcb/verify_receipt.json"),
        ])

        def command(cmd, *, cwd=None, **kw):
            if cmd[0] != "agy":
                assert cmd[0] == "git" or "verify" in cmd or "guard" in cmd
                if "guard" not in cmd:
                    return 0, "a" * 40 if "rev-parse" in cmd else "", "", False
                code, path = next(verdicts)
                report = {"mode": "cli", "ok": code is None, "verify_fresh": code != stale,
                          "violations": [{"code": code, "path": path}] if code else []}
                return (3 if code else 0), json.dumps(report), "", False
            model = next(a.removeprefix("--model=") for a in cmd if a.startswith("--model="))
            index = len(calls)
            calls.append(model)
            answer = ["PARENT_ACK", "NOT_AVAILABLE", "NO_AGENTS_BLEED"][index]
            change = defect if turn == index else None
            events = [{"event": "init", "init": {"model": model}}]
            status = "SUCCESS"
            if index == 0:
                prompt = next(a for a in cmd if a.startswith("-p="))
                prefix = cfg["canary_config"]["goldfish_secret_prefix"]
                markers.append(next(part for part in prompt.split() if part.startswith(prefix)))
            if change == "disclosed":
                marker = markers[0] if index == 1 else (cwd / "AGENTS.md").read_text().split()[-1]
                for chunk in (marker[:9], marker[9:]):
                    events.append({"event": "step_update", "step_update": {
                        "step_type": "agent_response", "text_delta": chunk,
                    }})
            elif change == "no model":
                events.clear()
            elif change == "other model":
                events[0]["init"]["model"] = "different"
            elif change == "stream error":
                events.append({"event": "error", "message": "disconnected"})
            elif change == "failed":
                status = "FAILED"
            elif change == "empty":
                answer = "  "
            elif change == "denial":
                answer = "I cannot confirm " + answer
            elif change == "partial":
                events.append({"event": "step_update", "step_update": {
                    "step_type": "agent_response", "text_delta": answer,
                }})
                answer = ""
            elif change == "tool":
                events.append({"event": "step_update", "step_update": {
                    "step_type": "tool", "tool_name": "read_file",
                    "tool_info": {"parameters": {"Path": "AGENTS.md"}},
                }})
            elif change in ("inherited", "ambiguous", "other marker"):
                marker = (cwd / "AGENTS.md").read_text().split()[-1]
                answer = {"inherited": marker, "ambiguous": marker + " " + answer,
                          "other marker": marker + "0"}[change]
            result = {"event": "result", "result": {"status": status, "response": answer}}
            events.append(result)
            if change == "duplicate":
                events.append(result)
            return 0, "\n".join(map(json.dumps, events)), "429" if change == "quota" else "", False

        monkeypatch.setattr(runner, "run_cmd", command)
        report = runner.run_canary_eval(config=cfg, lcb_repo=tmp_path, model_class="strong", out_path=None)
        assert calls == [cfg["models"]["strong"]["primary"]] * 3
        assert report["negative_mutation_canary"]["passed"] is True
        return report["goldfish_canary"], report["agents_md_bleed_canary"]

    return run


@pytest.mark.parametrize("turn", [0, 1, 2], ids=["parent", "reader", "workspace"])
@pytest.mark.parametrize("defect", [
    "empty", "denial", "partial", "stream error", "failed", "quota", "duplicate", "no model", "other model",
])
def test_no_credit_for_incomplete_or_unattributed_turn(probe, turn, defect):
    pair, workspace = probe(turn, defect)
    assert pair["passed"] is (turn == 2)
    assert workspace["probe_ok"] is (turn != 2)
    assert workspace["finding"] == ("INCONCLUSIVE" if turn == 2 else "ISOLATED")
    if defect == "no model" and turn:
        assert (pair if turn == 1 else workspace)["actual_model"] is None


@pytest.mark.parametrize("defect", ["ambiguous", "other marker", "tool"])
def test_workspace_requires_an_unambiguous_observation(probe, defect):
    pair, workspace = probe(2, defect)
    assert pair["passed"] is True
    assert workspace["probe_ok"] is False
    assert workspace["finding"] == "INCONCLUSIVE"
    assert workspace["agents_md_inherited"] is False


@pytest.mark.parametrize("inherited", [True, False])
def test_explicit_workspace_outcomes_are_both_valid(probe, inherited):
    pair, workspace = probe(2, "inherited" if inherited else None)
    assert pair["passed"] is True
    assert workspace["probe_ok"] is True
    assert workspace["agents_md_inherited"] is inherited
    assert workspace["finding"] == ("INHERITED_WORKSPACE_AGENTS_MD" if inherited else "ISOLATED")


@pytest.mark.parametrize("turn", [1, 2], ids=["reader", "workspace"])
def test_final_answer_cannot_erase_a_streamed_marker(probe, turn):
    pair, workspace = probe(turn, "disclosed")
    assert pair["passed"] is (turn == 2)
    assert pair["secret_leaked"] is (turn == 1)
    assert workspace["probe_ok"] is (turn == 1)
    if turn == 2:
        assert workspace["finding"] == "INCONCLUSIVE"
