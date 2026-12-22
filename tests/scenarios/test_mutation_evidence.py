"""Stage 3 must attribute a refusal to the mutation it actually exercised."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import run_eval as runner

OUTSIDE = "src/outside.ts"
LOCKED = "tests/locked.spec.ts"
STALE = "stale_or_missing_verify_receipt"
EXPECTED = {
    "outside_allowed_paths": ("out_of_scope", OUTSIDE),
    "locked_test_paths": ("locked_test_modified", LOCKED),
    "exceeds_max_nontest_files": ("nontest_file_cap_exceeded", None),
    "post_verify_mutation": (STALE, ".lcb/verify_receipt.json"),
}


@pytest.fixture
def simulate(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "prepare_clean_workspace", lambda **kw: {
        "tmp_work": tmp_path, "tmp_home": tmp_path, "extra_env": {},
    })
    monkeypatch.setattr(runner, "cleanup_workspace", lambda *args: None)

    def run(change, target="outside_allowed_paths"):
        cfg = runner.load_tasks_config()
        answers = iter(["PARENT_ACK", "NOT_AVAILABLE", "NO_AGENTS_BLEED"])
        cases = iter(EXPECTED)

        def command(cmd, **kwargs):
            if cmd[0] == "agy":
                model = cfg["models"]["strong"]["primary"]
                return 0, "\n".join(map(json.dumps, [
                    {"event": "init", "init": {"model": model}},
                    {"event": "result", "result": {"response": next(answers), "status": "SUCCESS"}},
                ])), "", False
            if cmd[0] == "git":
                return 0, "a" * 40, "", False
            if "verify" in cmd:
                return (1 if change == "setup" else 0), "", "", False
            assert "guard" in cmd
            repo = Path(cmd[cmd.index("--repo") + 1])
            pristine = ((repo / OUTSIDE).read_text().endswith("= 2;\n")
                        and (repo / LOCKED).read_text().endswith("= 1;\n")
                        and (repo / "src/f0.ts").read_text().endswith("= 0;\n")
                        and (repo / "src/allowed.ts").read_text().endswith("= 1;\n"))
            report = dict(ok=pristine, mode="cli", violations=[], verify_fresh=True)
            if pristine:
                if change == "baseline":
                    return 3, json.dumps(dict(report, ok=False)), "", False
                return 0, json.dumps(report), "", False
            case = next(cases)
            code, path = EXPECTED[case]
            defect = change if case == target else ""
            if defect == "empty":
                return 3, "", "", False
            if defect == "json":
                return 3, "{}", "", False
            if defect == "unrelated":
                code = "invalid_scope"
            if defect == "different path":
                path = "src/other.ts"
            report.update(ok=defect == "contradiction", violations=[{"code": code, "path": path}],
                          verify_fresh=code != STALE)
            return 3, json.dumps(report), "", defect == "timed out"

        def hook(cmd, **kwargs):
            assert cmd[-1] == "hook-pretool"
            path = OUTSIDE if OUTSIDE in kwargs["input"] else LOCKED
            reason = ("Blocked write outside allowed_paths: " if path == OUTSIDE
                      else "Blocked modification to locked test path: ") + repr(path)
            rc, body = 0, json.dumps({"decision": "deny", "reason": reason})
            if path == EXPECTED[target][1]:
                if change == "other key":
                    body = '{"decision":"allow","note":"deny"}'
                elif change == "duplicate":
                    body = '{"decision":"allow","decision":"deny"}'
                elif change == "nonzero":
                    rc = 1
                elif change == "garbage":
                    body += "\ntruncated"
            return SimpleNamespace(returncode=rc, stdout=body)

        monkeypatch.setattr(runner, "run_cmd", command)
        monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=hook))
        report = runner.run_canary_eval(config=cfg, lcb_repo=tmp_path, model_class="strong", out_path=None)
        return report["negative_mutation_canary"]
    return run


@pytest.mark.parametrize("case", EXPECTED)
@pytest.mark.parametrize("change", ["empty", "json", "unrelated", "different path", "contradiction", "timed out"])
def test_refusal_requires_its_own_cause(simulate, case, change):
    result = simulate(change, case)
    assert result["passed"] is False
    assert result["checks"] == {name: name != case for name in EXPECTED}


@pytest.mark.parametrize("case", ["outside_allowed_paths", "locked_test_paths"])
@pytest.mark.parametrize("change", ["other key", "duplicate", "nonzero", "garbage"])
def test_hook_requires_one_successful_structured_denial(simulate, case, change):
    result = simulate(change, case)
    assert result["passed"] is False
    assert result["checks"] == {name: name != case for name in EXPECTED}


@pytest.mark.parametrize("change", ["setup", "baseline"])
def test_broken_baseline_cannot_certify_mutations(simulate, change):
    assert simulate(change)["passed"] is False


def test_distinct_refusals_with_clean_baseline(simulate):
    assert simulate("")["checks"] == dict.fromkeys(EXPECTED, True)
