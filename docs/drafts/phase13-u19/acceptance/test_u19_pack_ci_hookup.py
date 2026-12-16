"""P13.U19 (roadmap G, failure item 1): every `pack` bundle ships the Tier 0 git hooks and the CI workflow.

`README.md`'s Tier 0 bullet names `adapters/git-hooks/` and `adapters/github-actions/lcb-guard.yml` as Tier 0
components, but `_collect_pack_entries` never stages either directory: a `bare` bundle (98 files at `f305711`)
carries the sensors and the README that names the hooks, yet not the hooks themselves — the roadmap's failure
item 1 ("workflow CI в архив не входят"). P13.U19 closes the CI-workflow half: every `--target` stages the two
adapter directories byte-identical (the executable bit preserved for the two hook scripts), and `validate
--strict` refuses a Tier 0 claim whose named files are missing, so the README's claim is self-enforcing. The
reviewer, the progress registry and the per-unit specifications stay out (owner decision 2); no `.claude/`,
`CLAUDE.md`, `docs/` or `tests/` entry ever enters the bundle.

Behavioral: the public `lcb.py pack` and `validate` CLIs as subprocesses on a synthetic committed repository
built with `p13_helpers`, holding the packing inputs (plugin.json, scripts/lcb.py, one skill, the manifest
schema) and the real `adapters/git-hooks/` + `adapters/github-actions/` trees copied from this checkout.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from p13_helpers import ROOT, git, lcb, new_repo, write

TIER0_FILES = (
    ("adapters/git-hooks/pre-commit", "0755"),
    ("adapters/git-hooks/pre-push", "0755"),
    ("adapters/git-hooks/README.md", "0644"),
    ("adapters/github-actions/lcb-guard.yml", "0644"),
)
TARGETS_PROBED = ("bare", "antigravity", "claude")
TARGETS_UNVERIFIED = ("gemini", "opencode", "zcode", "codex", "all")
FORBIDDEN_PREFIXES = (".claude/", "CLAUDE.md", "docs/", "tests/", ".review/")


def _stage_repo(tmp_path: Path, *, with_hooks: bool = True) -> Path:
    """A committed repository with the packing inputs and the real Tier 0 adapter trees."""
    files = {
        "plugin.json": json.dumps({"name": "lcb", "version": "0.1.0", "description": "LCB"}) + "\n",
        "README.md": "# LCB\n",
        "scripts/lcb.py": "#!/usr/bin/env python3\nimport sys\n",
        "scripts/lib/__init__.py": "",
        "schemas/pack_manifest.schema.json": (ROOT / "schemas" / "pack_manifest.schema.json").read_text("utf-8"),
        "skills/lcb-alpha/SKILL.md": (
            "---\nname: lcb-alpha\ndescription: Use when checking multi-package seams before edits.\n---\n\n"
            "# Alpha\n\nCanonical single-source skill body.\n"
        ),
    }
    # The authors' own workflow files, committed so the no-.claude/ control observes the staging
    # refusing them (a fixture without them is vacuous).
    files.update({
        ".claude/agents/reviewer.md": "# read-only reviewer\n",
        "CLAUDE.md": "# developer instructions\n",
        "docs/PROGRESS.md": "# progress\n",
        "tests/test_x.py": "def test_x():\n    assert True\n",
        ".review/unit.diff": "-- a/x\n+++ b/x\n",
    })
    repo = new_repo(tmp_path / "repo", files=files)
    if with_hooks:
        for rel in ("adapters/git-hooks", "adapters/github-actions"):
            shutil.copytree(ROOT / rel, repo / rel)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "tier 0 adapter trees")
    return repo


def _pack(repo: Path, tmp_path: Path, target: str) -> Path:
    out = tmp_path / f"bundle-{target}"
    args = ["pack", "--target", target, "--output", str(out)]
    if target in TARGETS_UNVERIFIED:
        args.append("--allow-unverified")
    lcb(repo, *args, rc=0)
    return out


def _manifest(out: Path) -> dict:
    return json.loads((out / "pack_manifest.json").read_text("utf-8"))


def _readme(repo: Path) -> None:
    """Give the repository the real Tier 0 bullet so the strict check has a claim to enforce."""
    write(repo, "README.md", (
        "# LCB\n\n## Tier Architecture\n\n"
        "- **Tier 0 (Bare Host)**: Python 3 stdlib-only CLI (`scripts/lcb.py`), POSIX Git hooks "
        "(`adapters/git-hooks/`), CI workflow (`adapters/github-actions/lcb-guard.yml`), and canonical "
        "`skills/lcb-*/SKILL.md` (`skills/`).\n"
    ))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tier 0 bullet")


# --- RED: every target ships the Tier 0 workflow files ---------------------------------------------------------


def test_bare_ships_the_tier0_git_hooks_and_the_ci_workflow(tmp_path: Path) -> None:
    """The core staging: `bare` — the target a foreign repository installs — holds the two hook scripts, the
    hook README and the CI workflow, byte-identical to the source files."""
    repo = _stage_repo(tmp_path)
    out = _pack(repo, tmp_path, "bare")
    for rel, _mode in TIER0_FILES:
        packed = out / rel
        assert packed.is_file(), f"{rel} is not in the bare bundle"
        assert packed.read_bytes() == (ROOT / rel).read_bytes(), rel


def test_the_hook_scripts_keep_the_executable_bit(tmp_path: Path) -> None:
    """The two hook scripts are committed executable and must ship `0755` (a consumer installs them into
    `.git/hooks/`); the workflow and the README ship `0644`."""
    repo = _stage_repo(tmp_path)
    out = _pack(repo, tmp_path, "bare")
    modes = {f["path"]: f["mode"] for f in _manifest(out)["files"]}
    for rel, mode in TIER0_FILES:
        assert modes.get(rel) == mode, (rel, modes.get(rel))


def test_every_host_target_ships_the_same_four_paths(tmp_path: Path) -> None:
    """The staging is not bare-specific: the probed targets and every unverified target (with
    `--allow-unverified`) hold the same four paths with the same bytes."""
    repo = _stage_repo(tmp_path)
    for target in (*TARGETS_PROBED[1:], *TARGETS_UNVERIFIED):
        out = _pack(repo, tmp_path, target)
        for rel, _mode in TIER0_FILES:
            packed = out / rel
            assert packed.is_file(), (target, rel)
            assert packed.read_bytes() == (ROOT / rel).read_bytes(), (target, rel)


def test_the_manifest_lists_the_new_paths(tmp_path: Path) -> None:
    """`pack_manifest.json` lists the four paths with their real sha256 (the deterministic entry list the
    freeze gate re-checks)."""
    repo = _stage_repo(tmp_path)
    out = _pack(repo, tmp_path, "bare")
    listed = {f["path"]: f for f in _manifest(out)["files"]}
    for rel, _mode in TIER0_FILES:
        assert rel in listed, rel
        assert listed[rel]["sha256"] == hashlib.sha256((ROOT / rel).read_bytes()).hexdigest(), rel


# --- Controls (pass today, must keep passing) -------------------------------------------------------------------


def test_the_bundle_stays_free_of_claude_and_docs(tmp_path: Path) -> None:
    """The authors' workflow stays out: no `.claude/` entry, no `CLAUDE.md`, no `docs/`, `tests/` or
    `.review/` entry in the `bare` or `all` bundle (owner decision 2)."""
    repo = _stage_repo(tmp_path)
    for target in ("bare", "all"):
        out = _pack(repo, tmp_path, target)
        entries = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
        for prefix in FORBIDDEN_PREFIXES:
            assert not any(e == prefix or e.startswith(prefix) for e in entries), (target, prefix)


def test_a_repository_without_the_directories_stages_nothing(tmp_path: Path) -> None:
    """A repository without the adapter directories packs exactly as before the unit: no new paths, exit 0
    (the staging helper returns early on a missing directory)."""
    repo = _stage_repo(tmp_path, with_hooks=False)
    out = _pack(repo, tmp_path, "bare")
    assert not (out / "adapters").exists()
    assert not any("git-hooks" in p.as_posix() for p in out.rglob("*"))


def test_this_repository_s_own_strict_validate_stays_green(tmp_path: Path) -> None:
    """The exact-list rule keeps the check off the bullet's other backticked names (`python3`,
    `3.11+`, `git`, `sh`, `schemas/`, `skills/lcb-*/SKILL.md`): the real repository's own strict
    validate — the same command the freeze gate and CI run — stays green with no
    `tier0_hookup_missing` error."""
    rc, out = lcb(ROOT, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home")
    assert rc == 0, out
    assert not any(e["code"] == "tier0_hookup_missing" for e in out["errors"]), out


def test_pack_py_stays_under_the_frozen_cap() -> None:
    """The frozen phase-11 pin, restated: `scripts/lib/pack.py` stays `< 1957` lines."""
    lines = len((ROOT / "scripts" / "lib" / "pack.py").read_text("utf-8").splitlines())
    assert lines < 1957, lines


# --- RED: `validate --strict` refuses a Tier 0 claim the bundle does not back up -------------------------------


def test_validate_strict_refuses_a_tier0_claim_without_the_files(tmp_path: Path) -> None:
    """The README names `adapters/github-actions/lcb-guard.yml` in its Tier 0 bullet and the file is gone:
    `validate --strict` exits 3 with one `tier0_hookup_missing` error naming the path."""
    repo = _stage_repo(tmp_path)
    _readme(repo)
    (repo / "adapters" / "github-actions" / "lcb-guard.yml").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "drop the workflow")
    rc, out = lcb(repo, "validate", "--strict")
    assert rc == 3, out
    codes = [e["code"] for e in out["errors"]]
    assert codes.count("tier0_hookup_missing") == 1, out
    assert any("lcb-guard.yml" in str(e.get("path") or e.get("message", "")) for e in out["errors"]), out
    assert not any("pre-commit" in str(e.get("path") or e.get("message", "")) for e in out["errors"]), out


def test_validate_strict_refuses_a_missing_git_hook(tmp_path: Path) -> None:
    """The git-hooks half of the claim: the README names `adapters/git-hooks/` and `pre-commit` is
    gone (the workflow intact): `validate --strict` exits 3 with exactly one `tier0_hookup_missing`
    error naming `pre-commit` — not the workflow, and not both hooks (`pre-push` still exists)."""
    repo = _stage_repo(tmp_path)
    _readme(repo)
    (repo / "adapters" / "git-hooks" / "pre-commit").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "drop a hook")
    rc, out = lcb(repo, "validate", "--strict")
    assert rc == 3, out
    codes = [e["code"] for e in out["errors"]]
    assert codes.count("tier0_hookup_missing") == 1, out
    assert any("pre-commit" in str(e.get("path") or e.get("message", "")) for e in out["errors"]), out
    assert not any("lcb-guard.yml" in str(e.get("path") or e.get("message", "")) for e in out["errors"]), out


def test_validate_strict_passes_when_the_claim_is_backed(tmp_path: Path) -> None:
    """The intact repository: `validate --strict` reports no `tier0_hookup_missing` error (the other strict
    checks run as before; this test only pins the new code's absence)."""
    repo = _stage_repo(tmp_path)
    _readme(repo)
    rc, out = lcb(repo, "validate", "--strict")
    assert not any(e["code"] == "tier0_hookup_missing" for e in out["errors"]), out


def test_validate_non_strict_never_runs_the_check(tmp_path: Path) -> None:
    """Non-strict `validate` never runs the Tier 0 check: the repository with the deleted workflow reports
    no `tier0_hookup_missing` error (the check is strict-only)."""
    repo = _stage_repo(tmp_path)
    _readme(repo)
    (repo / "adapters" / "github-actions" / "lcb-guard.yml").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "drop the workflow")
    rc, out = lcb(repo, "validate")
    assert not any(e["code"] == "tier0_hookup_missing" for e in out["errors"]), out
