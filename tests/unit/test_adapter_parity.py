"""Unit tests for single-source adapter parity and anti-fork invariants."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from conftest import REPO_ROOT, SCHEMAS_DIR, init_git_repo
from lib.git_ops import EXIT_OK, EXIT_POLICY_FAIL


def test_repo_adapters_are_thin_and_contain_zero_copied_skills() -> None:
    adapters_dir = REPO_ROOT / "adapters"
    for host in ("opencode", "gemini", "zcode", "claude"):
        assert (adapters_dir / host).is_dir(), f"Missing adapters/{host}"

    # Zero SKILL.md files anywhere under adapters/.
    assert list(adapters_dir.rglob("SKILL.md")) == []
    assert [p for p in adapters_dir.rglob("*") if p.name.lower() == "skill.md"] == []

    # OpenCode thin stub references canonical skills/ and scripts/lcb.py.
    oc_cfg = json.loads((adapters_dir / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert oc_cfg["skills"]["paths"] == ["../../skills"]
    oc_index = (adapters_dir / "opencode" / "index.mjs").read_text(encoding="utf-8")
    assert '"skills"' in oc_index and '"scripts", "lcb.py"' in oc_index
    oc_pkg = json.loads((adapters_dir / "opencode" / "package.json").read_text(encoding="utf-8"))
    assert oc_pkg["main"] == "index.mjs"

    # Gemini thin stub delegates to scripts/lcb.py and declares extension metadata.
    gem_ext = json.loads((adapters_dir / "gemini" / "gemini-extension.json").read_text(encoding="utf-8"))
    assert gem_ext["name"] == "lcb"
    gem_hooks = json.loads((adapters_dir / "gemini" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hook_cmd = gem_hooks["hooks"]["BeforeTool"][0]["hooks"][0]["command"]
    assert "scripts/lcb.py" in hook_cmd

    # ZCode thin stub declares plugin manifest and process hooks delegating to scripts/lcb.py.
    zc_manifest = json.loads(
        (adapters_dir / "zcode" / ".zcode-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert zc_manifest["name"] == "lcb"
    assert zc_manifest["skills"] == "./skills"
    assert zc_manifest["hooks"] == "./hooks/hooks.json"
    zc_hooks = json.loads((adapters_dir / "zcode" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    zc_pretool = zc_hooks["hooks"]["PreToolUse"][0]["hooks"][0]
    assert zc_pretool["type"] == "process"
    assert zc_pretool["command"] == "python3"
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" in zc_pretool["args"]
    assert "hook-zcode-pretool" in zc_pretool["args"]
    zc_stop = zc_hooks["hooks"]["Stop"][0]["hooks"][0]
    assert zc_stop["type"] == "process"
    assert zc_stop["command"] == "python3"
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" in zc_stop["args"]
    assert "hook-zcode-stop" in zc_stop["args"]

    # Claude thin schema-only stub is explicitly UNVERIFIED in adapter docs.
    cl_manifest = json.loads(
        (adapters_dir / "claude" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert cl_manifest["name"] == "lcb"
    assert cl_manifest["skills"] == "./skills/"
    cl_readme = (adapters_dir / "claude" / "README.md").read_text(encoding="utf-8")
    assert "UNVERIFIED" in cl_readme


def test_validate_rejects_forked_skill_md_and_duplicated_prose_in_adapters(
    run_lcb,
    tmp_path: Path,
) -> None:
    repo = init_git_repo(
        tmp_path / "parity-repo",
        files={
            "plugin.json": json.dumps({"name": "lcb-parity", "version": "0.1.0"}) + "\n",
            "scripts/lcb.py": "#!/usr/bin/env python3\nimport json\n",
            "skills/lcb-triage/SKILL.md": (
                "---\n"
                "name: lcb-triage\n"
                "description: Use when evaluating blast radius across coupled modules.\n"
                "---\n\n"
                "# LCB Triage\n\n"
                "Always lock characterization tests before modifying coupled legacy modules across packages.\n"
            ),
        },
    )
    shutil.copytree(REPO_ROOT / "adapters", repo / "adapters")

    assert run_lcb("--repo", str(repo), "validate", "--strict").returncode == EXIT_OK

    # Case 1: forked SKILL.md placed inside adapters/ fails.
    forked_skill = repo / "adapters" / "opencode" / "skills" / "lcb-triage" / "SKILL.md"
    forked_skill.parent.mkdir(parents=True)
    forked_skill.write_text(
        (repo / "skills" / "lcb-triage" / "SKILL.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    fork_res = run_lcb("--repo", str(repo), "validate")
    assert fork_res.returncode == EXIT_POLICY_FAIL
    assert "adapter_skill_fork" in {e["code"] for e in json.loads(fork_res.stdout)["errors"]}
    shutil.rmtree(repo / "adapters" / "opencode" / "skills")

    # Case 2: duplicated prose copied from canonical SKILL.md into an adapter README fails.
    readme_path = repo / "adapters" / "gemini" / "README.md"
    orig_readme = readme_path.read_text(encoding="utf-8")
    readme_path.write_text(
        orig_readme
        + "\nAlways lock characterization tests before modifying coupled legacy modules across packages.\n",
        encoding="utf-8",
    )
    dup_res = run_lcb("--repo", str(repo), "validate")
    assert dup_res.returncode == EXIT_POLICY_FAIL
    assert "adapter_duplicated_prose" in {e["code"] for e in json.loads(dup_res.stdout)["errors"]}


def test_pack_stages_all_adapters_preserving_canonical_skill_hashes(
    run_lcb,
    tmp_path: Path,
) -> None:
    repo = init_git_repo(
        tmp_path / "stage-repo",
        files={
            "plugin.json": json.dumps(
                {"name": "lcb", "version": "0.1.0", "description": "LCB"}
            )
            + "\n",
            "README.md": "# LCB\n",
            "LICENSE": "Apache-2.0\n",
            "SUPPORT.md": "# Support\n",
            "scripts/lcb.py": "#!/usr/bin/env python3\nimport sys\n",
            "scripts/lib/__init__.py": "",
            "schemas/pack_manifest.schema.json": (SCHEMAS_DIR / "pack_manifest.schema.json").read_text(
                encoding="utf-8"
            ),
            "skills/lcb-alpha/SKILL.md": (
                "---\n"
                "name: lcb-alpha\n"
                "description: Use when checking multi-package seams before edits.\n"
                "---\n\n"
                "# Alpha\n\nCanonical single-source skill body.\n"
            ),
            "adapters/antigravity/hooks.json": '{"lcb":{"Stop":[]}}\n',
        },
    )
    for host in ("opencode", "gemini", "zcode", "claude"):
        shutil.copytree(REPO_ROOT / "adapters" / host, repo / "adapters" / host)

    src_skill_sha = hashlib.sha256(
        (repo / "skills" / "lcb-alpha" / "SKILL.md").read_bytes()
    ).hexdigest()

    # Probed targets stage without --allow-unverified.
    gem_out = tmp_path / "dist-gemini"
    gem_res = run_lcb("--repo", str(repo), "pack", "--target", "gemini", "--output", str(gem_out))
    assert gem_res.returncode == EXIT_OK, gem_res.stdout
    assert (gem_out / "gemini-extension.json").is_file()
    assert (gem_out / "hooks" / "hooks.json").is_file()
    assert (gem_out / "skills" / "lcb-alpha" / "SKILL.md").is_file()
    assert list((gem_out / "adapters").rglob("SKILL.md")) == []

    oc_out = tmp_path / "dist-opencode"
    oc_res = run_lcb("--repo", str(repo), "pack", "--target", "opencode", "--output", str(oc_out))
    assert oc_res.returncode == EXIT_OK, oc_res.stdout
    oc_root_cfg = json.loads((oc_out / "opencode.json").read_text(encoding="utf-8"))
    assert oc_root_cfg["skills"]["paths"] == ["./skills"]
    assert (oc_out / "adapters" / "opencode" / "index.mjs").is_file()
    assert list((oc_out / "adapters").rglob("SKILL.md")) == []

    zc_out = tmp_path / "dist-zcode"
    zc_res = run_lcb("--repo", str(repo), "pack", "--target", "zcode", "--output", str(zc_out))
    assert zc_res.returncode == EXIT_OK, zc_res.stdout
    zc_payload = json.loads(zc_res.stdout)
    assert zc_payload["unverified"] is False
    assert zc_payload["verification_status"] == "probed"
    assert (zc_out / ".zcode-plugin" / "plugin.json").is_file()
    assert (zc_out / "hooks" / "hooks.json").is_file()
    assert (zc_out / "adapters" / "zcode" / "README.md").is_file()
    assert (zc_out / "skills" / "lcb-alpha" / "SKILL.md").is_file()
    assert list((zc_out / "adapters").rglob("SKILL.md")) == []

    # Combined target=all stages all host adapters with --allow-unverified.
    all_out = tmp_path / "dist-all"
    all_res = run_lcb(
        "--repo",
        str(repo),
        "pack",
        "--target",
        "all",
        "--output",
        str(all_out),
        "--allow-unverified",
    )
    assert all_res.returncode == EXIT_OK, all_res.stdout
    all_payload = json.loads(all_res.stdout)
    assert all_payload["unverified"] is True
    assert all_payload["verified_skill_hashes"] == {"skills/lcb-alpha/SKILL.md": src_skill_sha}
    assert (all_out / "hooks.json").is_file()
    assert (all_out / "gemini-extension.json").is_file()
    assert (all_out / "hooks" / "hooks.json").is_file()
    all_gem_hooks = json.loads((all_out / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "BeforeTool" in all_gem_hooks["hooks"]
    assert (all_out / "opencode.json").is_file()
    assert (all_out / ".zcode-plugin" / "plugin.json").is_file()
    all_zc_manifest = json.loads(
        (all_out / ".zcode-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert all_zc_manifest["hooks"] == "./adapters/zcode/hooks/hooks.json"
    assert (all_out / "adapters" / "zcode" / "hooks" / "hooks.json").is_file()
    assert (all_out / ".claude-plugin" / "plugin.json").is_file()
    assert (all_out / ".codex-plugin" / "plugin.json").is_file()
    assert list((all_out / "adapters").rglob("SKILL.md")) == []
