"""P7.U3: the Gemini hook and the OpenCode plugin read the host placeholder as no scope.

While Claude Code runs a sandboxed command on Linux, the host sees an empty regular file (mode 0444, one link)
at `.lcb/scope.json` when no scope exists (P6.U6). In a repository that Claude Code and Gemini CLI or OpenCode
drive at once, the other harness's hook fires in that window. Both adapters start `guard` only when something
exists at `.lcb/scope.json` (OpenCode also for a policy or a record); `guard` alone decides whether a scope is
active, so the placeholder gets the answer an absent file gets, and anything that is a scope is still enforced.

The Gemini hook is run exactly as `adapters/gemini/hooks/hooks.json` writes it, with `${extensionPath}` set to
this checkout (Gemini CLI substitutes it), from the repository's top level. The OpenCode plugin is imported by
`node` from `adapters/opencode/index.mjs`. Both find `python3` on PATH; here it is a shim that records each call.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))

import p4_helpers as h  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
GEMINI_HOOKS = ROOT / "adapters" / "gemini" / "hooks" / "hooks.json"
GEMINI_README = ROOT / "adapters" / "gemini" / "README.md"
OPENCODE_PLUGIN = ROOT / "adapters" / "opencode" / "index.mjs"
OPENCODE_README = ROOT / "adapters" / "opencode" / "README.md"

SENTENCE = (
    "An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an "
    "empty file there while a sandboxed command runs, and `guard`, not the adapter, decides."
)
MODES = [pytest.param(0o444, id="0444"), pytest.param(0o644, id="0644")]
ALLOW = (0, "{}\n", "")
DENY_PREFIX = "LCB guard: the working tree breaks the active scope. Next: "
GEMINI_PAYLOAD = {"hook_event_name": "BeforeTool", "tool_name": "write_file",
                  "tool_input": {"file_path": "src/app.py", "content": "def f():\n    return 2\n"}}
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not on PATH; the OpenCode plugin cannot be imported")


# --- fixtures --------------------------------------------------------------------------------------------


def _repo(tmp_path: Path, *, with_policy: bool = False) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy() if with_policy else None)
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    return repo


def _scope(repo: Path) -> Path:
    return repo / ".lcb" / "scope.json"


def _record_dir(repo: Path) -> Path:
    return h.git_dir(repo) / "lcb"


def _host_placeholder(path: Path, mode: int = 0o444) -> Path:
    """What the host sees while a sandboxed command runs: an empty regular file at a denied missing path."""
    assert not os.path.lexists(path)
    path.touch()
    path.chmod(mode)
    return path


MOUNT_POINTS = ["scope", "record", "policy_file"]


def _mount_point(repo: Path, kind: str) -> Path:
    """The path of one of P6's host mount points in a repository with no scope, record or policy."""
    return {"scope": _scope(repo), "record": _record_dir(repo), "policy_file": repo / ".lcb-policy.json"}[kind]


def _triage(repo: Path) -> dict[str, Any]:
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    return out


def _shim(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """Environment whose `python3` is this interpreter, logging each call's arguments to the returned file."""
    bin_dir = tmp_path / "shim-bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "python3-calls.log"
    shim = bin_dir / "python3"
    shim.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\nexec "{h.PY}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    env = h.clean_env(tmp_path / "home")
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    return env, log


def _calls(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


# --- Gemini ----------------------------------------------------------------------------------------------


def _gemini_command() -> str:
    entry = json.loads(GEMINI_HOOKS.read_text(encoding="utf-8"))["hooks"]["BeforeTool"][0]["hooks"][0]
    return str(entry["command"]).replace("${extensionPath}", str(ROOT))


def _gemini(repo: Path, tmp_path: Path, extra_env: dict[str, str] | None = None) -> tuple[int, str, str]:
    env, _log = _shim(tmp_path)
    env.update(extra_env or {})
    proc = subprocess.run(["sh", "-c", _gemini_command()], cwd=repo, env=env,
                          input=json.dumps({**GEMINI_PAYLOAD, "cwd": str(repo)}),
                          capture_output=True, text=True, timeout=60, check=False)
    return proc.returncode, proc.stdout, proc.stderr


def _denied(answer: tuple[int, str, str]) -> bool:
    rc, out, err = answer
    return rc == 2 and out == "" and err.startswith(DENY_PREFIX)


@pytest.mark.parametrize("mode", MODES)
def test_gemini_allows_with_an_empty_scope_file_and_no_record(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    assert _gemini(repo, tmp_path) == ALLOW
    _host_placeholder(_scope(repo), mode)
    assert _gemini(repo, tmp_path) == ALLOW, "the host placeholder is no scope; Gemini must not deny the tool"


def test_gemini_the_live_sequence_never_denies(tmp_path: Path) -> None:
    """Absent, the placeholder while a sandboxed command runs, absent again: the same answer throughout."""
    repo = _repo(tmp_path)
    answers = [_gemini(repo, tmp_path)]
    path = _host_placeholder(_scope(repo))
    answers.append(_gemini(repo, tmp_path))
    path.unlink()
    answers.append(_gemini(repo, tmp_path))
    assert answers == [ALLOW] * 3, answers


def test_gemini_allows_under_a_policy_before_any_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, with_policy=True)
    _host_placeholder(_scope(repo))
    assert _gemini(repo, tmp_path) == ALLOW


@pytest.mark.parametrize("with_policy", [False, True], ids=["no_policy", "policy"])
def test_gemini_allows_in_the_fresh_repository_seen_live(tmp_path: Path, with_policy: bool) -> None:
    """All of P6's host mount points at once: the scope file, `<git-dir>/lcb` and (no policy) `.lcb-policy.json`."""
    repo = _repo(tmp_path, with_policy=with_policy)
    _host_placeholder(_scope(repo))
    _host_placeholder(_record_dir(repo))
    if not with_policy:
        _host_placeholder(repo / ".lcb-policy.json")
    assert _gemini(repo, tmp_path) == ALLOW


def test_gemini_a_required_scope_does_not_change_the_answer(tmp_path: Path) -> None:
    """With `LCB_REQUIRE_SCOPE=1` the hook allows when the file is absent (no guard runs); the placeholder too."""
    repo = _repo(tmp_path)
    required = {"LCB_REQUIRE_SCOPE": "1"}
    assert _gemini(repo, tmp_path, required) == ALLOW
    _host_placeholder(_scope(repo))
    assert _gemini(repo, tmp_path, required) == ALLOW


def test_gemini_starts_python_only_when_something_is_at_the_scope_path(tmp_path: Path) -> None:
    """The hook's latency is unchanged where lcb is not used: no file, no Python process."""
    repo = _repo(tmp_path)
    _env, log = _shim(tmp_path)
    assert _gemini(repo, tmp_path) == ALLOW
    assert _calls(log) == []
    _host_placeholder(_scope(repo))
    assert _gemini(repo, tmp_path) == ALLOW
    calls = _calls(log)
    assert len(calls) == 1 and f"{ROOT / 'scripts' / 'lcb.py'} guard " in calls[0], calls


def test_gemini_still_guards_a_real_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _triage(repo)
    assert _gemini(repo, tmp_path) == ALLOW, "a clean tree inside the scope passes"
    h.write(repo, "README.md", "# out of scope\n")
    assert _denied(_gemini(repo, tmp_path)), "a change outside allowed_paths is still denied"


@pytest.mark.parametrize("mode", MODES)
def test_gemini_still_denies_an_emptied_recorded_scope(tmp_path: Path, mode: int) -> None:
    """Under a record an empty scope file is tampering (P0.U11, P6.U6), whatever its mode."""
    repo = _repo(tmp_path, with_policy=True)
    _triage(repo)
    assert (_record_dir(repo) / "scope.json").is_file()
    assert _gemini(repo, tmp_path) == ALLOW
    scope = _scope(repo)
    scope.write_bytes(b"")
    scope.chmod(mode)
    assert _denied(_gemini(repo, tmp_path))


@pytest.mark.parametrize("kind", MOUNT_POINTS)
def test_gemini_before_during_and_after_each_mount_point(tmp_path: Path, kind: str) -> None:
    """Each host mount point alone, absent then present then gone: always `{}`. Only something at
    `.lcb/scope.json` starts Python (one guard call); the hook does not look at the other two paths."""
    repo = _repo(tmp_path)
    _env, log = _shim(tmp_path)
    answers, calls = [], []
    for step in ("before", "during", "after"):
        if step == "during":
            path = _host_placeholder(_mount_point(repo, kind))
        if step == "after":
            path.unlink()
        before = len(_calls(log))
        answers.append(_gemini(repo, tmp_path))
        calls.append(len(_calls(log)) - before)
    assert answers == [ALLOW] * 3, answers
    assert calls == ([0, 1, 0] if kind == "scope" else [0, 0, 0]), calls


def test_gemini_still_denies_a_real_scope_beside_a_damaged_record(tmp_path: Path) -> None:
    repo = _repo(tmp_path, with_policy=True)
    _triage(repo)
    (_record_dir(repo) / "scope.json").write_bytes(b"x")
    assert _denied(_gemini(repo, tmp_path)), "a record that differs from the scope file is tampering"


def _unreadable(repo: Path, kind: str) -> None:
    scope = _scope(repo)
    if kind == "newline":
        scope.write_text("\n", encoding="utf-8")
    elif kind == "braces":
        scope.write_text("{}", encoding="utf-8")
    elif kind == "not_json":
        scope.write_text("{not json", encoding="utf-8")
    elif kind == "symlink_to_empty":
        (repo / ".lcb" / "empty").touch()
        scope.symlink_to("empty")
    elif kind == "hardlinked_empty":
        (repo / ".lcb" / "other").touch()
        os.link(repo / ".lcb" / "other", scope)
    elif kind == "directory":
        scope.mkdir()
    elif kind == "fifo":
        os.mkfifo(scope)
    else:  # pragma: no cover - a typo in the parameter list
        raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["newline", "braces", "not_json", "symlink_to_empty", "hardlinked_empty",
                                  "directory", "fifo"])
def test_gemini_still_denies_anything_else_at_the_scope_path(tmp_path: Path, kind: str) -> None:
    """Without a record anything but the placeholder is a present but unreadable scope (P6.U6): guard stops,
    so the hook denies. A FIFO does not block it."""
    repo = _repo(tmp_path)
    _unreadable(repo, kind)
    assert _denied(_gemini(repo, tmp_path))


# --- OpenCode --------------------------------------------------------------------------------------------


def _opencode(repo: Path, tmp_path: Path, calls: list[tuple[str, dict[str, Any]]],
              *, cli: Path | None = None) -> dict[str, Any]:
    """Import the plugin, send each tool call to `tool.execute.before`, then one `session.idle`."""
    env, log = _shim(tmp_path)
    log.unlink(missing_ok=True)
    options = {"lcbCliPath": str(cli)} if cli is not None else {}
    script = tmp_path / "drive_opencode.mjs"
    script.write_text(
        f"""
const mod = await import({json.dumps(OPENCODE_PLUGIN.as_uri())});
const repo = {json.dumps(str(repo))};
const prompts = [];
const ctx = {{ directory: repo, worktree: repo,
  client: {{ session: {{ prompt: async (req) => {{ prompts.push(req.body.parts[0].text); }} }} }} }};
const hooks = await mod.default(ctx, {json.dumps(options)});
const results = [];
for (const [tool, args] of {json.dumps(calls)}) {{
  try {{
    await hooks["tool.execute.before"]({{ tool, sessionID: "s1", callID: "c" }}, {{ args }});
    results.push({{ tool, decision: "allow" }});
  }} catch (err) {{
    results.push({{ tool, decision: "deny", reason: String(err && err.message) }});
  }}
}}
await hooks.event({{ event: {{ type: "session.idle", properties: {{ sessionID: "s1" }} }} }});
console.log(JSON.stringify({{ results, prompts }}));
""",
        encoding="utf-8",
    )
    proc = subprocess.run([str(NODE), str(script)], cwd=repo, env=env, capture_output=True, text=True,
                          timeout=120, check=False)
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    out["guard_calls"] = len(_calls(log))
    return out


WRITE_SRC = ("write", {"filePath": "src/app.py", "content": "def f():\n    return 2\n"})
WRITE_README = ("write", {"filePath": "README.md", "content": "# changed\n"})
WRITE_MIGRATION = ("write", {"filePath": "migrations/001.sql", "content": "drop table t;\n"})
BASH = ("bash", {"command": "ls"})


def _decisions(out: dict[str, Any]) -> list[str]:
    return [r["decision"] for r in out["results"]]


@needs_node
@pytest.mark.parametrize("mode", MODES)
def test_opencode_allows_with_an_empty_scope_file_and_no_record(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    absent = _opencode(repo, tmp_path, [WRITE_SRC, WRITE_README, BASH])
    assert (_decisions(absent), absent["prompts"], absent["guard_calls"]) == (["allow"] * 3, [], 0), absent
    _host_placeholder(_scope(repo), mode)
    during = _opencode(repo, tmp_path, [WRITE_SRC, WRITE_README, BASH])
    assert (_decisions(during), during["prompts"]) == (["allow"] * 3, []), during


@needs_node
@pytest.mark.parametrize("with_policy", [False, True], ids=["no_policy", "policy"])
def test_opencode_allows_in_the_fresh_repository_seen_live(tmp_path: Path, with_policy: bool) -> None:
    repo = _repo(tmp_path, with_policy=with_policy)
    _host_placeholder(_scope(repo))
    _host_placeholder(_record_dir(repo))
    if not with_policy:
        _host_placeholder(repo / ".lcb-policy.json")
    out = _opencode(repo, tmp_path, [WRITE_SRC, BASH])
    assert (_decisions(out), out["prompts"]) == (["allow", "allow"], []), out


@needs_node
def test_opencode_still_enforces_the_policy_beside_the_placeholder(tmp_path: Path) -> None:
    repo = _repo(tmp_path, with_policy=True)
    _host_placeholder(_scope(repo))
    out = _opencode(repo, tmp_path, [WRITE_SRC, WRITE_MIGRATION])
    assert _decisions(out) == ["allow", "deny"], out
    assert "protected path" in out["results"][1]["reason"], out


@needs_node
def test_opencode_still_guards_a_real_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _triage(repo)
    out = _opencode(repo, tmp_path, [WRITE_SRC, WRITE_README])
    assert _decisions(out) == ["allow", "deny"], out
    assert "allowed_paths" in out["results"][1]["reason"], out


@needs_node
def test_opencode_still_stops_on_an_emptied_recorded_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, with_policy=True)
    _triage(repo)
    _scope(repo).write_bytes(b"")
    out = _opencode(repo, tmp_path, [WRITE_SRC])
    assert _decisions(out) == ["deny"], out
    assert len(out["prompts"]) == 1 and "scope_state_tampered" in out["prompts"][0], out


@needs_node
def test_opencode_still_denies_an_unreadable_scope_with_no_record(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _unreadable(repo, "newline")
    out = _opencode(repo, tmp_path, [WRITE_SRC])
    assert _decisions(out) == ["deny"], out
    assert "Invalid scope.json" in out["results"][0]["reason"], out


@needs_node
@pytest.mark.parametrize("kind", MOUNT_POINTS)
def test_opencode_before_during_and_after_each_mount_point(tmp_path: Path, kind: str) -> None:
    """Each host mount point alone, absent then present then gone: every call is allowed and no stop prompt.
    Any of the three makes the plugin ask `guard` (two tool calls and one idle: three calls), which answers
    as without it; the plugin itself never judges the file."""
    repo = _repo(tmp_path)
    seen = []
    for step in ("before", "during", "after"):
        if step == "during":
            path = _host_placeholder(_mount_point(repo, kind))
        if step == "after":
            path.unlink()
        out = _opencode(repo, tmp_path, [WRITE_SRC, BASH])
        seen.append((_decisions(out), out["prompts"], out["guard_calls"]))
    assert seen == [(["allow", "allow"], [], 0), (["allow", "allow"], [], 3), (["allow", "allow"], [], 0)], seen


@needs_node
def test_opencode_still_stops_on_a_damaged_record_alone(tmp_path: Path) -> None:
    """A one-byte `<git-dir>/lcb` is an unusable record (P6.U7), not a placeholder: tampering, with no scope file."""
    repo = _repo(tmp_path)
    _record_dir(repo).write_bytes(b"x")
    out = _opencode(repo, tmp_path, [WRITE_SRC])
    assert _decisions(out) == ["deny"], out
    assert len(out["prompts"]) == 1 and "scope_state_tampered" in out["prompts"][0], out


@needs_node
@pytest.mark.parametrize("entry", ["index", "server"], ids=["1.x_index", "2.x_server"])
def test_opencode_policy_only_repo_invokes_guard_on_both_load_paths(tmp_path: Path, entry: str) -> None:
    """P1.U7's frozen wording says the adapter "must also trigger on a committed policy". The marker check
    legitimately moved into the shared `guard-core.mjs` helper when the 2.5.1 `server.mjs` route was added
    (one implementation, both load paths), so this verifies the real property behind that wording, deeper
    and for both host shapes: with only `.lcb-policy.json` at the repo top (no scope, no record), each load
    path's `isGuarded` probe returns true and the plugin starts the real guard per guarded tool call and at
    idle — exactly the historical behaviour the 1.x entry had when the marker lived in `index.mjs`."""
    repo = _repo(tmp_path, with_policy=True)
    assert not _scope(repo).exists() and not _record_dir(repo).exists()
    entry_uri = (OPENCODE_PLUGIN if entry == "index" else ROOT / "adapters" / "opencode" / "server.mjs").as_uri()
    env, log = _shim(tmp_path)
    log.unlink(missing_ok=True)
    script = tmp_path / "drive_policy_only.mjs"
    script.write_text(
        f"""
const mod = await import({json.dumps(entry_uri)});
const entry = {json.dumps(entry)};
const repo = {json.dumps(str(repo))};
const prompts = [];
const results = [];
let toolHook = null;
let idleHook = null;
if (entry === "index") {{
  const ctx = {{ directory: repo, worktree: repo,
    client: {{ session: {{ prompt: async (req) => {{ prompts.push(req.body.parts[0].text); }} }} }} }};
  const hooks = await mod.default(ctx, {{}});
  toolHook = (tool, args) => hooks["tool.execute.before"]({{ tool, sessionID: "s1" }}, {{ args }});
  idleHook = () => hooks.event({{ event: {{ type: "session.idle", properties: {{ sessionID: "s1" }} }} }});
}} else {{
  let registered = {{}};
  const input = {{
    options: {{}},
    location: {{ directory: repo, project: {{ canonical: repo }} }},
    tool: {{ hook: (name, cb) => {{ registered[name] = cb; }} }},
    session: {{
      hook: (name, cb) => {{ registered[name] = cb; }},
      prompt: async (req) => {{ prompts.push(req.text); }},
    }},
  }};
  await mod.default.setup(input);
  toolHook = (tool, args) => registered["execute.before"]({{ tool, input: args, sessionID: "s1" }});
  idleHook = () => registered["experimental.idle"]({{ sessionID: "s1" }});
}}
for (const [tool, args] of {json.dumps([WRITE_SRC, WRITE_MIGRATION])}) {{
  try {{
    await toolHook(tool, args);
    results.push({{ tool, decision: "allow" }});
  }} catch (err) {{
    results.push({{ tool, decision: "deny", reason: String(err && err.message) }});
  }}
}}
await idleHook();
// the documented helper is genuinely available from the 1.x entry point, and is the shared implementation
const core = await import({json.dumps((ROOT / "adapters" / "opencode" / "guard-core.mjs").as_uri())});
console.log(JSON.stringify({{ results, prompts, helper_is_shared: mod.isGuarded === core.isGuarded }}));
""",
        encoding="utf-8",
    )
    proc = subprocess.run([str(NODE), str(script)], cwd=repo, env=env, capture_output=True, text=True,
                          timeout=120, check=False)
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    out["guard_calls"] = len(_calls(log))
    # two tool calls + one idle, each starting the real guard on a policy-only repo
    assert out["guard_calls"] == 3, out
    assert _decisions(out) == ["allow", "deny"], out
    assert "protected path" in out["results"][1]["reason"], out
    # policy-only stop: the guard itself allows without a scope (no stop prompt) — it decided,
    # the plugin merely invoked it
    assert out["prompts"] == [], out
    if entry == "index":
        assert out["helper_is_shared"] is True, "index.mjs must re-export the guard-core isGuarded"
    calls = _calls(log)
    assert f"{ROOT / 'scripts' / 'lcb.py'} guard --mode hook-opencode-pretool" in calls[0], calls
    assert f"{ROOT / 'scripts' / 'lcb.py'} guard --mode hook-opencode-stop" in calls[-1], calls


@needs_node
def test_opencode_asks_guard_while_the_placeholder_is_there(tmp_path: Path) -> None:
    """What the chosen design costs: the plugin still starts `guard` for the placeholder (it does not repeat
    P6.U6's test in JavaScript), so a broken lcb install denies in that window, as it does under a policy."""
    repo = _repo(tmp_path)
    broken = tmp_path / "broken_lcb.py"
    broken.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    absent = _opencode(repo, tmp_path, [WRITE_SRC], cli=broken)
    assert (_decisions(absent), absent["guard_calls"]) == (["allow"], 0), absent
    _host_placeholder(_scope(repo))
    during = _opencode(repo, tmp_path, [WRITE_SRC], cli=broken)
    assert (_decisions(during), during["guard_calls"]) == (["deny"], 2), "one call per hook, both fail closed"
    assert "execution failed" in during["results"][0]["reason"], during
    assert len(during["prompts"]) == 1 and "execution failed" in during["prompts"][0], during


# --- docs ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("readme", [GEMINI_README, OPENCODE_README], ids=["gemini", "opencode"])
def test_the_adapter_readmes_state_the_rule(readme: Path) -> None:
    text = " ".join(readme.read_text(encoding="utf-8").split())
    assert SENTENCE in text


def test_the_opencode_readme_names_the_plugins_real_helper() -> None:
    text = OPENCODE_README.read_text(encoding="utf-8")
    assert "hasActiveScope" not in text, "the plugin's helper is isGuarded"
    assert "[adapters/opencode/index.mjs:isGuarded]" in text
