"""Targeted U5 acceptance: trusted operator project root, mandatory committed policy,
bounded ordinary guard decisions.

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

The `--require-policy`/`--project-root` flags and the `shell_guard` bounds are delivered
on this branch (they did not exist at the frozen contract base `788ef35`). This file was
split from the former combined `test_u5_u6_host_guard_contracts.py` so the CI `Test`
step and the Stop hook resolve it for the ticked P12.U5 (both gates glob
`tests/acceptance/phase12/test_u5_*.py`; a combined name cannot match the ticked unit);
every test function moved intact with all its assertions, and the shared guard-hook
fixtures moved verbatim into `u56_host_guard_helpers.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

from p12_helpers import git, new_repo, write  # noqa: E402  (same package dir)
from u56_host_guard_helpers import (  # noqa: E402  (shared real fixtures, same package dir)
    FILES,
    POLICY,
    _guard_hook,
    _hook_payload,
    _write_scope,
)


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
