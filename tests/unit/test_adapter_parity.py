"""Unit tests for single-source adapter parity and anti-fork invariants."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO_ROOT, SCHEMAS_DIR, init_git_repo
from lib.git_ops import EXIT_OK, EXIT_POLICY_FAIL


def test_repo_adapters_are_thin_and_contain_zero_copied_skills() -> None:
    adapters_dir = REPO_ROOT / "adapters"
    for host in ("opencode", "gemini", "zcode", "claude"):
        assert (adapters_dir / host).is_dir(), f"Missing adapters/{host}"

    # Zero SKILL.md files anywhere under adapters/.
    assert list(adapters_dir.rglob("SKILL.md")) == []
    assert [p for p in adapters_dir.rglob("*") if p.name.lower() == "skill.md"] == []

    # OpenCode native plugin references canonical skills/ and scripts/lcb.py.
    oc_cfg = json.loads((adapters_dir / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert oc_cfg["skills"]["paths"] == ["../../skills"]
    assert oc_cfg["plugin"] == ["./index.mjs"]
    oc_index = (adapters_dir / "opencode" / "index.mjs").read_text(encoding="utf-8")
    assert '"tool.execute.before"' in oc_index and '"shell.env"' in oc_index
    oc_guard_core = (adapters_dir / "opencode" / "guard-core.mjs").read_text(encoding="utf-8")
    assert '"scripts", "lcb.py"' in oc_guard_core
    oc_pkg = json.loads((adapters_dir / "opencode" / "package.json").read_text(encoding="utf-8"))
    assert oc_pkg["main"] == "index.mjs"
    # 2.x load path: package `exports` must expose the setup-plugin server entry that
    # OpenCode 2.5.1 resolves for plugin directories.
    assert oc_pkg["exports"]["./server"] == "./server.mjs"
    oc_server = (adapters_dir / "opencode" / "server.mjs").read_text(encoding="utf-8")
    assert "id:" in oc_server and "async setup(input)" in oc_server

    # Gemini thin stub delegates to scripts/lcb.py and declares extension metadata.
    gem_ext = json.loads((adapters_dir / "gemini" / "gemini-extension.json").read_text(encoding="utf-8"))
    assert gem_ext["name"] == "lcb"
    gem_hooks = json.loads((adapters_dir / "gemini" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hook_cmd = gem_hooks["hooks"]["BeforeTool"][0]["hooks"][0]["command"]
    assert "scripts/lcb.py" in hook_cmd
    gem_stop = gem_hooks["hooks"]["AfterAgent"][0]["hooks"][0]
    assert gem_stop["type"] == "command"
    assert "scripts/lcb.py" in gem_stop["command"]
    assert "hook-gemini-stop" in gem_stop["command"]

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

    # Claude plugin: manifest plus command hooks on hook-claude-*; verified live, so the docs drop UNVERIFIED.
    cl_manifest = json.loads(
        (adapters_dir / "claude" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert cl_manifest["name"] == "lcb"
    assert cl_manifest["skills"] == "./skills/"
    assert "stub" not in cl_manifest["description"].lower()
    assert "hooks" not in cl_manifest  # hooks/hooks.json at the plugin root loads without an entry
    cl_hooks = json.loads((adapters_dir / "claude" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    (cl_pre_entry,) = cl_hooks["hooks"]["PreToolUse"]
    assert cl_pre_entry["matcher"].split("|") == ["Write", "Edit", "MultiEdit", "NotebookEdit", "Bash"]
    (cl_pretool,) = cl_pre_entry["hooks"]
    assert cl_pretool["type"] == "command"
    assert cl_pretool["command"] == (
        'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" guard --mode hook-claude-pretool'
    )
    ((cl_stop,),) = [e["hooks"] for e in cl_hooks["hooks"]["Stop"]]
    assert cl_stop["type"] == "command"
    assert cl_stop["command"] == 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" guard --mode hook-claude-stop'
    cl_readme = (adapters_dir / "claude" / "README.md").read_text(encoding="utf-8")
    assert "UNVERIFIED" not in cl_readme
    assert "v2.1.335" in cl_readme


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

    # P11.U4: gemini, opencode and zcode are unverified hosts: refused without --allow-unverified.
    for host in ("gemini", "opencode", "zcode"):
        refused = run_lcb("--repo", str(repo), "pack", "--target", host, "--output", str(tmp_path / f"no-{host}"))
        assert refused.returncode == 3 and json.loads(refused.stdout)["code"] == "unverified_target", refused.stdout
    gem_out = tmp_path / "dist-gemini"
    gem_res = run_lcb("--repo", str(repo), "pack", "--target", "gemini", "--output", str(gem_out), "--allow-unverified")
    assert gem_res.returncode == EXIT_OK, gem_res.stdout
    assert (gem_out / "gemini-extension.json").is_file()
    assert (gem_out / "hooks" / "hooks.json").is_file()
    assert (gem_out / "skills" / "lcb-alpha" / "SKILL.md").is_file()
    assert list((gem_out / "adapters").rglob("SKILL.md")) == []

    oc_out = tmp_path / "dist-opencode"
    oc_res = run_lcb("--repo", str(repo), "pack", "--target", "opencode", "--output", str(oc_out), "--allow-unverified")
    assert oc_res.returncode == EXIT_OK, oc_res.stdout
    oc_root_cfg = json.loads((oc_out / "opencode.json").read_text(encoding="utf-8"))
    assert oc_root_cfg["skills"]["paths"] == ["./skills"]
    assert oc_root_cfg["plugin"] == ["./adapters/opencode"]
    assert (oc_out / "adapters" / "opencode" / "index.mjs").is_file()
    assert list((oc_out / "adapters").rglob("SKILL.md")) == []

    zc_out = tmp_path / "dist-zcode"
    zc_res = run_lcb("--repo", str(repo), "pack", "--target", "zcode", "--output", str(zc_out), "--allow-unverified")
    assert zc_res.returncode == EXIT_OK, zc_res.stdout
    zc_payload = json.loads(zc_res.stdout)
    assert zc_payload["unverified"] is True
    assert zc_payload["verification_status"] == "unverified"
    assert (zc_out / ".zcode-plugin" / "plugin.json").is_file()
    assert (zc_out / "hooks" / "hooks.json").is_file()
    assert (zc_out / "adapters" / "zcode" / "README.md").is_file()
    assert (zc_out / "skills" / "lcb-alpha" / "SKILL.md").is_file()
    assert list((zc_out / "adapters").rglob("SKILL.md")) == []

    cl_out = tmp_path / "dist-claude"
    cl_res = run_lcb("--repo", str(repo), "pack", "--target", "claude", "--output", str(cl_out))
    assert cl_res.returncode == EXIT_OK, cl_res.stdout
    cl_payload = json.loads(cl_res.stdout)
    assert cl_payload["unverified"] is False
    assert cl_payload["verification_status"] == "probed"
    assert (cl_out / ".claude-plugin" / "plugin.json").read_bytes() == (
        repo / "adapters" / "claude" / ".claude-plugin" / "plugin.json"
    ).read_bytes()
    assert (cl_out / "hooks" / "hooks.json").read_bytes() == (
        repo / "adapters" / "claude" / "hooks" / "hooks.json"
    ).read_bytes()
    assert (cl_out / "skills" / "lcb-alpha" / "SKILL.md").is_file()
    assert (cl_out / "scripts" / "lcb.py").is_file()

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
    all_oc_cfg = json.loads((all_out / "opencode.json").read_text(encoding="utf-8"))
    assert all_oc_cfg["plugin"] == ["./adapters/opencode"]
    assert all_oc_cfg["skills"]["paths"] == ["./skills"]
    assert (all_out / ".zcode-plugin" / "plugin.json").is_file()
    all_zc_manifest = json.loads(
        (all_out / ".zcode-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert all_zc_manifest["hooks"] == "./adapters/zcode/hooks/hooks.json"
    assert (all_out / "adapters" / "zcode" / "hooks" / "hooks.json").is_file()
    all_cl_manifest = json.loads((all_out / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert all_cl_manifest["hooks"] == "./adapters/claude/hooks/hooks.json"
    all_cl_hooks = json.loads((all_out / "adapters" / "claude" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "hook-claude-pretool" in all_cl_hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert (all_out / ".codex-plugin" / "plugin.json").is_file()
    assert list((all_out / "adapters").rglob("SKILL.md")) == []


def test_opencode_plugin_runtime_unit_and_real_lcb_e2e(tmp_path: Path) -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not available on host")

    # 1. Mocked unit verification + single default function export invariant + E2E against real lcb.py.
    repo = init_git_repo(
        tmp_path / "oc-e2e-repo",
        files={
            "src/app.py": "def val():\n    return 1\n",
            "tests/char_pinned.py": "def test_pin():\n    assert True\n",
            "packages/other/src/app.py": "x = 1\n",
            "README.md": "# App\n",
        },
    )
    base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    (repo / ".lcb").mkdir(parents=True, exist_ok=True)
    scope = {
        "schema_version": "1.0",
        "lane": "wave",
        "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": ["tests/char_*.py"],
        "locked_tests_base_ref": base_sha,
        "max_nontest_files": 2,
        "base_ref": base_sha,
        "verification_cmd": f"{sys.executable} -c pass",
    }
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope, indent=2), encoding="utf-8")

    mock_cli = tmp_path / "mock_lcb.py"
    mock_cli.write_text(
        "import json, sys\n"
        "payload = json.loads(sys.stdin.read() or '{}')\n"
        "mode = sys.argv[sys.argv.index('--mode') + 1]\n"
        "if mode == 'hook-opencode-pretool':\n"
        "    if payload.get('args', {}).get('filePath') == 'ALLOW.txt':\n"
        "        print(json.dumps({'decision': 'allow'}))\n"
        "    else:\n"
        "        print(json.dumps({'decision': 'deny', 'reason': 'mock blocked'}))\n"
        "else:\n"
        "    if payload.get('continuationActive'):\n"
        "        print(json.dumps({'decision': 'allow'}))\n"
        "    else:\n"
        "        print(json.dumps({'decision': 'block', 'reason': 'mock unverified'}))\n",
        encoding="utf-8",
    )

    plugin_uri = (REPO_ROOT / "adapters" / "opencode" / "index.mjs").as_uri()
    real_lcb_py = REPO_ROOT / "scripts" / "lcb.py"
    node_script = tmp_path / "verify_opencode_plugin.mjs"
    node_script.write_text(
        f"""
import assert from "node:assert/strict";
import {{ execFileSync }} from "node:child_process";
import {{ writeFileSync }} from "node:fs";
import {{ join }} from "node:path";

const mod = await import({json.dumps(plugin_uri)});
// `isGuarded` is the documented 1.x compatibility re-export of the shared guard-core
// helper (same function object), so the module surface is exactly those two exports.
assert.deepEqual(Object.keys(mod), ["default", "isGuarded"]);
assert.equal(typeof mod.default, "function");
assert.equal(typeof mod.isGuarded, "function");

const repoRoot = {json.dumps(str(repo))};
const subDir = join(repoRoot, "src");

// A. Mocked contract test (subdirectory cwd + config + shell.env + loop guard)
const prompts = [];
const mockHooks = await mod.default(
  {{
    directory: subDir,
    worktree: repoRoot,
    client: {{
      session: {{
        prompt: async (req) => {{
          prompts.push(req);
        }},
      }},
    }},
  }},
  {{ lcbCliPath: {json.dumps(str(mock_cli))} }}
);

const cfg = {{
  permission: {{
    external_directory: {{
      "/tmp/custom/*": "deny",
    }},
  }},
}};
await mockHooks.config(cfg);
assert.ok(cfg.skills.paths.includes({json.dumps(str(REPO_ROOT / "skills"))}));
const extKeys = Object.keys(cfg.permission.external_directory);
assert.equal(extKeys[0], "*");
assert.equal(cfg.permission.external_directory["*"], "ask");
assert.equal(cfg.permission.external_directory["/tmp/custom/*"], "deny");
assert.equal(cfg.permission.external_directory[{json.dumps(str(REPO_ROOT / "scripts") + "/**")}], "allow");
assert.equal(cfg.permission.external_directory[{json.dumps(str(REPO_ROOT / "skills") + "/**")}], "allow");

const envOut = {{ env: {{}} }};
await mockHooks["shell.env"]({{}}, envOut);
assert.equal(envOut.env.LCB_ROOT, {json.dumps(str(REPO_ROOT))});
assert.equal(envOut.env.LCB_BIN, {json.dumps(str(mock_cli))});

await mockHooks["tool.execute.before"](
  {{ tool: "write", sessionID: "s1", callID: "c1" }},
  {{ args: {{ filePath: "ALLOW.txt" }} }}
);
await assert.rejects(
  () => mockHooks["tool.execute.before"](
    {{ tool: "write", sessionID: "s1", callID: "c2" }},
    {{ args: {{ filePath: "DENY.txt" }} }}
  ),
  /mock blocked/
);

await mockHooks.event({{ event: {{ type: "session.idle", properties: {{ sessionID: "s1" }} }} }});
await mockHooks.event({{ event: {{ type: "session.idle", properties: {{ sessionID: "s1" }} }} }});
assert.equal(prompts.length, 1);

// B. Full E2E against REAL scripts/lcb.py (no mock)
const realPrompts = [];
const realHooks = await mod.default({{
  directory: repoRoot,
  worktree: repoRoot,
  client: {{
    session: {{
      prompt: async (req) => {{
        realPrompts.push(req);
      }},
    }},
  }},
}});

await realHooks["tool.execute.before"](
  {{ tool: "edit", sessionID: "s2", callID: "c1" }},
  {{ args: {{ filePath: "src/app.py", oldString: "1", newString: "2" }} }}
);
await assert.rejects(
  () => realHooks["tool.execute.before"](
    {{ tool: "write", sessionID: "s2", callID: "c2" }},
    {{ args: {{ filePath: "README.md", content: "x" }} }}
  ),
  /allowed_paths/
);
await assert.rejects(
  () => realHooks["tool.execute.before"](
    {{ tool: "apply_patch", sessionID: "s2", callID: "c3" }},
    {{ args: {{ patchText: "*** Begin Patch\\n*** Delete File: tests/char_pinned.py\\n*** End Patch\\n" }} }}
  ),
  /locked test/
);
await assert.rejects(
  () => realHooks["tool.execute.before"](
    {{ tool: "apply_patch", sessionID: "s2", callID: "c4" }},
    {{ args: {{ patchText: "*** Begin Patch\\n*** Add File: src/a.py\\n*** Add File: src/b.py\\n*** Add File: src/c.py\\n*** End Patch\\n" }} }}
  ),
  /cap 2/
);
await assert.rejects(
  () => realHooks["tool.execute.before"](
    {{ tool: "bash", sessionID: "s2", callID: "c5" }},
    {{ args: {{ command: "git -C . commit --no-verify -m bypass" }} }}
  ),
  /--no-verify/
);
await assert.rejects(
  () => realHooks["tool.execute.before"](
    {{ tool: "bash", sessionID: "s2", callID: "c6" }},
    {{ args: {{ command: "echo x > app.py", workdir: "packages/other" }} }}
  ),
  /allowed_paths/
);

writeFileSync(join(repoRoot, "src", "app.py"), "def val():\\n    return 9\\n");
await realHooks.event({{ event: {{ type: "session.idle", properties: {{ sessionID: "s2" }} }} }});
assert.equal(realPrompts.length, 1);
assert.match(realPrompts[0].body.parts[0].text, /stale_or_missing_verify_receipt/);

execFileSync({json.dumps(sys.executable)}, [{json.dumps(str(real_lcb_py))}, "--repo", repoRoot, "verify", "--", {json.dumps(sys.executable)}, "-c", "pass"]);
await realHooks.event({{ event: {{ type: "session.idle", properties: {{ sessionID: "s2" }} }} }});
assert.equal(realPrompts.length, 1);
""",
        encoding="utf-8",
    )

    res = subprocess.run([node_bin, str(node_script)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"


def test_opencode_plugin_guards_a_policy_without_a_scope(tmp_path: Path) -> None:
    """P1.U7: a committed `.lcb-policy.json` alone makes the OpenCode adapter run the guard."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not available on host")
    policy = {"schema_version": "1.0", "verify_commands": [["pytest"]], "ci_commands": [["pytest"]],
              "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": []}
    repo = init_git_repo(tmp_path / "oc-policy-repo", files={
        ".lcb-policy.json": json.dumps(policy) + "\n",
        "migrations/001.sql": "create table t (id int);\n",
        "src/app.py": "x = 1\n",
    })
    assert not (repo / ".lcb").exists()
    plugin_uri = (REPO_ROOT / "adapters" / "opencode" / "index.mjs").as_uri()
    node_script = tmp_path / "oc_policy.mjs"
    node_script.write_text(
        f"""
import assert from "node:assert/strict";
const mod = await import({json.dumps(plugin_uri)});
const repoRoot = {json.dumps(str(repo))};
const hooks = await mod.default({{ directory: repoRoot, worktree: repoRoot, client: {{ session: {{ prompt: async () => {{}} }} }} }});
await hooks["tool.execute.before"]({{ tool: "write", sessionID: "s", callID: "c1" }}, {{ args: {{ filePath: "src/app.py", content: "x" }} }});
await assert.rejects(
  () => hooks["tool.execute.before"]({{ tool: "write", sessionID: "s", callID: "c2" }}, {{ args: {{ filePath: "migrations/001.sql", content: "x" }} }}),
  /protected path/
);
""",
        encoding="utf-8",
    )
    res = subprocess.run([node_bin, str(node_script)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"


def test_opencode_251_plugin_runtime_unit_and_real_lcb_e2e(tmp_path: Path) -> None:
    """F3: the OpenCode 2.5.1 setup plugin (`server.mjs`) enforces the same guard
    decisions through the verified 2.5.1 ABI (`tool.hook("execute.before")` blocking,
    `session.hook("experimental.idle")` stop, `session.prompt` continuation)."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not available on host")

    repo = init_git_repo(
        tmp_path / "oc251-repo",
        files={
            "src/app.py": "def val():\n    return 1\n",
            "README.md": "# App\n",
        },
    )
    base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    (repo / ".lcb").mkdir(parents=True, exist_ok=True)
    scope = {
        "schema_version": "1.0",
        "lane": "wave",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "locked_tests_base_ref": base_sha,
        "max_nontest_files": 2,
        "base_ref": base_sha,
        "verification_cmd": f"{sys.executable} -c pass",
    }
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope, indent=2), encoding="utf-8")

    plugin_uri = (REPO_ROOT / "adapters" / "opencode" / "server.mjs").as_uri()
    node_script = tmp_path / "verify_oc251.mjs"
    node_script.write_text(
        f"""
import assert from "node:assert/strict";

const mod = await import({json.dumps(plugin_uri)});
assert.deepEqual(Object.keys(mod), ["default"]);
assert.equal(mod.default.id, "lcb");
assert.equal(typeof mod.default.setup, "function");

// The 2.x server entry shares the guard core with the 1.x entry, whose documented
// compatibility re-export of isGuarded must stay the same single implementation.
const core = await import({json.dumps((REPO_ROOT / "adapters" / "opencode" / "guard-core.mjs").as_uri())});
assert.equal(core.isGuarded.length >= 1, true);

const repoRoot = {json.dumps(str(repo))};

// Fake the verified 2.5.1 setup-input ABI (extracted from the installed
// @opencode/cli 2.5.1 binary; see adapters/opencode/README.md).
const hooks = {{
  tool: {{ }},
  session: {{ }},
}};
const prompts = [];
let idleCb = null;
hooks.tool.hook = (name, cb) => {{
  assert.equal(name, "execute.before");
  hooks.tool._before = cb;
}};
hooks.session.hook = (name, cb) => {{
  assert.equal(name, "experimental.idle");
  idleCb = cb;
}};
hooks.session.prompt = async (req) => {{ prompts.push(req); }};
const input = {{
  options: {{}},
  location: {{
    directory: repoRoot,
    project: {{ canonical: repoRoot }},
  }},
  tool: hooks.tool,
  session: hooks.session,
}};
await mod.default.setup(input);

// Benign: allowed in-scope edit passes (guard returns allow).
await hooks.tool._before({{ tool: "edit", input: {{ filePath: "src/app.py", oldString: "1", newString: "2" }} }});

// Policy-blocked: out-of-scope edit is denied by the real scripts/lcb.py guard.
await assert.rejects(
  () => hooks.tool._before({{ tool: "write", input: {{ filePath: "README.md", content: "x" }} }}),
  /allowed_paths/
);

// Stop route: blocked with a stale/missing verify receipt, then continuation-suppressed.
await idleCb({{ sessionID: "s1", background: [] }});
assert.equal(prompts.length, 1);
assert.match(prompts[0].text, /stale_or_missing_verify_receipt|out_of_scope/);
assert.equal(prompts[0].sessionID, "s1");
// second idle with continuationActive=true lets the stop through (no new prompt)
await idleCb({{ sessionID: "s1", background: [] }});
assert.equal(prompts.length, 1);
""",
        encoding="utf-8",
    )
    res = subprocess.run([node_bin, str(node_script)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"stdout:\\n{res.stdout}\\nstderr:\\n{res.stderr}"


def test_opencode_251_package_exports_server_entry_and_pack_stages_it(tmp_path: Path) -> None:
    """F3: the adapter package exposes the 2.x `exports["./server"]` entry and the
    packed `--target opencode` bundle loads as a plugin *directory*."""
    pkg = json.loads((REPO_ROOT / "adapters" / "opencode" / "package.json").read_text(encoding="utf-8"))
    assert pkg["exports"]["./server"] == "./server.mjs"
    assert pkg["type"] == "module"

    out = tmp_path / "oc-pack"
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "lcb.py"), "pack",
         "--target", "opencode", "--format", "dir", "--output", str(out), "--allow-unverified"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    assert (out / "adapters" / "opencode" / "server.mjs").is_file()
    assert (out / "adapters" / "opencode" / "guard-core.mjs").is_file()
    cfg = json.loads((out / "opencode.json").read_text(encoding="utf-8"))
    # 2.x resolves plugin directories via package `exports`; 1.x file paths fail there.
    assert cfg["plugin"] == ["./adapters/opencode"]
    # the staged package.json keeps the exports map so the directory entry resolves.
    staged_pkg = json.loads((out / "adapters" / "opencode" / "package.json").read_text(encoding="utf-8"))
    assert staged_pkg["exports"]["./server"] == "./server.mjs"


def test_zcode_hooks_conform_to_0184_schema_and_pack_validates(tmp_path: Path) -> None:
    """F3: `adapters/zcode/hooks/hooks.json` matches the ZCode 0.18.4 hook Zod schema
    (discriminated `type: process|command`, optional matcher, positive timeoutMs), and
    the packed bundle carries both `ZCODE_PLUGIN_ROOT` and legacy `CLAUDE_PLUGIN_ROOT`
    arg forms that the 0.18.4 CLI expands identically."""
    hooks = json.loads((REPO_ROOT / "adapters" / "zcode" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert set(hooks["hooks"].keys()) == {"PreToolUse", "Stop"}
    for event, groups in hooks["hooks"].items():
        assert event in {"PreToolUse", "Stop", "PostToolUse", "PostToolUseFailure",
                         "PermissionRequest", "SessionStart", "UserPromptSubmit"}
        for group in groups:
            matcher = group.get("matcher")
            assert matcher is None or isinstance(matcher, str)
            assert isinstance(group["hooks"], list) and len(group["hooks"]) >= 1
            for hook in group["hooks"]:
                assert hook["type"] in ("process", "command")
                assert isinstance(hook["command"], str) and hook["command"]
                if "timeoutMs" in hook:
                    assert isinstance(hook["timeoutMs"], int) and hook["timeoutMs"] > 0
                args = hook.get("args")
                assert args is None or (isinstance(args, list) and all(isinstance(a, str) for a in args))
    pre = hooks["hooks"]["PreToolUse"][0]
    assert any("${CLAUDE_PLUGIN_ROOT}" in a for a in pre["hooks"][0]["args"])

    out = tmp_path / "zc-pack"
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "lcb.py"), "pack",
         "--target", "zcode", "--format", "dir", "--output", str(out), "--allow-unverified"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr
    packed = json.loads((out / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert packed == hooks, "pack must not alter the zcode hook entries"


# --- Antigravity hook-chain edges (docs/FOLLOWUPS.md, 2026-12-10 P11.U4) ---------------------------------------
# The packed `hooks.json` command is run the way the Antigravity host runs it: `sh -c`, cwd = the workspace,
# the tool-call payload on stdin, an isolated HOME and no ambient LCB_*/CLAUDE_* variables.


def _ag_hook_command(event: str) -> str:
    hooks = json.loads((REPO_ROOT / "adapters" / "antigravity" / "hooks.json").read_text(encoding="utf-8"))
    data = hooks["lcb-guard"][event]
    groups = data[0]["hooks"] if "hooks" in data[0] else data
    commands = [h["command"] for h in groups if h.get("type") == "command"]
    assert len(commands) == 1, commands
    return commands[0]


def _run_ag_hook(command: str, cwd: Path, home: Path, **extra: str) -> tuple[int, dict[str, object]]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LCB_", "CLAUDE_", "ANTIGRAVITY_", "GIT_"))}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    proc = subprocess.run(["sh", "-c", command], cwd=cwd, env=env, capture_output=True, text=True,
                          input="{}", timeout=120, check=False)
    assert proc.stdout.strip(), f"hook printed nothing (rc={proc.returncode}, stderr={proc.stderr!r})"
    return proc.returncode, json.loads(proc.stdout)


def test_antigravity_relative_lcb_root_denies_without_running_it(tmp_path: Path) -> None:
    """A relative `LCB_ROOT` (`../bundle`) is not an absolute path, so the hook denies without trying it."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "scripts").mkdir()
    (bundle / "scripts" / "lcb.py").write_text("print('must not run')\n", encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    rc, out = _run_ag_hook(_ag_hook_command("PreToolUse"), workspace, tmp_path / "home", LCB_ROOT="../bundle")
    assert rc == 0 and out["decision"] == "deny", out
    assert "LCB_ROOT is set but is not an absolute path" in out["reason"], out


def test_antigravity_non_absolute_lcb_root_with_metacharacters_denies_without_running_it(
    tmp_path: Path,
) -> None:
    """A NON-absolute `LCB_ROOT` holding shell metacharacters is rejected by the `case ... in /*)` guard
    before any path is tried: the hook denies and the substitution is never evaluated."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    probe = tmp_path / "ran"
    rc, out = _run_ag_hook(
        _ag_hook_command("PreToolUse"), workspace, tmp_path / "home",
        LCB_ROOT=f"$(touch {probe})",
    )
    assert rc == 0 and out["decision"] == "deny", out
    assert not probe.exists(), "the metacharacter value was evaluated"
    assert "LCB_ROOT is set but is not an absolute path" in out["reason"], out


def test_antigravity_absolute_lcb_root_with_metacharacters_runs_the_literal_path(tmp_path: Path) -> None:
    """An ABSOLUTE `LCB_ROOT` whose value contains shell metacharacters is used as a literal path: the hook's
    `[ -f "$LCB_ROOT/scripts/lcb.py" ]` check and the `python3 "$LCB_ROOT/scripts/lcb.py"` call see the
    literal directory (created here under that exact name), the `$(...)` substitution is never evaluated
    (`$(touch pwned)` would create a file in the workspace), and the stub records the literal path it ran
    with. The payload has no `/`, so the metacharacter text is a single directory component."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    marker = tmp_path / "stub_argv0"
    literal = tmp_path / "$(touch pwned)"
    stub = literal / "scripts" / "lcb.py"
    (literal / "scripts").mkdir(parents=True)
    stub_lines = [
        "import json, sys",
        f"with open({str(marker)!r}, 'w', encoding='utf-8') as f:",
        "    f.write(sys.argv[0])",
        "print(json.dumps({'decision': 'allow'}))",
    ]
    stub.write_text("\n".join(stub_lines) + "\n", encoding="utf-8")
    rc, out = _run_ag_hook(_ag_hook_command("PreToolUse"), workspace, tmp_path / "home", LCB_ROOT=str(literal))
    assert rc == 0 and out["decision"] == "allow", out
    assert not (workspace / "pwned").exists(), "the metacharacter value was evaluated"
    assert marker.read_text(encoding="utf-8") == str(stub), marker.read_text(encoding="utf-8")


def test_antigravity_empty_stdout_from_lcb_gives_deny_and_continue_naming_lcb_root(tmp_path: Path) -> None:
    """An `lcb.py` under `LCB_ROOT` that exits with empty stdout makes the pretool hook deny and the stop
    hook continue, both naming `LCB_ROOT` in the reason."""
    bundle = tmp_path / "bundle"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "scripts" / "lcb.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    for event, decision in (("PreToolUse", "deny"), ("Stop", "continue")):
        rc, out = _run_ag_hook(_ag_hook_command(event), workspace, tmp_path / "home", LCB_ROOT=str(bundle))
        assert rc == 0 and out["decision"] == decision, (event, out)
        assert "LCB guard under LCB_ROOT printed no decision" in out["reason"], (event, out)


def test_antigravity_missing_python3_on_path_fails_closed_naming_lcb_root(tmp_path: Path) -> None:
    """With `python3` missing from `PATH`, the hook cannot run the guard and fails closed naming `LCB_ROOT`."""
    bundle = tmp_path / "bundle"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "scripts" / "lcb.py").write_text("print('must not run')\n", encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    bin_empty = tmp_path / "empty-bin"
    bin_empty.mkdir()
    for event, decision in (("PreToolUse", "deny"), ("Stop", "continue")):
        proc = _run_ag_hook_missing_python(_ag_hook_command(event), workspace, tmp_path / "home", str(bundle),
                                           bin_empty)
        assert proc.returncode == 0, (event, proc.stderr)
        out = json.loads(proc.stdout)
        assert out["decision"] == decision, (event, out)
        assert "LCB guard under LCB_ROOT printed no decision" in out["reason"], (event, out)


def _run_ag_hook_missing_python(command: str, cwd: Path, home: Path, lcb_root: str,
                                 bin_dir: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LCB_", "CLAUDE_", "ANTIGRAVITY_", "GIT_"))}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1", LCB_ROOT=lcb_root,
               PATH=str(bin_dir))  # only the empty directory: `sh` is exec'd by absolute path below
    return subprocess.run(["/bin/sh", "-c", command], cwd=cwd, env=env, capture_output=True, text=True,
                          input="{}", timeout=120, check=False)
