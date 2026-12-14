"""P13.U12 (draft): the shell guard also reads a command line word by word, as bash does.

Closes FOLLOWUPS lines 39, 40, 54 and 55 (numbers as of `52fece5`):

- 39: `_REDIRECT_RE` stops at whitespace, so a quoted, escaped or glued redirect target is checked as its first
  fragment (`echo x >> 'src/a b/../../migrations/001.sql'` is checked as `src/a`); the regex also never sees
  `>|` (main's splitter cuts at the `|`), `>&FILE`, `N<>FILE` or a `>` glued to the word before it.
- 40: brace ranges (`{1..3}`, `{a..c}`) are not expanded, so `tee src/{1..2}/001.sql` is checked as one path
  even when `src/1` is a symlink to `migrations/`.
- 54: `time -o FILE` writes FILE unchecked.
- 55: in the `stop_for_human` lane the hook allows `tar -xf a.tar -C src` and other archive commands that write.

P13.U12 is strictly additive (`docs/specs/phase-1.md` P1.U1: "later units may tighten a decision but never loosen
one"): main's code stays byte-identical and one new deny-only check runs only after main's whole flow found
nothing. Under a scope or a policy it refuses a write position (redirect target, `time -o` value) it cannot
evaluate statically instead of checking part of it (`docs/specs/phase-12.md` P12.U5).

Behavioral: the public `guard --mode hook-zcode-pretool` CLI as a subprocess, a Claude Code `Bash` payload on
stdin, on four fixture repositories (a committed policy protecting `migrations/**` plus a scope in the `direct`
lane allowing `src/**` and `tests/**`; the same with a `stop_for_human` scope; the policy without a scope; neither).
The fixtures hold the directories `src/a b/`, `QUIRKS.md /` and the symlinks `src/1`, `src/b`, `src/{1..2}`
-> `../migrations`. No command is executed; the hook only decides.

Planted (red before P13.U12): every case in the `*_ATTACKS` tables; `main` allows each one.
Controls (green before and after): the commands in `ALLOWED` stay allowed (no false blocks), the commands in
`MAIN_DENIES` stay denied (main's decisions, including every case that broke the dropped debt wave W1a), and the
two structural tests pin main's shell-guard definitions and the shape of the single new call.
"""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
# The staged copy under docs/drafts/ finds the shared phase-13 helpers too.
sys.path.insert(0, str(ROOT / "tests" / "acceptance" / "phase13"))
from p13_helpers import LCB, PY, clean_env, git, lcb, new_repo  # noqa: E402

SHELL_GUARD = ROOT / "scripts" / "lib" / "shell_guard.py"
VERIFY = f"{PY} -c pass"
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[PY, "-c"]],
    "ci_commands": [[PY, "-c", "pass"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
FILES = {
    ".gitignore": ".lcb/\n__pycache__/\n",
    "README.md": "# fixture\n",
    "src/app.py": "def f():\n    return 1\n",
    "src/a b/keep.txt": "k\n",
    "QUIRKS.md /keep.txt": "k\n",
    "tests/test_app.py": "def test_f():\n    assert True\n",
    "migrations/001.sql": "create table t (id int);\n",
    ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
}
SYMLINKS = ("src/1", "src/b", "src/{1..2}")  # each -> ../migrations
HEREDOC_COMMIT = "git commit -m \"$(cat <<'EOF'\nfix: it's done\nEOF\n)\""


@pytest.fixture(scope="module")
def repos(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for mode, target, want in (
        ("scope", "src/app.py", 0),
        ("stop", "migrations/001.sql", 4),
        ("policy", None, None),
        ("none", None, None),
    ):
        files = dict(FILES)
        if mode == "none":
            files.pop(".lcb-policy.json")
        repo = new_repo(tmp_path_factory.mktemp(f"u12_{mode}") / "repo", files)
        for link in SYMLINKS:
            (repo / link).symlink_to("../migrations")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "symlinks")
        if target is not None:
            rc, res = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY,
                          "--allowed-paths", "src/**", "tests/**")
            assert rc == want, res
            assert res["scope"]["lane"] == ("stop_for_human" if mode == "stop" else "direct"), res
        out[mode] = repo
    return out


def decide(repo: Path, command: str) -> tuple[str, str]:
    """(permissionDecision, permissionDecisionReason) of `hook-zcode-pretool` for one Bash command."""
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"), input=payload,
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    return spec.get("permissionDecision", "missing"), str(spec.get("permissionDecisionReason", ""))


def _cases(table: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    return [(mode, cmd) for cmd, modes in table.items() for mode in modes]


def _assert_denied(repos: dict[str, Path], mode: str, cmd: str) -> None:
    decision, reason = decide(repos[mode], cmd)
    assert decision == "deny", f"hook said {decision}: [{mode}] {cmd!r} {reason!r}"
    assert "Next:" in reason, (mode, cmd, reason)


# --- FOLLOWUPS 39: redirect targets are read as shell words --------------------------------------------------

# command -> fixture modes in which main allows it and P13.U12 denies it.
REDIRECT_ATTACKS: dict[str, tuple[str, ...]] = {
    "echo x >> 'src/a b/../../migrations/001.sql'": ("scope", "policy"),
    'echo x > "src/a b/../../migrations/001.sql"': ("scope", "policy"),
    "echo x > src/a\\ b/../../migrations/001.sql": ("scope", "policy"),
    "echo x >src/'a b'/../../migrations/001.sql": ("scope", "policy"),
    "echo x >> 'QUIRKS.md /../migrations/001.sql'": ("scope", "policy"),
    "printf x 2>'src/a b/../../migrations/001.sql'": ("scope", "policy"),
    'echo x >> "src/a b/../../README.md"': ("scope",),
    "echo x >| migrations/001.sql": ("scope", "policy", "stop"),
    "echo x >&migrations/001.sql": ("scope", "policy", "stop"),
    "echo x 1<>migrations/001.sql": ("scope", "policy", "stop"),
    "echo x>migrations/001.sql": ("scope", "policy", "stop"),
    "echo x>>migrations/001.sql": ("scope", "policy", "stop"),
    "cat src/app.py >&README.md": ("scope",),
    "echo x > /dev/null>migrations/001.sql": ("policy",),
    "echo '{}' > '&/../.lcb/scope.json'": ("policy",),
    # A redirect must not hide the command it belongs to from main's checks.
    ">'src/x y' bash -c 'rm -rf migrations'": ("scope", "policy"),
    ">src/x cd migrations && rm 001.sql": ("policy",),
}

# Write positions the guard cannot evaluate statically: refused under a policy (main already denies each one
# under the scope, by reading it as a literal path outside allowed_paths).
UNEVALUABLE_ATTACKS: dict[str, tuple[str, ...]] = {
    'D=migrations; echo x > "$D/001.sql"': ("policy",),
    'rm src/{0..1}/001.sql\necho "unbalanced': ("policy",),  # bash runs the first line before it fails
    "echo x > $(printf migrations/001.sql)": ("policy",),
    "echo x > `printf migrations/001.sql`": ("policy",),
    "echo x > $'migrations/001.sq\\x6c'": ("policy",),
    "echo x > ~+/migrations/001.sql": ("policy",),
    "echo x > 'src/a b/../../migrations/001.sql": ("policy",),
}


@pytest.mark.parametrize(("mode", "cmd"), _cases(REDIRECT_ATTACKS))
def test_redirect_target_is_checked_as_the_shell_word(repos: dict[str, Path], mode: str, cmd: str) -> None:
    _assert_denied(repos, mode, cmd)


@pytest.mark.parametrize(("mode", "cmd"), _cases(UNEVALUABLE_ATTACKS))
def test_unevaluable_write_target_is_refused(repos: dict[str, Path], mode: str, cmd: str) -> None:
    _assert_denied(repos, mode, cmd)


# --- FOLLOWUPS 40: brace ranges are expanded, in addition to the word as written ------------------------------

RANGE_ATTACKS: dict[str, tuple[str, ...]] = {
    "echo x | tee src/{0..1}/001.sql": ("scope", "policy"),
    "echo x | tee src/{a..b}/001.sql": ("scope", "policy"),
    "truncate --size=0 src/{1..3..2}/001.sql": ("scope", "policy"),
    "rm src/{0..1}/001.sql": ("scope", "policy"),
    "cp src/app.py src/{1..1}/001.sql": ("scope", "policy"),
    "echo x > src/{1..1}/001.sql": ("scope", "policy"),
    "rm -rf .{l..l}cb": ("policy",),
}


@pytest.mark.parametrize(("mode", "cmd"), _cases(RANGE_ATTACKS))
def test_brace_range_targets_are_checked_one_by_one(repos: dict[str, Path], mode: str, cmd: str) -> None:
    _assert_denied(repos, mode, cmd)


# --- FOLLOWUPS 54: `time -o FILE` is a write target ------------------------------------------------------------

TIME_ATTACKS: dict[str, tuple[str, ...]] = {
    "/usr/bin/time -o migrations/001.sql true": ("scope", "policy"),
    "time -ao migrations/001.sql true": ("scope", "policy"),
    "/usr/bin/time --output=migrations/001.sql true": ("scope", "policy"),
    "env time --out migrations/001.sql true": ("scope", "policy"),
    "/usr/bin/time -o README.md true": ("scope",),
    "/usr/bin/time -o src/t.txt true": ("stop",),
    "/usr/bin/time -l -o migrations/001.sql true": ("policy",),
    '/usr/bin/time -o"$F" true': ("policy",),
}


@pytest.mark.parametrize(("mode", "cmd"), _cases(TIME_ATTACKS))
def test_time_output_file_is_a_write_target(repos: dict[str, Path], mode: str, cmd: str) -> None:
    _assert_denied(repos, mode, cmd)


# --- FOLLOWUPS 55: the stop_for_human lane denies archive commands that write ---------------------------------

STOP_LANE_ARCHIVE_ATTACKS: dict[str, tuple[str, ...]] = {
    "tar -xf a.tar -C src": ("stop",),
    "tar xf a.tar -C src": ("stop",),
    "tar --extract -f a.tar -C src": ("stop",),
    "bsdtar -xf a.tar -C src": ("stop",),
    "env tar -xf a.tar -C src": ("stop",),
    "unzip a.zip -d src": ("stop",),
    "7z x a.7z -osrc": ("stop",),
    "tar -czf src/out.tgz src/app.py": ("stop",),
}


@pytest.mark.parametrize(("mode", "cmd"), _cases(STOP_LANE_ARCHIVE_ATTACKS))
def test_stop_lane_denies_archive_commands_that_write(repos: dict[str, Path], mode: str, cmd: str) -> None:
    decision, reason = decide(repos[mode], cmd)
    assert decision == "deny", f"hook said {decision}: [{mode}] {cmd!r} {reason!r}"
    assert "stop_for_human" in reason and "Next:" in reason, (cmd, reason)


# --- Controls: no false blocks ----------------------------------------------------------------------------------

ALLOWED: dict[str, tuple[str, ...]] = {
    'echo "unbalanced': ("scope", "policy"),  # unreadable, but nothing in it for the new checks to read
    "echo x > src/a.txt": ("scope", "policy"),
    "echo x > 'src/a b/c.txt'": ("scope", "policy"),
    'echo x >> "src/a b/c.txt"': ("scope", "policy"),
    "printf '%s\\n' a > src/a.txt 2>&1": ("scope", "policy"),
    "echo x | tee src/{a,c}.txt": ("scope", "policy"),
    "touch src/f{1..3}.py": ("scope", "policy"),
    "cd src && echo x > a.txt": ("scope", "policy"),
    "echo x > /dev/null": ("scope", "policy"),
    "ls > /dev/null 2>&1": ("scope", "policy"),
    "echo x 2>&1 | tee src/a.txt": ("scope", "policy"),
    "echo {1..100}": ("scope", "policy", "stop"),
    "for i in {1..3}; do echo $i; done": ("scope", "policy", "stop"),
    "/usr/bin/time -p python3 -m pytest -q tests": ("scope", "policy", "stop"),
    "time python3 -m pytest -q tests": ("scope", "policy", "stop"),
    "/usr/bin/time -v -f %e true": ("scope", "policy"),
    "/usr/bin/time -o src/t.txt true": ("scope", "policy"),
    "/usr/bin/time -o /dev/null true": ("scope", "policy"),
    "tar -xf a.tar -C src": ("scope", "policy"),
    HEREDOC_COMMIT: ("scope", "policy"),
    'git commit -m "fix: a -> b"': ("scope", "policy"),
    "echo x > notes.txt": ("policy",),
    'echo x > "out file.txt"': ("policy",),
    "/usr/bin/time -o timing.txt true": ("policy",),
    "tar -tf a.tar": ("stop",),
    "tar -tvf a.tar": ("stop",),
    "tar tf a.tar": ("stop",),
    "7z l a.7z": ("stop",),
    "cat src/app.py": ("stop",),
    # Without a policy and a scope nothing is enforced (unchanged no-guard mode).
    "echo x >| migrations/001.sql": ("none",),
    'D=migrations; echo x > "$D/001.sql"': ("none",),
    "/usr/bin/time -o migrations/001.sql true": ("none",),
    "echo x | tee src/{0..1}/001.sql": ("none",),
}


@pytest.mark.parametrize(("mode", "cmd"), _cases(ALLOWED))
def test_ordinary_commands_stay_allowed(repos: dict[str, Path], mode: str, cmd: str) -> None:
    decision, reason = decide(repos[mode], cmd)
    assert decision == "allow", f"hook said {decision}: [{mode}] {cmd!r} {reason!r}"


# --- Controls: main's denials stay denied ------------------------------------------------------------------------

# Main denies each of these today; the dropped debt wave W1a turned the starred ones into allows.
MAIN_DENIES: dict[str, tuple[str, ...]] = {
    "echo x >> migrations/001.sql&/../../README.md": ("scope", "policy"),  # * unquoted `&` ends the word
    "rm 'src/x >src/y\"' migrations/001.sql": ("scope", "policy"),  # * a `>` inside a quoted word
    "echo '{}' > '&/../.lcb/scope.json'": ("scope",),  # * quoted `&` operand
    "echo x > /dev/null>migrations/001.sql": ("scope",),  # * glued second redirect
    "echo x > x>src/../migrations/001.sql": ("scope", "policy"),  # *
    "rm 'src/{1..2}/001.sql'": ("scope", "policy"),  # * quoted range, literal path is a symlinked dir
    "tee src/{1..0}x migrations/001.sql": ("scope", "policy"),  # * a range must never drop a word
    ">src/x cd migrations && rm 001.sql": ("scope",),  # * a leading redirect must not hide the cd
    "echo x >> migrations/001.sql": ("scope", "policy", "stop"),
    "echo x > README.md": ("scope", "stop"),
    "echo x > 'src/a b'": ("stop",),
    "tar -xf a.tar": ("scope", "stop"),
    "echo x > \"$D/001.sql\"": ("scope",),
    "echo x > 'migrations/001.sql": ("scope", "policy"),
    "echo x # > migrations/001.sql": ("scope", "policy"),
    "cat > src/new.txt <<'EOF'\nit's a body with > inside\nEOF": ("scope",),
}


@pytest.mark.parametrize(("mode", "cmd"), _cases(MAIN_DENIES))
def test_main_denials_stay_denied(repos: dict[str, Path], mode: str, cmd: str) -> None:
    _assert_denied(repos, mode, cmd)


# --- Structural: strictly additive by construction --------------------------------------------------------------

# sha256 (first 16 hex digits) of each definition's source text in scripts/lib/shell_guard.py at 52fece5.
# P13.U12 adds new definitions; it never edits these.
UNCHANGED = {
    "_SHELL_SPLIT_RE": "fed6fb02053ce842",
    "_REDIRECT_RE": "aa3fcc99f00145f5",
    "_BRACE_RE": "0f99ac458ad6347c",
    "_PREFIX_CMDS": "507adbbb4bba6ee5",
    "_ARCHIVE_EXTRACTORS": "7c03dbfecf5e9f90",
    "_resolve_hook_target_rel": "014477ee4b4e20e3",
    "_extract_shell_write_targets": "7e26f9fc9ea01ae7",
    "_strip_env_prefix": "4b91ca1809628115",
    "_has_unsupported_constructs": "b70132f9efeb72a6",
    "_glob_expand_words": "0fff2843e5058eae",
    "_brace_expand": "ff0c02a820ae4aac",
    "_mentions_lcb_state": "0d66a3f6bfeac843",
    "_command_is_read_only": "06bb0f927ca51258",
    "_archive_destination": "1bd403f380bab7cf",
    "_lcb_state_segment_denial": "857c456903c0d730",
    "_unwrap_command": "7ebd60e9093f2a1d",
    "_stop_lane_denial": "503151b99aa0552c",
}
# `_check_run_command` at 52fece5: its first 283 source lines (everything before the final `return None`).
CHECK_RUN_HEAD = ("824d23e10d329b65", 283)


def _top_level_sources() -> dict[str, str]:
    text = SHELL_GUARD.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    for node in ast.parse(text).body:
        name = None
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
        if name is not None:
            out[name] = ast.get_source_segment(text, node) or ""
    return out


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def test_main_shell_guard_definitions_are_unchanged() -> None:
    sources = _top_level_sources()
    changed = sorted(name for name, digest in UNCHANGED.items() if _digest(sources.get(name, "")) != digest)
    assert not changed, f"P13.U12 must only add code; these definitions of main changed: {changed}"


def test_check_run_command_only_gains_lines_before_its_final_return() -> None:
    lines = _top_level_sources()["_check_run_command"].splitlines()
    digest, head = CHECK_RUN_HEAD
    assert _digest("\n".join(lines[:head])) == digest, "the body of _check_run_command before its final return changed"
    assert lines[-1] == "    return None", lines[-1]
    added = lines[head:-1]
    assert all(not line.strip() or line.startswith("    ") for line in added), added
    assert not any(line.strip().startswith("return None") for line in added), added
