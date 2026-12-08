"""P10.U1: Deterministic doc-drift sensor, `scripts/lib/README.md` no-growth budget & CI ratchet parity.

Closes FOLLOWUPS L55, L88, L142, L196, L197, L198 per Owner Decision 3 (2026-12-08).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
LCB = ROOT / "scripts" / "lcb.py"
PY = sys.executable

MAINTAINED_DOC_GLOBS = [
    "README.md",
    "SUPPORT.md",
    "adapters/**/README.md",
    "scripts/**/README.md",
    "skills/**/SKILL.md",
    "tests/**/README.md",
    "docs/*.md",
]

_REF_RE = re.compile(r"\[(scripts/lib/[A-Za-z0-9_]+\.py:[A-Za-z0-9_.]+)\]")
_README_CITE_RE = re.compile(
    r"\[((?:scripts|adapters)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+:[A-Za-z_][A-Za-z0-9_.]*)\](?!\()"
)
_SHA256_CELL_RE = re.compile(r"`[0-9a-f]{64}`")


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


def _run_lcb(repo: Path, *args: str, home: Path | None = None) -> tuple[int, dict[str, Any]]:
    env = _clean_env(home or (repo.parent / ".lcb-test-home"))
    proc = subprocess.run(
        [PY, str(repo / "scripts" / "lcb.py"), "--repo", str(repo), *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.stdout.strip(), f"empty stdout (rc={proc.returncode}, stderr={proc.stderr!r})"
    return proc.returncode, json.loads(proc.stdout)


def _copy_validated_repo(tmp_path: Path) -> Path:
    """Create a standalone disposable git repo copying the validated LCB layout."""
    dst = tmp_path / "repo"
    dst.mkdir()
    for fname in ("plugin.json", "README.md", "SUPPORT.md", "LICENSE"):
        src = ROOT / fname
        if src.is_file():
            shutil.copy2(src, dst / fname)
    for dname in ("scripts", "schemas", "skills", "adapters"):
        shutil.copytree(
            ROOT / dname,
            dst / dname,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    env = _clean_env(tmp_path / "home")
    subprocess.run(["git", "-C", str(dst), "init", "-q", "-b", "main"], env=env, check=True)
    subprocess.run(["git", "-C", str(dst), "config", "user.name", "Test"], env=env, check=True)
    subprocess.run(["git", "-C", str(dst), "config", "user.email", "test@example.invalid"], env=env, check=True)
    subprocess.run(["git", "-C", str(dst), "add", "-A"], env=env, check=True)
    subprocess.run(["git", "-C", str(dst), "commit", "-q", "-m", "baseline"], env=env, check=True)
    return dst


def _help_subcommands() -> list[str]:
    proc = subprocess.run(
        [PY, str(LCB), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    in_pos = False
    cmds: list[str] = []
    for line in proc.stdout.splitlines():
        if line.strip() == "positional arguments:":
            in_pos = True
            continue
        if in_pos:
            if line and not line.startswith(" "):
                break
            m = re.match(r"^\s{4}([a-z][a-z0-9-]+)\s+", line)
            if m:
                cmds.append(m.group(1))
    return cmds


def test_clean_repo_passes_strict_validation_and_doc_budgets(tmp_path: Path) -> None:
    rc, out = _run_lcb(
        ROOT, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc == 0 and out["ok"] is True and out["errors"] == [] and out["warnings"] == [], out
    budgets = out.get("doc_budgets")
    assert isinstance(budgets, dict) and "scripts/lib/README.md" in budgets, out
    lib_budget = budgets["scripts/lib/README.md"]
    ceiling = lib_budget["ceiling"]
    words = lib_budget["words"]
    assert ceiling <= 8700, lib_budget
    assert words <= ceiling, lib_budget
    assert (ceiling - words) / ceiling >= 0.05, lib_budget


def test_readme_reconciles_counts_drops_volatile_columns_and_fixes_l55_citation(tmp_path: Path) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    actual_schemas = sorted(p.name for p in (ROOT / "schemas").glob("*.json") if p.is_file())
    assert f"{len(actual_schemas)} JSON schemas" in readme

    # L55: moved symbol citation points to shell_guard.py, not guard.py.
    assert "[scripts/lib/guard.py:_check_run_command]" not in readme
    assert "[scripts/lib/shell_guard.py:_check_run_command]" in readme

    # Every [scripts/...] and [adapters/...] citation in README.md resolves.
    cites = sorted(set(_README_CITE_RE.findall(readme)))
    assert cites, "README.md has no citations to check"
    rc, grounded = _run_lcb(ROOT, "ground", "--no-tsc", "--citations", *cites, home=tmp_path / "home")
    assert rc == 0 and grounded["ok"] is True and grounded["errors"] == [], grounded

    # D3: volatile Body Bytes and SHA-256 columns are dropped from Skills table.
    skills_hdr = re.search(r"^##\s+Skills\b.*$", readme, re.MULTILINE)
    assert skills_hdr is not None
    rest = readme[skills_hdr.end() :]
    next_hdr = re.search(r"^##\s+", rest, re.MULTILINE)
    skills_sec = rest[: next_hdr.start()] if next_hdr is not None else rest
    table_lines = [ln.strip() for ln in skills_sec.splitlines() if ln.strip().startswith("|")]
    assert table_lines, "README.md Skills section lost its table"
    assert "Body Bytes" not in table_lines[0] and "SHA-256" not in table_lines[0], table_lines[0]
    assert not any(_SHA256_CELL_RE.search(ln) for ln in table_lines[1:]), table_lines


def test_support_md_reconciles_schema_and_subcommand_counts() -> None:
    support = (ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    actual_schemas = sorted(
        p.name.removesuffix(".schema.json").removesuffix(".json")
        for p in (ROOT / "schemas").glob("*.json")
        if p.is_file()
    )
    assert f"JSON Schema drafts (`{len(actual_schemas)}` files)" in support
    schema_row = next((ln for ln in support.splitlines() if "`schemas/`" in ln and "Covers" in ln), "")
    assert schema_row, "SUPPORT.md missing schemas/ row"
    listed_stems = re.findall(r"`([a-z0-9_]+)`", schema_row.split("Covers", 1)[1].split("|", 1)[0])
    assert sorted(listed_stems) == actual_schemas

    actual_cmds = _help_subcommands()
    assert len(actual_cmds) >= 13, actual_cmds
    sub_match = re.search(r"`(\d+)`\s+subcommands\s*\(([^)]+)\)", support)
    assert sub_match is not None, "SUPPORT.md missing subcommand count/list"
    assert int(sub_match.group(1)) == len(actual_cmds)
    listed_cmds = re.findall(r"`([a-z0-9-]+)`", sub_match.group(2))
    assert set(listed_cmds) == set(actual_cmds) and len(listed_cmds) == len(actual_cmds)


def test_claude_readme_documents_project_below_lcb_root() -> None:
    text = (ROOT / "adapters" / "claude" / "README.md").read_text(encoding="utf-8")
    assert "project_below_lcb_root" in text


def test_maintained_docs_pass_ground_check_links_including_release_matrix(tmp_path: Path) -> None:
    rc, out = _run_lcb(
        ROOT, "ground", "--check-links", "--docs", *MAINTAINED_DOC_GLOBS, home=tmp_path / "home"
    )
    assert rc == 0 and out["ok"] is True and out["errors"] == [], out
    rm_links = [
        item for item in out["links"] if item["source_file"] == "tests/scenarios/release_matrix/README.md"
    ]
    assert rm_links and all(item["ok"] for item in rm_links), rm_links


def test_ci_workflow_runs_ground_check_links_and_diff(tmp_path: Path) -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["check"]["steps"]
    names = [step.get("name", "") for step in steps]
    runs = [str(step.get("run", "")) for step in steps]
    ground_idx = next(
        (i for i, r in enumerate(runs) if "ground" in r and "--check-links" in r and "--diff" in r),
        None,
    )
    assert ground_idx is not None, "ci.yml must run `lcb.py ground` with `--diff` and `--check-links`"
    assert names.index("Validate") < ground_idx < names.index("Test"), names

    # Execute the actual CI Ground step directly against ROOT (read-only).
    env = _clean_env(tmp_path / "ci-home")
    env["PATH"] = f"{Path(PY).parent}{os.pathsep}{env.get('PATH', '')}"
    env.pop("BASE_SHA", None)
    step_script = runs[ground_idx].replace("python ", f'"{PY}" ')
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step_script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_negative_undocumented_schema_file_triggers_drift_error(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    (repo / "schemas" / "undocumented_extra.schema.json").write_text(
        json.dumps({"$id": "https://lcb.local/schemas/undocumented_extra.schema.json", "type": "object"}) + "\n",
        encoding="utf-8",
    )
    rc, out = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc == 3 and out["ok"] is False, out
    drift_paths = {e["path"] for e in out["errors"] if e["code"] == "doc_schema_count_drift"}
    assert {"README.md", "SUPPORT.md"} <= drift_paths, out["errors"]


def test_negative_undocumented_skill_and_volatile_hash_column_fail(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    extra_dir = repo / "skills" / "lcb-extra-sensor"
    extra_dir.mkdir(parents=True)
    (extra_dir / "SKILL.md").write_text(
        "---\n"
        "name: lcb-extra-sensor\n"
        "description: Use when checking extra sensor drift. Do NOT use for ordinary edits.\n"
        "---\n\n"
        "# Extra Sensor\n\n"
        "Run `python3 scripts/lcb.py --repo . validate --strict`.\n",
        encoding="utf-8",
    )
    rc, out = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc == 3 and out["ok"] is False, out
    assert any(e["code"] == "doc_skill_count_drift" and e["path"] == "README.md" for e in out["errors"]), out

    shutil.rmtree(extra_dir)
    readme = repo / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8").replace(
            "| Skill | Purpose |\n|---|---|",
            "| Skill | Purpose | SHA-256 |\n|---|---|---|",
            1,
        ),
        encoding="utf-8",
    )
    rc_vol, out_vol = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_vol == 3 and out_vol["ok"] is False, out_vol
    assert any(
        e["code"] == "doc_volatile_skill_metadata" and e["path"] == "README.md" for e in out_vol["errors"]
    ), out_vol


def test_negative_undocumented_subcommand_triggers_drift_error(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    lcb_path = repo / "scripts" / "lcb.py"
    src = lcb_path.read_text(encoding="utf-8")
    replaced = src.replace(
        "_attach_global_options(parser, is_root=True)",
        'subparsers.add_parser("undocumented-cmd", help="Extra")\n    _attach_global_options(parser, is_root=True)',
        1,
    )
    assert replaced != src
    lcb_path.write_text(replaced, encoding="utf-8")
    rc, out = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc == 3 and out["ok"] is False, out
    assert any(e["code"] == "doc_subcommand_drift" and e["path"] == "SUPPORT.md" for e in out["errors"]), out


def test_negative_broken_readme_citation_triggers_error(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    readme = repo / "README.md"
    text = readme.read_text(encoding="utf-8")
    mutated = text.replace(
        "[scripts/lib/shell_guard.py:_check_run_command]",
        "[scripts/lib/guard.py:_check_run_command]",
        1,
    )
    assert mutated != text
    readme.write_text(mutated, encoding="utf-8")
    rc, out = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc == 3 and out["ok"] is False, out
    assert any(
        e["code"] == "doc_broken_citation" and e.get("target") == "scripts/lib/guard.py:_check_run_command"
        for e in out["errors"]
    ), out


def test_negative_lib_readme_headroom_and_ceiling_fail(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    rc_ok, out_ok = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_ok == 0 and "doc_budgets" in out_ok, out_ok
    ceiling = int(out_ok["doc_budgets"]["scripts/lib/README.md"]["ceiling"])
    lib_readme = repo / "scripts" / "lib" / "README.md"
    original = lib_readme.read_text(encoding="utf-8")
    orig_words = len(original.split())

    # Inflate to 96% of ceiling (4% headroom < 5% required, still <= ceiling).
    target_low_headroom = int(ceiling * 0.96) + 1
    assert orig_words < target_low_headroom <= ceiling
    pad_low = " ".join(["padding"] * (target_low_headroom - orig_words))
    lib_readme.write_text(original + "\n" + pad_low + "\n", encoding="utf-8")
    rc_low, out_low = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_low == 3 and out_low["ok"] is False, out_low
    assert any(
        e["code"] == "doc_budget_headroom_low" and e["path"] == "scripts/lib/README.md" for e in out_low["errors"]
    ), out_low

    # Inflate past ceiling.
    pad_over = " ".join(["padding"] * (ceiling + 10 - orig_words))
    lib_readme.write_text(original + "\n" + pad_over + "\n", encoding="utf-8")
    rc_over, out_over = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_over == 3 and out_over["ok"] is False, out_over
    assert any(
        e["code"] == "doc_word_budget_exceeded" and e["path"] == "scripts/lib/README.md"
        for e in out_over["errors"]
    ), out_over


def test_negative_dead_relative_link_fails_ground_check_links(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8") + "\nSee [broken target](does-not-exist-p10u1.md).\n",
        encoding="utf-8",
    )
    rc, out = _run_lcb(repo, "ground", "--check-links", "--docs", "README.md", home=tmp_path / "home")
    assert rc == 3 and out["ok"] is False, out
    assert any(
        item.get("target") == "does-not-exist-p10u1.md" and item.get("reason") == "missing_target"
        for item in out["links"]
    ), out


def test_lib_readme_preserves_frozen_reference_and_sentence_pins(tmp_path: Path) -> None:
    text = (ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8")
    refs = sorted(set(_REF_RE.findall(text)))
    assert len(refs) > 250, f"expected >250 refs, got {len(refs)}"
    rc, out = _run_lcb(ROOT, "ground", "--no-tsc", "--citations", *refs, home=tmp_path / "home")
    assert rc == 0 and out["ok"] is True and out["errors"] == [], out
    flat = " ".join(text.split())
    assert (
        "`run drive --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, verifying and "
        "integrating always run, and the plan's verify commands are never cut short."
    ) in flat
    assert "Stop replies for `test_audit_failed`" in text
    words = len(text.split())
    assert words <= 8700 and (8700 - words) / 8700 >= 0.05, words
