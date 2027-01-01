"""Unit tests for the debt-w5 wave: one focused test per `docs/FOLLOWUPS.md` item fixed here."""

from __future__ import annotations

import json

from conftest import init_git_repo, run_lcb  # noqa: F401  (fixture)

# --- FOLLOWUPS 2026-12-02 P1.U2: the guard_result schema's mode enum must cover every guard --mode choice ------


def test_guard_result_schema_mode_enum_covers_every_guard_mode_choice() -> None:
    """`schemas/guard_result.schema.json` accepts as `mode` exactly the modes `scripts/lib/guard.py` offers as
    `--mode` choices (the hook adapters run `guard --mode hook-claude-*` / `hook-gemini-*`), and its
    `$comment` names every hook mode."""
    from pathlib import Path as _Path

    from conftest import REPO_ROOT, SCHEMAS_DIR

    guard = (REPO_ROOT / "scripts" / "lib" / "guard.py").read_text(encoding="utf-8")
    block = guard.split('"--mode",', 1)[1].split("],", 1)[0]
    choices = [line.strip().strip('",') for line in block.splitlines() if line.strip().startswith('"')]
    assert {"hook-claude-pretool", "hook-claude-stop", "hook-gemini-stop"} <= set(choices), choices
    schema = json.loads((_Path(SCHEMAS_DIR) / "guard_result.schema.json").read_text(encoding="utf-8"))
    enum = schema["properties"]["mode"]["enum"]
    assert sorted(enum) == sorted(choices), (sorted(set(choices) - set(enum)), sorted(set(enum) - set(choices)))
    comment = schema["$comment"]
    for mode in (m for m in enum if m.startswith("hook-")):
        assert mode in comment, mode


# --- FOLLOWUPS 2026-12-04 CI: the shipped GitHub Actions template must not use the Node 20 actions ------------


def test_shipped_github_actions_template_uses_the_current_node_actions() -> None:
    """`adapters/github-actions/lcb-guard.yml` pins `actions/checkout@v5` and `actions/setup-python@v6`, the
    versions `.github/workflows/ci.yml` already uses (GitHub deprecates the Node.js 20 builds behind @v4/@v5)."""
    from conftest import REPO_ROOT as _REPO_ROOT

    template = (_REPO_ROOT / "adapters" / "github-actions" / "lcb-guard.yml").read_text(encoding="utf-8")
    ci = (_REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for action in ("actions/checkout", "actions/setup-python"):
        shipped = {ln.split("uses:", 1)[1].strip() for ln in template.splitlines() if f"uses: {action}@" in ln}
        repo = {ln.split("uses:", 1)[1].strip() for ln in ci.splitlines() if f"uses: {action}@" in ln}
        assert shipped and shipped == repo, (action, shipped, repo)
