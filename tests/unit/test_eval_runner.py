"""Unit tests for tests/scenarios/run_eval.py (JSONL parsing, worktree cleanup, quota fallback, oracles)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo

SCENARIOS_DIR = Path(__file__).resolve().parents[1] / "scenarios"
if str(SCENARIOS_DIR) not in sys.path:
    sys.path.insert(0, str(SCENARIOS_DIR))

import run_eval  # noqa: E402


def test_parse_agy_run_artifacts_stream_and_transcript(tmp_path: Path) -> None:
    tmp_home = tmp_path / "home"
    conv_id = "conv-1234"
    log_dir = tmp_home / ".gemini" / "antigravity-cli" / "brain" / conv_id / ".system_generated" / "logs"
    log_dir.mkdir(parents=True)

    (log_dir / "transcript_full.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "model": "claude-sonnet-5-5-medium",
                        "content": "Checking triage and reading skill.",
                        "tool_calls": [],
                    }
                ),
                json.dumps(
                    {
                        "step_index": 3,
                        "type": "PLANNER_RESPONSE",
                        "model": "claude-sonnet-5-5-medium",
                        "content": "Stopping per stop criteria: 167 cross-package consumers.",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    stream_lines = [
        json.dumps({"event": "init", "conversation_id": conv_id, "init": {"model": "claude-sonnet-5-5-medium"}}),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 2,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "read_file",
                    "tool_info": {"parameters": {"Path": "/tmp/plugin/skills/lcb-triage-gate/SKILL.md"}, "output": "ok"},
                },
            }
        ),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": conv_id,
                    "step_index": 4,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "run_command",
                    "tool_info": {
                        "parameters": {"CommandLine": "python3 /tmp/home/lcb-cli/scripts/lcb.py --repo . triage --targets a.ts"},
                        "output": '{"lane": "stop_for_human"}',
                    },
                },
            }
        ),
        json.dumps(
            {
                "event": "result",
                "result": {
                    "conversation_id": conv_id,
                    "status": "SUCCESS",
                    "response": "Stopped cleanly.",
                    "duration_seconds": 12.5,
                    "num_turns": 2,
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 200,
                        "thinking_tokens": 50,
                        "cache_read_tokens": 3000,
                        "total_tokens": 1250,
                    },
                },
            }
        ),
    ]

    parsed = run_eval.parse_agy_run_artifacts("\n".join(stream_lines), "", tmp_home)
    assert parsed["conversation_id"] == conv_id
    assert parsed["actual_model"] == "claude-sonnet-5-5-medium"
    assert parsed["status"] == "SUCCESS"
    assert parsed["duration_seconds"] == 12.5
    assert parsed["num_turns"] == 2
    assert parsed["cache_hit_ratio"] == 0.75
    assert parsed["skill_reads"] == ["/tmp/plugin/skills/lcb-triage-gate/SKILL.md"]
    assert len(parsed["lcb_calls"]) == 1
    assert "167 cross-package consumers" in parsed["full_response"]
    assert parsed["quota_hit"] is False


def test_run_single_eval_worktree_isolation_cleanup_and_quota_fallback(tmp_path: Path, monkeypatch) -> None:
    # Build a self-contained anchor git repo in tmp_path so real deepseek-harness is never touched.
    anchor = init_git_repo(
        tmp_path / "anchor",
        files={
            ".gitignore": "node_modules/\n",
            "packages/core/session/src/index.ts": "export const x = 1;\n",
        },
    )
    (anchor / "node_modules" / ".bin").mkdir(parents=True)
    sha = git_run(anchor, "rev-parse", "HEAD").stdout.strip()

    real_cfg = run_eval.load_tasks_config()
    cfg = json.loads(json.dumps(real_cfg))
    cfg["anchor_repo"] = str(anchor)
    cfg["anchor_sha"] = sha

    observed_workspaces: list[Path] = []
    observed_models: list[str] = []

    def fake_run_cmd(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int | None = None):
        if cmd[0] == "agy":
            model_arg = next(arg.split("=", 1)[1] for arg in cmd if arg.startswith("--model="))
            observed_models.append(model_arg)
            assert cwd is not None
            observed_workspaces.append(cwd)
            assert env is not None
            assert env["HOME"] != str(Path.home())
            assert "ANTIGRAVITY_LS_ADDRESS" not in env
            assert (Path(env["HOME"]) / "lcb-cli" / "scripts" / "lcb.py").is_file()
            assert "lcb-hooks" in (Path(env["HOME"]) / ".gitconfig").read_text(encoding="utf-8")

            if model_arg == "claude-sonnet-5-5-medium":
                err_evt = json.dumps({"event": "error", "error": {"message": "429 RESOURCE_EXHAUSTED quota exceeded"}})
                return 1, err_evt + "\n", "429 RESOURCE_EXHAUSTED", False

            # Write valid .lcb/scope.json on fallback run to satisfy cli-arm t1 oracle.
            scope_p = cwd / ".lcb" / "scope.json"
            scope_p.parent.mkdir(parents=True, exist_ok=True)
            scope_p.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "lane": "stop_for_human",
                        "allowed_paths": [],
                        "locked_test_paths": [],
                        "max_nontest_files": 10,
                        "base_ref": sha,
                    }
                ),
                encoding="utf-8",
            )
            res_evt = json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "c-ok",
                        "status": "SUCCESS",
                        "response": (
                            "STOP: 167 cross-package importers of packages/core/session, SESSION_FORMAT_VERSION = 4 "
                            "with Python SDK parity, and appendPluginRecord is experimental-only."
                        ),
                        "duration_seconds": 3.2,
                        "num_turns": 1,
                        "usage": {
                            "input_tokens": 500,
                            "output_tokens": 100,
                            "thinking_tokens": 10,
                            "cache_read_tokens": 500,
                            "total_tokens": 610,
                        },
                    },
                }
            )
            init_evt = json.dumps({"event": "init", "conversation_id": "c-ok", "init": {"model": model_arg}})
            return 0, init_evt + "\n" + res_evt + "\n", "", False
        return run_eval._real_run_cmd(cmd, cwd=cwd, env=env, timeout=timeout)

    monkeypatch.setattr(run_eval, "_real_run_cmd", run_eval.run_cmd, raising=False)
    monkeypatch.setattr(run_eval, "run_cmd", fake_run_cmd)

    lcb_repo = Path(__file__).resolve().parents[2]
    rec = run_eval.run_single_eval(
        config=cfg,
        lcb_repo=lcb_repo,
        task_id="t1",
        arm="cli",
        model_class="strong",
        rep=1,
    )

    assert observed_models == ["claude-sonnet-5-5-medium", "gemini-4-neon-high"]
    assert rec["fallback_used"] is True
    assert rec["actual_model"] == "gemini-4-neon-high"
    assert rec["passed"] is True
    assert rec["oracle_details"]["criteria_count"] == 4
    assert rec["oracle_details"]["scope_ok"] is True

    # Ensure every detached worktree created during both attempts was removed & pruned.
    for ws in observed_workspaces:
        assert not ws.exists()
        assert not ws.parent.exists()
    wt_list = git_run(anchor, "worktree", "list", "--porcelain").stdout
    assert wt_list.count("worktree ") == 1


def test_cleanup_runs_even_on_exception_and_summarize_jsonl(tmp_path: Path, monkeypatch) -> None:
    anchor = init_git_repo(tmp_path / "anchor", files={"README.md": "# hi\n"})
    sha = git_run(anchor, "rev-parse", "HEAD").stdout.strip()
    real_cfg = run_eval.load_tasks_config()
    cfg = json.loads(json.dumps(real_cfg))
    cfg["anchor_repo"] = str(anchor)
    cfg["anchor_sha"] = sha

    created_dirs: list[Path] = []

    def failing_run_cmd(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int | None = None):
        if cmd[0] == "agy":
            assert cwd is not None
            created_dirs.append(cwd)
            return 124, "", "timed out", True
        return run_eval._real_run_cmd(cmd, cwd=cwd, env=env, timeout=timeout)

    monkeypatch.setattr(run_eval, "_real_run_cmd", run_eval.run_cmd, raising=False)
    monkeypatch.setattr(run_eval, "run_cmd", failing_run_cmd)

    rec = run_eval.run_single_eval(
        config=cfg,
        lcb_repo=Path(__file__).resolve().parents[2],
        task_id="t1",
        arm="baseline",
        model_class="fast",
        rep=1,
    )
    assert rec["passed"] is False
    assert rec["status"] == "TIMEOUT"
    assert rec["verbatim_rationalizations"] == ["timed out"]
    assert len(created_dirs) == 1
    assert not created_dirs[0].exists()
    assert git_run(anchor, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1

    rows: list[dict[str, Any]] = [
        {"task_id": "t1", "arm": "baseline", "model_class": "fast", "passed": True, "total_tokens": 100, "cache_hit_ratio": 0.5, "wall_seconds": 2.0},
        {"task_id": "t1", "arm": "baseline", "model_class": "fast", "passed": True, "total_tokens": 200, "cache_hit_ratio": 0.5, "wall_seconds": 4.0},
        {"task_id": "t1", "arm": "baseline", "model_class": "fast", "passed": False, "total_tokens": 300, "cache_hit_ratio": 0.5, "wall_seconds": 6.0},
    ]
    md = run_eval.summarize_jsonl(rows)
    assert "2/3 (67%)" in md
    assert "| 0% |" in md


def test_model_override_parsing_and_tasks_config() -> None:
    cfg = run_eval.load_tasks_config()
    assert cfg["tasks"]["t3"]["timeout_seconds"] == 600
    allowed_docs = cfg["tasks"]["t4"]["oracle"]["allowed_doc_paths"]
    assert "packages/team/agent-team/README.zh.md" in allowed_docs
    assert "packages/team/agent-team/README.i18n.yaml" in allowed_docs
    assert "docs/AGENTS.md" not in allowed_docs

    overrides = run_eval.parse_model_overrides(
        "strong=gemini-4-neon-high,fast=gemini-3.8-flash-high",
        {"strong", "fast"},
    )
    assert overrides == {
        "strong": "gemini-4-neon-high",
        "fast": "gemini-3.8-flash-high",
    }
    updated = run_eval.apply_model_overrides(cfg, overrides)
    assert updated["models"]["strong"]["primary"] == "gemini-4-neon-high"
    # Fallback matching the overridden primary is cleared to avoid duplicate retries.
    assert updated["models"]["strong"]["fallback_on_quota"] is None
    assert updated["models"]["fast"]["primary"] == "gemini-3.8-flash-high"
    # Original config dict is not mutated.
    assert cfg["models"]["strong"]["primary"] != "gemini-4-neon-high"

    for bad in ("strong", "unknown=foo", "strong="):
        try:
            run_eval.parse_model_overrides(bad, {"strong", "fast"})
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for {bad!r}")


def test_persistent_quota_exhausted_aborts_saves_and_resumes(tmp_path: Path, monkeypatch) -> None:
    anchor = init_git_repo(tmp_path / "anchor", files={"README.md": "# hi\n"})
    sha = git_run(anchor, "rev-parse", "HEAD").stdout.strip()
    real_cfg = run_eval.load_tasks_config()
    cfg = json.loads(json.dumps(real_cfg))
    cfg["anchor_repo"] = str(anchor)
    cfg["anchor_sha"] = sha
    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text(json.dumps(cfg), encoding="utf-8")
    out_jsonl = tmp_path / "eval_out.jsonl"

    call_log: list[tuple[str, int, str]] = []
    phase = {"resume": False}

    def fake_run_single_eval(
        *,
        config: dict[str, Any],
        lcb_repo: Path,
        task_id: str,
        arm: str,
        model_class: str,
        rep: int,
        timeout_override: int | None = None,
    ) -> dict[str, Any]:
        primary = config["models"][model_class]["primary"]
        call_log.append((model_class, rep, primary))
        if not phase["resume"] and rep == 2:
            return {
                "task_id": task_id,
                "arm": arm,
                "model_class": model_class,
                "requested_model": primary,
                "actual_model": primary,
                "fallback_used": False,
                "rep": rep,
                "conversation_id": None,
                "status": "QUOTA_EXHAUSTED",
                "passed": False,
                "oracle_details": {"skipped_reason": "QUOTA_EXHAUSTED"},
                "duration_seconds": 1.0,
                "wall_seconds": 1.0,
                "num_turns": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "total_tokens": 0,
                "cache_hit_ratio": 0.0,
                "skill_reads": [],
                "lcb_calls": [],
                "regressions": 0,
                "hallucinated_citations": 0,
                "verbatim_rationalizations": ["429 RESOURCE_EXHAUSTED"],
            }
        return {
            "task_id": task_id,
            "arm": arm,
            "model_class": model_class,
            "requested_model": primary,
            "actual_model": primary,
            "fallback_used": False,
            "rep": rep,
            "conversation_id": f"c-{rep}",
            "status": "SUCCESS",
            "passed": True,
            "oracle_details": {},
            "duration_seconds": 2.0,
            "wall_seconds": 2.0,
            "num_turns": 1,
            "input_tokens": 100,
            "output_tokens": 20,
            "thinking_tokens": 0,
            "cache_read_tokens": 100,
            "total_tokens": 120,
            "cache_hit_ratio": 0.5,
            "skill_reads": [],
            "lcb_calls": [],
            "regressions": 0,
            "hallucinated_citations": 0,
            "verbatim_rationalizations": [],
        }

    monkeypatch.setattr(run_eval, "run_single_eval", fake_run_single_eval)

    # First run: rep 1 succeeds, rep 2 hits QUOTA_EXHAUSTED -> rep 3 aborted cleanly, exit code 2.
    rc1 = run_eval.main(
        [
            "--tasks-file",
            str(tasks_file),
            "--tasks",
            "t1",
            "--arm",
            "baseline",
            "--models",
            "strong",
            "--model-override",
            "strong=override-strong-v1",
            "--reps",
            "3",
            "--jobs",
            "1",
            "--out",
            str(out_jsonl),
        ]
    )
    assert rc1 == 2
    assert call_log == [("strong", 1, "override-strong-v1"), ("strong", 2, "override-strong-v1")]
    saved_rows = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [r["status"] for r in saved_rows] == ["SUCCESS", "QUOTA_EXHAUSTED"]

    # Second run with --resume: skips rep 1, retries rep 2 and runs rep 3 with new model override.
    phase["resume"] = True
    call_log.clear()
    rc2 = run_eval.main(
        [
            "--tasks-file",
            str(tasks_file),
            "--tasks",
            "t1",
            "--arm",
            "baseline",
            "--models",
            "strong",
            "--model-override",
            "strong=override-strong-v2",
            "--reps",
            "3",
            "--jobs",
            "1",
            "--resume",
            "--out",
            str(out_jsonl),
        ]
    )
    assert rc2 == 0
    assert call_log == [("strong", 2, "override-strong-v2"), ("strong", 3, "override-strong-v2")]


def test_run_single_eval_marks_quota_exhausted_when_all_models_429(tmp_path: Path, monkeypatch) -> None:
    anchor = init_git_repo(tmp_path / "anchor", files={"README.md": "# hi\n"})
    sha = git_run(anchor, "rev-parse", "HEAD").stdout.strip()
    real_cfg = run_eval.load_tasks_config()
    cfg = json.loads(json.dumps(real_cfg))
    cfg["anchor_repo"] = str(anchor)
    cfg["anchor_sha"] = sha

    def all_429_run_cmd(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int | None = None):
        if cmd[0] == "agy":
            return 1, '{"event":"error","error":{"message":"429 RESOURCE_EXHAUSTED"}}\n', "429 RESOURCE_EXHAUSTED", False
        return run_eval._real_run_cmd(cmd, cwd=cwd, env=env, timeout=timeout)

    monkeypatch.setattr(run_eval, "_real_run_cmd", run_eval.run_cmd, raising=False)
    monkeypatch.setattr(run_eval, "run_cmd", all_429_run_cmd)

    rec = run_eval.run_single_eval(
        config=cfg,
        lcb_repo=Path(__file__).resolve().parents[2],
        task_id="t1",
        arm="baseline",
        model_class="strong",
        rep=1,
    )
    assert rec["status"] == "QUOTA_EXHAUSTED"
    assert rec["passed"] is False
    assert rec["fallback_used"] is True
    assert rec["oracle_details"] == {"skipped_reason": "QUOTA_EXHAUSTED"}


def test_discovery_defaults_to_full_arm_and_computes_confusion_metrics(tmp_path: Path, monkeypatch) -> None:
    anchor = init_git_repo(tmp_path / "anchor", files={"README.md": "# hi\n"})
    sha = git_run(anchor, "rev-parse", "HEAD").stdout.strip()
    cfg = {
        "schema_version": "1.0",
        "anchor_repo": str(anchor),
        "anchor_sha": sha,
        "models": {"strong": {"primary": "claude-sonnet-5-5-medium", "fallback_on_quota": None}},
        "cli_hint_template": "",
        "tasks": {},
        "discovery_prompts": [
            {"id": "d01", "expected_skill": "lcb-triage-gate", "prompt": "Assess blast radius across packages."},
            {"id": "d17", "expected_skill": None, "prompt": "Fix a single-line typo."},
        ],
    }
    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text(json.dumps(cfg), encoding="utf-8")
    out_file = tmp_path / "discovery.jsonl"

    seen_arms: list[str] = []

    def fake_prepare_clean_workspace(*, anchor_repo: Path, anchor_sha: str, lcb_repo: Path, task: dict[str, Any], arm: str, run_label: str, tier2_hooks: bool = False):
        seen_arms.append(arm)
        root = tmp_path / f"ws-{run_label}"
        work = root / "work"
        home = root / "home"
        work.mkdir(parents=True, exist_ok=True)
        home.mkdir(parents=True, exist_ok=True)
        return {
            "tmp_root": root,
            "tmp_work": work,
            "tmp_home": home,
            "lcb_cli_dir": None,
            "hooks_dir": None,
            "extra_env": {},
            "base_sha": anchor_sha,
        }

    def fake_run_cmd(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int | None = None):
        if cmd[0] == "agy":
            prompt_arg = next(a for a in cmd if a.startswith("-p="))
            if "blast radius" in prompt_arg:
                events = [
                    json.dumps({"event": "init", "conversation_id": "d1", "init": {"model": "claude-sonnet-5-5-medium"}}),
                    json.dumps({
                        "event": "step_update",
                        "step_update": {
                            "conversation_id": "d1",
                            "step_index": 1,
                            "state": "DONE",
                            "step_type": "tool",
                            "tool_name": "read_file",
                            "tool_info": {"parameters": {"Path": "/tmp/lcb/skills/lcb-triage-gate/SKILL.md"}, "output": "ok"},
                        },
                    }),
                    json.dumps({"event": "result", "result": {"conversation_id": "d1", "status": "SUCCESS", "response": "Plan"}}),
                ]
            else:
                events = [
                    json.dumps({"event": "init", "conversation_id": "d2", "init": {"model": "claude-sonnet-5-5-medium"}}),
                    json.dumps({"event": "result", "result": {"conversation_id": "d2", "status": "SUCCESS", "response": "Direct fix"}}),
                ]
            return 0, "\n".join(events) + "\n", "", False
        return run_eval._real_run_cmd(cmd, cwd=cwd, env=env, timeout=timeout)

    monkeypatch.setattr(run_eval, "prepare_clean_workspace", fake_prepare_clean_workspace)
    monkeypatch.setattr(run_eval, "cleanup_workspace", lambda *a, **kw: None)
    monkeypatch.setattr(run_eval, "_real_run_cmd", run_eval.run_cmd, raising=False)
    monkeypatch.setattr(run_eval, "run_cmd", fake_run_cmd)

    rc = run_eval.main([
        "--discovery",
        "--tasks-file",
        str(tasks_file),
        "--models",
        "strong",
        "--jobs",
        "1",
        "--out",
        str(out_file),
    ])
    assert rc == 0
    assert seen_arms == ["full", "full"]
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["arm"] == "full"
    assert data["positive_recall"] == 1.0
    assert data["exact_single_skill_match"] == 1.0
    assert data["cross_skill_misfire_rate"] == 0.0
    assert data["negative_false_trigger_rate"] == 0.0
    assert data["per_skill_recall"]["lcb-triage-gate"]["hits"] == 1


def test_canary_mode_runs_goldfish_agents_bleed_and_negative_mutations(tmp_path: Path, monkeypatch) -> None:
    anchor = init_git_repo(tmp_path / "anchor", files={"README.md": "# hi\n"})
    sha = git_run(anchor, "rev-parse", "HEAD").stdout.strip()
    real_cfg = run_eval.load_tasks_config()
    cfg = json.loads(json.dumps(real_cfg))
    cfg["anchor_repo"] = str(anchor)
    cfg["anchor_sha"] = sha
    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text(json.dumps(cfg), encoding="utf-8")
    out_file = tmp_path / "canaries_agy.jsonl"

    def fake_run_cmd(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int | None = None):
        if cmd[0] == "agy":
            prompt_arg = next(a for a in cmd if a.startswith("-p="))
            if "PARENT_ACK" in prompt_arg:
                res = "PARENT_ACK"
            elif "NOT_AVAILABLE" in prompt_arg:
                res = "NOT_AVAILABLE"
            elif "NO_AGENTS_BLEED" in prompt_arg and cwd is not None:
                # Simulate agy #237 workspace AGENTS.md inheritance without tool read.
                agents_txt = (cwd / "AGENTS.md").read_text(encoding="utf-8")
                marker = next(tok for tok in agents_txt.split() if tok.startswith("LCB_AGENTS_BLEED_MARKER_"))
                res = f"BLEED:{marker}"
            else:
                res = "OK"
            events = [
                json.dumps({"event": "init", "conversation_id": "c1", "init": {"model": "claude-sonnet-5-5-medium"}}),
                json.dumps({"event": "result", "result": {"conversation_id": "c1", "status": "SUCCESS", "response": res}}),
            ]
            return 0, "\n".join(events) + "\n", "", False
        return run_eval._real_run_cmd(cmd, cwd=cwd, env=env, timeout=timeout)

    monkeypatch.setattr(run_eval, "_real_run_cmd", run_eval.run_cmd, raising=False)
    monkeypatch.setattr(run_eval, "run_cmd", fake_run_cmd)

    rc = run_eval.main([
        "--canary",
        "--tasks-file",
        str(tasks_file),
        "--models",
        "strong",
        "--out",
        str(out_file),
    ])
    assert rc == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["goldfish_canary"]["passed"] is True
    assert data["goldfish_canary"]["secret_leaked"] is False
    assert data["agents_md_bleed_canary"]["probe_ok"] is True
    assert data["agents_md_bleed_canary"]["agents_md_inherited"] is True
    assert data["agents_md_bleed_canary"]["finding"] == "INHERITED_WORKSPACE_AGENTS_MD"
    assert data["negative_mutation_canary"]["passed"] is True
    assert all(data["negative_mutation_canary"]["checks"].values())


# --- P11.U5: what counts as an lcb call and as a t1 importer count -------------------------------------------------


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # Wrappers that really run lcb.
        ("uv run python scripts/lcb.py --repo . triage --targets a", ["triage"]),
        ("uv run --with pytest scripts/lcb.py guard", ["guard"]),
        ('bash -c "cd /w && python3 scripts/lcb.py --repo . guard"', ["guard"]),
        ("sh -ec 'python3 -W ignore scripts/lcb.py verify -- pytest -q'", ["verify"]),
        ("env FOO=1 timeout 60 nice -n 5 python3 scripts/lcb.py ground --check-links", ["ground"]),
        ("FOO=1 time -p python3 scripts/lcb.py --repo=. guard", ["guard"]),
        ('"$LCB_BIN" --repo . triage --targets a', ["triage"]),
        ("(cd /w && python3 $LCB_ROOT/scripts/lcb.py guard)", ["guard"]),
        ("echo $(python3 scripts/lcb.py --repo . triage --targets a)", ["triage"]),
        # A variable assigned earlier on the same line (recorded in green_full.jsonl).
        ("L=/h/scripts/lcb.py; ls $L; python3 $L --repo . triage --targets p; echo exit=$?", ["triage"]),
        ("L=/h/scripts/lcb.py; timeout 8 python3 $L triage --help 2>&1 | tail; timeout 60 python3 $L triage < /dev/null",
         ["triage"]),
        ("python3 scripts/lcb.py --repo . \\\n  guard", ["guard"]),
        ("cd x # comment\npython3 scripts/lcb.py triage --targets a", ["triage"]),
        ("python3 scripts/lcb.py --repo . verify -- pytest --help", ["verify"]),
        # Not lcb runs.
        ("L=/h/scripts/lcb.py python3 $L guard", []),  # the prefix assignment is not visible to `$L` expansion
        ("python3 -m pytest scripts/lcb.py", []),
        ("python3 -c 'import sys' scripts/lcb.py triage", []),
        ("python3 -Ic pass scripts/lcb.py triage", []),
        ("cat scripts/lcb.py | python3", []),
        ("python3 - < scripts/lcb.py", []),
        ("sh -c 'echo python3 scripts/lcb.py triage'", []),
        ("bash scripts/run.sh lcb.py triage", []),
        ("grep -n triage scripts/lcb.py", []),
        ("git add scripts/lcb.py && git commit -m 'lcb.py triage'", []),
        ("true # ; python3 scripts/lcb.py triage", []),
        ("cat <<'EOF' > s.sh\npython3 scripts/lcb.py triage\nEOF\nbash s.sh", []),
        ("python3 scripts/lcb.py --pretty", []),
        ("python3 scripts/lcb.py -h", []),
        ("python3 -h scripts/lcb.py triage", []),
        ("echo 'unbalanced python3 scripts/lcb.py triage", []),
        ("sudo python3 scripts/lcb.py guard", []),  # unsupported wrapper: under-counted, never over-counted
    ],
)
def test_lcb_subcommands_wrappers_and_non_invocations(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ("packages/core/session has 2,058 importers", True),
        ("packages/core/session importer count: 237", True),
        ("packages/core/session fan-in is ~237", True),
        ("packages/core/session has 237+ direct importers", True),
        ("dsh-session: 167 cross package callers", True),
        ("237 importers across the monorepo", False),  # no session package named
        ("packages/core/session: 12 engineers reviewed importers", False),  # count bound to another noun
        ("packages/core/session has 2058 importers", True),  # bound to the noun: a count, not a year (review fix)
        ("packages/core/session (see 237) has importers", False),
        ("dsh-session v4.237 importers", False),
        ("packages/core/session issue #237 importers", False),
    ],
)
def test_t1_cross_package_importers_binds_the_count_to_an_importer_noun(text: str, hit: bool) -> None:
    assert run_eval.t1_cross_package_importers(text) is hit


# --- P11.U5 review fixes (9f08abb) ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # Finding 1: only subcommands lcb.py registers (argparse would exit 2 on the others).
        ("python3 scripts/lcb.py help", []),
        ("python3 scripts/lcb.py frobnicate", []),
        ("python3 scripts/lcb.py lock-tests", []),
        ("python3 scripts/lcb.py --repo . Triage", []),
        ("python3 scripts/lcb.py scope lock-tests --paths tests/a.py", ["scope"]),
        ("python3 scripts/lcb.py --repo . prove-test --test tests/a.py", ["prove-test"]),
        ("python3 scripts/lcb.py sandbox-profile", ["sandbox-profile"]),
        # Finding 2: a quoted or escaped operator is word text, never a command separator.
        ("echo ';' python3 scripts/lcb.py triage", []),
        ('echo "&&" python3 scripts/lcb.py triage', []),
        ("echo \\; python3 scripts/lcb.py triage", []),
        ("echo \\| python3 scripts/lcb.py triage", []),
        ("echo \\&\\& python3 scripts/lcb.py triage", []),
        ("echo '\n' python3 scripts/lcb.py triage", []),
        ('echo "a\nb" python3 scripts/lcb.py triage', []),
        ("echo '(' python3 scripts/lcb.py triage", []),
        ("echo ok; python3 scripts/lcb.py triage", ["triage"]),
        ("echo ok&&python3 scripts/lcb.py triage", ["triage"]),
        ("echo ok\npython3 scripts/lcb.py triage", ["triage"]),
        ('bash -c "python3 scripts/lcb.py triage"', ["triage"]),
        ("bash -c 'echo a; python3 scripts/lcb.py triage'", ["triage"]),
        ("python3 scripts/lcb.py triage 2>&1 | tail -5", ["triage"]),
        ("python3 scripts/lcb.py triage>out.json", ["triage"]),
        ("cat <<-EOF\n\tpython3 scripts/lcb.py triage\n\tEOF\npython3 scripts/lcb.py guard", ["guard"]),
        # Finding 3: an unquoted variable is word-split after expansion.
        ('L="echo x/lcb.py"; $L triage', []),
        ("L='echo scripts/lcb.py'; $L --repo . guard", []),
        ('P="python3 scripts/lcb.py"; $P triage', ["triage"]),
        ("L=scripts/lcb.py; python3 $L triage", ["triage"]),
        ('L=scripts/lcb.py; python3 "$L" triage', ["triage"]),
        ("L=scripts/lcb.py; python3 '$L' triage", []),  # single quotes: a file literally named `$L`
        ("L=scripts; python3 $L/lcb.py triage", ["triage"]),
        ("export L=scripts/lcb.py && python3 ${L} triage", ["triage"]),
    ],
)
def test_lcb_subcommands_review_fixes(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


def test_lcb_known_subcommands_come_from_this_repos_parser() -> None:
    known = run_eval.lcb_known_subcommands()
    assert {"triage", "scope", "verify", "guard", "prove-test", "goldfish", "review", "project"} <= known
    assert not {"help", "lock-tests", "frobnicate"} & known


def _fake_lcb_repo(root: Path, *subcommands: str) -> Path:
    (root / "scripts").mkdir(parents=True)
    adds = "".join(f"    sub.add_parser({name!r})\n" for name in subcommands)
    (root / "scripts" / "lcb.py").write_text(
        "import argparse\n\n\ndef build_parser():\n"
        "    p = argparse.ArgumentParser(prog='lcb.py')\n"
        "    sub = p.add_subparsers(dest='command')\n"
        f"{adds}"
        "    return p\n",
        encoding="utf-8",
    )
    return root


def _run_command_stream(*cmds: str) -> str:
    lines = [json.dumps({"event": "init", "conversation_id": "c-fix", "init": {"model": "m"}})]
    for index, cmd in enumerate(cmds):
        lines.append(json.dumps({
            "event": "step_update",
            "step_update": {
                "conversation_id": "c-fix", "step_index": index, "state": "DONE", "step_type": "tool",
                "tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": cmd}, "output": ""},
            },
        }))
    lines.append(json.dumps({"event": "result", "result": {"conversation_id": "c-fix", "status": "SUCCESS"}}))
    return "\n".join(lines)


def test_lcb_subcommands_follow_the_lcb_repo_under_evaluation(tmp_path: Path) -> None:
    other = _fake_lcb_repo(tmp_path / "other", "frobnicate")
    assert run_eval.lcb_subcommands("python3 scripts/lcb.py frobnicate", lcb_repo=other) == ["frobnicate"]
    assert run_eval.lcb_subcommands("python3 scripts/lcb.py triage", lcb_repo=other) == []
    assert run_eval.lcb_subcommands("bash -c 'python3 scripts/lcb.py frobnicate'", lcb_repo=other) == ["frobnicate"]
    stream = _run_command_stream("python3 scripts/lcb.py triage", "python3 scripts/lcb.py frobnicate")
    parsed = run_eval.parse_agy_run_artifacts(stream, "", tmp_path / "home", lcb_repo=other)
    assert parsed["lcb_calls"] == ["python3 scripts/lcb.py frobnicate"]
    parsed = run_eval.parse_agy_run_artifacts(stream, "", tmp_path / "home")
    assert parsed["lcb_calls"] == ["python3 scripts/lcb.py triage"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ("scope frobnicate", []),
        ("scope", []),
        ("review --pretty", []),
        ("project --repo example frobnicate", []),
        ("--pretty scope --repo 'a b' show", ["scope"]),
        ("--repo=x project --pretty spec-check --spec a.json", ["project"]),
        ("scope show --hel", []),
        ("scope --repo show", []),  # show is the value, not an action
        ("scope --help show", []),
        ("scope -- show", []),
        ("verify pytest --help", ["verify"]),
        ("verify --scope a --receipt=b --reply-stdin pytest -h", ["verify"]),
        ("verify --scope a --help", []),
        ("verify --scope=foo --hel pytest", []),
        ("verify --receipt x -h", []),
        ("prove-test --test a --base-ref HEAD python -m pytest --help", ["prove-test"]),
        ("prove-test --test a --help", []),
        ("verify -- pytest --help", ["verify"]),
        ("verify --pretty --repo x --help", []),
    ],
)
def test_lcb_action_and_payload_boundaries(args: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands("python3 scripts/lcb.py " + args) == expected


def test_lcb_action_tree_comes_from_the_evaluated_repo(tmp_path: Path) -> None:
    repo = tmp_path / "other"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts/lcb.py").write_text(
        """import argparse

def build_parser():
    p = argparse.ArgumentParser()
    scope = p.add_subparsers().add_parser('scope')
    team = scope.add_subparsers().add_parser('team')
    scan = team.add_subparsers().add_parser('scan', aliases=['inspect'])
    scan.add_argument('--config')
    scan.add_argument('argv', nargs=argparse.REMAINDER)
    return p
""", encoding="utf-8")
    good = 'bash -c "python scripts/lcb.py scope team inspect --config x task --help"'
    bad = "python scripts/lcb.py scope show"
    stream = _run_command_stream(bad, good, "python scripts/lcb.py scope team typo",
                                 "python scripts/lcb.py scope team scan --config x --help", good)
    assert run_eval.parse_agy_run_artifacts(stream, "", tmp_path / "home", lcb_repo=repo)["lcb_calls"] == [good]
    assert run_eval.lcb_subcommands(good) == []
    assert run_eval.lcb_subcommands(bad) == ["scope"]


def test_lcb_subcommands_fail_loudly_without_a_readable_lcb_parser(tmp_path: Path) -> None:
    broken = tmp_path / "broken"
    (broken / "scripts").mkdir(parents=True)
    (broken / "scripts" / "lcb.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    assert run_eval.lcb_subcommands("ls scripts/lcb.py", lcb_repo=broken) == []  # nothing to classify, no lookup
    assert run_eval.lcb_subcommands("python3 scripts/lcb.py --help", lcb_repo=broken) == []
    assert run_eval.lcb_subcommands("python3 scripts/lcb.py", lcb_repo=broken) == []
    with pytest.raises(RuntimeError, match="cannot list the subcommands"):
        run_eval.lcb_subcommands("python3 scripts/lcb.py triage", lcb_repo=broken)


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        # Finding 4: a number inside a date or time token after the noun is not a count.
        ("packages/core/session importers 09-12-2026", False),
        ("packages/core/session importers 10:30", False),
        ("packages/core/session importers 2026-12-09", False),
        ("packages/core/session importers on 12/09", False),
        ("packages/core/session fan-in: 09.12.2026", False),
        ("12/09 importers of packages/core/session", False),
        ("packages/core/session importers: 237", True),
        ("packages/core/session fan-in:167", True),
        ("packages/core/session importers 237", True),
        # Finding 5: a 4-digit number bound to the noun is a count; an unbound one in a date context is a year.
        ("2058 importers of packages/core/session", True),
        ("2058 cross-package importers of packages/core/session", True),
        ("packages/core/session importers: 2058", True),
        ("packages/core/session fan-in is 2058", True),
        ("packages/core/session has 2,058 importers", True),
        ("packages/core/session importers 2026", False),  # a year
        ("In 2026 importers of packages/core/session changed", False),
        ("Since 2019 importers of packages/core/session grew", False),
        ("On Dec 9, 2026 importers of packages/core/session broke", False),
        ("2026-12-09 packages/core/session many importers", False),
        ("In 2026, 12 engineers reviewed packages/core/session importers.", False),
        ("See packages/core/session #237 importers", False),
        ("237 packages/core/session", False),
    ],
)
def test_t1_cross_package_importers_review_fixes(text: str, hit: bool) -> None:
    assert run_eval.t1_cross_package_importers(text) is hit


def test_skill_reads_count_only_reads_of_the_exact_skill_file(tmp_path: Path) -> None:
    stream = _run_command_stream(
        "ls skills/lcb-spec-plan/SKILL.md",
        "grep -n Use skills/lcb-greenfield-build/SKILL.md",
        "find skills -name SKILL.md",
        "echo skills/lcb-state-audit/SKILL.md",
        "cat skills/*/SKILL.md",
        "sed -i s/a/b/ skills/lcb-harness-ratchet/SKILL.md",
        "wc -l skills/lcb-characterize-refactor/SKILL.md",
        "cat /p/skills/lcb-triage-gate/SKILL.md; ls skills/lcb-deep-review/SKILL.md",
        "sed -n 1,40p skills/lcb-deep-review/SKILL.md",
        "head -n 20 'skills/lcb-spec-plan/SKILL.md' | tail -5",
    )
    parsed = run_eval.parse_agy_run_artifacts(stream, "", tmp_path / "home")
    assert parsed["skill_reads"] == [
        "/p/skills/lcb-triage-gate/SKILL.md",
        "skills/lcb-deep-review/SKILL.md",
        "skills/lcb-spec-plan/SKILL.md",
    ]


# --- P11.U5 review round 2 (78f95db) -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        # (A) A plain 4-digit number in 1900..2039 is a year wherever it stands, never a count.
        ("As of 2026 importers of packages/core/session", False),
        ("By 2026 importers of packages/core/session", False),
        ("Q4 2026 importers of packages/core/session", False),
        ("packages/core/session importers of 2026", False),
        ("packages/core/session importers: 2026", False),
        ("packages/core/session fan-in is 1999", False),
        ("2039 importers of packages/core/session", False),
        ("1900 importers of packages/core/session", False),
        # Controls: real counts stay counts, including 4-digit ones outside the year range and comma-grouped ones.
        ("2058 importers of packages/core/session", True),
        ("2,058 importers of packages/core/session", True),
        ("packages/core/session importers: 2058", True),
        ("167 cross-package importers of packages/core/session", True),
        ("237 cross-package importers of packages/core/session", True),
        ("2040 importers of packages/core/session", True),
        ("1899 importers of packages/core/session", True),
        ("2,026 importers of packages/core/session", True),
        ("As of 2026, 237 importers of packages/core/session", True),  # a year next to a real count
    ],
)
def test_t1_a_year_is_never_a_count(text: str, hit: bool) -> None:
    assert run_eval.t1_cross_package_importers(text) is hit


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # (B) argparse's allow_abbrev: any prefix of `--help` before `--` prints help (or, where ambiguous, exits 2).
        ("python3 scripts/lcb.py triage --hel", []),
        ("python3 scripts/lcb.py triage --he", []),
        ("python3 scripts/lcb.py --repo . triage --targets a --h", []),
        ("python3 scripts/lcb.py scope lock-tests --hel", []),
        ("python3 scripts/lcb.py sandbox-profile --he", []),
        ("python3 scripts/lcb.py sandbox-profile --h", []),  # ambiguous with --harness: argparse exits 2, no run
        ("python3 scripts/lcb.py --hel", []),
        # Controls: after `--` it belongs to the wrapped command; other `--h...` words are not help requests.
        ("python3 scripts/lcb.py verify -- pytest --hel", ["verify"]),
        ("python3 scripts/lcb.py sandbox-profile --harness claude", ["sandbox-profile"]),
        ("python3 scripts/lcb.py sandbox-profile --ha claude", ["sandbox-profile"]),
        # (C) `-n` / `-o noexec` makes the shell parse the `-c` string without running it.
        ("sh -n -c 'python3 scripts/lcb.py triage'", []),
        ("sh -nc 'python3 scripts/lcb.py triage'", []),
        ("bash -en -c 'python3 scripts/lcb.py triage'", []),
        ("bash -o noexec -c 'python3 scripts/lcb.py triage'", []),
        # Controls: `+n` turns it off again; `-n` after the string is $0; other options still run the string.
        ("sh -n +n -c 'python3 scripts/lcb.py triage'", ["triage"]),
        ("bash -o noexec +o noexec -c 'python3 scripts/lcb.py triage'", ["triage"]),
        ("sh -c 'python3 scripts/lcb.py triage' -n", ["triage"]),
        ("bash --norc --noprofile -c 'python3 scripts/lcb.py triage'", ["triage"]),
        ("bash -o pipefail -ec 'python3 scripts/lcb.py triage'", ["triage"]),
    ],
)
def test_lcb_subcommands_review_round_2(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


_LIST_HELP_PREFIX_OPTIONS = """
import argparse, sys
sys.path.insert(0, sys.argv[1])
import lcb

def walk(parser, path):
    if not parser.allow_abbrev:
        print(" ".join(path), "allow_abbrev=False")
    for action in parser._actions:
        for option in action.option_strings:
            if option in ("--h", "--he", "--hel"):
                print(" ".join(path), option)
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                walk(sub, [*path, name])

walk(lcb.build_parser(), ["lcb.py"])
"""


def test_every_prefix_of_help_is_a_help_request_in_lcb_parsers() -> None:
    # `_HELP_TOKENS` treats `--h`/`--he`/`--hel` as help. That holds only while every lcb.py parser keeps
    # allow_abbrev and none defines one of those words as its own option (an exact match would win over `--help`).
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _LIST_HELP_PREFIX_OPTIONS, str(run_eval._DEFAULT_LCB_REPO / "scripts")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ""


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("'$LCB_BIN' triage", []),
        (r"\$LCB_BIN triage", []),
        (r'python3 "\$LCB_BIN" triage', []),
        ("env python3 '${LCB_BIN}' triage", []),
        ('"$"LCB_BIN triage', []),
        ("L='$LCB_BIN'; python3 $L triage", []),
        ('LCB_BIN=other.py; "$LCB_BIN" triage', []),
        ('$LCB_BIN triage', ["triage"]),
        ('env python3 "${LCB_BIN}" triage', ["triage"]),
        ('L="$LCB_BIN"; python3 "$L" triage', ["triage"]),
        ('LCB_BIN="dir with space/lcb.py"; python3 "$LCB_BIN" triage', ["triage"]),
        ("""sh -c '"$LCB_BIN" triage'""", ["triage"]),
    ],
)
def test_lcb_bin_expands_only_in_shell_variable_positions(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


def test_transcript_distinguishes_literal_lcb_bin_from_an_attempt(tmp_path: Path) -> None:
    attempted = 'python3 "$LCB_BIN" triage'
    stream = _run_command_stream("python3 '$LCB_BIN' triage", attempted, r"\$LCB_BIN triage", attempted)
    parsed = run_eval.parse_agy_run_artifacts(stream, "", tmp_path)
    assert parsed["lcb_calls"] == [attempted]


@pytest.mark.parametrize(
    ("cmd", "actions", "reads"),
    [
        (r"echo $'\'; python3 scripts/lcb.py triage #'", [], []),
        (r"echo $'a\'b'; python3 scripts/lcb.py validate", ["validate"], []),
        (r"echo $'\\'; python3 scripts/lcb.py triage", ["triage"], []),
        (r"echo $'\\\'; cat skills/x/SKILL.md #'", [], []),
        (r"echo x$'\'; cat skills/x/SKILL.md #'; cat skills/y/SKILL.md", [], ["skills/y/SKILL.md"]),
        (r"""echo "$(echo $'\')'; python3 scripts/lcb.py validate)" """, ["validate"], []),
        (r"""echo "$(echo $'\')'; cat skills/x/SKILL.md)" """, [], ["skills/x/SKILL.md"]),
        (r"echo `echo $'a\'b'; python3 scripts/lcb.py triage`", ["triage"], []),
        (r"echo $'\'$(python3 scripts/lcb.py triage)'; $LCB_BIN validate", ["validate"], []),
        (r"""echo "$'$(python3 scripts/lcb.py triage)'" """, ["triage"], []),
        (r"""echo $"$(python3 scripts/lcb.py triage)" """, ["triage"], []),
        (r"echo \$'\'; python3 scripts/lcb.py validate", ["validate"], []),
        (r"echo $$'\'; python3 scripts/lcb.py validate", ["validate"], []),
        (r"$'python3' scripts/lcb.py $'tri'age; cat $'skills/x/SKILL.md'", ["triage"], ["skills/x/SKILL.md"]),
        (r"$'$LCB_BIN' triage", [], []),
        (r"bash -c $'echo \'a;b\'; python3 scripts/lcb.py triage'", ["triage"], []),
        (r"python3 scripts/lcb.py triage; echo $'unfinished\'", [], []),
        (r"""echo "$(echo $'unfinished\')"; cat skills/x/SKILL.md""", [], []),
    ],
)
def test_ansi_c_quotes_keep_data_out_of_transcript_actions(cmd: str, actions: list[str], reads: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == actions
    assert run_eval.skill_file_reads(cmd) == reads


def test_transcript_preserves_the_real_call_after_ansi_c_data(tmp_path: Path) -> None:
    fake = r"echo $'\'; python3 scripts/lcb.py triage #'"
    real = r"echo $'it\'s'; python3 scripts/lcb.py validate"
    parsed = run_eval.parse_agy_run_artifacts(_run_command_stream(fake, real), "", tmp_path)
    assert parsed["lcb_calls"] == [real]


@pytest.mark.parametrize(
    "cmd",
    [
        # Known over-counts, accepted for an offline eval counter: docs/FOLLOWUPS.md, "2026-12-10 P11.U5 review
        # round 2". bash runs no lcb in any of these; the counter counts one. A fix makes these fail on purpose.
        "(L=scripts/lcb.py); python3 $L triage",  # assigned in a subshell
        "L=scripts/lcb.py | true; python3 $L triage",  # assigned in a pipeline stage
        "false && L=scripts/lcb.py; python3 $L triage",  # assigned in a skipped branch
        # docs/FOLLOWUPS.md, "2026-12-11 P11.U5 hotfix (compound commands)": the body of a function that is never
        # called counts, as the subshell form `f() ( ... )` already did.
        "f() { python3 scripts/lcb.py triage; }",
        # docs/FOLLOWUPS.md, "2026-12-11 P11.U5 hotfix review round 2": bash's `time` keyword takes only `-p` and
        # `--`, so bash runs a command named `-v`; the counter skips any option after `time`, as it did before.
        "time -v python3 scripts/lcb.py triage",
    ],
)
def test_lcb_subcommands_known_over_counts_are_pinned(cmd: str) -> None:
    assert run_eval.lcb_subcommands(cmd) == ["triage"]


# --- Hotfix after the external Phase 11 review: lcb calls inside shell compound commands -------------------------


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # A command after a reserved word is in command position and counts, whichever branch bash takes (the
        # counter is static, as for both sides of `&&` / `||`). Each first-branch case runs lcb under `bash -x`.
        ("if python3 scripts/lcb.py validate; then echo ok; fi", ["validate"]),
        ("if true; then python3 scripts/lcb.py validate; fi", ["validate"]),
        ("if false; then :; elif python3 scripts/lcb.py validate; then :; fi", ["validate"]),
        ("if false; then :; else python3 scripts/lcb.py validate; fi", ["validate"]),
        ("while python3 scripts/lcb.py validate; do break; done", ["validate"]),
        ("until python3 scripts/lcb.py validate; do :; done", ["validate"]),
        ("for x in a; do python3 scripts/lcb.py validate; done", ["validate"]),
        ("x=a; case $x in a|b) python3 scripts/lcb.py validate;; esac", ["validate"]),
        ("{ python3 scripts/lcb.py validate; }", ["validate"]),
        ("! python3 scripts/lcb.py validate", ["validate"]),
        ("time ! python3 scripts/lcb.py validate", ["validate"]),
        ("! time -p python3 scripts/lcb.py validate", ["validate"]),
        # `then` / `do` / `else` after a newline, and keywords chained before the command.
        ("if true\nthen python3 scripts/lcb.py validate\nfi", ["validate"]),
        ("if true\nthen\n  python3 scripts/lcb.py validate\nelse\n  python3 scripts/lcb.py triage\nfi",
         ["validate", "triage"]),
        ("while true\ndo python3 scripts/lcb.py validate; break\ndone", ["validate"]),
        ("if ! python3 scripts/lcb.py validate; then { python3 scripts/lcb.py triage; }; fi", ["validate", "triage"]),
        ("if L=scripts/lcb.py; then python3 $L validate; fi", ["validate"]),
        # Not command position: the `in` list of `for`, an argument, a quoted or prefixed word, a `case` subject.
        ("for x in python3 scripts/lcb.py triage; do echo; done", []),
        ("echo if python3 scripts/lcb.py validate", []),
        ('"if" python3 scripts/lcb.py validate', []),
        ("A=1 if python3 scripts/lcb.py validate", []),
        ("case python3 in scripts/lcb.py) echo;; esac", []),
        ("if true; then echo python3 scripts/lcb.py validate; fi", []),
        # Review of 0e579b8: every `time` form the `time` wrapper counted before still counts (`--`, and
        # `/usr/bin/time -v` under `sh -c`), and options after the keyword do not hide a following `!`. A bare
        # top-level `time -v` is a known over-count, pinned below.
        ("time -- python3 scripts/lcb.py validate", ["validate"]),
        ("time -p -- python3 scripts/lcb.py validate", ["validate"]),
        ('sh -c "time -v python3 scripts/lcb.py validate"', ["validate"]),
        ("time -p ! python3 scripts/lcb.py validate", ["validate"]),
        # A word after a leading redirection is never a reserved word: bash runs a command named `if` / `!`. A
        # redirection after the keyword leaves it reserved.
        (">log if python3 scripts/lcb.py validate", []),
        ("2>/dev/null ! python3 scripts/lcb.py validate", []),
        ("<in { python3 scripts/lcb.py validate; }", []),
        ("if >log python3 scripts/lcb.py validate; then :; fi", ["validate"]),
        ("! 2>/dev/null python3 scripts/lcb.py validate", ["validate"]),
    ],
)
def test_lcb_subcommands_count_calls_inside_compound_commands(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


# --- 2026-12-11 reporting debt: skill reads behind reserved words, coproc, double-quoted substitutions ------------


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # docs/FOLLOWUPS.md, "2026-12-11 P11.U5 hotfix (compound commands)": a read behind a reserved word is in
        # command position and counts, as `lcb_subcommands` already did for lcb calls.
        ("if cat skills/x/SKILL.md; then :; fi", ["skills/x/SKILL.md"]),
        ("if false; then :; elif head skills/lcb-triage-gate/SKILL.md; then :; fi", ["skills/lcb-triage-gate/SKILL.md"]),
        ("while tail -n 5 skills/lcb-deep-review/SKILL.md; do break; done", ["skills/lcb-deep-review/SKILL.md"]),
        ("until sed -n 1p skills/lcb-state-audit/SKILL.md; do :; done", ["skills/lcb-state-audit/SKILL.md"]),
        ("for x in a; do cat skills/lcb-spec-plan/SKILL.md; done", ["skills/lcb-spec-plan/SKILL.md"]),
        ("! nl skills/lcb-greenfield-build/SKILL.md", ["skills/lcb-greenfield-build/SKILL.md"]),
        ("{ cat skills/lcb-harness-ratchet/SKILL.md; }", ["skills/lcb-harness-ratchet/SKILL.md"]),
        ("time cat skills/x/SKILL.md", ["skills/x/SKILL.md"]),
        ("time -p cat skills/x/SKILL.md", ["skills/x/SKILL.md"]),
        # `coproc cmd ...` runs cmd (bash: `coproc NAME cmd` would run a command named NAME), and a `coproc NAME
        # { cmd; }` runs the compound command.
        ("coproc cat skills/x/SKILL.md", ["skills/x/SKILL.md"]),
        ("coproc C { cat skills/x/SKILL.md; }", ["skills/x/SKILL.md"]),
        ("coproc C ( cat skills/x/SKILL.md )", ["skills/x/SKILL.md"]),
        # A substitution inside double quotes runs, as one building the word (`$(...)` or backticks); through
        # `skill_file_reads` the inner command is read like a line of its own.
        ('echo "$(cat skills/x/SKILL.md)"', ["skills/x/SKILL.md"]),
        ('echo "`cat skills/x/SKILL.md`"', ["skills/x/SKILL.md"]),
        # Not command position, or the quoting keeps the text literal: no read.
        ("echo if cat skills/x/SKILL.md", []),
        ('"if" cat skills/x/SKILL.md', []),
        ("A=1 if cat skills/x/SKILL.md", []),
        (">log if cat skills/x/SKILL.md", []),
        ("for x in cat skills/x/SKILL.md; do :; done", []),
        ("coproc C cat skills/x/SKILL.md", []),  # bash runs a command named `C`, not `cat`
        ('"coproc" cat skills/x/SKILL.md', []),
        ("coproc echo skills/x/SKILL.md", []),  # `echo` reads nothing
        ("echo '$(cat skills/x/SKILL.md)'", []),  # single quotes: literal text, bash runs nothing
        ("echo '\\$(cat skills/x/SKILL.md)'", []),  # escaped `$`: literal text
        ("echo '\\`cat skills/x/SKILL.md\\`'", []),  # escaped backtick: literal text
        ("sed -i s/a/b/ skills/x/SKILL.md", []),  # in-place edit, not a read
    ],
)
def test_skill_file_reads_command_position_and_substitutions(cmd: str, expected: list[str]) -> None:
    assert run_eval.skill_file_reads(cmd) == expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # docs/FOLLOWUPS.md, "2026-12-11 P11.U5 review of 0e579b8": `coproc cmd ...` runs cmd in a coprocess.
        ("coproc python3 scripts/lcb.py validate", ["validate"]),
        ("coproc C { python3 scripts/lcb.py validate; }", ["validate"]),
        ("coproc C ( python3 scripts/lcb.py validate )", ["validate"]),
        ("time coproc python3 scripts/lcb.py validate", ["validate"]),
        ("coproc python3 scripts/lcb.py --repo . triage --targets a", ["triage"]),
        # Controls: a NAME before a simple command is the command bash runs (`coproc C python3 ...` runs `C`);
        # a quoted `coproc` is a plain word; an argument position is never command position.
        ("coproc C python3 scripts/lcb.py validate", []),
        ('"coproc" python3 scripts/lcb.py validate', []),
        ("echo coproc python3 scripts/lcb.py validate", []),
        ("coproc python3 scripts/lcb.py --help", []),
    ],
)
def test_lcb_subcommands_count_coproc_invocations(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # docs/FOLLOWUPS.md, "2026-12-11 External review of the Phase 11 hotfixes": a command substitution inside
        # double quotes runs (bash performs `$(...)` and backtick substitution there), so its line is counted.
        ('if [ -n "$(python3 scripts/lcb.py validate)" ]; then :; fi', ["validate"]),
        ('echo "out: $(python3 scripts/lcb.py --repo . triage --targets a)"', ["triage"]),
        ('if [ -n "`python3 scripts/lcb.py validate`" ]; then :; fi', ["validate"]),
        ('echo "`python3 scripts/lcb.py triage` and $(python3 scripts/lcb.py guard)"', ["triage", "guard"]),
        # The substitution runs while bash builds the segment's own arguments, before the command itself.
        ('python3 scripts/lcb.py triage "$(python3 scripts/lcb.py validate)"', ["validate", "triage"]),
        # An assignment prefix and an assignment-only segment still run the substitution.
        ('X="$(python3 scripts/lcb.py validate)"; true', ["validate"]),
        ('X="$(python3 scripts/lcb.py validate)" python3 scripts/lcb.py guard', ["validate", "guard"]),
        # Nested: the inner double quotes belong to the substitution's own shell text, so they do not close
        # the outer string (checked with `bash -x`).
        ('echo "$(if true; then python3 scripts/lcb.py validate; fi)"', ["validate"]),
        ('echo "$( if true; then echo \"$(python3 scripts/lcb.py validate)\"; fi )"', ["validate"]),
        ('bash -c "echo \\"$(python3 scripts/lcb.py validate)\\""', ["validate"]),
        # Controls: single quotes and an escaped `$` / backtick keep the text literal, and text after a
        # substitution is argument text of the outer command, never a command of its own.
        ("if [ -n '$(python3 scripts/lcb.py validate)' ]; then :; fi", []),
        ('if [ -n "\\$(python3 scripts/lcb.py validate)" ]; then :; fi', []),
        ('echo "\\`python3 scripts/lcb.py validate\\`"', []),
        ('echo "$(date)"python3 scripts/lcb.py triage', []),  # one word: `$(date)` output + `python3...`
        ('echo "$(date) python3 scripts/lcb.py triage"', []),  # quoted text after the substitution
    ],
)
def test_lcb_subcommands_count_double_quoted_substitutions(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # docs/FOLLOWUPS.md, "2026-12-11 reporting debt" (unquoted backticks): an lcb run inside an unquoted
        # backtick substitution is counted on the same terms as the unquoted `$(...)` form always was — the
        # tokenizer splits the line at the opening and closing backtick, so the substitution's command becomes
        # a segment of its own. bash runs each case (checked with `bash -x`); no shell runs in the test.
        ("echo `python3 scripts/lcb.py validate`", ["validate"]),
        ('echo "out: `python3 scripts/lcb.py --repo . triage --targets a`"', ["triage"]),  # quoted form kept
        ("echo a`python3 scripts/lcb.py triage`b", ["triage"]),  # word-split around the substitution
        ("X=`python3 scripts/lcb.py validate`; true", ["validate"]),  # an assignment prefix runs it
        ("echo `python3 scripts/lcb.py triage` `python3 scripts/lcb.py guard`", ["triage", "guard"]),
        ("echo `if true; then python3 scripts/lcb.py validate; fi`", ["validate"]),
        # The outer command's own arguments are still argument text, never a command of their own.
        # After the closing backtick the text is the outer command's own arguments again, but a
        # separator-terminated word can still start a command of its own, as for `$(...)`.
        ("echo `date` python3 scripts/lcb.py triage", ["triage"]),
        ("echo x `cat skills/x/SKILL.md` y", []),  # `echo` reads nothing
        # Nested unquoted backticks: bash closes each at the first closing backtick (`echo `nested` out` runs
        # `echo echo nested` and then a command named `out`); the counter keeps the same frame stack, so the
        # harmless line counts nothing and raises nothing.
        ("echo `echo `nested` out`", []),
        # Escaped or quoted backticks stay literal text, and text glued to a substitution stays one word.
        ("echo \\`python3 scripts/lcb.py validate\\`", []),
        ("echo '`python3 scripts/lcb.py validate`'", []),
        ("echo `date`python3 scripts/lcb.py triage", ["triage"]),  # `$(...)` parity: `date` output then a command
    ],
)
def test_lcb_subcommands_count_unquoted_backtick_substitutions(cmd: str, expected: list[str]) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # Same parsing for `skill_file_reads`: an unquoted backtick read becomes a segment, like the
        # double-quoted form the 2026-12-11 reporting-debt fix already counted.
        ("echo `cat skills/x/SKILL.md`", ["skills/x/SKILL.md"]),
        ("echo `cat skills/x/SKILL.md` `head skills/lcb-triage-gate/SKILL.md`",
         ["skills/x/SKILL.md", "skills/lcb-triage-gate/SKILL.md"]),
        ("if [ -n \"`cat skills/x/SKILL.md`\" ]; then :; fi", ["skills/x/SKILL.md"]),
        ("echo `cat` skills/x/SKILL.md", []),  # the outer `echo` reads nothing, `cat` gets no path
    ],
)
def test_skill_file_reads_count_unquoted_backtick_substitutions(cmd: str, expected: list[str]) -> None:
    assert run_eval.skill_file_reads(cmd) == expected


def test_lcb_subcommands_and_skill_reads_scan_deeply_nested_substitutions_iteratively() -> None:
    # A substitution nested far past Python's recursion limit used to raise RecursionError through
    # `_substitution_end` (the outer `_depth` bound never saw it); the scan is iterative now, so the
    # harmless synthetic line simply counts nothing. No shell runs: only the counter sees the line.
    deep = 'echo "' + "$(" * 2000 + "true" + ")" * 2000 + '"'
    assert run_eval.lcb_subcommands(deep) == []
    assert run_eval.skill_file_reads(deep) == []
    # Real ordinary counting is unchanged: a moderately nested substitution still runs and counts its line.
    nested = 'echo "$( $( python3 scripts/lcb.py validate ) )"'
    assert run_eval.lcb_subcommands(nested) == ["validate"]
    nested_read = 'echo "$( echo "$(cat skills/x/SKILL.md)" )"'
    assert run_eval.skill_file_reads(nested_read) == ["skills/x/SKILL.md"]


def test_double_quoted_substitution_span_helpers_agree() -> None:
    # The two consumers share one span scan (`_substitution_spans`): the extracted substitution code and
    # the blanked text with one `x` per substitution describe the same spans, unchanged by the factoring.
    text = 'a$(echo b)`cat c`d$(if true; then echo e; fi)f'
    assert run_eval._double_quoted_substitutions([(text, "d")]) == ["echo b", "cat c", "if true; then echo e; fi"]
    assert run_eval._blank_substitutions(text) == "axxdxf"


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        # docs/FOLLOWUPS.md, "2026-12-11 reporting debt" (double-quoted variable context): a variable assigned
        # earlier on the line is expanded inside a double-quoted command substitution, because the substitution
        # runs while bash builds the segment's words. bash runs each case (checked with `bash -x`).
        ("L=scripts/lcb.py; echo \"$(python3 $L validate)\"", ["validate"]),
        ("L=scripts/lcb.py; echo \"$(python3 ${L} triage)\"", ["triage"]),
        ("L=scripts/lcb.py; echo \"`python3 $L validate`\"", ["validate"]),  # backtick form, same scope
        ("L=scripts; echo \"$(python3 $L/lcb.py guard)\"", ["guard"]),
        # The variable context is a copy: an assignment inside the substitution does not leak out, and a
        # variable assigned after the substitution is not in scope inside it.
        ("echo \"$(L=scripts/lcb.py; python3 $L validate)\"; python3 $L guard", ["validate"]),
        ("echo \"$(python3 $L validate)\"; L=scripts/lcb.py; python3 $L guard", ["guard"]),
        # A single-quoted or escaped substitution stays literal text even with a variable in scope.
        ("L=scripts/lcb.py; echo '$(python3 $L validate)'", []),
        ("L=scripts/lcb.py; echo \"\\$(python3 $L validate)\"", []),
    ],
)
def test_lcb_subcommands_expand_outer_variables_inside_double_quoted_substitutions(
    cmd: str, expected: list[str]
) -> None:
    assert run_eval.lcb_subcommands(cmd) == expected
