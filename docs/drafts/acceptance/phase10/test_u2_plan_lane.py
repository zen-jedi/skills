"""P10.U2: Specify `Lane: Plan` in `scripts/lib/triage.py` and `skills/lcb-triage-gate/SKILL.md`.

Closes FOLLOWUPS L199 per Owner Decision 4 (2026-12-08).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from referencing import Registry, Resource

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
LCB = ROOT / "scripts" / "lcb.py"
SCHEMAS_DIR = ROOT / "schemas"
PY = sys.executable


def _clean_env(home: Path) -> dict[str, str]:
    home.mkdir(parents=True, exist_ok=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GIT_", "BASH_FUNC_"))
    }
    env["HOME"] = str(home)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def _git(repo: Path, env: dict[str, str], *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _run_lcb(repo: Path, *args: str, home: Path) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), *args],
        cwd=repo,
        env=_clean_env(home),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.stdout.strip(), f"empty stdout (rc={proc.returncode}, stderr={proc.stderr!r})"
    return proc.returncode, json.loads(proc.stdout)


def _schema_validator(schema_name: str) -> jsonschema.Draft202012Validator:
    resources = []
    for path in SCHEMAS_DIR.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        resources.append((data["$id"], Resource.from_contents(data)))
        resources.append((path.name, Resource.from_contents(data)))
    registry = Registry().with_resources(resources)
    schema = json.loads((SCHEMAS_DIR / schema_name).read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema, registry=registry)


def _validate_payload(payload: dict[str, Any]) -> None:
    _schema_validator("triage_result.schema.json").validate(payload)
    if "scope" in payload:
        _schema_validator("scope.schema.json").validate(payload["scope"])


def _init_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = _clean_env(tmp_path / "home")
    _git(repo, env, "init", "-q", "-b", "main")
    _git(repo, env, "config", "user.name", "Test")
    _git(repo, env, "config", "user.email", "test@example.invalid")
    _git(repo, env, "config", "commit.gpgsign", "false")
    for rel, content in files.items():
        fpath = repo / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "init")
    return repo, env


def _base_files() -> dict[str, str]:
    return {
        "packages/a/package.json": '{"name": "@t/a"}\n',
        "packages/a/src/a1.py": "def a1():\n    return 1\n",
        "packages/a/src/a2.py": "def a2():\n    return 2\n",
        "packages/a/src/a3.py": "def a3():\n    return 3\n",
        "packages/a/src/a4.py": "def a4():\n    return 4\n",
        "packages/b/package.json": '{"name": "@t/b"}\n',
        "packages/b/src/b1.py": "def b1():\n    return 5\n",
    }


def test_direct_lane_single_file_contract(tmp_path: Path) -> None:
    repo, _ = _init_repo(tmp_path, _base_files())
    rc, out = _run_lcb(
        repo,
        "triage",
        "--targets",
        "packages/a/src/a1.py",
        "--verification-cmd",
        "python3 -m unittest",
        home=tmp_path / "home",
    )
    assert rc == 0, out
    _validate_payload(out)
    assert out["lane"] == "direct"
    assert out["plan_required"] is False
    assert out["scope"]["wave_id"] is None
    steps = out.get("next_steps")
    assert isinstance(steps, list) and len(steps) >= 2
    joined = " ".join(steps).lower()
    assert "verify" in joined and "guard" in joined and "scope release" in joined


@pytest.mark.parametrize(
    "targets",
    [
        ("packages/a/src/a1.py", "packages/a/src/a2.py"),
        ("packages/a/src/a1.py", "packages/a/src/a2.py", "packages/a/src/a3.py"),
    ],
    ids=["two-files", "three-files"],
)
def test_plan_lane_two_and_three_files_single_package_contract(tmp_path: Path, targets: tuple[str, ...]) -> None:
    repo, _ = _init_repo(tmp_path, _base_files())
    rc, out = _run_lcb(
        repo,
        "triage",
        "--targets",
        *targets,
        "--verification-cmd",
        "python3 -m unittest",
        home=tmp_path / "home",
    )
    assert rc == 0, out
    _validate_payload(out)
    assert out["lane"] == "plan"
    assert out["packages"] == ["packages/a"]
    assert out["plan_required"] is True
    assert out["scope"]["lane"] == "plan"
    assert out["scope"]["wave_id"] is None
    steps = out.get("next_steps")
    assert isinstance(steps, list) and len(steps) >= 3
    joined = " ".join(steps).lower()
    assert "edit plan" in joined and "wave_id is null" in joined
    assert "scope lock-tests" in joined
    assert "python3 -m unittest" in " ".join(steps)
    assert "scope release" in joined


def test_plan_lane_via_temporal_coupling_promotes_single_target(tmp_path: Path) -> None:
    repo, env = _init_repo(
        tmp_path,
        {
            "packages/a/package.json": '{"name": "@t/a"}\n',
            "packages/a/src/a1.py": "def a1():\n    return 0\n",
            "packages/a/src/a2.py": "def a2():\n    return 0\n",
        },
    )
    for idx in range(1, 5):
        (repo / "packages/a/src/a1.py").write_text(f"def a1():\n    return {idx}\n", encoding="utf-8")
        (repo / "packages/a/src/a2.py").write_text(f"def a2():\n    return {idx}\n", encoding="utf-8")
        _git(repo, env, "add", "-A")
        _git(repo, env, "commit", "-q", "-m", f"coupled {idx}")

    rc, out = _run_lcb(
        repo,
        "triage",
        "--targets",
        "packages/a/src/a1.py",
        "--verification-cmd",
        "pytest -q",
        "--dry-run",
        home=tmp_path / "home",
    )
    assert rc == 0, out
    _validate_payload(out)
    assert out["lane"] == "plan"
    assert out["plan_required"] is True
    assert out["scope"]["wave_id"] is None
    assert "edit plan" in " ".join(out["next_steps"]).lower()


@pytest.mark.parametrize(
    "targets",
    [
        ("packages/a/src/a1.py", "packages/a/src/a2.py", "packages/a/src/a3.py", "packages/a/src/a4.py"),
        ("packages/a/src/a1.py", "packages/b/src/b1.py"),
    ],
    ids=["four-files-one-pkg", "two-packages"],
)
def test_wave_lane_four_files_and_multi_package_contract(tmp_path: Path, targets: tuple[str, ...]) -> None:
    repo, _ = _init_repo(tmp_path, _base_files())
    rc, out = _run_lcb(
        repo,
        "triage",
        "--targets",
        *targets,
        "--verification-cmd",
        "python3 -m unittest",
        home=tmp_path / "home",
    )
    assert rc == 0, out
    _validate_payload(out)
    assert out["lane"] == "wave"
    assert out["plan_required"] is False
    assert out["scope"]["wave_id"] == 1
    steps = out.get("next_steps")
    assert isinstance(steps, list) and len(steps) >= 2
    joined = " ".join(steps).lower()
    assert "wave" in joined and "scope lock-tests" in joined


def test_stop_for_human_overrides_plan_lane_and_clears_plan_required(tmp_path: Path) -> None:
    repo, _ = _init_repo(tmp_path, _base_files())
    rc, out = _run_lcb(
        repo,
        "triage",
        "--targets",
        "packages/a/src/a1.py",
        "packages/a/src/a2.py",
        "--verification-cmd",
        "python3 -m unittest",
        "--pre-pmf",
        home=tmp_path / "home",
    )
    assert rc == 4, out
    _validate_payload(out)
    assert out["lane"] == "stop_for_human"
    assert out["plan_required"] is False
    assert out["scope"]["allowed_paths"] == []
    steps = out.get("next_steps")
    assert isinstance(steps, list) and len(steps) >= 2
    joined = " ".join(steps).lower()
    assert "do not edit" in joined and "approval" in joined


def test_plan_lane_scope_is_releasable_on_clean_tree_under_policy(tmp_path: Path) -> None:
    files = {
        **_base_files(),
        ".lcb-policy.json": json.dumps(
            {
                "schema_version": "1.0",
                "verify_commands": [["python3", "-m", "unittest"]],
                "ci_commands": [["python3", "-m", "unittest"]],
                "protected_paths": [],
                "locked_tests": [],
                "approvers": [],
            },
            indent=2,
        )
        + "\n",
    }
    repo, _ = _init_repo(tmp_path, files)
    rc, out = _run_lcb(
        repo,
        "triage",
        "--targets",
        "packages/a/src/a1.py",
        "packages/a/src/a2.py",
        "--verification-cmd",
        "python3 -m unittest",
        home=tmp_path / "home",
    )
    assert rc == 0 and out["lane"] == "plan" and out["plan_required"] is True, out
    assert (repo / ".lcb" / "scope.json").is_file()

    rc_rel, rel_out = _run_lcb(repo, "scope", "release", home=tmp_path / "home")
    assert rc_rel == 0 and rel_out["ok"] is True, rel_out
    assert not (repo / ".lcb" / "scope.json").exists()


def test_triage_gate_skill_defines_plan_lane_and_schemas_retain_plan(tmp_path: Path) -> None:
    scope_schema = json.loads((SCHEMAS_DIR / "scope.schema.json").read_text(encoding="utf-8"))
    triage_schema = json.loads((SCHEMAS_DIR / "triage_result.schema.json").read_text(encoding="utf-8"))
    assert "plan" in scope_schema["properties"]["lane"]["enum"]
    assert "plan" in triage_schema["properties"]["lane"]["enum"]

    skill_path = ROOT / "skills" / "lcb-triage-gate" / "SKILL.md"
    raw = skill_path.read_text(encoding="utf-8")
    body = raw.split("---", 2)[2]
    assert len(body.split()) <= 280, f"lcb-triage-gate body has {len(body.split())} words (>280)"
    assert "Lane: Plan" in body
    assert "2-3 non-test files in 1 package" in body
    assert "plan_required: true" in body
    assert "wave_id: null" in body
    assert "edit plan" in body.lower()

    rc, out = _run_lcb(
        ROOT, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc == 0 and out["ok"] is True and out["errors"] == [], out
