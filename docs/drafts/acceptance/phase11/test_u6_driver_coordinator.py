"""P11.U6: multi-driver worktree coordinator, deterministic stall detector, `max_open_waves`, per-wave `readonly_paths`.

Closes `docs/specs/phase-9.md:213` (multi-driver coordinator deferred from Phase 9/10) and the outline's
`readonly_paths` / no-progress requirements. Every driver (OpenCode 2.4 HTTP, Claude CLI, Antigravity CLI) feeds the
one per-worktree compare-and-swap journal `refs/worktree/lcb-runs/<id>`, and a wave is integrated only through
`run resume`'s own host verification.

Planted negative controls: a Claude CLI worker that never commits (empty diff), an Antigravity CLI worker that
commits the same failing tree, an OpenCode server whose turns always fail (all stopped as `no_progress` with the
journal kept), a wave commit touching `readonly_paths` (modified, deleted or renamed away; refused with
`readonly_path_modified`, journal unchanged), a second open wave beyond `max_open_waves` (`max_open_waves_reached`),
a manual worker on a driven run (`wrong_worker`), a missing driver binary (`driver_unavailable`), a worker that hangs
past the wait budget (killed, `wait_timeout`), and malformed plans (`invalid_run_plan`). Positive controls: the manual
run protocol still integrates with a host receipt counting one executed test (passes on the pre-phase code), a legacy
plan still starts and its checkpoint matches `schemas/run.schema.json`, and a well-behaved Claude CLI worker
integrates with host verification counting one executed test.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from p11_helpers import PY, ROOT, clean_env, collected, git, lcb, new_repo, write

RUN_SCHEMA = json.loads((ROOT / "schemas" / "run.schema.json").read_text(encoding="utf-8"))
VERIFY = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_app.py"]
APP_OK = "def value():\n    return 2\n"
TEST = "from app import value\n\n\ndef test_value():\n    assert value() == 2\n"


def _bwrap_works() -> bool:
    found = shutil.which("bwrap")
    if found is None:
        return False
    probe = subprocess.run(
        [found, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True, check=False
    )
    return probe.returncode == 0


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="host verification needs `bwrap` with user namespaces")


def _repo(tmp_path: Path) -> Path:
    return new_repo(
        tmp_path / "repo",
        {
            ".gitignore": ".lcb/\n__pycache__/\n",
            "app.py": "def value():\n    return 1\n",
            "conftest.py": "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n",
            "tests/test_app.py": TEST,
        },
    )


def _env(tmp_path: Path, bins: Path | None = None) -> dict[str, str]:
    env = clean_env(tmp_path / "home")
    if bins is not None:
        env["PATH"] = f"{bins}:{env['PATH']}"
    return env


def _run(repo: Path, tmp_path: Path, *args: object, rc: int | None = None, bins: Path | None = None,
         timeout: int = 240) -> dict[str, Any]:
    return lcb(repo, *args, rc=rc, env=_env(tmp_path, bins), timeout=timeout)[1]


def _start(repo: Path, tmp_path: Path, plan: dict, run_id: str = "default", rc: int = 0) -> dict[str, Any]:
    path = tmp_path / f"plan-{run_id}.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return _run(repo, tmp_path, "run", "start", "--id", run_id, "--plan", path, rc=rc)


def _journal(repo: Path, run_id: str = "default") -> str:
    return git(repo, "rev-parse", "-q", "--verify", f"refs/worktree/lcb-runs/{run_id}", check=False)


def _wave_commit(repo: Path, token: str, message: str = "wave") -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"{message}\n\nLCB-Wave: {token}")
    return git(repo, "rev-parse", "HEAD")


def _fake(bins: Path, name: str, body: str) -> Path:
    bins.mkdir(parents=True, exist_ok=True)
    path = bins / name
    path.write_text(f"#!{PY}\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


_COUNTER = """import os, pathlib, subprocess, sys
counter = pathlib.Path({counter!r})
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
prompt = sys.stdin.read()
token = os.environ["LCB_WAVE_TOKEN"]
assert "LCB-Wave: " + token in prompt, prompt
"""

_COMMIT = """
def commit(app_text):
    pathlib.Path("app.py").write_text(app_text)
    subprocess.run(["git", "add", "app.py"], check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    amend = ["--amend"] if head != os.environ["LCB_WAVE_BASE"] else []
    subprocess.run(["git", "commit", "-q", *amend, "-m", "wave\\n\\nLCB-Wave: " + token], check=True)
"""


def _driven_plan(kind: str, command: list[str], **extra: Any) -> dict:
    return {
        "mode": "build",
        "goal": "Return two",
        "driver": {"kind": kind, "command": command, "max_attempts": extra.pop("max_attempts", 5)},
        "tasks": [{"id": "w1", "prompt": "Make value() return 2.", "verify": VERIFY, **extra.pop("task", {})}],
        **extra,
    }


def _attempts(state: dict) -> list[dict]:
    return (state["claim"] or {}).get("attempts", [])


# --- Positive regression controls (pass on the pre-phase code) -------------------------------------------------


@needs_bwrap
def test_manual_run_protocol_still_integrates_with_host_receipt(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _start(repo, tmp_path, {"mode": "build", "goal": "Return two", "tasks": [{"id": "w1", "verify": VERIFY}]})
    claimed = _run(repo, tmp_path, "run", "resume", "--worker", "human", rc=0)
    assert claimed["event"] == "claimed"
    token = claimed["run"]["claim"]["token"]
    write(repo, "app.py", APP_OK)
    _wave_commit(repo, token)
    receipt = _run(repo, tmp_path, "verify", "--", *VERIFY, rc=0)
    assert receipt["passed"] is True and receipt["tests_executed"] == 1
    out = _run(repo, tmp_path, "run", "resume", "--token", token, rc=0)
    assert out["event"] == "integrated" and out["status"] == "accepted"
    assert out["host_receipt"]["tests_executed"] == 1 and out["host_receipt"]["passed"] is True
    jsonschema.validate(out["run"], RUN_SCHEMA)


def test_legacy_plan_still_starts_and_matches_schema(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    out = _start(repo, tmp_path, {"mode": "build", "goal": "g", "tasks": [{"id": "w1", "verify": VERIFY}]})
    assert out["event"] == "started"
    jsonschema.validate(out["run"], RUN_SCHEMA)
    assert out["next"]["action"] == "claim"


# --- Plan contract ---------------------------------------------------------------------------------------------


def test_driver_plan_with_all_new_fields_starts_and_matches_schema(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    plan = _driven_plan(
        "antigravity-cli", ["antigravity", "--headless"], no_progress_rounds=2, max_open_waves=3,
        task={"readonly_paths": ["tests/**", "conftest.py"]},
    )
    out = _start(repo, tmp_path, plan)
    assert out["event"] == "started" and out["run"]["plan"]["driver"]["kind"] == "antigravity-cli"
    jsonschema.validate(out["run"], RUN_SCHEMA)
    status = _run(repo, tmp_path, "run", "status", rc=0)
    assert status["next"]["action"] == "claim"


@pytest.mark.parametrize(
    "mutation",
    [
        "no_progress_rounds_zero", "no_progress_rounds_text", "max_open_waves_zero", "readonly_not_list",
        "readonly_empty_glob", "driver_unknown_kind", "driver_and_opencode", "driver_review_mode",
        "driver_without_prompt", "driver_zero_attempts", "driver_empty_command",
    ],
)
def test_malformed_plans_are_refused(tmp_path: Path, mutation: str) -> None:
    repo = _repo(tmp_path)
    plan = _driven_plan("claude-cli", ["claude", "-p"])
    if mutation == "no_progress_rounds_zero":
        plan["no_progress_rounds"] = 0
    elif mutation == "no_progress_rounds_text":
        plan["no_progress_rounds"] = "2"
    elif mutation == "max_open_waves_zero":
        plan["max_open_waves"] = 0
    elif mutation == "readonly_not_list":
        plan["tasks"][0]["readonly_paths"] = "tests/**"
    elif mutation == "readonly_empty_glob":
        plan["tasks"][0]["readonly_paths"] = [""]
    elif mutation == "driver_unknown_kind":
        plan["driver"]["kind"] = "codex-cli"
    elif mutation == "driver_and_opencode":
        plan["opencode"] = {"server": "http://127.0.0.1:9", "max_attempts": 1}
    elif mutation == "driver_review_mode":
        plan["mode"] = "review"
    elif mutation == "driver_without_prompt":
        del plan["tasks"][0]["prompt"]
    elif mutation == "driver_zero_attempts":
        plan["driver"]["max_attempts"] = 0
    else:
        plan["driver"]["command"] = []
    out = _start(repo, tmp_path, plan, rc=2)
    assert out["code"] == "invalid_run_plan"
    assert _journal(repo) == ""


# --- readonly_paths at integration -----------------------------------------------------------------------------


@pytest.mark.parametrize("touch", ["modify", "delete", "rename_away"])
def test_wave_touching_readonly_paths_is_refused_with_journal_unchanged(tmp_path: Path, touch: str) -> None:
    repo = _repo(tmp_path)
    plan = {"mode": "build", "goal": "g",
            "tasks": [{"id": "w1", "verify": VERIFY, "readonly_paths": ["tests/**"]}]}
    _start(repo, tmp_path, plan)
    token = _run(repo, tmp_path, "run", "resume", "--worker", "human", rc=0)["run"]["claim"]["token"]
    write(repo, "app.py", APP_OK)
    if touch == "modify":
        write(repo, "tests/test_app.py", TEST + "\n\ndef test_extra():\n    assert True\n")
        _wave_commit(repo, token)
        _run(repo, tmp_path, "verify", "--", *VERIFY, rc=0)  # a passing receipt does not lift the refusal
    else:
        if touch == "delete":
            (repo / "tests/test_app.py").unlink()
        else:
            git(repo, "mv", "tests/test_app.py", "test_app_moved.py")
        _wave_commit(repo, token)
    before = _journal(repo)
    out = _run(repo, tmp_path, "run", "resume", "--token", token, rc=3)
    assert out["code"] == "readonly_path_modified", out
    assert out["details"]["paths"] == ["tests/test_app.py"] and out["details"]["task"] == "w1"
    assert _journal(repo) == before
    state = _run(repo, tmp_path, "run", "status")["run"]
    assert state["completed"] == {} and state["claim"]["token"] == token


def test_wave_outside_readonly_paths_reaches_verification(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    plan = {"mode": "build", "goal": "g",
            "tasks": [{"id": "w1", "verify": VERIFY, "readonly_paths": ["tests/**", "conftest.py"]}]}
    _start(repo, tmp_path, plan)
    token = _run(repo, tmp_path, "run", "resume", "--worker", "human", rc=0)["run"]["claim"]["token"]
    write(repo, "app.py", APP_OK)
    _wave_commit(repo, token)
    _run(repo, tmp_path, "verify", "--", *VERIFY, rc=0)
    rc, out = lcb(repo, "run", "resume", "--token", token, env=_env(tmp_path))
    assert out.get("code") != "readonly_path_modified", out
    if _bwrap_works():
        assert rc == 0 and out["event"] == "integrated" and out["host_receipt"]["tests_executed"] == 1


# --- max_open_waves ---------------------------------------------------------------------------------------------


def test_max_open_waves_refuses_a_claim_beyond_the_cap(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    manual = {"mode": "build", "goal": "g", "tasks": [{"id": "w1", "verify": VERIFY}]}
    _start(repo, tmp_path, manual, run_id="first")
    assert _run(repo, tmp_path, "run", "resume", "--id", "first", "--worker", "a", rc=0)["event"] == "claimed"

    _start(repo, tmp_path, {**manual, "max_open_waves": 1}, run_id="capped")
    before = _journal(repo, "capped")
    out = _run(repo, tmp_path, "run", "resume", "--id", "capped", "--worker", "b", rc=3)
    assert out["code"] == "max_open_waves_reached", out
    assert out["details"]["max_open_waves"] == 1 and len(out["details"]["open_waves"]) == 1
    assert _journal(repo, "capped") == before
    assert _run(repo, tmp_path, "run", "status", "--id", "capped")["run"]["claim"] is None

    _start(repo, tmp_path, {**manual, "max_open_waves": 2}, run_id="roomy")
    assert _run(repo, tmp_path, "run", "resume", "--id", "roomy", "--worker", "c", rc=0)["event"] == "claimed"


# --- Driven runs: stall detector, cancel, worker identity -------------------------------------------------------


def test_claude_cli_worker_with_empty_diff_stops_as_no_progress(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    counter = tmp_path / "claude-calls"
    bins = tmp_path / "bins"
    _fake(bins, "claude", _COUNTER.format(counter=str(counter)) + "print('nothing to do')\n")
    _start(repo, tmp_path, _driven_plan("claude-cli", ["claude", "-p"], max_attempts=5, no_progress_rounds=2))
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "60", rc=4, bins=bins)
    assert (out["status"], out["reason"]) == ("failed", "no_progress"), out
    attempts = _attempts(out["run"])
    assert [a["status"] for a in attempts] == ["failed", "failed"]
    assert {a["reason"] for a in attempts} == {"empty_diff"} and len({a["error_hash"] for a in attempts}) == 1
    assert counter.read_text() == "2"
    assert out["run"]["claim"]["worker"] == "claude-cli"
    jsonschema.validate(out["run"], RUN_SCHEMA)

    status = _run(repo, tmp_path, "run", "status", rc=4)
    assert status["reason"] == "no_progress" and status["run"]["stop_reason"] == "no_progress"
    again = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "60", rc=4, bins=bins)
    assert again["reason"] == "no_progress" and counter.read_text() == "2"


def test_antigravity_cli_worker_repeating_one_failing_tree_stops_as_no_progress(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    counter = tmp_path / "agy-calls"
    bins = tmp_path / "bins"
    _fake(bins, "antigravity", _COUNTER.format(counter=str(counter)) + _COMMIT
          + "commit('def value():\\n    return 3\\n')\n")
    plan = _driven_plan("antigravity-cli", ["antigravity", "--headless"], max_attempts=6, no_progress_rounds=3)
    _start(repo, tmp_path, plan)
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "120", rc=4, bins=bins)
    assert (out["status"], out["reason"]) == ("failed", "no_progress"), out
    attempts = _attempts(out["run"])
    assert len(attempts) == 3 and counter.read_text() == "3"
    assert {a["reason"] for a in attempts} == {"verification_failed"}
    assert len({a["error_hash"] for a in attempts}) == 1
    assert all(a["verification"]["tests_executed"] == 1 for a in attempts)
    assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == out["run"]["base_sha"]
    jsonschema.validate(out["run"], RUN_SCHEMA)


def test_changing_failures_are_progress_until_one_repeats(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    counter = tmp_path / "agy-calls"
    bins = tmp_path / "bins"
    _fake(bins, "antigravity", _COUNTER.format(counter=str(counter)) + _COMMIT
          + "commit('def value():\\n    return %d\\n' % (3 if n == 1 else 4))\n")
    plan = _driven_plan("antigravity-cli", ["antigravity"], max_attempts=6, no_progress_rounds=2)
    _start(repo, tmp_path, plan)
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "120", rc=4, bins=bins)
    assert out["reason"] == "no_progress", out
    hashes = [a["error_hash"] for a in _attempts(out["run"])]
    assert len(hashes) == 3 and hashes[0] != hashes[1] == hashes[2]
    assert counter.read_text() == "3"


def test_without_no_progress_rounds_the_attempt_budget_still_applies(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    counter = tmp_path / "claude-calls"
    bins = tmp_path / "bins"
    _fake(bins, "claude", _COUNTER.format(counter=str(counter)))
    _start(repo, tmp_path, _driven_plan("claude-cli", ["claude"], max_attempts=3))
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "60", rc=4, bins=bins)
    assert out["reason"] == "host_budget_exhausted" and counter.read_text() == "3"


@pytest.fixture
def failing_opencode():
    sessions: dict[str, dict] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def reply(self, payload: object) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/session":
                self.reply({"data": sessions.setdefault(body["id"], {"info": body})["info"]})
                return
            sid = self.path.split("/")[3]
            sessions[sid]["user"] = {**body, "type": "user"}
            self.reply({"data": {"id": body["id"], "sessionID": sid}})

        def do_GET(self) -> None:
            session = sessions[self.path.split("/")[3]]
            messages = []
            if user := session.get("user"):
                messages.append(user)
                if "type=user" not in self.path:
                    messages.append({"type": "idle", "outcome": "failed", "error": "model_unavailable"})
            if "order=desc" in self.path:
                messages.reverse()
            self.reply({"data": messages})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", sessions
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_opencode_http_driver_repeating_one_failure_stops_as_no_progress(tmp_path: Path, failing_opencode) -> None:
    url, sessions = failing_opencode
    repo = _repo(tmp_path)
    plan = {
        "mode": "review",
        "goal": "Check",
        "opencode": {"server": url, "max_attempts": 5},
        "no_progress_rounds": 2,
        "tasks": [{"id": "r1", "prompt": "answer", "verify": [PY, "-c", "import sys; sys.stdin.read()"]}],
    }
    _start(repo, tmp_path, plan)
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "60", rc=4)
    assert (out["status"], out["reason"]) == ("failed", "no_progress"), out
    assert len(sessions) == 2 and len(_attempts(out["run"])) == 2
    assert out["run"]["claim"]["worker"] == "opencode/vllm/glm-5.3"
    jsonschema.validate(out["run"], RUN_SCHEMA)


def test_hung_worker_is_killed_at_the_wait_budget(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    pidfile = tmp_path / "claude.pid"
    bins = tmp_path / "bins"
    _fake(bins, "claude", f"import os, time\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n")
    _start(repo, tmp_path, _driven_plan("claude-cli", ["claude"], no_progress_rounds=2))
    started = time.monotonic()
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "8", rc=4, bins=bins)
    assert time.monotonic() - started < 45
    assert out["reason"] == "wait_timeout" and _attempts(out["run"])[-1]["last_wait"] == "wait_timeout"
    pid = int(pidfile.read_text())
    alive = subprocess.run(["kill", "-0", str(pid)], capture_output=True, check=False).returncode == 0
    assert not alive, f"worker {pid} survived the wait budget"


def test_driven_run_refuses_a_manual_worker_and_a_missing_binary(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _start(repo, tmp_path, _driven_plan("claude-cli", ["lcb-p11-no-such-claude"]))
    before = _journal(repo)
    assert _run(repo, tmp_path, "run", "resume", "--worker", "human", rc=3)["code"] == "wrong_worker"
    assert _journal(repo) == before
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "10", rc=3)
    assert out["code"] == "driver_unavailable" and out["details"]["kind"] == "claude-cli"


@needs_bwrap
def test_claude_cli_worker_integrates_only_through_host_verification(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    counter = tmp_path / "claude-calls"
    bins = tmp_path / "bins"
    _fake(bins, "claude", _COUNTER.format(counter=str(counter)) + _COMMIT + f"commit({APP_OK!r})\n")
    _start(repo, tmp_path, _driven_plan("claude-cli", ["claude", "-p"], no_progress_rounds=2,
                                        task={"readonly_paths": ["tests/**"]}))
    out = _run(repo, tmp_path, "run", "drive", "--wait-seconds", "120", rc=0, bins=bins)
    assert out["status"] == "accepted", out
    proof = out["run"]["completed"]["w1"]
    assert proof["worker"] == "claude-cli" and proof["verification"]["tests_executed"] == 1
    assert proof["commit"] == git(repo, "rev-parse", "HEAD") == out["run"]["integrated_sha"]
    assert counter.read_text() == "1"
    jsonschema.validate(out["run"], RUN_SCHEMA)


@needs_bwrap
def test_driven_wave_passing_only_outside_the_namespace_is_not_integrated(tmp_path: Path) -> None:
    """The coordinator's own `verify` sees the host environment; `run resume`'s host verification does not.
    A wave whose check passes only outside the namespace must be refused, proving integration goes through it."""
    repo = _repo(tmp_path)
    bins = tmp_path / "bins"
    _fake(bins, "claude", _COUNTER.format(counter=str(tmp_path / "calls")) + _COMMIT + f"commit({APP_OK!r})\n")
    check = [PY, "-c", "import os, sys; sys.exit(0 if os.environ.get('P11_OUTSIDE_ONLY') == '1' else 1)"]
    plan = _driven_plan("claude-cli", ["claude"], no_progress_rounds=2)
    plan["tasks"][0]["verify"] = check
    _start(repo, tmp_path, plan)
    env = _env(tmp_path, bins)
    env["P11_OUTSIDE_ONLY"] = "1"
    rc, out = lcb(repo, "run", "drive", "--wait-seconds", "120", env=env)
    assert (rc, out.get("code")) == (3, "host_verification_failed"), out
    state = _run(repo, tmp_path, "run", "status")["run"]
    assert state["completed"] == {} and state["integrated_sha"] == state["base_sha"]


def test_driver_adapters_expose_one_interface_for_three_hosts() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from lib import driver_adapters
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    assert set(driver_adapters.KINDS) == {"opencode-http", "claude-cli", "antigravity-cli"}
    plans = [
        {"opencode": {"server": "http://127.0.0.1:9", "max_attempts": 1}},
        {"driver": {"kind": "claude-cli", "command": ["claude"], "max_attempts": 1}},
        {"driver": {"kind": "antigravity-cli", "command": ["antigravity"], "max_attempts": 1}},
    ]
    for plan in plans:
        worker = driver_adapters.for_plan(plan)
        assert all(callable(getattr(worker, name, None)) for name in ("start", "poll", "cancel")), plan


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert collected(Path(__file__), tmp_path / "home") == 30

