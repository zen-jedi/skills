"""P10.U1: Deterministic doc-drift sensor, `scripts/lib/README.md` no-growth budget & CI ratchet parity.

Closes FOLLOWUPS L55, L88, L142, L196, L197, L198 per Owner Decisions 3 and 12 (2026-12-08).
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
            m = re.match(r"^\s{4}([a-z][a-z0-9-]+)(?:\s|$)", line)
            if m:
                cmds.append(m.group(1))
    return cmds


def _locate_skills_table_indices(lines: list[str]) -> tuple[int, int, int]:
    """Return `(header_idx, sep_idx, first_row_idx)` for the markdown table under `## Skills`."""
    sec_start = next(
        (i for i, ln in enumerate(lines) if re.match(r"^##\s+Skills\b", ln)),
        None,
    )
    assert sec_start is not None, "README.md missing `## Skills` heading"
    sec_end = next(
        (i for i in range(sec_start + 1, len(lines)) if re.match(r"^##\s+", lines[i])),
        len(lines),
    )
    table_indices = [i for i in range(sec_start + 1, sec_end) if lines[i].strip().startswith("|")]
    assert len(table_indices) >= 3, f"README.md Skills table too short: {table_indices}"
    hdr_idx, sep_idx, first_row_idx = table_indices[0], table_indices[1], table_indices[2]
    assert re.fullmatch(r"[\|\s:-]+", lines[sep_idx].strip()), f"unexpected separator row: {lines[sep_idx]!r}"
    return hdr_idx, sep_idx, first_row_idx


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
    assert ceiling == 8700, lib_budget
    assert words <= 8265, lib_budget
    assert lib_budget["headroom_words"] == ceiling - words, lib_budget
    assert lib_budget["headroom"] == round((ceiling - words) / ceiling, 4), lib_budget
    assert lib_budget["headroom_pct"] == round((ceiling - words) / ceiling * 100.0, 2), lib_budget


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

    # D3: volatile Body Words, Body Bytes, and SHA-256 columns are dropped from Skills table.
    lines = readme.splitlines()
    hdr_idx, _sep_idx, first_row_idx = _locate_skills_table_indices(lines)
    header = lines[hdr_idx]
    assert not re.search(r"\b(?:body\s+(?:words|bytes)|sha-?256)\b", header, re.IGNORECASE), header
    sec_end = next((i for i in range(hdr_idx + 1, len(lines)) if re.match(r"^##\s+", lines[i])), len(lines))
    data_rows = [ln for ln in lines[first_row_idx:sec_end] if ln.strip().startswith("|")]
    assert data_rows and not any(_SHA256_CELL_RE.search(ln) for ln in data_rows), data_rows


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
    listed_stems = re.findall(r"`([a-z0-9_.-]+)`", schema_row.split("Covers", 1)[1].split("|", 1)[0])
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
    clean_text = readme.read_text(encoding="utf-8")
    base_lines = clean_text.splitlines()
    hdr_idx, sep_idx, first_row_idx = _locate_skills_table_indices(base_lines)

    # Header-independent check 1: append a volatile SHA-256 column to whatever table header exists.
    hdr_lines = list(base_lines)
    hdr_lines[hdr_idx] = hdr_lines[hdr_idx].rstrip() + " SHA-256 |"
    hdr_lines[sep_idx] = hdr_lines[sep_idx].rstrip() + "---|"
    mutated_hdr = "\n".join(hdr_lines) + "\n"
    assert mutated_hdr != clean_text
    readme.write_text(mutated_hdr, encoding="utf-8")
    rc_vol, out_vol = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_vol == 3 and out_vol["ok"] is False, out_vol
    assert any(
        e["code"] == "doc_volatile_skill_metadata" and e["path"] == "README.md" for e in out_vol["errors"]
    ), out_vol

    # Header-independent check 2: keep a non-volatile table header and splice a 64-hex digest cell into a row.
    cell_lines = list(base_lines)
    cell_lines[hdr_idx] = "| Name | Summary | Digest |"
    cell_lines[sep_idx] = "|---|---|---|"
    cell_lines[first_row_idx] = cell_lines[first_row_idx].rstrip() + " `" + ("a" * 64) + "` |"
    readme.write_text("\n".join(cell_lines) + "\n", encoding="utf-8")
    rc_cell, out_cell = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_cell == 3 and out_cell["ok"] is False, out_cell
    assert any(
        e["code"] == "doc_volatile_skill_metadata" and e["path"] == "README.md" for e in out_cell["errors"]
    ), out_cell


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


def test_negative_subcommand_discovery_empty_fails_closed(tmp_path: Path) -> None:
    """When SUPPORT.md declares subcommands, empty or broken AST discovery must fail closed, not skip parity."""
    repo = _copy_validated_repo(tmp_path)
    lcb_path = repo / "scripts" / "lcb.py"
    orig_src = lcb_path.read_text(encoding="utf-8")

    # 1. Valid stdlib-only scripts/lcb.py whose build_parser registers subcommands opaquely (AST yields []).
    opaque_src = orig_src.replace(
        "for module in (triage, guard, ground, worktree, pack, goldfish, sandbox, run, review, project):\n"
        "        module.register_subparsers(subparsers)",
        "mods = [triage, guard, ground, worktree, pack, goldfish, sandbox, run, review, project]\n"
        "    for mod in mods:\n"
        "        getattr(mod, 'register_subparsers')(subparsers)",
        1,
    )
    assert opaque_src != orig_src
    lcb_path.write_text(opaque_src, encoding="utf-8")
    rc_empty, out_empty = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_empty == 3 and out_empty["ok"] is False, out_empty
    assert any(
        e["code"] == "cli_subcommand_discovery_failed" and e["path"] == "scripts/lcb.py"
        for e in out_empty["errors"]
    ), out_empty

    # 2. Unparseable scripts/lcb.py also emits cli_subcommand_discovery_failed (running validator from ROOT).
    lcb_path.write_text("def build_parser(:\n    pass\n", encoding="utf-8")
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "validate", "--strict", "--require-skills", "--builtin-collisions"],
        cwd=ROOT,
        env=_clean_env(tmp_path / "home"),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.stdout.strip(), f"empty stdout (rc={proc.returncode}, stderr={proc.stderr!r})"
    out_syntax = json.loads(proc.stdout)
    assert proc.returncode == 3 and out_syntax["ok"] is False, out_syntax
    assert any(
        e["code"] == "cli_subcommand_discovery_failed" and e["path"] == "scripts/lcb.py"
        for e in out_syntax["errors"]
    ), out_syntax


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


def test_lib_readme_budget_reports_informational_headroom_and_refuses_above_ceiling(tmp_path: Path) -> None:
    repo = _copy_validated_repo(tmp_path)
    rc_ok, out_ok = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_ok == 0 and "doc_budgets" in out_ok, out_ok
    ceiling = int(out_ok["doc_budgets"]["scripts/lib/README.md"]["ceiling"])
    assert ceiling == 8700
    lib_readme = repo / "scripts" / "lib" / "README.md"
    original = lib_readme.read_text(encoding="utf-8")
    orig_words = len(original.split())
    assert orig_words <= 8265, orig_words

    # 1. 8,500 words (200 words / ~2.30% headroom < 5%, still <= 8,700): PASSES strict validation, reports info.
    target_mid = 8500
    pad_mid = " ".join(["padding"] * (target_mid - orig_words))
    lib_readme.write_text(original + "\n" + pad_mid + "\n", encoding="utf-8")
    rc_mid, out_mid = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_mid == 0 and out_mid["ok"] is True and out_mid["errors"] == [] and out_mid["warnings"] == [], out_mid
    mid_budget = out_mid["doc_budgets"]["scripts/lib/README.md"]
    assert mid_budget["words"] == 8500, mid_budget
    assert mid_budget["headroom_words"] == 200, mid_budget
    assert mid_budget["headroom_pct"] == round(200 / 8700 * 100.0, 2), mid_budget

    # 2. Exact 8,700-word ceiling (0 headroom): PASSES strict validation.
    pad_exact = " ".join(["padding"] * (ceiling - orig_words))
    lib_readme.write_text(original + "\n" + pad_exact + "\n", encoding="utf-8")
    rc_exact, out_exact = _run_lcb(
        repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home"
    )
    assert rc_exact == 0 and out_exact["ok"] is True and out_exact["errors"] == [], out_exact
    exact_budget = out_exact["doc_budgets"]["scripts/lib/README.md"]
    assert exact_budget["words"] == 8700 and exact_budget["headroom_words"] == 0, exact_budget

    # 3. 8,701 words (1 word past ceiling): FAILS strict validation with doc_word_budget_exceeded.
    pad_over = " ".join(["padding"] * (ceiling + 1 - orig_words))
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
    # TD-28 replaced the pre-freeze "never cut short" wording: the coordinator's own verifications are
    # bounded by `--verify-seconds` instead (the sentence P6.U5 pins verbatim).
    assert (
        "`run drive --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, verifying and "
        "integrating always run. `--verify-seconds` (TD-28, default 900) bounds each verification the "
        "coordinator runs itself, including the second host checker; a deliberate expiry is a "
        "`verification_timeout` that cannot integrate."
    ) in flat
    assert "Stop replies for `test_audit_failed`" in text
    # Decision 12b: stated limitations remain intact after the 5-8% trim.
    assert "Guard modes `cli`, `pre-commit`, `pre-push` and `ci` do not check." in text
    assert "Global, system and environment-supplied config are not checked" in text
    assert "Other harnesses' hook modes still use the payload's `cwd`" in text
    words = len(text.split())
    assert words <= 8265, f"shipped scripts/lib/README.md has {words} words (> 8265; require >=5% headroom below 8700)"
