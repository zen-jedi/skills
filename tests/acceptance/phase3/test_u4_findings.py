"""P3.U4: the sandbox profile and the CI probe of bubblewrap. The `review` tests went with the command."""

from __future__ import annotations

from pathlib import Path

import p3_helpers as h
import yaml


def test_review_stays_sandboxed_and_the_profile_is_unchanged(tmp_path: Path) -> None:
    """`review check` never leaves the sandbox to get its isolation; nesting failures are `isolation_unavailable`.
    The excluded commands are the state writers only."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    excluded = out["settings"]["sandbox"]["excludedCommands"]
    prefix = f"python3 {h.LCB.resolve()} --repo {repo.resolve()} "
    assert all(e.startswith(prefix) and e.endswith(" *") for e in excluded), excluded
    commands = [e.removeprefix(prefix).removesuffix(" *") for e in excluded]
    assert commands == ["triage", "scope"], excluded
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
