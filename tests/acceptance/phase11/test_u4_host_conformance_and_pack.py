"""P11.U4: first-class Antigravity + Claude + headless OpenCode 2.4 conformance and an honest `pack.py`.

Closes FOLLOWUPS L229 (`_KEBAB_RE`), L230 (`_WORKFLOW_LEAK_RE` false positive), L231 (`_DESC_STRICT_LEN`),
L233 (OpenCode 2.x plugin marked `probed`), L234 and L239 (Gemini adapter without `AfterAgent`, `BeforeTool`
short-circuit), plus owner decision D4 (Antigravity, Claude Code and headless OpenCode 2.4 HTTP are the
first-class hosts; `opencode` plugin, `gemini`, `zcode` and `codex` are `unverified`).

Planted controls: a packed Antigravity hook in a foreign repo without `./scripts/lcb.py` (denies the protected
write via `$LCB_ROOT`; fails closed without it or with a wrong `$LCB_ROOT`), unverified targets packed without
`--allow-unverified` (`unverified_target`), skill names `-a`, `a-` and `a--b`, a 246-character description,
and genuine workflow-leak descriptions. Positive regression controls (pass before and after U4): the in-repo
`./scripts/lcb.py` hook fallback, the packed Claude bundle in a foreign repo, `probed` for `bare`,
`antigravity` and `claude`, every documented `pack` command, a valid kebab name and existing leak patterns.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

import pytest
from p11_helpers import LCB, PY, ROOT, clean_env, collected, commit, copy_lcb_tree, git, lcb, new_repo, write

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["python3", "-m", "pytest", "-q"]],
    "ci_commands": [["python3", "-m", "pytest", "-q"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
FOREIGN_FILES = {
    "README.md": "# foreign project\n",
    "src/app.py": "def run():\n    return 1\n",
    "migrations/001.sql": "select 1;\n",
    ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
}
TRIGGER_ONLY = "Use when a regression shows up after running benchmarks on a large repo. Do NOT use for docs."
VALIDATE = ("validate", "--strict", "--require-skills", "--builtin-collisions")


# --- helpers ---------------------------------------------------------------------------------------------------


def _pack(target: str, out: Path, home: Path, *extra: str) -> tuple[int, dict[str, Any]]:
    return lcb(ROOT, "pack", "--target", target, "--format", "dir", "--output", out, *extra, home=home, cwd=ROOT)


@pytest.fixture(scope="module")
def ag_bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("u4_ag")
    rc, out = _pack("antigravity", base / "bundle", base / "home")
    assert rc == 0, out
    assert (base / "bundle" / "hooks.json").is_file() and (base / "bundle" / "scripts" / "lcb.py").is_file()
    return base / "bundle"


def _ag_command(hooks_file: Path, event: str) -> str:
    data = json.loads(hooks_file.read_text(encoding="utf-8"))["lcb-guard"][event]
    hooks = data[0]["hooks"] if "hooks" in data[0] else data
    commands = [h["command"] for h in hooks if h.get("type") == "command"]
    assert len(commands) == 1, commands
    return commands[0]


def _run_hook(command: str, cwd: Path, payload: dict[str, Any], home: Path, **extra: str) -> tuple[int, dict]:
    """Run a hook command the way a host shell does: `sh -c`, cwd = the workspace, payload on stdin."""
    proc = subprocess.run(
        ["sh", "-c", command],
        cwd=cwd,
        input=json.dumps(payload),
        env=clean_env(home, **extra),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.stdout.strip(), f"hook printed nothing (rc={proc.returncode}, stderr={proc.stderr!r})"
    return proc.returncode, json.loads(proc.stdout)


def _write_call(repo: Path, rel: str) -> dict[str, Any]:
    return {"cwd": str(repo), "toolCall": {"name": "write_file", "args": {"path": str(repo / rel)}}}


def _validated_copy(tmp_path: Path) -> Path:
    repo = copy_lcb_tree(tmp_path / "repo")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "P11 Test")
    git(repo, "config", "user.email", "p11@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    commit(repo, "baseline")
    return repo


def _set_description(repo: Path, skill: str, description: str) -> None:
    path = repo / "skills" / skill / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    new = re.sub(r"(?m)^description:.*$", "description: " + description, text, count=1)
    assert new != text
    path.write_text(new, encoding="utf-8")


def _codes_for(out: dict[str, Any], prefix: str, key: str = "errors") -> set[str]:
    return {e["code"] for e in out[key] if str(e.get("path", "")).startswith(prefix)}


def _exact_len(text: str, n: int) -> str:
    assert len(text) < n
    return text + "a" * (n - len(text))


# --- 1. Antigravity: packed hooks enforce in a foreign repo -----------------------------------------------------


def test_packed_antigravity_pretool_enforces_in_foreign_repo_via_lcb_root(ag_bundle: Path, tmp_path: Path) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    assert not (foreign / "scripts" / "lcb.py").exists()
    pre = _ag_command(ag_bundle / "hooks.json", "PreToolUse")
    home = tmp_path / "home"
    rc, denied = _run_hook(pre, foreign, _write_call(foreign, "migrations/001.sql"), home, LCB_ROOT=str(ag_bundle))
    assert rc == 0 and denied["decision"] == "deny", denied
    assert "Next:" in denied["reason"], denied
    rc, allowed = _run_hook(pre, foreign, _write_call(foreign, "src/app.py"), home, LCB_ROOT=str(ag_bundle))
    assert rc == 0 and allowed == {"decision": "allow"}, allowed


def test_packed_antigravity_stop_enforces_in_foreign_repo_via_lcb_root(ag_bundle: Path, tmp_path: Path) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    home = tmp_path / "home"
    lcb(foreign, "triage", "--targets", "src/app.py", "--verification-cmd", "python3 -m pytest -q",
        "--allowed-paths", "src/**", rc=0, home=home)
    stop = _ag_command(ag_bundle / "hooks.json", "Stop")
    rc, clean = _run_hook(stop, foreign, {"cwd": str(foreign)}, home, LCB_ROOT=str(ag_bundle))
    assert rc == 0 and clean.get("decision") in ("allow", "continue"), clean
    write(foreign, "README.md", "# edited outside the scope\n")
    rc, blocked = _run_hook(stop, foreign, {"cwd": str(foreign)}, home, LCB_ROOT=str(ag_bundle))
    assert rc == 0 and blocked["decision"] == "continue", blocked
    assert "README.md" in blocked["reason"], blocked


@pytest.mark.parametrize("lcb_root", ["unset", "empty_dir"])
def test_packed_antigravity_hooks_fail_closed_without_a_resolvable_lcb(
    ag_bundle: Path, tmp_path: Path, lcb_root: str
) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    extra = {} if lcb_root == "unset" else {"LCB_ROOT": str((tmp_path / "not-a-bundle").resolve())}
    (tmp_path / "not-a-bundle").mkdir()
    home = tmp_path / "home"
    pre = _ag_command(ag_bundle / "hooks.json", "PreToolUse")
    rc, denied = _run_hook(pre, foreign, _write_call(foreign, "src/app.py"), home, **extra)
    assert rc == 0 and denied["decision"] == "deny", denied
    assert "LCB_ROOT" in denied["reason"] and "Next:" in denied["reason"], denied
    stop = _ag_command(ag_bundle / "hooks.json", "Stop")
    rc, stopped = _run_hook(stop, foreign, {"cwd": str(foreign)}, home, **extra)
    assert rc == 0 and stopped["decision"] == "continue" and "LCB_ROOT" in stopped["reason"], stopped


def test_antigravity_hook_keeps_the_in_repo_scripts_fallback(tmp_path: Path) -> None:
    """Positive regression control: a workspace that carries its own `./scripts/lcb.py` still enforces."""
    repo = copy_lcb_tree(tmp_path / "inrepo")
    for rel, text in FOREIGN_FILES.items():
        write(repo, rel, text)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "P11 Test")
    git(repo, "config", "user.email", "p11@example.invalid")
    commit(repo, "in-repo install")
    pre = _ag_command(ROOT / "adapters" / "antigravity" / "hooks.json", "PreToolUse")
    rc, denied = _run_hook(pre, repo, _write_call(repo, "migrations/001.sql"), tmp_path / "home")
    assert rc == 0 and denied["decision"] == "deny", denied


def test_packed_claude_bundle_enforces_in_foreign_repo(tmp_path: Path) -> None:
    """Positive regression control: the Claude bundle resolves lcb.py through `${CLAUDE_PLUGIN_ROOT}`."""
    rc, out = _pack("claude", tmp_path / "claude", tmp_path / "home")
    assert rc == 0 and out["verification_status"] == "probed", out
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    hooks = json.loads((tmp_path / "claude" / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    command = hooks["PreToolUse"][0]["hooks"][0]["command"]
    command = command.replace("${CLAUDE_PLUGIN_ROOT}", str(tmp_path / "claude"))
    payload = {"cwd": str(foreign), "tool_name": "Edit", "tool_input": {"file_path": str(foreign / "migrations/001.sql")}}
    rc, denied = _run_hook(command, foreign, payload, tmp_path / "home", CLAUDE_PROJECT_DIR=str(foreign))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny", denied


# --- 2. Honest verification status ----------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["opencode", "gemini", "zcode"])
def test_unverified_host_targets_need_the_flag_and_say_unverified(tmp_path: Path, target: str) -> None:
    rc, refused = _pack(target, tmp_path / "refused", tmp_path / "home")
    assert rc == 3 and refused["code"] == "unverified_target" and refused["details"] == {"target": target}, refused
    assert not (tmp_path / "refused").exists()
    rc, out = _pack(target, tmp_path / "bundle", tmp_path / "home", "--allow-unverified")
    assert rc == 0 and out["verification_status"] == "unverified" and out["unverified"] is True, out
    manifest = json.loads((tmp_path / "bundle" / "pack_manifest.json").read_text(encoding="utf-8"))
    assert manifest["verification_status"] == "unverified" and manifest["unverified"] is True, manifest
    assert "scripts/lib/opencode.py" in {f["path"] for f in manifest["files"]}, "headless driver must still ship"


@pytest.mark.parametrize("target", ["bare", "antigravity", "claude"])
def test_first_class_targets_stay_probed(tmp_path: Path, target: str) -> None:
    rc, out = _pack(target, tmp_path / "bundle", tmp_path / "home")
    assert rc == 0 and out["verification_status"] == "probed" and out["unverified"] is False, out
    rc, codex = _pack("codex", tmp_path / "codex", tmp_path / "home")
    assert rc == 3 and codex["code"] == "unverified_target", codex


_PACK_LINE = re.compile(r"python3 scripts/lcb\.py (?:--repo \S+ )?(pack --target [^`\n]+)")


def test_every_documented_pack_command_runs_as_written(tmp_path: Path) -> None:
    docs = [ROOT / "README.md", *sorted((ROOT / "adapters").glob("*/README.md"))]
    commands = [(doc, m.group(1).strip()) for doc in docs for m in _PACK_LINE.finditer(doc.read_text("utf-8"))]
    assert len(commands) >= 5, commands
    for i, (doc, line) in enumerate(commands):
        argv = shlex.split(line)
        if "--output" in argv:
            argv[argv.index("--output") + 1] = str(tmp_path / f"out{i}")
        rc, out = lcb(ROOT, *argv, home=tmp_path / "home", cwd=ROOT)
        assert rc == 0 and out.get("ok") is True, (doc.relative_to(ROOT).as_posix(), line, out)


def _cell(row: str, index: int) -> str:
    return row.split("|")[index + 1].strip()


def test_adapter_docs_state_the_honest_host_matrix() -> None:
    oc = (ROOT / "adapters" / "opencode" / "README.md").read_text(encoding="utf-8")
    assert "2.4.3" in oc and "scripts/lib/opencode.py" in oc and "1.19.3" in oc and "unverified" in oc.lower()
    gem = (ROOT / "adapters" / "gemini" / "README.md").read_text(encoding="utf-8")
    assert "AfterAgent" in gem and "BeforeTool" in gem and "unverified" in gem.lower()
    zc = (ROOT / "adapters" / "zcode" / "README.md").read_text(encoding="utf-8")
    assert "unverified" in zc.lower()
    ag = (ROOT / "adapters" / "antigravity" / "README.md").read_text(encoding="utf-8")
    assert "LCB_ROOT" in ag and "hook-pretool" in ag and "hook-stop" in ag
    index = (ROOT / "adapters" / "README.md").read_text(encoding="utf-8")
    for name in ("opencode", "gemini", "zcode"):
        bullet = next(ln for ln in index.splitlines() if ln.startswith(f"- `{name}`"))
        assert "unverified" in bullet.lower(), bullet
    wanted = ("opencode", "gemini", "zcode", "codex", "agy", "claude")
    status = {}
    for ln in (ROOT / "SUPPORT.md").read_text("utf-8").splitlines():
        cells = ln.split("|")
        if ln.startswith("| `") and len(cells) > 6 and cells[1].split()[0].strip("`") in wanted:
            status[cells[1].split()[0].strip("`")] = _cell(ln, 4).upper()
    assert set(status) == set(wanted), status
    for name in ("opencode", "gemini", "zcode", "codex"):
        assert "UNVERIFIED" in status[name], (name, status[name])
    for name in ("agy", "claude"):
        assert "PROBED" in status[name] and "UNVERIFIED" not in status[name], (name, status[name])


# --- 3. Skill name, description length and workflow-leak rules -----------------------------------------------


def test_skill_names_follow_the_agent_skills_kebab_rule(tmp_path: Path) -> None:
    repo = _validated_copy(tmp_path)
    for name in ("-a", "a-", "a--b"):
        write(repo, f"skills/{name}/SKILL.md", f"---\nname: {name}\ndescription: Use when testing names. Do NOT "
              "use for edits.\n---\n\n# Name\n\nText.\n")
    rc, out = lcb(repo, *VALIDATE, home=tmp_path / "home")
    assert rc == 3 and out["ok"] is False, out
    for name in ("-a", "a-", "a--b"):
        assert "invalid_skill_dir_name" in _codes_for(out, f"skills/{name}"), (name, out["errors"])
        assert "skill_name_mismatch" in _codes_for(out, f"skills/{name}/SKILL.md"), (name, out["errors"])


def test_valid_kebab_skill_name_raises_no_name_error(tmp_path: Path) -> None:
    """Positive regression control."""
    repo = _validated_copy(tmp_path)
    write(repo, "skills/lcb-extra-ok2/SKILL.md", "---\nname: lcb-extra-ok2\ndescription: Use when testing names. "
          "Do NOT use for edits.\n---\n\n# Name\n\nText.\n")
    _, out = lcb(repo, *VALIDATE, home=tmp_path / "home")
    codes = _codes_for(out, "skills/lcb-extra-ok2")
    assert not codes & {"invalid_skill_dir_name", "skill_name_mismatch"}, out["errors"]


def test_description_strict_limit_is_245_characters(tmp_path: Path) -> None:
    repo = _validated_copy(tmp_path)
    stem = "Use when auditing coupled state transitions across several files. Do NOT use for single-file edits "
    _set_description(repo, "lcb-state-audit", _exact_len(stem, 245))
    rc, ok = lcb(repo, *VALIDATE, home=tmp_path / "home")
    assert rc == 0 and ok["errors"] == [] and ok["warnings"] == [], ok

    _set_description(repo, "lcb-state-audit", _exact_len(stem, 246))
    rc, strict = lcb(repo, *VALIDATE, home=tmp_path / "home")
    assert rc == 3 and _codes_for(strict, "skills/lcb-state-audit") == {"description_exceeds_strict_limit"}, strict
    rc, loose = lcb(repo, "validate", "--require-skills", home=tmp_path / "home")
    assert rc == 0, loose
    assert "description_exceeds_strict_limit" in _codes_for(loose, "skills/lcb-state-audit", "warnings"), loose


def test_trigger_only_after_running_phrase_is_not_a_workflow_leak(tmp_path: Path) -> None:
    repo = _validated_copy(tmp_path)
    _set_description(repo, "lcb-state-audit", TRIGGER_ONLY)
    rc, out = lcb(repo, *VALIDATE, home=tmp_path / "home")
    assert "description_workflow_leak" not in _codes_for(out, "skills/lcb-state-audit"), out["errors"]
    assert rc == 0 and out["ok"] is True, out


@pytest.mark.parametrize(
    "description",
    [
        "Use when editing a hotspot. After running triage, write the scope file. Do NOT use for docs.",
        "Use when editing a hotspot. Run triage, then edit the module. Do NOT use for docs.",
        "Use when editing a hotspot. Step 2 is the verify call. Do NOT use for docs.",
    ],
)
def test_genuine_workflow_leaks_are_still_refused(tmp_path: Path, description: str) -> None:
    repo = _validated_copy(tmp_path)
    _set_description(repo, "lcb-state-audit", description)
    rc, out = lcb(repo, *VALIDATE, home=tmp_path / "home")
    assert rc == 3 and "description_workflow_leak" in _codes_for(out, "skills/lcb-state-audit"), out


# --- 4. pack.py split -------------------------------------------------------------------------------------------


def test_skill_rules_live_in_a_flat_pack_validate_module(tmp_path: Path) -> None:
    module = ROOT / "scripts" / "lib" / "pack_validate.py"
    assert module.is_file(), "scripts/lib/pack_validate.py is missing"
    assert len((ROOT / "scripts" / "lib" / "pack.py").read_text("utf-8").splitlines()) < 1957
    assert len((ROOT / "scripts" / "lib" / "guard.py").read_text("utf-8").splitlines()) <= 2433
    assert not (ROOT / "scripts" / "lib" / "pack_validate").exists(), "no nested subpackage"
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); from lib import pack, pack_validate as v\n"
        "assert v.DESC_STRICT_LEN == 245, v.DESC_STRICT_LEN\n"
        "bad = [n for n in ('-a', 'a-', 'a--b', 'A', 'a_b') if v.KEBAB_RE.fullmatch(n)]\n"
        "good = [n for n in ('a', 'a1', 'lcb-state-audit', '0-9') if not v.KEBAB_RE.fullmatch(n)]\n"
        "assert not bad and not good, (bad, good)\n"
        "assert callable(pack._parse_frontmatter) and callable(pack.validate_repository)\n"
    )
    proc = subprocess.run([PY, "-c", probe, str(ROOT / "scripts")], env=clean_env(tmp_path / "home"),
                          capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    rc, out = lcb(ROOT, *VALIDATE, home=tmp_path / "home", cwd=ROOT)
    assert rc == 0 and out["errors"] == [] and out["warnings"] == [], out
    assert LCB.is_file()


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert collected(Path(__file__), tmp_path / "home") == 23
