"""Unit tests for `lcb.py validate` and `lcb.py pack` subsystems."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from conftest import REPO_ROOT, SCHEMAS_DIR, init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_POLICY_FAIL
from lib.pack import _parse_frontmatter


def _write_skill(
    repo: Path,
    name: str,
    *,
    fm_name: str | None = None,
    description: str = "Use when auditing multi-file invariants before structural edits.",
    body: str = "# Sample Skill\n\nRun `python3 scripts/lcb.py validate --strict`.\n",
    extra_refs: dict[str, str] | None = None,
) -> Path:
    skill_dir = repo / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    actual_fm_name = name if fm_name is None else fm_name
    content = (
        f"---\n"
        f"name: {actual_fm_name}\n"
        f"description: >-\n"
        f"  {description}\n"
        f"---\n\n"
        f"{body}"
    )
    skill_path = skill_dir / "SKILL.md"
    skill_path.write_text(content, encoding="utf-8")
    if extra_refs:
        for rel, ref_content in extra_refs.items():
            ref_path = skill_dir / "references" / rel
            ref_path.parent.mkdir(parents=True, exist_ok=True)
            ref_path.write_text(ref_content, encoding="utf-8")
    return skill_path


def _make_valid_plugin_repo(base: Path) -> Path:
    repo = init_git_repo(
        base,
        files={
            "plugin.json": json.dumps(
                {
                    "name": "lcb-sample",
                    "version": "0.1.0",
                    "description": "Sample LCB test plugin.",
                },
                indent=2,
            )
            + "\n",
            "README.md": "# Sample Plugin\n",
            "LICENSE": "Apache-2.0\n",
            "SUPPORT.md": "# Support\n",
            "scripts/lcb.py": "#!/usr/bin/env python3\nimport json\nfrom lib.helper import ok\n",
            "scripts/lib/__init__.py": "",
            "scripts/lib/helper.py": "import pathlib\n\ndef ok() -> bool:\n    return True\n",
            "schemas/pack_manifest.schema.json": (SCHEMAS_DIR / "pack_manifest.schema.json").read_text(
                encoding="utf-8"
            ),
        },
    )
    return repo


def test_validate_real_repo_strict_passes(run_lcb) -> None:
    res = run_lcb("--repo", str(REPO_ROOT), "validate", "--strict")
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    assert res.stderr == ""
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["errors"] == []
    assert payload["scripts_checked"] >= 6
    assert payload["adapters_checked"] >= 6


def test_validate_zero_skills_warning_vs_require_skills(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "no-skills")
    res = run_lcb("--repo", str(repo), "validate", "--strict")
    assert res.returncode == EXIT_OK
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["skills_checked"] == 0
    assert any(w["code"] == "no_skills_found" for w in payload["warnings"])

    req_res = run_lcb("--repo", str(repo), "validate", "--require-skills")
    assert req_res.returncode == EXIT_POLICY_FAIL
    req_payload = json.loads(req_res.stdout)
    assert req_payload["ok"] is False
    assert any(e["code"] == "no_skills_found" for e in req_payload["errors"])


def test_validate_rejects_plugin_schema_and_bad_manifest(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "bad-manifest")
    (repo / "plugin.json").write_text(
        json.dumps(
            {
                "$schema": "https://example.com/plugin.schema.json",
                "name": "lcb-sample",
                "version": "0.1.0",
            }
        ),
        encoding="utf-8",
    )
    res = run_lcb("--repo", str(repo), "validate")
    assert res.returncode == EXIT_POLICY_FAIL
    codes = {e["code"] for e in json.loads(res.stdout)["errors"]}
    assert "schema_key_forbidden" in codes

    (repo / "plugin.json").write_text(json.dumps({"name": "Bad_Plugin_Name"}), encoding="utf-8")
    res_bad_name = run_lcb("--repo", str(repo), "validate")
    assert res_bad_name.returncode == EXIT_POLICY_FAIL
    assert "invalid_plugin_name" in {e["code"] for e in json.loads(res_bad_name.stdout)["errors"]}


def test_validate_skill_frontmatter_size_and_word_budgets(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "skill-rules")
    _write_skill(
        repo,
        "lcb-valid-skill",
        body=(
            "# Valid Skill\n\n"
            "See [reference guide](references/guide.md#deep-checks) and [self](#valid-skill).\n\n"
            "Contact ops@example.com or inspect `@skills/lcb-valid-skill/SKILL.md`.\n\n"
            "```bash\n"
            "# @path/to/ignored-inside-fence.md\n"
            "python3 scripts/lcb.py validate --strict\n"
            "```\n"
        ),
        extra_refs={"guide.md": "# Reference\n\n## Deep Checks\n\nAll good.\n"},
    )
    ok_res = run_lcb("--repo", str(repo), "validate", "--strict")
    assert ok_res.returncode == EXIT_OK, ok_res.stdout
    ok_payload = json.loads(ok_res.stdout)
    assert ok_payload["skills_checked"] == 1
    assert ok_payload["warnings"] == []

    # Description >500 chars warns in non-strict and fails in --strict; >1024 always fails.
    long_550 = "Use when " + ("coupled modules require verification " * 16)
    assert 500 < len(long_550) <= 1024
    _write_skill(repo, "lcb-valid-skill", description=long_550)
    assert run_lcb("--repo", str(repo), "validate").returncode == EXIT_OK
    strict_desc = run_lcb("--repo", str(repo), "validate", "--strict")
    assert strict_desc.returncode == EXIT_POLICY_FAIL
    assert "description_exceeds_strict_limit" in {
        e["code"] for e in json.loads(strict_desc.stdout)["errors"]
    }

    # First-person and workflow-summary leaks fail.
    _write_skill(
        repo,
        "lcb-valid-skill",
        description="Use when I refactor code. Step 1: run triage, then run verify.",
    )
    leak_res = run_lcb("--repo", str(repo), "validate")
    assert leak_res.returncode == EXIT_POLICY_FAIL
    leak_codes = {e["code"] for e in json.loads(leak_res.stdout)["errors"]}
    assert "description_first_person" in leak_codes
    assert "description_workflow_leak" in leak_codes

    # Body >= 24,000 bytes fails --strict.
    _write_skill(
        repo,
        "lcb-valid-skill",
        description="Use when checking byte limits on skill payloads.",
        body="# Large\n\n" + ("x" * 24_050) + "\n",
    )
    big_bytes = run_lcb("--repo", str(repo), "validate", "--strict")
    assert big_bytes.returncode == EXIT_POLICY_FAIL
    assert "body_exceeds_24k_bytes" in {e["code"] for e in json.loads(big_bytes.stdout)["errors"]}

    # Word budget: 420 words warns without failing --strict; 460 words fails --strict.
    words_420 = " ".join(["token"] * 420)
    _write_skill(
        repo,
        "lcb-valid-skill",
        description="Use when validating word budget targets.",
        body=f"# Budget\n\n{words_420}\n",
    )
    warn_420 = run_lcb("--repo", str(repo), "validate", "--strict")
    assert warn_420.returncode == EXIT_OK
    assert any(w["code"] == "body_exceeds_word_target" for w in json.loads(warn_420.stdout)["warnings"])

    words_460 = " ".join(["token"] * 460)
    _write_skill(
        repo,
        "lcb-valid-skill",
        description="Use when validating strict word budget ceilings.",
        body=f"# Budget\n\n{words_460}\n",
    )
    fail_460 = run_lcb("--repo", str(repo), "validate", "--strict")
    assert fail_460.returncode == EXIT_POLICY_FAIL
    assert "body_exceeds_word_budget" in {e["code"] for e in json.loads(fail_460.stdout)["errors"]}


@pytest.mark.parametrize(
    "value, expected_exit",
    [
        pytest.param("я" * 500, EXIT_OK, id="cyrillic-500"),
        pytest.param("я" * 501, EXIT_POLICY_FAIL, id="cyrillic-501"),
        pytest.param("0" * 499 + "1", EXIT_OK, id="leading-zeros-500"),
        pytest.param("0" * 500 + "1", EXIT_POLICY_FAIL, id="leading-zeros-501"),
    ],
)
def test_compatibility_length_in_validate_and_pack(run_lcb, tmp_path: Path, value: str, expected_exit: int) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "source")
    skill = _write_skill(repo, "lcb-sample-skill")
    content = skill.read_text(encoding="utf-8")
    skill.write_text(content.replace("description:", f"compatibility: {value}\ndescription:", 1), encoding="utf-8")

    output = tmp_path / "bundle"
    validate = run_lcb("--repo", str(repo), "validate", "--strict")
    pack = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--format", "dir", "--output", str(output))
    assert (validate.returncode, pack.returncode) == (expected_exit, expected_exit), (validate.stdout, pack.stdout)
    if expected_exit == EXIT_OK:
        assert (output / skill.relative_to(repo)).read_bytes() == skill.read_bytes()
    else:
        assert "invalid_compatibility" in {error["code"] for error in json.loads(validate.stdout)["errors"]}
        failure = json.loads(pack.stdout)
        assert failure["code"] == "validation_failed"
        assert "invalid_compatibility" in {error["code"] for error in failure["details"]["errors"]}
        assert not output.exists()


def test_quoted_frontmatter_scalars_keep_internal_hash_and_drop_trailing_comments(
    run_lcb, tmp_path: Path
) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "quoted-hash")
    skill = _write_skill(repo, "lcb-sample-skill")

    # A quoted description keeps an internal " #" and only a trailing comment is dropped:
    # cutting at the internal " #" left a leading quote and failed description checks.
    for quoted in (
        '"Use when auditing #237 leaks across coupled modules."  # comment',
        "'Use when auditing #237 leaks across coupled modules.'  # comment",
    ):
        skill.write_text(
            f"---\nname: lcb-sample-skill\ndescription: {quoted}\n"
            "---\n\n# Sample Skill\n\nRun `python3 scripts/lcb.py validate --strict`.\n",
            encoding="utf-8",
        )
        desc_res = run_lcb("--repo", str(repo), "validate", "--strict")
        assert desc_res.returncode == EXIT_OK, desc_res.stdout
        assert json.loads(desc_res.stdout)["errors"] == []

    # A quoted compatibility with an internal " #" plus a trailing comment: the
    # 500-character limit applies to the real value, not a comment-cut prefix of it.
    inner = (("plugin hosts #mixed rule " * 20) + "edge")[:500]
    assert len(inner) == 500 and " #" in inner
    for value, expected_exit in ((inner, EXIT_OK), (inner + "x", EXIT_POLICY_FAIL)):
        skill.write_text(
            "---\nname: lcb-sample-skill\n"
            f'compatibility: "{value}"  # trailing comment\n'
            "description: Use when auditing multi-file invariants before structural edits.\n"
            "---\n\n# Sample Skill\n\nRun `python3 scripts/lcb.py validate --strict`.\n",
            encoding="utf-8",
        )
        output = tmp_path / f"bundle-{len(value)}"
        validate = run_lcb("--repo", str(repo), "validate", "--strict")
        pack = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--format", "dir", "--output", str(output))
        assert (validate.returncode, pack.returncode) == (expected_exit, expected_exit), (
            validate.stdout,
            pack.stdout,
        )
        if expected_exit == EXIT_OK:
            assert (output / skill.relative_to(repo)).read_bytes() == skill.read_bytes()
        else:
            assert "invalid_compatibility" in {error["code"] for error in json.loads(validate.stdout)["errors"]}
            failure = json.loads(pack.stdout)
            assert failure["code"] == "validation_failed"
            assert "invalid_compatibility" in {error["code"] for error in failure["details"]["errors"]}
            assert not output.exists()


# A decoded unit carrying a quote, an escaped backslash before p and before n, and spaces:
# 25 characters once YAML decodes the double-quoted form.
_DQ_UNIT_DEC = "it's a \"q\" \\p c:\\ntmp v "  # 24 chars
_DQ_UNIT_ENC = "it's a \\\"q\\\" \\\\p c:\\\\ntmp v "
# 24 * 20 = 480 decoded chars from the tricky unit, padded to the exact boundary.
_DQ_TRICKY_500 = _DQ_UNIT_DEC * 20 + "0123456789" * 2
_DQ_TRICKY_500_ENC = _DQ_UNIT_ENC * 20 + "0123456789" * 2


def _block_value(header: str, second_len: int, *, blank_line: bool = False, trailing_blank: bool = False) -> str:
    """A block-scalar `compatibility:` value: a 250-char line, then a 250-ish char line."""
    mid = "\n\n  " if blank_line else "\n  "
    value = f"{header}\n  {'n' * 250}{mid}{'s' * second_len}"
    return value + "\n" if trailing_blank else value


@pytest.mark.parametrize(
    "encoded, decoded, expected_exit, expected_code, compat_last",
    [
        # Frozen controls: plain and single-quoted ('' doubling) scalars.
        pytest.param("n" * 500, "n" * 500, EXIT_OK, None, False, id="plain-500"),
        pytest.param("n" * 501, "n" * 501, EXIT_POLICY_FAIL, "invalid_compatibility", False, id="plain-501"),
        pytest.param(
            "'" + _DQ_TRICKY_500.replace("'", "''") + "'",
            _DQ_TRICKY_500,
            EXIT_OK,
            None,
            False,
            id="single-quoted-doubled-500",
        ),
        pytest.param(
            "'" + _DQ_TRICKY_500.replace("'", "''") + "v'",
            _DQ_TRICKY_500 + "v",
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="single-quoted-doubled-501",
        ),
        # Double-quoted escapes decode in one pass: \" \\ and a backslash before n
        # (an escaped backslash never turns the following n into a newline).
        pytest.param(
            '"' + _DQ_TRICKY_500_ENC + '"',
            _DQ_TRICKY_500,
            EXIT_OK,
            None,
            False,
            id="dq-escapes-500",
        ),
        pytest.param(
            '"' + _DQ_TRICKY_500_ENC + 'x"',
            _DQ_TRICKY_500 + "x",
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="dq-escapes-501",
        ),
        # A real newline escape and a numeric unicode escape each count as one decoded char.
        pytest.param(
            '"' + "n" * 250 + "\\n" + "s" * 249 + '"',
            "n" * 250 + "\n" + "s" * 249,
            EXIT_OK,
            None,
            False,
            id="dq-newline-escape-500",
        ),
        pytest.param(
            '"' + "n" * 250 + "\\n" + "s" * 250 + '"',
            "n" * 250 + "\n" + "s" * 250,
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="dq-newline-escape-501",
        ),
        pytest.param(
            '"aaaaaaaaa\\u044f' + "b" * 490 + '"',
            "a" * 9 + "я" + "b" * 490,
            EXIT_OK,
            None,
            False,
            id="dq-unicode-escape-500",
        ),
        pytest.param(
            '"aaaaaaaaa\\u044f' + "b" * 491 + '"',
            "a" * 9 + "я" + "b" * 491,
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="dq-unicode-escape-501",
        ),
        pytest.param(
            '"aaaaaaaaaя' + "b" * 490 + '"',
            "a" * 9 + "я" + "b" * 490,
            EXIT_OK,
            None,
            False,
            id="dq-unicode-literal-500",
        ),
        # Malformed supported encodings are rejected as invalid frontmatter.
        pytest.param('"a\\qb"', None, EXIT_POLICY_FAIL, "invalid_frontmatter", False, id="dq-unsupported-escape"),
        pytest.param('"a\\u04"', None, EXIT_POLICY_FAIL, "invalid_frontmatter", False, id="dq-truncated-unicode-escape"),
        # Block scalars: the 500-char limit applies to the chomped/folded value.
        pytest.param(_block_value("|-", 249), "n" * 250 + "\n" + "s" * 249, EXIT_OK, None, False, id="literal-strip-500"),
        pytest.param(
            _block_value("|-", 250), "n" * 250 + "\n" + "s" * 250, EXIT_POLICY_FAIL, "invalid_compatibility", False, id="literal-strip-501"
        ),
        # Clip keeps exactly one trailing newline: 500 content chars pass, 501 fail.
        pytest.param(_block_value("|", 248), "n" * 250 + "\n" + "s" * 248 + "\n", EXIT_OK, None, False, id="literal-clip-500"),
        pytest.param(
            _block_value("|", 249), "n" * 250 + "\n" + "s" * 249 + "\n", EXIT_POLICY_FAIL, "invalid_compatibility", False, id="literal-clip-501"
        ),
        # Keep preserves a trailing blank line's break too.
        pytest.param(
            _block_value("|+", 247, trailing_blank=True),
            "n" * 250 + "\n" + "s" * 247 + "\n\n",
            EXIT_OK,
            None,
            False,
            id="literal-keep-blank-500",
        ),
        pytest.param(
            _block_value("|+", 248, trailing_blank=True),
            "n" * 250 + "\n" + "s" * 248 + "\n\n",
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="literal-keep-blank-501",
        ),
        # Folded: a blank line folds to one newline (not two), clip adds one trailing break.
        pytest.param(
            _block_value(">-", 249, blank_line=True),
            "n" * 250 + "\n" + "s" * 249,
            EXIT_OK,
            None,
            False,
            id="folded-strip-blank-500",
        ),
        pytest.param(
            _block_value(">-", 250, blank_line=True),
            "n" * 250 + "\n" + "s" * 250,
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="folded-strip-blank-501",
        ),
        pytest.param(
            _block_value(">", 248, blank_line=True),
            "n" * 250 + "\n" + "s" * 248 + "\n",
            EXIT_OK,
            None,
            False,
            id="folded-clip-blank-500",
        ),
        pytest.param(
            _block_value(">", 249, blank_line=True),
            "n" * 250 + "\n" + "s" * 249 + "\n",
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="folded-clip-blank-501",
        ),
        # A more-indented folded line keeps its break and its extra indentation.
        pytest.param(
            ">-\n  " + "n" * 200 + "\n   " + "m" * 200 + "\n  " + "s" * 97,
            "n" * 200 + "\n" + " " + "m" * 200 + "\n" + "s" * 97,
            EXIT_OK,
            None,
            False,
            id="folded-more-indented-500",
        ),
        pytest.param(
            ">-\n  " + "n" * 200 + "\n   " + "m" * 200 + "\n  " + "s" * 98,
            "n" * 200 + "\n" + " " + "m" * 200 + "\n" + "s" * 98,
            EXIT_POLICY_FAIL,
            "invalid_compatibility",
            False,
            id="folded-more-indented-501",
        ),
        # Block scalars ending at the closing `---` (compatibility last) chomp the same way.
        pytest.param(_block_value("|", 248), "n" * 250 + "\n" + "s" * 248 + "\n", EXIT_OK, None, True, id="literal-clip-eof-500"),
        pytest.param(
            _block_value("|", 249), "n" * 250 + "\n" + "s" * 249 + "\n", EXIT_POLICY_FAIL, "invalid_compatibility", True, id="literal-clip-eof-501"
        ),
        pytest.param(_block_value("|+", 248), "n" * 250 + "\n" + "s" * 248 + "\n", EXIT_OK, None, True, id="literal-keep-eof-500"),
    ],
)
def test_supported_scalar_decoding_boundaries(
    run_lcb,
    tmp_path: Path,
    encoded: str,
    decoded: str | None,
    expected_exit: int,
    expected_code: str | None,
    compat_last: bool,
) -> None:
    """The 500-char compatibility limit counts the YAML-decoded value for every
    supported scalar form; rejection produces no archive (no PyYAML at runtime)."""
    repo = _make_valid_plugin_repo(tmp_path / "scalar-boundaries")
    skill = _write_skill(repo, "lcb-sample-skill")
    desc = "description: Use when auditing multi-file invariants before structural edits."
    compat = f"compatibility: {encoded}"
    first, second = (compat, desc) if not compat_last else (desc, compat)
    skill.write_text(
        f"---\nname: lcb-sample-skill\n{first}\n{second}\n"
        "---\n\n# Sample Skill\n\nRun `python3 scripts/lcb.py validate --strict`.\n",
        encoding="utf-8",
    )

    fm, _, _ = _parse_frontmatter(skill.read_text(encoding="utf-8"))
    if decoded is None:
        assert fm is None, "a malformed supported encoding must be invalid frontmatter"
    else:
        assert fm is not None and fm["compatibility"] == decoded
        assert len(decoded) in (500, 501)

    output = tmp_path / "bundle"
    validate = run_lcb("--repo", str(repo), "validate", "--strict")
    pack = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--format", "dir", "--output", str(output))
    assert (validate.returncode, pack.returncode) == (expected_exit, expected_exit), (validate.stdout, pack.stdout)
    if expected_exit == EXIT_OK:
        assert (output / skill.relative_to(repo)).read_bytes() == skill.read_bytes()
    else:
        assert expected_code in {error["code"] for error in json.loads(validate.stdout)["errors"]}
        failure = json.loads(pack.stdout)
        assert failure["code"] == "validation_failed"
        assert expected_code in {error["code"] for error in failure["details"]["errors"]}
        assert not output.exists()


def test_validate_broken_links_at_loads_and_collisions(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "links-at")
    _write_skill(
        repo,
        "lcb-links",
        body=(
            "# Links\n\n"
            "Broken file [missing](references/nope.md) and bad anchor [bad](references/guide.md#nope).\n"
            "Force load @skills/lcb-links/SKILL.md and @path/to/file.md.\n"
        ),
        extra_refs={"guide.md": "# Guide\n\n## Real Section\n\nOk.\n"},
    )
    res = run_lcb("--repo", str(repo), "validate")
    assert res.returncode == EXIT_POLICY_FAIL
    codes = [e["code"] for e in json.loads(res.stdout)["errors"]]
    assert codes.count("broken_relative_link") == 2
    assert "at_force_load" in codes

    # Clean skill tested against collision lists (txt + json + builtin).
    _write_skill(repo, "lcb-links", body="# Clean\n\nValid text.\n")
    txt_list = tmp_path / "collisions.txt"
    txt_list.write_text("# comment\nlcb-links\n", encoding="utf-8")
    col_txt = run_lcb("--repo", str(repo), "validate", "--collision-list", str(txt_list))
    assert col_txt.returncode == EXIT_POLICY_FAIL
    assert "skill_collision" in {e["code"] for e in json.loads(col_txt.stdout)["errors"]}

    json_list = tmp_path / "collisions.json"
    json_list.write_text(json.dumps({"skills": ["lcb-links"]}), encoding="utf-8")
    col_json = run_lcb("--repo", str(repo), "validate", "--collision-list", str(json_list))
    assert col_json.returncode == EXIT_POLICY_FAIL
    assert "skill_collision" in {e["code"] for e in json.loads(col_json.stdout)["errors"]}

    missing_list = run_lcb("--repo", str(repo), "validate", "--collision-list", str(tmp_path / "absent.json"))
    assert missing_list.returncode == EXIT_CLI_ERROR

    _write_skill(repo, "brainstorming", body="# Collide\n\nValid text.\n")
    col_builtin = run_lcb("--repo", str(repo), "validate", "--collision-list", "builtin")
    assert col_builtin.returncode == EXIT_POLICY_FAIL
    assert "skill_collision" in {e["code"] for e in json.loads(col_builtin.stdout)["errors"]}


def test_validate_ast_stdlib_only_root_files_and_symlink_escapes(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "ast-root")
    (repo / "scripts" / "lib" / "bad_third_party.py").write_text(
        "import requests\nfrom yaml import safe_load\n",
        encoding="utf-8",
    )
    res_ast = run_lcb("--repo", str(repo), "validate")
    assert res_ast.returncode == EXIT_POLICY_FAIL
    ast_errors = [e for e in json.loads(res_ast.stdout)["errors"] if e["code"] == "non_stdlib_import"]
    assert {e["module"] for e in ast_errors} == {"requests", "yaml"}
    (repo / "scripts" / "lib" / "bad_third_party.py").unlink()

    for forbidden in ("AGENTS.md", "GEMINI.md", "hooks/hooks.json"):
        target = repo / forbidden
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("forbidden\n", encoding="utf-8")
        res_forb = run_lcb("--repo", str(repo), "validate")
        assert res_forb.returncode == EXIT_POLICY_FAIL
        assert "forbidden_root_file" in {e["code"] for e in json.loads(res_forb.stdout)["errors"]}
        target.unlink()

    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    escape_link = repo / "escape.txt"
    escape_link.symlink_to(outside)
    res_sym = run_lcb("--repo", str(repo), "validate")
    assert res_sym.returncode == EXIT_POLICY_FAIL
    assert "symlink_escape" in {e["code"] for e in json.loads(res_sym.stdout)["errors"]}


def test_pack_unverified_gate_overwrite_refusal_and_allowlist(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "pack-src")
    _write_skill(
        repo,
        "lcb-sample-skill",
        extra_refs={"notes.md": "# Notes\n\nReferenced file.\n"},
    )
    # Create excluded repo content that must never enter the packed bundle.
    (repo / "tests" / "unit").mkdir(parents=True)
    (repo / "tests" / "unit" / "test_ignore.py").write_text("assert True\n", encoding="utf-8")
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text("{}", encoding="utf-8")
    (repo / "scripts" / "lib" / "__pycache__").mkdir()
    (repo / "scripts" / "lib" / "__pycache__" / "helper.cpython-314.pyc").write_bytes(b"pyc")
    (repo / "adapters" / "antigravity").mkdir(parents=True)
    (repo / "adapters" / "antigravity" / "hooks.json").write_text('{"lcb":{}}\n', encoding="utf-8")

    # Unverified targets fail without --allow-unverified.
    for target in ("codex", "all"):
        out = tmp_path / f"fail-{target}"
        res = run_lcb("--repo", str(repo), "pack", "--target", target, "--output", str(out))
        assert res.returncode == EXIT_POLICY_FAIL
        assert json.loads(res.stdout)["code"] == "unverified_target"
        assert not out.exists()

    # Claude is verified: it packs without --allow-unverified and records probed status.
    (repo / "adapters" / "claude" / ".claude-plugin").mkdir(parents=True)
    (repo / "adapters" / "claude" / ".claude-plugin" / "plugin.json").write_text(
        '{"name":"lcb-sample","version":"0.1.0","skills":"./skills/"}\n',
        encoding="utf-8",
    )
    cl_out = tmp_path / "claude-bundle"
    cl_res = run_lcb(
        "--repo",
        str(repo),
        "pack",
        "--target",
        "claude",
        "--output",
        str(cl_out),
    )
    assert cl_res.returncode == EXIT_OK, cl_res.stdout
    cl_payload = json.loads(cl_res.stdout)
    assert cl_payload["unverified"] is False
    assert cl_payload["verification_status"] == "probed"
    assert cl_payload["allow_unverified"] is False
    assert (cl_out / ".claude-plugin" / "plugin.json").is_file()
    cl_manifest = json.loads((cl_out / "pack_manifest.json").read_text(encoding="utf-8"))
    assert cl_manifest["verification_status"] == "probed"
    assert cl_manifest["unverified"] is False

    # Passing --allow-unverified to a verified target is still accepted and changes no status.
    cl_flag_out = tmp_path / "claude-bundle-flag"
    cl_flag_res = run_lcb(
        "--repo", str(repo), "pack", "--target", "claude", "--output", str(cl_flag_out), "--allow-unverified"
    )
    assert cl_flag_res.returncode == EXIT_OK, cl_flag_res.stdout
    cl_flag_payload = json.loads(cl_flag_res.stdout)
    assert cl_flag_payload["unverified"] is False
    assert cl_flag_payload["verification_status"] == "probed"

    # Antigravity stages hooks.json -> bundle root and enforces allowlist/exclusions.
    ag_out = tmp_path / "agy-bundle"
    ag_res = run_lcb("--repo", str(repo), "pack", "--target", "antigravity", "--output", str(ag_out))
    assert ag_res.returncode == EXIT_OK, ag_res.stdout
    ag_payload = json.loads(ag_res.stdout)
    assert ag_payload["unverified"] is False
    assert ag_payload["verification_status"] == "probed"
    assert (ag_out / "hooks.json").is_file()
    assert (ag_out / "skills" / "lcb-sample-skill" / "references" / "notes.md").is_file()
    assert not (ag_out / "tests").exists()
    assert not (ag_out / ".lcb").exists()
    assert not (ag_out / ".git").exists()
    assert not (ag_out / "scripts" / "lib" / "__pycache__").exists()

    # Refuses existing --output destination.
    dup_res = run_lcb("--repo", str(repo), "pack", "--target", "antigravity", "--output", str(ag_out))
    assert dup_res.returncode == EXIT_POLICY_FAIL
    assert json.loads(dup_res.stdout)["code"] == "output_exists"

    # Fails if validate --strict fails without creating output.
    (repo / "plugin.json").write_text('{"$schema":"bad","name":"lcb-sample"}', encoding="utf-8")
    bad_out = tmp_path / "never-created"
    bad_res = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--output", str(bad_out))
    assert bad_res.returncode == EXIT_POLICY_FAIL
    assert json.loads(bad_res.stdout)["code"] == "validation_failed"
    assert not bad_out.exists()


def test_pack_reproducible_zip_and_targz_and_skill_hash_parity(run_lcb, tmp_path: Path) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "repro-src")
    skill_path = _write_skill(
        repo,
        "lcb-repro",
        extra_refs={"detail.md": "# Detail\n\nContent.\n"},
    )
    expected_sha = hashlib.sha256(skill_path.read_bytes()).hexdigest()

    zip1 = tmp_path / "bundle-one.zip"
    zip2 = tmp_path / "bundle-two.zip"
    r1 = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--output", str(zip1), "--format", "zip")
    r2 = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--output", str(zip2), "--format", "zip")
    assert r1.returncode == EXIT_OK and r2.returncode == EXIT_OK
    p1 = json.loads(r1.stdout)
    p2 = json.loads(r2.stdout)
    assert p1["archive_sha256"] == p2["archive_sha256"]
    assert hashlib.sha256(zip1.read_bytes()).hexdigest() == p1["archive_sha256"]
    assert zip1.read_bytes() == zip2.read_bytes()
    assert p1["verified_skill_hashes"] == {"skills/lcb-repro/SKILL.md": expected_sha}

    with zipfile.ZipFile(zip1, "r") as zf:
        names = zf.namelist()
        assert names == sorted(names, key=lambda s: s.encode("utf-8"))
        for info in zf.infolist():
            assert info.date_time == (1980, 1, 1, 0, 0, 0)
            perm = (info.external_attr >> 16) & 0o777
            if info.filename == "scripts/lcb.py":
                assert perm == 0o755
            else:
                assert perm == 0o644

    tgz1 = tmp_path / "bundle-one.tar.gz"
    tgz2 = tmp_path / "bundle-two.tar.gz"
    t1 = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--output", str(tgz1), "--format", "tar.gz")
    t2 = run_lcb("--repo", str(repo), "pack", "--target", "bare", "--output", str(tgz2), "--format", "tar.gz")
    assert t1.returncode == EXIT_OK and t2.returncode == EXIT_OK
    tp1 = json.loads(t1.stdout)
    tp2 = json.loads(t2.stdout)
    assert tp1["archive_sha256"] == tp2["archive_sha256"]
    assert hashlib.sha256(tgz1.read_bytes()).hexdigest() == tp1["archive_sha256"]
    assert tgz1.read_bytes() == tgz2.read_bytes()
    assert tp1["verified_skill_hashes"] == {"skills/lcb-repro/SKILL.md": expected_sha}

    with tarfile.open(tgz1, "r:gz") as tf:
        members = tf.getmembers()
        mnames = [m.name for m in members]
        assert mnames == sorted(mnames, key=lambda s: s.encode("utf-8"))
        for m in members:
            assert m.mtime == 0
            assert m.uid == 0
            assert m.gid == 0
            assert m.mode in (0o644, 0o755)
        skill_data = tf.extractfile("skills/lcb-repro/SKILL.md")
        assert skill_data is not None
        assert hashlib.sha256(skill_data.read()).hexdigest() == expected_sha


def test_pack_zcode_dir_zip_parity_and_target_all_preserves_gemini_hooks(
    run_lcb,
    tmp_path: Path,
) -> None:
    repo = _make_valid_plugin_repo(tmp_path / "zcode-pack-src")
    skill_path = _write_skill(
        repo,
        "lcb-zcode-check",
        extra_refs={"detail.md": "# Detail\n\nContent.\n"},
    )
    shutil.copytree(REPO_ROOT / "adapters" / "zcode", repo / "adapters" / "zcode")
    shutil.copytree(REPO_ROOT / "adapters" / "gemini", repo / "adapters" / "gemini")
    expected_sha = hashlib.sha256(skill_path.read_bytes()).hexdigest()

    # P11.U4: target=zcode is unverified and packs only with --allow-unverified in dir format.
    zc_dir = tmp_path / "zcode-dir"
    dir_res = run_lcb("--repo", str(repo), "pack", "--target", "zcode", "--output", str(zc_dir), "--allow-unverified")
    assert dir_res.returncode == EXIT_OK, dir_res.stdout
    dir_payload = json.loads(dir_res.stdout)
    assert dir_payload["unverified"] is True
    assert dir_payload["verification_status"] == "unverified"
    assert dir_payload["verified_skill_hashes"] == {"skills/lcb-zcode-check/SKILL.md": expected_sha}
    assert (zc_dir / ".zcode-plugin" / "plugin.json").is_file()
    assert (zc_dir / "hooks" / "hooks.json").is_file()
    assert (zc_dir / "skills" / "lcb-zcode-check" / "SKILL.md").is_file()
    assert (zc_dir / "scripts" / "lcb.py").is_file()
    assert (zc_dir / "schemas" / "pack_manifest.schema.json").is_file()
    zc_manifest = json.loads((zc_dir / "pack_manifest.json").read_text(encoding="utf-8"))
    assert zc_manifest["target"] == "zcode"
    assert zc_manifest["unverified"] is True
    assert zc_manifest["verification_status"] == "unverified"

    # Deterministic zip SHA-256 parity for target=zcode.
    zip1 = tmp_path / "zcode-one.zip"
    zip2 = tmp_path / "zcode-two.zip"
    z1 = run_lcb("--repo", str(repo), "pack", "--target", "zcode", "--output", str(zip1), "--format", "zip", "--allow-unverified")
    z2 = run_lcb("--repo", str(repo), "pack", "--target", "zcode", "--output", str(zip2), "--format", "zip", "--allow-unverified")
    assert z1.returncode == EXIT_OK and z2.returncode == EXIT_OK
    zp1 = json.loads(z1.stdout)
    zp2 = json.loads(z2.stdout)
    assert zp1["unverified"] is True
    assert zp1["verification_status"] == "unverified"
    assert zp1["archive_sha256"] == zp2["archive_sha256"]
    assert hashlib.sha256(zip1.read_bytes()).hexdigest() == zp1["archive_sha256"]
    assert zip1.read_bytes() == zip2.read_bytes()
    with zipfile.ZipFile(zip1, "r") as zf:
        names = set(zf.namelist())
        assert ".zcode-plugin/plugin.json" in names
        assert "hooks/hooks.json" in names
        assert "skills/lcb-zcode-check/SKILL.md" in names
        assert "scripts/lcb.py" in names
        assert "schemas/pack_manifest.schema.json" in names

    # target=all rewrites ZCode manifest hooks path and preserves Gemini hooks/hooks.json.
    all_dir = tmp_path / "all-dir"
    all_res = run_lcb(
        "--repo",
        str(repo),
        "pack",
        "--target",
        "all",
        "--output",
        str(all_dir),
        "--allow-unverified",
    )
    assert all_res.returncode == EXIT_OK, all_res.stdout
    # An unverified target packed with --allow-unverified records unverified status.
    all_payload = json.loads(all_res.stdout)
    assert all_payload["verification_status"] == "unverified"
    assert all_payload["unverified"] is True
    all_manifest = json.loads((all_dir / "pack_manifest.json").read_text(encoding="utf-8"))
    assert all_manifest["verification_status"] == "unverified"
    assert all_manifest["unverified"] is True
    all_zc_plugin = json.loads((all_dir / ".zcode-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert all_zc_plugin["hooks"] == "./adapters/zcode/hooks/hooks.json"
    all_zc_hooks = json.loads((all_dir / "adapters" / "zcode" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "PreToolUse" in all_zc_hooks["hooks"]
    assert "Stop" in all_zc_hooks["hooks"]
    all_gem_hooks = json.loads((all_dir / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "BeforeTool" in all_gem_hooks["hooks"]


def test_pack_real_repo_zcode_passes_zcode_plugin_validator(run_lcb, tmp_path: Path) -> None:
    zcode_cli = Path("/opt/ZCode/resources/glm/zcode.cjs")
    validator = Path(
        "/opt/ZCode/resources/glm/packages/plugin-creator-plugin/skills/plugin-creator/scripts/validate-plugin.mjs"
    )
    node_bin = shutil.which("node")
    if not (node_bin and zcode_cli.is_file() and validator.is_file()):
        pytest.skip("ZCode CLI / validate-plugin.mjs / node not available on host")

    bundle_dir = tmp_path / "lcb-zcode-bundle"
    pack_res = run_lcb(
        "--repo",
        str(REPO_ROOT),
        "pack",
        "--target",
        "zcode",
        "--format",
        "dir",
        "--allow-unverified",
        "--output",
        str(bundle_dir),
    )
    assert pack_res.returncode == EXIT_OK, pack_res.stdout + pack_res.stderr

    tmp_home = tmp_path / "zcode-home"
    tmp_home.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(tmp_home)
    val_res = subprocess.run(
        [node_bin, str(validator), str(bundle_dir), "--cli", str(zcode_cli)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert val_res.returncode == 0, f"stdout:\n{val_res.stdout}\nstderr:\n{val_res.stderr}"
