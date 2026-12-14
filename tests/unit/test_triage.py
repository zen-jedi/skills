"""Unit tests for `lcb.py triage` (churn, coupling, boundaries, stop-criteria, scope lock)."""

from __future__ import annotations

import json
import random
import re
import warnings
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from referencing import Registry, Resource

from conftest import SCHEMAS_DIR, git_run, init_git_repo
from lib import triage as triage_module
from lib.git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_POLICY_FAIL, EXIT_STOP_FOR_HUMAN
from lib.triage import (
    _analyze_packages_and_imports,
    _glob_to_regex,
    _matches_glob,
    _normalize_rel,
)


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


# --- P11.U2: literal-safe bracket globs, literal targets, single-package fan-in -------------------------


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("app/users/[id]/page.tsx", "app/users/[id]/page.tsx", True),
        ("app/users/[id]/page.tsx", "app/users/i/page.tsx", True),  # the class reading is kept
        ("app/users/[id]/page.tsx", "app/users/x/page.tsx", False),
        ("app/users/[id]/other.tsx", "app/users/[id]/page.tsx", False),
        ("app/users/[id]/**", "app/users/[id]/edit/page.tsx", True),
        ("app/users/[id]", "app/users/[id]/page.tsx", False),
        ("app/blog/[...slug]/page.tsx", "app/blog/[...slug]/page.tsx", True),
        ("app/blog/[...slug]/page.tsx", "app/blog/s/page.tsx", True),
        ("app/[!x]/a", "app/y/a", True),
        ("app/[!x]/a", "app/x/a", False),
        ("app/[^x]/a", "app/x/a", False),
        ("app/[!x]/a", "app/[!x]/a", True),
        ("src/a[]b.ts", "src/a[]b.ts", True),
        ("src/a[]b.ts", "src/ab.ts", False),
        ("src/a[!]b.ts", "src/a[!]b.ts", True),
        ("src/a[^]b.ts", "src/a[^]b.ts", True),
        ("src/a[b.ts", "src/a[b.ts", True),
        ("src/*[]b.ts", "src/x[]b.ts", True),  # through the regex, not the exact-match fast path
        ("src/*[!]b.ts", "src/x[!]b.ts", True),
        ("src/*[^]b.ts", "src/x[^]b.ts", True),
        ("src/*[b.ts", "src/x[b.ts", True),
        ("src/[[]id].ts", "src/[id].ts", True),
        ("src/*[id].ts", "src/x[id].ts", True),
        ("src/*[id].ts", "src/xi.ts", True),
        ("src/[a-c].ts", "src/b.ts", True),
        ("src/[a-c].ts", "src/-.ts", False),
        ("src/[-a].ts", "src/-.ts", True),
    ],
)
def test_bracket_glob_matches_its_literal_text_and_its_class(pattern: str, path: str, expected: bool) -> None:
    assert _matches_glob(path, pattern) is expected


@pytest.mark.parametrize("pattern", ["src/[+--].ts", "src/[a&&b].ts", "src/[a||b].ts", "src/[~~a].ts", "src/[[a].ts"])
def test_bracket_glob_class_members_compile_without_warnings(pattern: str) -> None:
    _glob_to_regex.cache_clear()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert _matches_glob(pattern, pattern) is True
        assert _matches_glob("src/zz.ts", pattern) is False
    assert _matches_glob("src/,.ts", "src/[+--].ts") is True  # `+--` is still the range `+` .. `-`


def test_reversed_bracket_range_still_fails_closed() -> None:
    # Before P11.U2 a reversed range raised as well; a raise denies the hook call instead of matching nothing.
    with pytest.raises(re.error):
        _matches_glob("src/b.ts", "src/[z-a].ts")


def _pre_u2_glob_regex(pattern: str) -> re.Pattern[str]:
    """Frozen copy of `_glob_to_regex` before P11.U2 (class-only brackets): the coverage oracle."""
    norm = _normalize_rel(pattern)
    if pattern.replace("\\", "/").endswith("/"):
        norm = f"{norm}/**" if norm else "**"
    parts, i, n = ["^"], 0, len(norm)
    while i < n:
        ch = norm[i]
        if ch == "*":
            if i + 1 < n and norm[i + 1] == "*":
                if i + 2 < n and norm[i + 2] == "/":
                    parts.append("(?:.+/)?")
                    i += 3
                    continue
                parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
        elif ch == "?":
            parts.append("[^/]")
        elif ch == "[":
            end = norm.find("]", i + 1)
            if end == -1:
                parts.append(re.escape(ch))
            else:
                body = norm[i + 1 : end]
                parts.append(f"[{'^' + body[1:] if body.startswith('!') else body}]")
                i = end
        else:
            parts.append(re.escape(ch))
        i += 1
    parts.append("$")
    return re.compile("".join(parts))


def test_bracket_glob_never_covers_less_than_before_p11_u2() -> None:
    # Patterns with an empty `[]` compiled before only by accident (the class swallowed the `[^/]` of a
    # later `*` or `?`); the matcher keeps that coverage for them too.
    for pattern, path in [("[]*", "]["), ("[]?", "["), ("*[]*", "a"), ("[]?*", "]!^b-[")]:
        assert _pre_u2_glob_regex(pattern).match(path) and _matches_glob(path, pattern), (pattern, path)
    rng = random.Random(1121)
    alphabet = "ab[]!^-/*?.&~|"
    patterns = ["[]-[|b[]", "src/[!]a]", "x[]abc]y", "a/[[]id]/**"]
    patterns += ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 8))) for _ in range(4000)]
    checked = 0
    for pattern in patterns:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)
                before = _pre_u2_glob_regex(pattern)
        except re.error:
            continue  # the hooks denied every call for this pattern before P11.U2
        for _ in range(12):
            path = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 8)))
            if before.match(_normalize_rel(path)) and _normalize_rel(pattern):
                checked += 1
                assert _matches_glob(path, pattern), (pattern, path)
    assert checked > 200, checked


def test_triage_target_naming_an_existing_bracket_file_is_literal(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "literal-target",
        files={"app/[id].ts": "export const a = 1\n", "app/i.ts": "export const i = 1\n"},
    )
    res = run_lcb("--repo", str(repo), "triage", "--targets", "app/[id].ts", "--verification-cmd", "true", "--dry-run")
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["targets"] == ["app/[id].ts"], out  # not expanded to the class match `app/i.ts`
    glob_res = run_lcb("--repo", str(repo), "triage", "--targets", "app/[i].ts", "--verification-cmd", "true", "--dry-run")
    assert glob_res.returncode == EXIT_OK, glob_res.stdout + glob_res.stderr
    assert json.loads(glob_res.stdout)["targets"] == ["app/i.ts"]  # no such file: still a glob


@pytest.mark.parametrize(
    ("flag", "value"),
    [("--targets", "src/[z-a].ts"), ("--allowed-paths", "src/[z-a].ts"), ("--locked-tests", "src/[z-a]*")],
)
def test_triage_refuses_a_user_glob_the_matcher_cannot_compile(tmp_path: Path, run_lcb, flag: str, value: str) -> None:
    """P11.U2 line (FOLLOWUPS:249): a reversed bracket range in a user glob is exit 2 `invalid_target` (a
    documented bad-input result), not an internal_error from `re.error`; valid classes and literal bracket
    files keep their behaviour (the tests above and below pin it)."""
    repo = init_git_repo(tmp_path / "bad-glob", files={"src/a.ts": "1\n", "src/b.ts": "1\n"})
    args = ["--repo", str(repo), "triage", "--targets", "src/a.ts", flag, value, "--verification-cmd", "true", "--dry-run"]
    res = run_lcb(*args)
    assert res.returncode == EXIT_CLI_ERROR, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_target" and value in out["error"] and "bad character range" in out["error"], out
    ok = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/a.ts", "--allowed-paths", "src/[a-z].ts",
        "--locked-tests", "src/[a-z]*", "--verification-cmd", "true", "--dry-run",
    )
    assert ok.returncode == EXIT_OK, ok.stdout + ok.stderr


@pytest.mark.parametrize(("importers", "seam"), [(5, True), (4, False)])
def test_internal_fan_in_counts_distinct_non_test_importers(tmp_path: Path, run_lcb, importers: int, seam: bool) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "app"\nversion = "0.1"\n',
        "app/__init__.py": "",
        "app/core.py": "def helper():\n    return 1\n",
    }
    for i in range(importers):
        files[f"app/m{i}.py"] = "from app.core import helper\nfrom app import core\n\n\nX = helper()\n"
    for i in range(3):
        files[f"app/test_m{i}.py"] = "from app.core import helper\n"
        files[f"app/tests/check_{i}.py"] = "from app.core import helper\n"
    repo = init_git_repo(tmp_path / f"fan-{importers}", files=files)
    res = run_lcb("--repo", str(repo), "triage", "--targets", "app/core.py", "--verification-cmd", "true", "--dry-run")
    out = json.loads(res.stdout)
    _validate_triage_and_scope(out)
    fan_in = out["entrypoint_fan_in"]
    assert fan_in["max_internal_importers"] == importers, fan_in
    assert ("public_api_or_migration_seam" in out["stop_criteria_triggered"]) is seam, out
    assert out["door_kind"] == ("one_way" if seam else "two_way"), out
    if seam:
        assert res.returncode == EXIT_STOP_FOR_HUMAN
        entry = fan_in["per_target"]["app/core.py"]
        assert entry["internal_importers"] == [f"app/m{i}.py" for i in range(importers)], entry
        assert entry["internal_importer_count"] == importers and entry["is_entrypoint"] is True, entry
    else:
        assert res.returncode == EXIT_OK
        assert "internal_importers" not in fan_in["per_target"].get("app/core.py", {}), fan_in
        assert not any("Expand" in step for step in out["next_steps"]), out["next_steps"]


def _single_package_importer_files(lang: str, importers: int) -> dict[str, str]:
    """A one-package repo whose target has `importers` same-package non-test importers (P11.U2 seam)."""
    files: dict[str, str] = {}
    if lang == "py":
        files["pyproject.toml"] = '[project]\nname = "app"\nversion = "0.1"\n'
        files["app/__init__.py"] = ""
        files["app/core.py"] = "def helper():\n    return 1\n"
        for i in range(importers):
            files[f"app/m{i}.py"] = f"from app.core import helper\n\n\ndef f{i}():\n    return helper()\n"
    else:
        files["package.json"] = '{"name": "app", "version": "0.1.0"}\n'
        files["src/core.ts"] = "export function helper(): number { return 1 }\n"
        for i in range(importers):
            files[f"src/m{i}.ts"] = f"import {{ helper }} from './core'\nexport const f{i} = () => helper()\n"
    return files


@pytest.mark.parametrize("lang", ["py", "ts"])
def test_triage_counts_untracked_same_package_importers(tmp_path: Path, run_lcb, lang: str) -> None:
    """FOLLOWUPS 252: `git grep` cannot see an untracked file, so it is parsed whole from
    `full_parse_files`; the single-package skip dropped it before `_record_imports`, muting the seam."""
    files = _single_package_importer_files(lang, 4)
    repo = init_git_repo(tmp_path / f"untracked-fan-{lang}", files=files)
    # Two more same-package importers left untracked: `git grep` never matches them.
    full = _single_package_importer_files(lang, 6)
    for i in (4, 5):
        rel = f"app/m{i}.py" if lang == "py" else f"src/m{i}.ts"
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(full[rel], encoding="utf-8")
    target = "app/core.py" if lang == "py" else "src/core.ts"
    res = run_lcb("--repo", str(repo), "triage", "--targets", target, "--verification-cmd", "true", "--dry-run")
    assert res.returncode == EXIT_STOP_FOR_HUMAN, res.stdout + res.stderr
    out = json.loads(res.stdout)
    _validate_triage_and_scope(out)
    fan_in = out["entrypoint_fan_in"]
    prefix = "app/m" if lang == "py" else "src/m"
    suffix = ".py" if lang == "py" else ".ts"
    assert fan_in["max_internal_importers"] == 6, fan_in
    assert fan_in["per_target"][target]["internal_importers"] == [f"{prefix}{i}{suffix}" for i in range(6)], fan_in
    assert "public_api_or_migration_seam" in out["stop_criteria_triggered"], out


def test_triage_fallback_without_git_grep_counts_same_package_importers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FOLLOWUPS 252: when `git grep` errors, the fallback loop skipped every same-package non-target file
    before `_record_imports`, so `max_internal_importers` stayed 0 and the seam could not fire; the
    fallback must count the same importers (tracked and untracked) as the grep-driven path."""
    files = _single_package_importer_files("py", 4)
    repo = init_git_repo(tmp_path / "fallback-fan", files=files)
    untracked = ["app/m4.py", "app/m5.py"]
    for rel, text in _single_package_importer_files("py", 6).items():
        if rel in untracked:
            (repo / rel).write_text(text, encoding="utf-8")
    repo_files = sorted(files) + untracked

    packages, cross_pkg_imports, fan_grep = _analyze_packages_and_imports(
        repo, ["app/core.py"], repo_files, untracked_files=untracked
    )
    assert packages == ["."] and not cross_pkg_imports, (packages, cross_pkg_imports)
    assert fan_grep["max_internal_importers"] == 6, fan_grep

    monkeypatch.setattr(triage_module, "_git_grep_matching_lines", lambda root, patterns: None)
    _pkgs, _cross, fan_fallback = _analyze_packages_and_imports(
        repo, ["app/core.py"], repo_files, untracked_files=untracked
    )
    assert fan_fallback["max_internal_importers"] == fan_grep["max_internal_importers"] == 6, fan_fallback
    target_entry = fan_fallback["per_target"]["app/core.py"]
    assert target_entry["internal_importers"] == fan_grep["per_target"]["app/core.py"]["internal_importers"], (
        fan_fallback
    )
    assert target_entry["internal_importer_count"] == 6 and target_entry["is_entrypoint"] is True, target_entry


# --- P13.U9: a file path triage writes into allowed_paths admits that file only -------------------


def test_triage_records_literal_paths_for_glob_character_file_targets(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "literal-paths",
        files={
            "app/users/[id]/page.tsx": "export default function Page() { return 1 }\n",
            "app/users/i/page.tsx": "export default function I() { return 1 }\n",
            "src/what?.ts": "export const q = 1\n",
            "src/whatX.ts": "export const x = 1\n",
            "src/a.py": "x = 1\n",
        },
    )
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx", "src/what?.ts", "src/a.py",
        "--verification-cmd", "true", "--dry-run",
    )
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    out = json.loads(res.stdout)
    _validate_triage_and_scope(out)
    scope = out["scope"]
    assert scope["literal_paths"] == ["app/users/[id]/page.tsx", "src/what?.ts"], scope
    assert {"app/users/[id]/page.tsx", "src/what?.ts", "src/a.py"} <= set(scope["allowed_paths"]), scope


def test_triage_writes_no_literal_paths_key_for_plain_targets(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(tmp_path / "plain-target", files={"src/a.py": "x = 1\n"})
    res = run_lcb("--repo", str(repo), "triage", "--targets", "src/a.py", "--verification-cmd", "true")
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    _schema_validator("scope.schema.json").validate(scope)
    assert "literal_paths" not in scope, scope


def test_triage_allowed_paths_values_are_never_literal(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "explicit-glob",
        files={"app/users/[id]/page.tsx": "1\n", "app/users/i/page.tsx": "1\n", "src/a.py": "1\n"},
    )
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/a.py", "--allowed-paths", "app/users/[id]/page.tsx",
        "--verification-cmd", "true", "--dry-run",
    )
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    scope = json.loads(res.stdout)["scope"]
    assert "app/users/[id]/page.tsx" in scope["allowed_paths"], scope
    assert "literal_paths" not in scope, scope  # a human-written glob keeps P11.U2's reading


def test_retriage_turning_a_literal_entry_back_into_a_glob_is_widening(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "retriage-glob",
        files={"app/users/[id]/page.tsx": "1\n", "app/users/i/page.tsx": "1\n"},
    )
    first = run_lcb("--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx", "--verification-cmd", "true")
    assert first.returncode == EXIT_OK, first.stdout + first.stderr
    before = (repo / ".lcb" / "scope.json").read_bytes()
    second = run_lcb(
        "--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx",
        "--allowed-paths", "app/users/[id]/page.tsx", "--verification-cmd", "true",
    )
    assert second.returncode == EXIT_POLICY_FAIL, second.stdout + second.stderr
    out = json.loads(second.stdout)
    assert out["code"] == "scope_widening_blocked", out
    assert "app/users/[id]/page.tsx" in out["details"]["widening"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_identical_retriage_of_a_literal_target_and_narrowing_to_literal_pass(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "retriage-same",
        files={"app/users/[id]/page.tsx": "1\n", "app/users/i/page.tsx": "1\n", "src/a.py": "1\n"},
    )
    first = run_lcb("--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx", "--verification-cmd", "true")
    assert first.returncode == EXIT_OK, first.stdout + first.stderr
    again = run_lcb("--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx", "--verification-cmd", "true")
    assert again.returncode == EXIT_OK, again.stdout + again.stderr  # same literal entry: not widening
    # Turning a glob entry into a literal one is narrowing: over a scope holding the entry as a
    # human-written glob (`--allowed-paths`, not in `literal_paths`), re-triaging the same file as a
    # target lists it in `literal_paths` and is accepted.
    released = run_lcb("--repo", str(repo), "scope", "release")
    assert released.returncode == EXIT_OK, released.stdout + released.stderr
    glob_scope = run_lcb("--repo", str(repo), "triage", "--targets", "src/a.py",
                         "--allowed-paths", "app/users/[id]/page.tsx", "--verification-cmd", "true")
    assert glob_scope.returncode == EXIT_OK, glob_scope.stdout + glob_scope.stderr
    assert "literal_paths" not in json.loads(glob_scope.stdout)["scope"]  # `--allowed-paths` is never literal
    narrowed = run_lcb("--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx",
                       "--verification-cmd", "true")
    assert narrowed.returncode == EXIT_OK, narrowed.stdout + narrowed.stderr
    assert json.loads(narrowed.stdout)["scope"]["literal_paths"] == ["app/users/[id]/page.tsx"]


def test_guard_and_pretool_hook_refuse_a_literal_entry_s_class_sibling(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(
        tmp_path / "sibling-refusal",
        files={
            ".gitignore": ".lcb/\n",
            "app/users/[id]/page.tsx": "1\n",
            "app/users/i/page.tsx": "1\n",
            "src/what?.ts": "1\n",
            "src/whatX.ts": "1\n",
        },
    )
    res = run_lcb("--repo", str(repo), "triage", "--targets", "app/users/[id]/page.tsx", "src/what?.ts",
                  "--verification-cmd", "true")
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert scope["literal_paths"] == ["app/users/[id]/page.tsx", "src/what?.ts"], scope
    for rel in ("app/users/i/page.tsx", "src/whatX.ts"):
        (repo / rel).write_text("changed\n", encoding="utf-8")
        guard = run_lcb("--repo", str(repo), "guard", "--mode", "cli", "--no-require-verify")
        out = json.loads(guard.stdout)
        assert ("out_of_scope", rel) in [(v["code"], v.get("path")) for v in out.get("violations", [])], (rel, out)
        payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
        hook = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
        decision = json.loads(hook.stdout)["hookSpecificOutput"]["permissionDecision"]
        assert decision == "deny", (rel, hook.stdout)
        (repo / rel).write_text("1\n", encoding="utf-8")  # restore for the next sibling
    for rel in ("app/users/[id]/page.tsx", "src/what?.ts"):  # the targets themselves stay admitted
        payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
        hook = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
        decision = json.loads(hook.stdout)["hookSpecificOutput"]["permissionDecision"]
        assert decision == "allow", (rel, hook.stdout)


# --- P13.U9 review: glob targets and directory targets are never literal ---------------------------


@pytest.mark.parametrize(
    ("target", "expected_allowed"),
    [
        ("src", ["src/**"]),  # a directory target
        (".", ["**"]),  # the repository root as a directory target
        ("src/*.py", ["src/*.py"]),  # a star glob target
        ("app/users/[id]/*.tsx", ["app/users/[id]/*.tsx"]),  # a bracket glob target (not a file name)
    ],
    ids=["directory", "root_directory", "star_glob", "bracket_glob"],
)
def test_directory_and_glob_targets_write_no_literal_paths(
    tmp_path: Path, run_lcb, target: str, expected_allowed: list[str]
) -> None:
    repo = init_git_repo(
        tmp_path / "glob-target",
        files={
            ".gitignore": ".lcb/\n",
            "src/a.py": "x = 1\n",
            "src/b.py": "y = 1\n",
            "app/users/i/page.tsx": "1\n",
            "app/users/d/page.tsx": "1\n",
        },
    )
    res = run_lcb("--repo", str(repo), "triage", "--targets", target, "--verification-cmd", "true")
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    _schema_validator("scope.schema.json").validate(scope)
    assert scope["allowed_paths"] == expected_allowed, scope  # byte-identical scope shape to origin/main
    assert "literal_paths" not in scope, scope
    # The target's files stay admitted: guard reports no out_of_scope and the pretool hook allows them.
    covered = ["app/users/i/page.tsx"] if target == "app/users/[id]/*.tsx" else ["src/a.py", "src/b.py"]
    (repo / covered[0]).write_text("changed = 1\n", encoding="utf-8")
    guard = run_lcb("--repo", str(repo), "guard", "--mode", "cli", "--no-require-verify")
    out = json.loads(guard.stdout)
    assert ("out_of_scope", covered[0]) not in [(v["code"], v.get("path")) for v in out.get("violations", [])], out
    admitted = covered
    for rel in admitted:
        payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
        hook = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
        decision = json.loads(hook.stdout)["hookSpecificOutput"]["permissionDecision"]
        assert decision == "allow", (rel, hook.stdout)


def test_directory_target_with_coupled_files_keeps_coverage(tmp_path: Path, run_lcb) -> None:
    """A directory target plus temporally coupled files: `_covered` and `_widening_patterns`'s
    `subtree_closed` still read the directory glob as a glob, not as a literal entry."""
    repo = init_git_repo(
        tmp_path / "dir-coupled",
        files={".gitignore": ".lcb/\n", "src/a.py": "x = 1\n", "src/b.py": "y = 1\n"},
    )
    res = run_lcb("--repo", str(repo), "triage", "--targets", "src", "--verification-cmd", "true")
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert scope["allowed_paths"] == ["src/**"] and "literal_paths" not in scope, scope
    # A coupled file under the directory glob is covered (no duplicate allowed_paths entry), and a
    # re-triage over the same directory target is not widening.
    again = run_lcb("--repo", str(repo), "triage", "--targets", "src", "--verification-cmd", "true")
    assert again.returncode == EXIT_OK, again.stdout + again.stderr
    new_scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert new_scope["allowed_paths"] == ["src/**"] and "literal_paths" not in new_scope, new_scope
