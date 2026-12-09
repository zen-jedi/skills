"""P11.U2: literal `[id]` globs, polyglot `is_test_path`, single-package fan-in + `door_kind`, and `ground` gaps.

Closes FOLLOWUPS lines 204 (comma line lists in `ground --diff`), 221 (`[id]` globs), 222 (polyglot test
paths), 225 (TS `export * from`), 226 (`__init__.py` re-exports without `__all__`), 227 (reference-style
links and `foo(1).md`) and 228 (single-package fan-in). `door_kind` is the additive triage field from
`docs/drafts/phase-11-outline.md` (P11.U2 item 2).

Planted negative controls: a literal pattern naming a sibling file still leaves the edited file
`out_of_scope`; a bracket-glob target naming a missing file stays exit 2 `missing_target`; a real
non-test file under a `test` directory that is not a test root (`src/commands/test/run.ts`) still burns
the non-test cap; four sibling importers, or six importers that are all tests, do not raise the seam; a
broken reference-style link, an out-of-range comma line list and a 2-hop `export *` chain still fail;
a symbol that really disappeared behind a barrel is still reported removed.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from p11_helpers import PY, ROOT, clean_env, collected, commit, lcb, new_repo, write
from referencing import Registry, Resource

VERIFY = f"{PY} -c pass"
BRACKET_PAGE = "app/users/[id]/page.tsx"
SLUG_PAGE = "app/blog/[...slug]/page.tsx"
EMPTY_CLASS = "src/a[]b.ts"


def _home(tmp_path: Path) -> Path:
    return tmp_path / "home"


def _next_app(tmp_path: Path) -> Path:
    return new_repo(
        tmp_path / "repo",
        {
            BRACKET_PAGE: "export default function Page() { return 1 }\n",
            "app/users/i/page.tsx": "export default function I() { return 1 }\n",
            "app/users/sibling.tsx": "export const s = 1\n",
            SLUG_PAGE: "export default function Blog() { return 1 }\n",
            EMPTY_CLASS: "export const ab = 1\n",
            "src/a.py": "x = 1\n",
        },
    )


def _validator(name: str) -> jsonschema.Draft202012Validator:
    """Offline validator: every `$ref` resolves from `schemas/`, never over the network."""
    resources = []
    for path in (ROOT / "schemas").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        resources += [(data["$id"], Resource.from_contents(data)), (path.name, Resource.from_contents(data))]
    schema = json.loads((ROOT / "schemas" / name).read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema, registry=Registry().with_resources(resources))


def _violations(out: dict) -> list[tuple[str, str | None]]:
    return [(v["code"], v.get("path")) for v in out.get("violations", [])]


# --- Part A: literal-safe globs (FOLLOWUPS 221) --------------------------------------------------------


@pytest.mark.parametrize(
    "pattern",
    [BRACKET_PAGE, "app/users/[id]/**", "app/**", "app/users/[[]id]/page.tsx"],
    ids=["literal_file", "literal_dir_glob", "control_double_star", "control_escaped_class"],
)
def test_bracket_literal_allowed_paths_admit_the_edit(tmp_path: Path, pattern: str) -> None:
    repo = _next_app(tmp_path)
    lcb(repo, "triage", "--targets", "src/a.py", "--allowed-paths", pattern, "--verification-cmd", VERIFY,
        rc=0, home=_home(tmp_path))
    write(repo, BRACKET_PAGE, "export default function Page() { return 2 }\n")
    _rc, out = lcb(repo, "guard", "--mode", "cli", home=_home(tmp_path))
    assert ("out_of_scope", BRACKET_PAGE) not in _violations(out), out
    assert out["nontest_files"] == [BRACKET_PAGE], out


def test_planted_literal_sibling_pattern_does_not_widen_scope(tmp_path: Path) -> None:
    repo = _next_app(tmp_path)
    lcb(repo, "triage", "--targets", "src/a.py", "--allowed-paths", "app/users/[id]/other.tsx",
        "--verification-cmd", VERIFY, rc=0, home=_home(tmp_path))
    write(repo, BRACKET_PAGE, "export default function Page() { return 2 }\n")
    _rc, out = lcb(repo, "guard", "--mode", "cli", home=_home(tmp_path))
    assert ("out_of_scope", BRACKET_PAGE) in _violations(out), out


@pytest.mark.parametrize("target", [BRACKET_PAGE, SLUG_PAGE, EMPTY_CLASS])
def test_triage_targets_accept_bracket_literal_paths(tmp_path: Path, target: str) -> None:
    repo = _next_app(tmp_path)
    _rc, out = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY, "--dry-run", rc=0,
                   home=_home(tmp_path))
    assert out["targets"] == [target], out
    assert target in out["scope"]["allowed_paths"], out["scope"]


def test_planted_missing_bracket_target_stays_missing_target(tmp_path: Path) -> None:
    repo = _next_app(tmp_path)
    _rc, out = lcb(repo, "triage", "--targets", "app/users/[id]/missing.tsx", "--verification-cmd", VERIFY,
                   "--dry-run", rc=2, home=_home(tmp_path))
    assert out["code"] == "missing_target", out


def _zcode_write(repo: Path, rel: str, home: Path) -> str:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
    _rc, out = lcb(repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload, home=home)
    return out.get("hookSpecificOutput", {}).get("permissionDecision", "missing")


def _policy_repo(tmp_path: Path, protected: list[str]) -> Path:
    repo = _next_app(tmp_path)
    policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [], "locked_tests": [],
              "protected_paths": protected, "approvers": []}
    write(repo, ".lcb-policy.json", json.dumps(policy) + "\n")
    commit(repo, "policy")
    return repo


def test_protected_bracket_literal_is_denied_and_class_semantics_kept(tmp_path: Path) -> None:
    repo = _policy_repo(tmp_path, [BRACKET_PAGE])
    assert _zcode_write(repo, BRACKET_PAGE, _home(tmp_path)) == "deny"
    # The pattern still means what it meant before: one character of the class `[id]`.
    assert _zcode_write(repo, "app/users/i/page.tsx", _home(tmp_path)) == "deny"
    # Control: an unrelated file stays writable.
    assert _zcode_write(repo, "app/users/sibling.tsx", _home(tmp_path)) != "deny"


def test_empty_bracket_pattern_no_longer_crashes_every_hook(tmp_path: Path) -> None:
    repo = _policy_repo(tmp_path, [EMPTY_CLASS])
    assert _zcode_write(repo, EMPTY_CLASS, _home(tmp_path)) == "deny"
    assert _zcode_write(repo, "src/a.py", _home(tmp_path)) != "deny"
    rc, out = lcb(repo, "sandbox-profile", "--harness", "claude", home=_home(tmp_path))
    assert rc == 0 and out["ok"] is True, out


def test_sandbox_profile_reports_bracket_literal_as_unexpanded(tmp_path: Path) -> None:
    repo = _policy_repo(tmp_path, [BRACKET_PAGE])
    rc, out = lcb(repo, "sandbox-profile", "--harness", "claude", home=_home(tmp_path))
    assert rc == 0, out
    warning = next(w for w in out["warnings"] if w["pattern"] == BRACKET_PAGE)
    assert warning["code"] == "glob_not_enforced_by_sandbox", warning
    # Matched by the hooks, but a path with `[` gets no exact Claude Code rule.
    assert BRACKET_PAGE in warning["unexpanded"] and BRACKET_PAGE not in warning["expanded"], warning


# --- Part B: polyglot is_test_path (FOLLOWUPS 222) -----------------------------------------------------


@pytest.mark.parametrize(
    ("relpath", "expected"),
    [
        ("test/helper.js", True),
        ("spec/models/user_spec.rb", True),
        ("src/test/java/com/acme/FooTest.java", True),
        ("services/api/src/test/kotlin/ApiTest.kt", True),
        ("src/__mocks__/api.ts", True),
        ("src/a.type-test.ts", True),
        ("src/commands/test/run.ts", False),
        ("src/spec_parser.py", False),
        ("docs/test-plan.md", False),
        ("tests/unit/test_git_ops.py", True),
        ("src/app.py", False),
    ],
)
def test_is_test_path_polyglot_layouts(tmp_path: Path, relpath: str, expected: bool) -> None:
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); from lib.git_ops import is_test_path; "
        "print(is_test_path(sys.argv[2]))"
    )
    proc = subprocess.run(
        [PY, "-c", probe, str(ROOT / "scripts"), relpath],
        env=clean_env(_home(tmp_path)), capture_output=True, text=True, check=True,
    )
    assert proc.stdout.strip() == str(expected), (relpath, proc.stdout, proc.stderr)


POLYGLOT_TESTS = {
    "test/helper.js": "module.exports = 1\n",
    "spec/user_spec.rb": "describe 'x' do end\n",
    "src/test/java/FooTest.java": "class FooTest {}\n",
    "src/__mocks__/api.ts": "export const api = 1\n",
    "src/a.type-test.ts": "export {}\n",
}


def test_polyglot_test_files_do_not_burn_the_nontest_cap(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo", {"src/a.py": "x = 1\n"})
    lcb(repo, "triage", "--targets", "src/a.py", "--allowed-paths", "**", "--max-nontest-files", "1",
        "--verification-cmd", VERIFY, rc=0, home=_home(tmp_path))
    write(repo, "src/a.py", "x = 2\n")
    for rel, text in POLYGLOT_TESTS.items():
        write(repo, rel, text)
    _rc, out = lcb(repo, "guard", "--mode", "cli", home=_home(tmp_path))
    assert "nontest_file_cap_exceeded" not in [code for code, _ in _violations(out)], out
    assert out["nontest_files"] == ["src/a.py"], out
    assert sorted(out["test_files"]) == sorted(POLYGLOT_TESTS), out
    assert out["test_count"] == len(POLYGLOT_TESTS) == 5, out


def test_planted_source_under_nested_test_dir_still_burns_the_cap(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo", {"src/a.py": "x = 1\n", "src/commands/test/run.ts": "export {}\n"})
    lcb(repo, "triage", "--targets", "src/a.py", "--allowed-paths", "**", "--max-nontest-files", "1",
        "--verification-cmd", VERIFY, rc=0, home=_home(tmp_path))
    write(repo, "src/a.py", "x = 2\n")
    write(repo, "src/commands/test/run.ts", "export const changed = 1\n")
    _rc, out = lcb(repo, "guard", "--mode", "cli", home=_home(tmp_path))
    assert ("nontest_file_cap_exceeded", None) in _violations(out), out
    assert out["nontest_count"] == 2, out


# --- Part C: single-package fan-in and door_kind (FOLLOWUPS 228) ---------------------------------------


def _fan_in_repo(tmp_path: Path, lang: str, importers: int, *, as_tests: bool = False) -> tuple[Path, str]:
    files: dict[str, str] = {}
    if lang == "py":
        files["pyproject.toml"] = '[project]\nname = "app"\nversion = "0.1"\n'
        files["app/__init__.py"] = ""
        files["app/core.py"] = "def helper():\n    return 1\n"
        for i in range(importers):
            rel = f"tests/test_m{i}.py" if as_tests else f"app/m{i}.py"
            files[rel] = f"from app.core import helper\n\n\ndef f{i}():\n    return helper()\n"
        target = "app/core.py"
    else:
        files["package.json"] = json.dumps({"name": "app", "version": "0.1.0"}) + "\n"
        files["src/core.ts"] = "export function helper(): number { return 1 }\n"
        for i in range(importers):
            rel = f"src/m{i}.test.ts" if as_tests else f"src/m{i}.ts"
            files[rel] = f"import {{ helper }} from './core'\nexport const f{i} = () => helper()\n"
        target = "src/core.ts"
    return new_repo(tmp_path / f"fan-{lang}-{importers}", files), target


@pytest.mark.parametrize("lang", ["py", "ts"])
def test_single_package_internal_fan_in_raises_seam_and_one_way_door(tmp_path: Path, lang: str) -> None:
    repo, target = _fan_in_repo(tmp_path, lang, 6)
    _rc, out = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY, "--dry-run", rc=4,
                   home=_home(tmp_path))
    assert out["packages"] == ["."], out
    assert "public_api_or_migration_seam" in out["stop_criteria_triggered"], out
    assert out["lane"] == "stop_for_human" and out["door_kind"] == "one_way", out
    fan_in = out["entrypoint_fan_in"]
    assert fan_in["max_external_packages"] == 0 and fan_in["max_internal_importers"] == 6, fan_in
    assert fan_in["per_target"][target]["internal_importer_count"] == 6, fan_in
    joined = " ".join(out["next_steps"])
    assert joined.index("Expand") < joined.index("Migrate") < joined.index("Contract"), out["next_steps"]
    schema = json.loads((ROOT / "schemas" / "triage_result.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["door_kind"]["enum"] == ["two_way", "one_way"], schema["properties"].get("door_kind")
    _validator("triage_result.schema.json").validate(out)


def test_allow_public_api_lifts_the_stop_but_keeps_one_way_door(tmp_path: Path) -> None:
    repo, target = _fan_in_repo(tmp_path, "py", 6)
    _rc, out = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY, "--allow-public-api",
                   "--dry-run", rc=0, home=_home(tmp_path))
    assert "public_api_or_migration_seam" not in out["stop_criteria_triggered"], out
    assert out["door_kind"] == "one_way", out


@pytest.mark.parametrize(("importers", "as_tests"), [(4, False), (6, True)], ids=["below_threshold", "tests_only"])
def test_planted_low_or_test_only_fan_in_does_not_raise_the_seam(tmp_path: Path, importers: int, as_tests: bool) -> None:
    repo, target = _fan_in_repo(tmp_path, "py", importers, as_tests=as_tests)
    _rc, out = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY, "--dry-run", rc=0,
                   home=_home(tmp_path))
    assert "public_api_or_migration_seam" not in out["stop_criteria_triggered"], out


def test_door_kind_two_way_below_threshold_and_one_way_for_migrations(tmp_path: Path) -> None:
    repo, target = _fan_in_repo(tmp_path, "py", 4)
    _rc, out = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY, "--dry-run", rc=0,
                   home=_home(tmp_path))
    assert out["door_kind"] == "two_way" and out["entrypoint_fan_in"]["max_internal_importers"] == 4, out
    write(repo, "migrations/001_init.sql", "create table t (id int);\n")
    commit(repo, "migration")
    _rc, mig = lcb(repo, "triage", "--targets", "migrations/001_init.sql", "--verification-cmd", VERIFY,
                   "--dry-run", rc=4, home=_home(tmp_path))
    assert "public_api_or_migration_seam" in mig["stop_criteria_triggered"] and mig["door_kind"] == "one_way", mig


# --- Part D: ground re-exports, links and line lists (FOLLOWUPS 204, 225, 226, 227) --------------------


def _ground_repo(tmp_path: Path) -> Path:
    return new_repo(
        tmp_path / "ground",
        {
            "pkg/store.py": "class Foo:\n    pass\n",
            "pkg/__init__.py": "from os import path\nfrom .store import Foo\n",
            "src/store.ts": "export class Store {}\n",
            "src/index.ts": "export * from './store';\n",
            "src/top.ts": "export * from './index';\n",
            "src/a.ts": "export * from './b';\nexport const A = 1;\n",
            "src/b.ts": "export * from './a';\nexport const B = 1;\n",
            "src/lines.txt": "a\nb\nc\n",
            "docs/foo(1).md": "# One\n",
        },
    )


def _citations(repo: Path, home: Path, *cites: str) -> dict[str, dict]:
    _rc, out = lcb(repo, "ground", "--no-tsc", "--citations", *cites, home=home, timeout=60)
    return {c["target"]: c for c in out["citations"]}


def test_ground_resolves_one_hop_star_exports_and_init_reexports(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    good = ["pkg/__init__.py:Foo", "src/index.ts:Store", "src/a.ts:B", "src/b.ts:A"]
    rc, out = lcb(repo, "ground", "--no-tsc", "--citations", *good, home=_home(tmp_path), timeout=60)
    assert rc == 0 and out["ok"] is True, out
    assert all(c["exists"] for c in out["citations"]), out["citations"]


def test_planted_star_export_misses_still_fail(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    bad = ["src/top.ts:Store", "src/a.ts:Missing", "pkg/__init__.py:path", "src/index.ts:Nope"]
    rc, out = lcb(repo, "ground", "--no-tsc", "--citations", *bad, home=_home(tmp_path), timeout=60)
    assert rc == 3 and out["ok"] is False, out
    by_target = {c["target"]: c for c in out["citations"]}
    # `export *` is followed one hop only (cycle-safe); absolute imports in `__init__.py` are not re-exports.
    assert {t: c["reason"] for t, c in by_target.items()} == {t: "symbol_not_found" for t in bad}, by_target


def test_ground_comma_line_lists_are_line_citations(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    cites = _citations(repo, _home(tmp_path), "src/lines.txt:1,3", "src/lines.txt:1,2-3", "src/lines.txt:2-3")
    assert cites["src/lines.txt:1,3"]["exists"] is True, cites
    assert (cites["src/lines.txt:1,3"]["kind"], cites["src/lines.txt:1,3"]["line"],
            cites["src/lines.txt:1,3"]["end_line"]) == ("line_list", 1, 3), cites
    assert cites["src/lines.txt:1,2-3"]["exists"] is True, cites
    assert cites["src/lines.txt:2-3"]["kind"] == "line_range", cites  # control: ranges unchanged


def test_planted_out_of_range_line_list_still_fails(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    rc, out = lcb(repo, "ground", "--no-tsc", "--citations", "src/lines.txt:1,9", home=_home(tmp_path))
    assert rc == 3, out
    cite = out["citations"][0]
    assert cite["exists"] is False and cite["reason"].startswith("line_out_of_bounds"), cite


def test_ground_diff_accepts_comma_line_lists_in_changed_docs(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    write(repo, "docs/notes.md", "See `src/lines.txt:1,3` and `src/lines.txt:2`.\n")
    commit(repo, "doc with a line list")
    rc, out = lcb(repo, "ground", "--diff", "HEAD~1..HEAD", "--check-links", home=_home(tmp_path))
    stale = [m for m in out["diff_drift"]["stale_mentions"] if m.get("doc") == "docs/notes.md"]
    assert stale == [], out["diff_drift"]
    assert rc == 0, out


def _moved_symbol_diff(tmp_path: Path, lang: str, *, keep_name: bool) -> dict:
    name = "Store" if keep_name else "Renamed"
    if lang == "ts":
        repo = new_repo(tmp_path / "mv", {"src/index.ts": "export class Store {}\n"})
        write(repo, "src/store.ts", f"export class {name} {{}}\n")
        write(repo, "src/index.ts", "export * from './store';\n")
    else:
        repo = new_repo(tmp_path / "mv", {"pkg/__init__.py": "class Store:\n    pass\n"})
        write(repo, "pkg/store.py", f"class {name}:\n    pass\n")
        write(repo, "pkg/__init__.py", f"from .store import {name}\n")
    commit(repo, "move behind barrel")
    _rc, out = lcb(repo, "ground", "--diff", "HEAD~1..HEAD", home=tmp_path / "home")
    return out


@pytest.mark.parametrize("lang", ["ts", "py"])
def test_ground_diff_moving_a_symbol_behind_a_barrel_is_not_removal(tmp_path: Path, lang: str) -> None:
    out = _moved_symbol_diff(tmp_path, lang, keep_name=True)
    removed = [r["symbol"] for r in out["diff_drift"]["removed_or_renamed_symbols"]]
    assert "Store" not in removed, out["diff_drift"]


@pytest.mark.parametrize("lang", ["ts", "py"])
def test_planted_real_rename_behind_a_barrel_is_still_reported(tmp_path: Path, lang: str) -> None:
    out = _moved_symbol_diff(tmp_path, lang, keep_name=False)
    removed = [r["symbol"] for r in out["diff_drift"]["removed_or_renamed_symbols"]]
    assert "Store" in removed, out["diff_drift"]


def _links(repo: Path, home: Path, body: str) -> tuple[int, dict]:
    write(repo, "README.md", body)
    return lcb(repo, "ground", "--check-links", "--docs", "README.md", home=home)


def test_reference_links_and_balanced_parens_are_checked(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    body = (
        "See [one](docs/foo(1).md), [two][good], [Good][] and [three][GOOD].\n\n"
        "```\n[bad]: docs/ignored-in-fence.md\n```\n\n"
        "[good]: docs/foo(1).md\n"
    )
    rc, out = _links(repo, _home(tmp_path), body)
    assert rc == 0 and out["ok"] is True, out
    targets = sorted({item["target"] for item in out["links"]})
    assert targets == ["docs/foo(1).md"], out["links"]
    assert len(out["links"]) >= 2 and all(item["ok"] for item in out["links"]), out["links"]


def test_planted_broken_reference_link_fails_check_links(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    rc, out = _links(repo, _home(tmp_path), "See [g][ref].\n\n[ref]: docs/missing.md\n")
    assert rc == 3 and out["ok"] is False, out
    assert any(item["target"] == "docs/missing.md" and item["reason"] == "missing_target" for item in out["links"]), out


def test_control_dead_inline_link_still_fails_check_links(tmp_path: Path) -> None:
    repo = _ground_repo(tmp_path)
    rc, out = _links(repo, _home(tmp_path), "See [x](does-not-exist-p11u2.md).\n")
    assert rc == 3, out
    assert any(i["target"] == "does-not-exist-p11u2.md" and i["reason"] == "missing_target" for i in out["links"]), out


# --- Guards on this file --------------------------------------------------------------------------------


def test_new_ground_links_module_is_flat_and_stdlib_only() -> None:
    module = ROOT / "scripts" / "lib" / "ground_links.py"
    assert module.is_file(), "P11.U2 adds the flat module scripts/lib/ground_links.py"
    assert not (ROOT / "scripts" / "lib" / "ground_links").exists()
    tree = ast.parse(module.read_text(encoding="utf-8"))
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                for alias in node.names}
    imported |= {node.module.split(".")[0] for node in ast.walk(tree)
                 if isinstance(node, ast.ImportFrom) and node.module and node.level == 0}
    assert imported <= set(sys.stdlib_module_names), imported - set(sys.stdlib_module_names)
    lines = len((ROOT / "scripts" / "lib" / "guard.py").read_text(encoding="utf-8").splitlines())
    assert lines <= 2433, lines


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert collected(Path(__file__), tmp_path / "home") == 45
