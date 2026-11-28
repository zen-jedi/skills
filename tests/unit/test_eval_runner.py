"""Unit tests for tests/scenarios/run_eval.py (JSONL parsing, worktree cleanup, quota fallback, oracles)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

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
                            "STOP: 167 cross-package importers, SESSION_FORMAT_VERSION = 4 "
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
