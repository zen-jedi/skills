"""P0.U8: no false blocks on artifacts the skills require; every deny says what to do next."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
from p0_helpers import (
    LCB_ROOT,
    PYTEST,
    PYTEST_CMD,
    bash_hook,
    git,
    lcb,
    make_repo,
    policy,
    write,
    write_hook,
)


def _scoped(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(
        repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD,
        "--allowed-paths", "src/**", "tests/**",
    )
    assert rc == 0, out
    return repo


def test_quirks_log_is_writable_in_scope(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    assert write_hook(repo, "QUIRKS.md")[0] == "allow"


def test_goldfish_pack_writes_valid_bundle(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    write(repo, "src/app.py", "def f():\n    return 1  # touched\n")
    rc, out = lcb(repo, "goldfish", "pack")
    assert rc == 0, out
    bundle_path = repo / ".lcb" / "goldfish_bundle.json"
    assert bundle_path.is_file(), out
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    schema = json.loads((LCB_ROOT / "schemas" / "goldfish_bundle.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(bundle, schema)
    assert {"schema_version", "base_ref", "diff_paths", "scope"} <= set(schema.get("required", []))
    assert "src/app.py" in bundle["diff_paths"]


def test_skills_point_to_goldfish_pack() -> None:
    for skill in sorted((LCB_ROOT / "skills").glob("*/SKILL.md")):
        text = skill.read_text(encoding="utf-8")
        if "goldfish_bundle" in text:
            assert "goldfish pack" in text, f"{skill} tells the agent to write the bundle by hand"


def test_tool_caches_do_not_count_as_tree_mutation(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    write(repo, ".gitignore", "")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "no ignores")
    rc, out = lcb(repo, "verify", "--", *PYTEST, "-q", "tests", bytecode=True)
    assert rc == 0, out
    assert out.get("passed") is True, out


def test_every_deny_says_what_to_do_next(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    denies = [
        write_hook(repo, "README.md"),
        write_hook(repo, ".lcb/scope.json"),
        write_hook(repo, "migrations/001.sql"),
        bash_hook(repo, "git commit --no-verify -m x"),
    ]
    stop_repo = make_repo(tmp_path / "stop", with_policy=policy())
    rc, _ = lcb(stop_repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", PYTEST_CMD)
    assert rc == 4
    denies.append(write_hook(stop_repo, "src/app.py"))
    for decision, reason in denies:
        assert decision == "deny", reason
        assert "Next:" in reason, f"deny without guidance: {reason!r}"
