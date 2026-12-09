"""Unit tests for `lcb.py triage` (churn, coupling, boundaries, stop-criteria, scope lock)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
from referencing import Registry, Resource

from conftest import SCHEMAS_DIR, git_run, init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_POLICY_FAIL, EXIT_STOP_FOR_HUMAN


def _schema_validator(schema_name: str) -> jsonschema.Draft202012Validator:
    resources = []
    for path in SCHEMAS_DIR.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        uri = data["$id"]
        resources.append((uri, Resource.from_contents(data)))
        resources.append((path.name, Resource.from_contents(data)))
    registry = Registry().with_resources(resources)
    schema = json.loads((SCHEMAS_DIR / schema_name).read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema, registry=registry)


def _validate_triage_and_scope(payload: dict[str, Any]) -> None:
    _schema_validator("triage_result.schema.json").validate(payload)
    if "scope" in payload:
        _schema_validator("scope.schema.json").validate(payload["scope"])


def _commit_file(repo: Path, rel: str, content: str, msg: str) -> None:
    fpath = repo / rel
    fpath.parent.mkdir(parents=True, exist_ok=True)
    fpath.write_text(content, encoding="utf-8")
    git_run(repo, "add", rel)
    git_run(repo, "commit", "-m", msg)


def test_triage_direct_plan_wave_lanes_and_schemas(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "lanes",
        files={
            "packages/a/package.json": '{"name": "@t/a"}\n',
            "packages/a/src/a1.ts": "export function a1(x: number) { if (x > 0) return 1; if (x < 0) return -1; return 0; }\n",
            "packages/a/src/a2.ts": "export function a2() { return 2; }\n",
            "packages/a/src/a3.ts": "export function a3() { return 3; }\n",
            "packages/a/tests/a1.spec.ts": "import { a1 } from '../src/a1';\n",
            "packages/b/package.json": '{"name": "@t/b"}\n',
            "packages/b/src/b1.ts": "export function b1() { return 4; }\n",
        },
    )
    # Bump churn on a1.ts so it is a hotspot (>=3 commits).
    for idx in range(3):
        _commit_file(
            repo,
            "packages/a/src/a1.ts",
            f"export function a1(x: number) {{ if (x > {idx}) return 1; if (x < 0) return -1; if (x === 99) return 2; return 0; }}\n",
            f"feat: tweak a1 {idx}",
        )

    # 1. Direct lane (<=1 non-test file, matching test discovered).
    direct_res = run_lcb("--repo", str(repo), "triage", "--targets", "packages/a/src/a1.ts")
    assert direct_res.returncode == EXIT_OK
    direct_json = json.loads(direct_res.stdout)
    _validate_triage_and_scope(direct_json)
    assert direct_json["lane"] == "direct"
    assert direct_json["scope_path"] == ".lcb/scope.json"
    assert (repo / ".lcb" / "scope.json").is_file()
    assert "non_hotspot" not in direct_json["stop_criteria_triggered"]
    assert "lt_3_states" not in direct_json["stop_criteria_triggered"]

    (repo / ".lcb" / "scope.json").unlink()  # D1 (P11.U1): a human ends the active scope before the next task
    # 2. Plan lane (2-3 non-test files in single package).
    plan_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/a/src/a1.ts",
        "packages/a/src/a2.ts",
        "--verification-cmd",
        "npm test",
    )
    assert plan_res.returncode == EXIT_OK
    plan_json = json.loads(plan_res.stdout)
    _validate_triage_and_scope(plan_json)
    assert plan_json["lane"] == "plan"
    assert plan_json["wave_id"] if "wave_id" in plan_json else plan_json["scope"]["wave_id"] is None

    (repo / ".lcb" / "scope.json").unlink()  # D1 (P11.U1): a human ends the active scope before the next task
    # 3. Wave lane (>=2 packages, --max-nontest-files capped <=10).
    wave_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/a/src/a1.ts",
        "packages/b/src/b1.ts",
        "--verification-cmd",
        "npm test",
        "--max-nontest-files",
        "25",
    )
    assert wave_res.returncode == EXIT_OK
    wave_json = json.loads(wave_res.stdout)
    _validate_triage_and_scope(wave_json)
    assert wave_json["lane"] == "wave"
    assert wave_json["packages"] == ["packages/a", "packages/b"]
    assert wave_json["scope"]["wave_id"] == 1
    assert wave_json["scope"]["max_nontest_files"] == 10


def test_triage_raw_vs_source_churn_hotspot_and_temporal_coupling(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "coupling",
        files={
            "src/hot.py": "def hot(a, b):\n    if a:\n        return 1\n    if b:\n        return 2\n    if a == b:\n        return 3\n    return 0\n",
            "src/partner.py": "def partner():\n    return 1\n",
            "src/bulk_noise.py": "def noise():\n    return 1\n",
            "src/cold.py": "def cold():\n    return 1\n",
            "docs/notes.md": "# Notes\n",
            "package-lock.json": "{}\n",
            "tests/test_hot.py": "def test_hot():\n    assert True\n",
        },
    )

    # 4 co-change commits between hot.py and partner.py + docs/lockfile noise.
    for idx in range(4):
        (repo / "src" / "hot.py").write_text(f"def hot(a, b):\n    if a > {idx}:\n        return 1\n    if b:\n        return 2\n    if a == b:\n        return 3\n    return 0\n", encoding="utf-8")
        (repo / "src" / "partner.py").write_text(f"def partner():\n    return {idx}\n", encoding="utf-8")
        (repo / "docs" / "notes.md").write_text(f"# Notes {idx}\n", encoding="utf-8")
        (repo / "package-lock.json").write_text(f'{{"v": {idx}}}\n', encoding="utf-8")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-m", f"feat: coupled {idx}")

    # 4 bulk commits touching 55 files (>50) alongside hot.py and bulk_noise.py.
    for b_idx in range(4):
        for f_idx in range(55):
            bf = repo / "bulk" / f"f_{f_idx}.py"
            bf.parent.mkdir(parents=True, exist_ok=True)
            bf.write_text(f"VAL = {b_idx}\n", encoding="utf-8")
        (repo / "src" / "hot.py").write_text(f"def hot(a, b):\n    if a > {10 + b_idx}:\n        return 1\n    if b:\n        return 2\n    if a == b:\n        return 3\n    return 0\n", encoding="utf-8")
        (repo / "src" / "bulk_noise.py").write_text(f"def noise():\n    return {b_idx}\n", encoding="utf-8")
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-m", f"chore: bulk {b_idx}")

    # Query hot.py: partner.py is temporally coupled; bulk_noise.py is ignored because >50-file commits are excluded.
    hot_res = run_lcb("--repo", str(repo), "triage", "--targets", "src/hot.py", "--dry-run")
    assert hot_res.returncode == EXIT_OK
    hot_json = json.loads(hot_res.stdout)
    _validate_triage_and_scope(hot_json)
    coupled_paths = [c["path"] for c in hot_json["temporal_coupling"]]
    assert "src/partner.py" in coupled_paths
    assert "src/bulk_noise.py" not in coupled_paths
    assert hot_json["hotspot_percentile"] > 80.0
    assert hot_json["scope_path"] is None
    assert not (repo / ".lcb" / "scope.json").exists()

    # Query docs + source together: raw_churn includes docs/notes.md & lockfile; source_churn excludes them.
    mixed_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "docs/notes.md",
        "package-lock.json",
        "--verification-cmd",
        "pytest",
        "--dry-run",
    )
    assert mixed_res.returncode == EXIT_OK
    mixed_json = json.loads(mixed_res.stdout)
    assert mixed_json["raw_churn"]["commits"] >= 5
    assert mixed_json["source_churn"]["commits"] == 0

    # Cold file (<3 source commits and low percentile) triggers non_hotspot & lt_3_states.
    cold_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/cold.py",
        "--verification-cmd",
        "pytest",
        "--dry-run",
    )
    assert cold_res.returncode == EXIT_OK
    cold_json = json.loads(cold_res.stdout)
    assert "non_hotspot" in cold_json["stop_criteria_triggered"]
    assert "lt_3_states" in cold_json["stop_criteria_triggered"]


def test_triage_stop_criteria_missing_oracle_mixed_dirty_pre_pmf(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "stops",
        files={"src/app.py": "def run(x):\n    return x\n"},
    )

    # 1. missing_oracle (no --verification-cmd and no matching test file) -> exit 4 + empty allowed_paths.
    no_oracle = run_lcb("--repo", str(repo), "triage", "--targets", "src/app.py")
    assert no_oracle.returncode == EXIT_STOP_FOR_HUMAN
    no_oracle_json = json.loads(no_oracle.stdout)
    _validate_triage_and_scope(no_oracle_json)
    assert no_oracle_json["lane"] == "stop_for_human"
    assert "missing_oracle" in no_oracle_json["stop_criteria_triggered"]
    assert no_oracle_json["scope"]["allowed_paths"] == []
    assert json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))["allowed_paths"] == []

    # 2. --pre-pmf -> exit 4.
    pre_pmf = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/app.py",
        "--verification-cmd",
        "pytest",
        "--pre-pmf",
        "--dry-run",
    )
    assert pre_pmf.returncode == EXIT_STOP_FOR_HUMAN
    assert "pre_pmf" in json.loads(pre_pmf.stdout)["stop_criteria_triggered"]

    # 3. --intent mixed -> exit 4.
    mixed_intent = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/app.py",
        "--verification-cmd",
        "pytest",
        "--intent",
        "mixed",
        "--dry-run",
    )
    assert mixed_intent.returncode == EXIT_STOP_FOR_HUMAN
    assert "mixed_tidy_and_fix" in json.loads(mixed_intent.stdout)["stop_criteria_triggered"]

    (repo / ".lcb" / "scope.json").unlink()  # D1 (P11.U1): a human ends the active scope before the next task
    # 4. Dirty .lcb/ alone does NOT trigger mixed_tidy_and_fix, whereas dirty src/ DOES.
    clean_with_lcb = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/app.py",
        "--verification-cmd",
        "pytest",
        "--states-count",
        "4",
    )
    assert clean_with_lcb.returncode == EXIT_OK
    clean_json = json.loads(clean_with_lcb.stdout)
    assert "mixed_tidy_and_fix" not in clean_json["stop_criteria_triggered"]
    assert "lt_3_states" not in clean_json["stop_criteria_triggered"]

    (repo / "src" / "app.py").write_text("def run(x):\n    return x + 1\n", encoding="utf-8")
    dirty_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/app.py",
        "--verification-cmd",
        "pytest",
        "--dry-run",
    )
    assert dirty_res.returncode == EXIT_STOP_FOR_HUMAN
    assert "mixed_tidy_and_fix" in json.loads(dirty_res.stdout)["stop_criteria_triggered"]


def test_triage_public_api_fan_in_and_migration_seams(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "seams",
        files={
            "packages/core/package.json": '{"name": "@org/core", "main": "src/index.ts"}\n',
            "packages/core/src/index.ts": "export const VERSION = 4;\nexport { helper } from './internal';\n",
            "packages/core/src/internal.ts": "export function helper() { return 1; }\n",
            "packages/app1/package.json": '{"name": "@org/app1"}\n',
            "packages/app1/src/one.ts": "import { VERSION } from '@org/core';\nexport const x = VERSION;\n",
            "packages/app1/src/one_b.ts": "import { VERSION } from '@org/core';\nexport const y = VERSION;\n",
            "packages/app2/package.json": '{"name": "@org/app2"}\n',
            "packages/app2/src/two.ts": "import { VERSION } from '@org/core';\nexport const z = VERSION;\n",
            "packages/py_core/pyproject.toml": '[project]\nname = "py-core"\n',
            "packages/py_core/__init__.py": "def api():\n    return 1\n",
            "packages/py_c1/pyproject.toml": '[project]\nname = "py-c1"\n',
            "packages/py_c1/main.py": "from packages.py_core import api\n",
            "packages/py_c2/pyproject.toml": '[project]\nname = "py-c2"\n',
            "packages/py_c2/main.py": "import packages.py_core\n",
            "db/migrations/001_init.sql": "CREATE TABLE users (id INT);\n",
        },
    )

    # 1. TS entrypoint with 2 external packages -> exit 4 unless --allow-public-api.
    ts_stop = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/src/index.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert ts_stop.returncode == EXIT_STOP_FOR_HUMAN
    ts_json = json.loads(ts_stop.stdout)
    assert "public_api_or_migration_seam" in ts_json["stop_criteria_triggered"]
    assert ts_json["entrypoint_fan_in"]["max_external_packages"] == 2
    assert len(ts_json["cross_package_imports"]) >= 3

    ts_allow = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/src/index.ts",
        "--verification-cmd",
        "vitest run",
        "--allow-public-api",
        "--dry-run",
    )
    assert ts_allow.returncode == EXIT_OK

    # 2. Internal helper (0 external package importers) -> exit 0.
    internal_ok = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/src/internal.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert internal_ok.returncode == EXIT_OK
    assert "public_api_or_migration_seam" not in json.loads(internal_ok.stdout)["stop_criteria_triggered"]

    # 3. Python package entrypoint with 2 external packages -> exit 4.
    py_stop = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/py_core/__init__.py",
        "--verification-cmd",
        "pytest",
        "--dry-run",
    )
    assert py_stop.returncode == EXIT_STOP_FOR_HUMAN
    assert "public_api_or_migration_seam" in json.loads(py_stop.stdout)["stop_criteria_triggered"]

    # 4. Migration SQL file -> exit 4 unless --allow-public-api.
    sql_stop = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "db/migrations/001_init.sql",
        "--verification-cmd",
        "pytest",
        "--dry-run",
    )
    assert sql_stop.returncode == EXIT_STOP_FOR_HUMAN
    assert "public_api_or_migration_seam" in json.loads(sql_stop.stdout)["stop_criteria_triggered"]


def test_triage_unborn_repo_invalid_ref_and_path_escape(unborn_repo: Path, temp_repo: Path, tmp_path: Path, run_lcb) -> None:
    (unborn_repo / "app.py").write_text("def x():\n    return 1\n", encoding="utf-8")
    # Unborn repo with untracked file -> mixed_tidy_and_fix (exit 4), does not crash on git log.
    unborn_res = run_lcb(
        "--repo",
        str(unborn_repo),
        "triage",
        "--targets",
        "app.py",
        "--verification-cmd",
        "pytest",
        "--dry-run",
    )
    assert unborn_res.returncode == EXIT_STOP_FOR_HUMAN
    assert json.loads(unborn_res.stdout)["base_ref"] == "HEAD"

    # Invalid --base-ref -> exit 2.
    bad_ref = run_lcb(
        "--repo",
        str(temp_repo),
        "triage",
        "--targets",
        "src/app.py",
        "--base-ref",
        "refs/heads/does-not-exist",
        "--verification-cmd",
        "pytest",
    )
    assert bad_ref.returncode == EXIT_CLI_ERROR

    # Traversal escape -> exit 3.
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    escape_res = run_lcb(
        "--repo",
        str(temp_repo),
        "triage",
        "--targets",
        "../outside.py",
        "--verification-cmd",
        "pytest",
    )
    assert escape_res.returncode == EXIT_POLICY_FAIL


def test_triage_planned_nonexistent_targets_and_safety(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "planned",
        files={
            "packages/core/session/package.json": '{"name": "@org/session", "main": "src/index.ts"}\n',
            "packages/core/session/src/index.ts": "export class Session { run(a: boolean, b: boolean) { if (a) return 1; if (b) return 2; return 3; } }\n",
        },
    )

    # 1. Planned non-existent output path whose parent dir exists inside repo -> accepted (not exit 2).
    planned_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/session/src/store.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert planned_res.returncode == EXIT_OK
    planned_json = json.loads(planned_res.stdout)
    _validate_triage_and_scope(planned_json)
    assert planned_json["targets"] == ["packages/core/session/src/store.ts"]
    assert planned_json["planned_targets"] == ["packages/core/session/src/store.ts"]
    assert planned_json["packages"] == ["packages/core/session"]
    assert planned_json["raw_churn"]["per_target"]["packages/core/session/src/store.ts"] == 0
    assert planned_json["source_churn"]["per_target"]["packages/core/session/src/store.ts"] == 0
    assert planned_json["target_details"] == [
        {
            "path": "packages/core/session/src/store.ts",
            "exists": False,
            "package": "packages/core/session",
        }
    ]
    assert "packages/core/session/src/store.ts" in planned_json["scope"]["allowed_paths"]

    # 2. Mix of existing + planned target paths.
    mixed_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/session/src/index.ts",
        "packages/core/session/src/store.ts",
        "--verification-cmd",
        "vitest run",
        "--allow-public-api",
        "--dry-run",
    )
    assert mixed_res.returncode == EXIT_OK
    mixed_json = json.loads(mixed_res.stdout)
    _validate_triage_and_scope(mixed_json)
    by_path = {item["path"]: item for item in mixed_json["target_details"]}
    assert by_path["packages/core/session/src/index.ts"]["exists"] is True
    assert by_path["packages/core/session/src/store.ts"]["exists"] is False

    # 3. Missing ancestor directory -> still exit 2 (CLI error).
    missing_parent = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/session/does_not_exist/store.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert missing_parent.returncode == EXIT_CLI_ERROR

    # 4. Escaping planned path (traversal) -> exit 3 (policy fail).
    escape_planned = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "../planned_escape.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert escape_planned.returncode == EXIT_POLICY_FAIL

    # 5. Symlinked parent directory escaping repo -> exit 3 (policy fail).
    external_dir = tmp_path / "external_dir"
    external_dir.mkdir()
    (repo / "packages" / "core" / "session" / "escape_link").symlink_to(external_dir)
    symlink_escape = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/session/escape_link/store.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert symlink_escape.returncode == EXIT_POLICY_FAIL


def test_triage_fast_fan_in_relative_and_untracked_importers(tmp_path: Path, run_lcb) -> None:
    files = {
        "packages/core/package.json": '{"name": "@org/core", "main": "src/index.ts"}\n',
        "packages/core/src/index.ts": "export const API = 1;\n",
        "packages/core/src/helper.ts": "export const HELPER = 2;\n",
        "packages/c1/package.json": '{"name": "@org/c1"}\n',
        "packages/c1/src/use_rel.ts": "import { HELPER } from '../../core/src/helper';\nexport const a = HELPER;\n",
        "packages/c2/package.json": '{"name": "@org/c2"}\n',
        "packages/c2/src/use_bare.ts": "import { API } from '@org/core';\nexport const b = API;\n",
        "packages/c3/package.json": '{"name": "@org/c3"}\n',
        "packages/c3/src/use_rel_idx.ts": "import { API } from '../../core/src/index';\nexport const c = API;\n",
    }
    # Add noise packages that never import @org/core.
    for idx in range(15):
        files[f"packages/noise{idx}/package.json"] = f'{{"name": "@org/noise{idx}"}}\n'
        files[f"packages/noise{idx}/src/main.ts"] = f"export const n{idx} = {idx};\n"
    repo = init_git_repo(tmp_path / "fast_fanin", files=files)

    # Entrypoint has 2 tracked external importers (bare + relative) -> exit 4.
    ep_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/src/index.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert ep_res.returncode == EXIT_STOP_FOR_HUMAN
    ep_json = json.loads(ep_res.stdout)
    assert ep_json["entrypoint_fan_in"]["max_external_packages"] == 3
    assert ep_json["entrypoint_fan_in"]["external_packages"] == ["packages/c1", "packages/c2", "packages/c3"]

    # Non-entrypoint helper imported relatively by 1 external package -> fan-in 1 (not >=2).
    helper_res = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "packages/core/src/helper.ts",
        "--verification-cmd",
        "vitest run",
        "--dry-run",
    )
    assert helper_res.returncode == EXIT_OK
    helper_json = json.loads(helper_res.stdout)
    assert helper_json["entrypoint_fan_in"]["max_external_packages"] == 1
    assert helper_json["entrypoint_fan_in"]["external_packages"] == ["packages/c1"]
