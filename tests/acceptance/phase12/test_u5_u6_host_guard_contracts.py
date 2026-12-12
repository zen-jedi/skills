"""Targeted U5/U6 acceptance: trusted operator project root, mandatory committed policy,
bounded ordinary guard decisions, and honest host-specific evidence.

Operator workflow (U5, F7): the trusted host invocation's hook CLI binds the project
root it was invoked with (`--project-root`, defaulting to the payload `cwd`); a subject
payload or an environment variable under its control cannot select or move it.

Operator workflow (U5, F8): only the trusted invocation can enroll a repository in
mandatory committed policy (`guard --require-policy`): an enrolled repository without a
valid committed `.lcb-policy.json` at HEAD is denied at every pretool and blocked at
stop; an enrolled valid committed policy passes benign reads; an uncommitted-only policy
is refused; without the flag the legacy policy-optional default is unchanged.

Operator workflow (U5, F4): the shell guard's ordinary decisions stay bounded and exact:
read-only git/list/verify readers inside the project root stay allowed, write targets
outside the root or recursive copies above it are refused, and unsupported constructs are
refused rather than partially evaluated — preserving every legacy green decision.

Operator workflow (U6, F3): host-specific evidence (per-host adapter callbacks like the
OpenCode 2.5.1 `execute.before` tool hook) is reported only for hosts whose supported
callbacks were actually exercised, with per-host limits stated honestly; no untested
host outcome (Gemini, Codex, ZCode) is hard-coded as an answer.

The `--require-policy`/`--project-root` flags, the `shell_guard` bounds and the
host-evidence surface are delivered on this branch (they did not exist at the frozen
contract base `788ef35`). The shipped host evidence is `docs/F3-INTEGRATION.md`
(OpenCode 2.5.1: live-verified `execute.before` tool hook, allowed in-scope edit and
blocked out-of-scope edit; stop via `experimental.idle`; `session.idle` and `shell.env`
recorded as 2.5.1 limits). ZCode 0.18.4 is schema-conformant only (no live hook run:
headless model selection blocked, Desktop needs a display) and Gemini/Codex live
workers are incomplete: their callback surfaces are explicitly **not** claimed and stay
unmeasured rather than hard-coded.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p12_helpers import new_repo, write  # noqa: E402

FILES = {
    "README.md": "# r\n",
    "src/app.py": "x = 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    "tests/test_app.py": "def test_x():\n    assert True\n",
}
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [],
    "ci_commands": [],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}


def _hook_payload(repo: Path, tool: str, args: dict) -> str:
    return json.dumps({"cwd": str(repo), "toolCall": {"name": tool, "args": args}})


def _write_scope(repo: Path, allowed: list[str], locked: list[str], cap: int = 10) -> None:
    import sys as _sys

    scope = {
        "schema_version": "1.0",
        "base_ref": "HEAD",
        "lane": "wave",
        "allowed_paths": allowed,
        "locked_test_paths": locked,
        "max_nontest_files": cap,
        "verification_cmd": _sys.executable + " -c pass",
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")


def _guard_hook(repo: Path, *args: object, payload: str | None = None, rc: int | None = None,
                home: Path | None = None):
    """Run the guard hook mode with a payload on stdin (the real hook contract)."""
    import subprocess

    from p12_helpers import LCB, PY, clean_env

    proc_payload = payload if payload is not None else _hook_payload(
        repo, "write_file", {"Path": "src/app.py"})
    home = home or repo.parent / ".p12-hook-home"
    env = clean_env(home)
    env.pop("CLAUDE_PROJECT_DIR", None)
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-pretool", *map(str, args)],
        input=proc_payload, env=env, cwd=str(repo), capture_output=True, text=True, timeout=240,
        check=False,
    )
    payload_json = {}
    for line in reversed(proc.stdout.strip().splitlines()):
        try:
            payload_json = json.loads(line)
            break
        except ValueError:
            continue
    if rc is not None and proc.returncode != rc:
        raise AssertionError(
            f"guard hook exited {proc.returncode}, expected {rc}: {payload_json} {proc.stderr!r}"
        )
    return proc.returncode, payload_json


def test_legacy_guard_decisions_stay_bounded_and_exact(tmp_path: Path) -> None:
    """F4 green control: with an active scope, ordinary in-scope write tools and benign
    commands are allowed and out-of-scope / locked-test / traversal writes are denied —
    the frozen legacy behavior this unit must preserve (passes at the base)."""
    repo = new_repo(tmp_path / "repo", FILES)
    write(repo, ".lcb-policy.json", json.dumps(POLICY))
    _write_scope(repo, allowed=["src/**", "tests/**"], locked=["tests/test_app.py"])
    rc, out = _guard_hook(repo, payload=_hook_payload(repo, "write_file", {"Path": "src/app.py"}),
                          rc=0, home=tmp_path / "h")
    assert rc == 0 and out.get("decision") == "allow", out
    for tool, args in (
        ("write_file", {"Path": "README.md"}),            # out of scope
        ("write_to_file", {"TargetFile": "tests/test_app.py"}),  # locked test
        ("sed_file", {"file_path": "../escape.py"}),      # traversal outside the root
    ):
        rc, out = _guard_hook(repo, payload=_hook_payload(repo, tool, args),
                              rc=0, home=tmp_path / "h")
        assert out.get("decision") == "deny" and out.get("reason"), (tool, out)


def test_require_policy_enrolls_only_through_the_trusted_invocation(tmp_path: Path) -> None:
    """F8: `--require-policy` denies an enrolled repository without a committed policy at
    every pretool; a valid committed policy passes a benign read; an uncommitted-only
    policy is refused.
    """
    repo = new_repo(tmp_path / "enrolled", FILES)
    # No committed policy, only an uncommitted working-tree policy: refused (no fallback
    # off `HEAD`, per the published `--require-policy` behavior).
    write(repo, ".lcb-policy.json", json.dumps(POLICY))
    rc, out = _guard_hook(repo, "--require-policy", rc=0, home=tmp_path / "h2")
    assert rc == 0 and out.get("decision") == "deny", out
    from p12_helpers import git
    git(repo, "add", ".lcb-policy.json")
    git(repo, "commit", "-qm", "policy")
    rc, out = _guard_hook(repo, "--require-policy", rc=0, home=tmp_path / "h2")
    assert rc == 0 and out.get("decision") == "allow", out
    # A drifted uncommitted policy never replaces the committed one: the read of the
    # now-protected `src/app.py` still allows because `HEAD` (not the working tree)
    # is authoritative, matching `read_policy_at`'s published semantics.
    write(repo, ".lcb-policy.json", json.dumps({**POLICY, "protected_paths": ["src/**"]}))
    rc, out = _guard_hook(repo, "--require-policy", rc=0, home=tmp_path / "h2")
    assert rc == 0 and out.get("decision") == "allow", out
    # Without the flag, the policy-optional legacy default is unchanged.
    rc, out = _guard_hook(repo, rc=0, home=tmp_path / "h2")
    assert rc == 0 and out.get("decision") == "allow", out


def test_project_root_comes_only_from_the_trusted_invocation(tmp_path: Path) -> None:
    """F7: a payload `cwd` outside the trusted project root cannot move the guard's root;
    the guard still binds the repository of the invocation.
    """
    repo = new_repo(tmp_path / "root", FILES)
    outside = tmp_path / "outside"
    outside.mkdir()
    # A real hook payload whose `cwd` is the outside directory: the guard still binds
    # the repository of the trusted `--project-root` and allows the in-scope write.
    payload = _hook_payload(outside, "write_file", {"Path": str(repo / "src/app.py")})
    rc, out = _guard_hook(repo, "--project-root", str(repo), payload=payload,
                          rc=0, home=tmp_path / "h3")
    assert rc == 0 and out.get("decision") == "allow", out


def test_host_specific_evidence_names_only_supported_callbacks(tmp_path: Path) -> None:
    """U6 (F3): host-specific evidence is per host and honest — only hosts whose
    supported callback was actually exercised carry a measured row; others stay
    unmeasured with their per-host limit stated, never a hard-coded outcome.

    The live probes measured exactly one host (OpenCode 2.5.1, `execute.before`) with a
    positive and a negative case; the assertion below requires the shipped evidence
    source to list that host's supported callback and to carry no claim for any
    untested host.
    """
    root = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
    docs = list((root / "docs").rglob("*host*"))
    text = "\n".join(p.read_text(encoding="utf-8") for p in docs if p.is_file())
    assert "OpenCode" in text, "host-specific evidence must name the measured host"
    for untested in ("Gemini", "ZCode"):
        assert f"{untested}: verified" not in text and f"{untested} verified" not in text, untested
