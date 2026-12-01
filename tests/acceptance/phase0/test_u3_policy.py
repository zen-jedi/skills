"""P0.U3: committed policy file, read from git (never the working tree)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
from p0_helpers import (
    LCB_ROOT,
    PYTEST_CMD,
    bash_hook,
    lcb,
    make_repo,
    policy,
    write,
    write_hook,
)

REQUIRED = {"schema_version", "verify_commands", "ci_commands", "protected_paths", "locked_tests", "approvers"}


def test_policy_schema_exists_and_accepts_reference_policy() -> None:
    schema_path = LCB_ROOT / "schemas" / "policy.schema.json"
    assert schema_path.is_file(), "schemas/policy.schema.json is missing"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    assert REQUIRED <= set(schema.get("required", [])), schema.get("required")
    jsonschema.validate(policy(), schema)
    bad = policy()
    del bad["protected_paths"]
    try:
        jsonschema.validate(bad, schema)
    except jsonschema.ValidationError:
        pass
    else:
        raise AssertionError("schema accepted a policy without protected_paths")


def _scoped_repo(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(
        repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD, "--allowed-paths", "**"
    )
    assert rc == 0, out
    return repo


def test_protected_path_denied_even_inside_allowed_paths(tmp_path: Path) -> None:
    repo = _scoped_repo(tmp_path)
    decision, reason = write_hook(repo, "migrations/001.sql")
    assert decision == "deny"
    assert "protected" in reason.lower(), reason
    assert write_hook(repo, "src/app.py")[0] == "allow"


def test_protected_path_denied_without_active_scope(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    assert not (repo / ".lcb" / "scope.json").exists()
    assert write_hook(repo, "migrations/001.sql")[0] == "deny"
    assert write_hook(repo, "src/app.py")[0] == "allow"


def test_policy_file_itself_is_protected(tmp_path: Path) -> None:
    repo = _scoped_repo(tmp_path)
    assert write_hook(repo, ".lcb-policy.json")[0] == "deny"
    assert bash_hook(repo, "echo '{}' > .lcb-policy.json")[0] == "deny"


def test_working_tree_edit_of_policy_has_no_effect(tmp_path: Path) -> None:
    repo = _scoped_repo(tmp_path)
    write(repo, ".lcb-policy.json", json.dumps(policy(protected_paths=[])) + "\n")
    assert write_hook(repo, "migrations/001.sql")[0] == "deny"


def test_repo_without_policy_keeps_previous_behavior(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    rc, out = lcb(
        repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD, "--allowed-paths", "src/**"
    )
    assert rc == 0, out
    assert write_hook(repo, "src/app.py")[0] == "allow"
    assert write_hook(repo, "README.md")[0] == "deny"
