"""P12.U1 (F5): the skill-frontmatter YAML-subset conformance table's concrete boundaries.

Behavioral: the normal CLI (`validate --strict`, `pack --target bare`) as a
subprocess on benign synthetic plugin repos. No network, no PyYAML at runtime.
The 500/501 boundaries and quoted-literal decodings are pinned against
`docs/frontmatter-yaml-subset.md` (differential evidence recorded there against
PyYAML 6.0.3, offline).
"""

from __future__ import annotations

import json
from pathlib import Path

from p12_helpers import lcb, new_repo, write

# A minimal valid plugin repo the same shape `tests/unit/test_validate_pack.py` uses,
# so `validate`/`pack` exercise only the frontmatter path under test.
SCHEMA = (
    Path(__file__).resolve().parents[3] / "schemas" / "pack_manifest.schema.json"
)


def _plugin_repo(path: Path) -> Path:
    return new_repo(path, files={
        "plugin.json": json.dumps({
            "name": "lcb-sample",
            "version": "0.1.0",
            "description": "Sample LCB test plugin.",
        }, indent=2) + "\n",
        "README.md": "# Sample Plugin\n",
        "LICENSE": "Apache-2.0\n",
        "SUPPORT.md": "# Support\n",
        "scripts/lcb.py": "#!/usr/bin/env python3\nimport json\nfrom lib.helper import ok\n",
        "scripts/lib/__init__.py": "",
        "scripts/lib/helper.py": "import pathlib\n\ndef ok() -> bool:\n    return True\n",
        "schemas/pack_manifest.schema.json": SCHEMA.read_text(encoding="utf-8"),
    })


def _skill_with(repo: Path, compat: str, *, name: str = "lcb-sample-skill") -> Path:
    skill = write(repo, f"skills/{name}/SKILL.md",
                  "---\n"
                  f"name: {name}\n"
                  f"compatibility: {compat}\n"
                  "description: Use when auditing multi-file invariants before structural edits.\n"
                  "---\n\n"
                  "# Sample Skill\n\nRun `python3 scripts/lcb.py validate --strict`.\n")
    return skill


def _validate_and_pack(repo: Path, out: Path) -> tuple[int, int, dict]:
    _, validate = lcb(repo, "validate", "--strict")
    _, pack = lcb(repo, "pack", "--target", "bare", "--format", "dir", "--output", str(out))
    return validate.get("ok") is True, pack.get("ok") is True, pack


def test_plain_scalar_boundary_is_500_not_501(tmp_path: Path) -> None:
    """Plain compatibility stays raw text; 500 characters pass, 501 fail in both
    `validate` and `pack` with `invalid_compatibility`."""
    for total, ok_expected in ((500, True), (501, False)):
        repo = _plugin_repo(tmp_path / f"plain-{total}")
        skill = _skill_with(repo, "a" * total)
        out = tmp_path / f"bundle-plain-{total}"
        ok_validate, ok_pack, _ = _validate_and_pack(repo, out)
        assert ok_validate == ok_expected, total
        assert ok_pack == ok_expected, total
        if ok_expected:
            assert (out / skill.relative_to(repo)).read_bytes() == skill.read_bytes()
        else:
            assert not out.exists()


def test_quoted_literals_decode_before_the_limit_counts(tmp_path: Path) -> None:
    """Quoted literals are decoded, then the 500-character limit counts the decoded
    value: a single-quoted '' pair and double-quoted escapes each collapse to one
    character, so the 500/501 boundary moves with the decoded length."""
    def single_quoted(total: int) -> str:
        # 'it''s' decodes to 4 characters ('' becomes one '), padded to `total`.
        return "'" + "it''s" + "a" * (total - 4) + "'"

    def dq_escape(total: int) -> str:
        # 'a\tb' decodes to 3 characters (\t becomes one), padded to `total`.
        return '"a\tb' + "b" * (total - 3) + '"'

    cases = [
        (single_quoted(500), 500),   # exactly 500 decoded -> accepted
        (single_quoted(501), 501),   # 501 decoded -> refused
        (dq_escape(500), 500),
        (dq_escape(501), 501),
    ]
    for i, (encoded, decoded_len) in enumerate(cases):
        repo = _plugin_repo(tmp_path / f"quoted-{i}")
        _skill_with(repo, encoded)
        out = tmp_path / f"bundle-quoted-{i}"
        ok_validate, ok_pack, _ = _validate_and_pack(repo, out)
        expected = decoded_len <= 500
        assert ok_validate == expected, (encoded[:12], decoded_len)
        assert ok_pack == expected, (encoded[:12], decoded_len)


def test_block_scalar_limit_counts_the_decoded_value(tmp_path: Path) -> None:
    """A literal block's decoded value (chomping exact) is what the limit counts:
    `|-` strips the trailing break, so 500 content characters pass and 501 fail."""
    for total, expected in ((500, True), (501, False)):
        repo = _plugin_repo(tmp_path / f"block-{total}")
        _skill_with(repo, "|-\n  " + "n" * total)
        out = tmp_path / f"bundle-block-{total}"
        ok_validate, ok_pack, _ = _validate_and_pack(repo, out)
        assert ok_validate == expected, total
        assert ok_pack == expected, total


def test_malformed_supported_encoding_is_invalid_frontmatter(tmp_path: Path) -> None:
    """A malformed supported encoding (`\\q`, a truncated `\\u04`, `\\'` which is not
    in PyYAML's vocabulary) is `invalid_frontmatter` in both entrypoints."""
    for i, encoded in enumerate(('"a\\qb"', '"a\\u04"', '"a\\\'b"')):
        repo = _plugin_repo(tmp_path / f"bad-{i}")
        _skill_with(repo, encoded)
        _, validate = lcb(repo, "validate", "--strict")
        assert validate["ok"] is False
        codes = {e["code"] for e in validate["errors"]}
        assert "invalid_frontmatter" in codes, (encoded, codes)
        out = tmp_path / f"bundle-bad-{i}"
        _, pack = lcb(repo, "pack", "--target", "bare", "--format", "dir", "--output", str(out))
        assert pack["ok"] is False and not out.exists()


def test_compatibility_raw_text_and_internal_hash_survive(tmp_path: Path) -> None:
    """The documented special cases: `compatibility: 007` stays raw text (a plain
    scalar is not typed for this key) and passes; an internal `#` in a quoted
    scalar is content while a trailing ` #` comment is dropped."""
    repo = _plugin_repo(tmp_path / "raw")
    _skill_with(repo, "007")
    ok_validate, ok_pack, _ = _validate_and_pack(repo, tmp_path / "bundle-raw")
    assert ok_validate and ok_pack

    repo2 = _plugin_repo(tmp_path / "hash")
    # an internal '#' inside double quotes is content (not a comment), so the decoded
    # value stays 500 characters and passes
    _skill_with(repo2, '"' + "fix for #237 leak" + "a" * 483 + '"')
    ok_validate, ok_pack, _ = _validate_and_pack(repo2, tmp_path / "bundle-hash")
    assert ok_validate and ok_pack

    repo3 = _plugin_repo(tmp_path / "comment")
    # a trailing ' # c' comment is dropped, so the decoded value is 500 characters
    _skill_with(repo3, '"' + "b" * 500 + '" # c')
    ok_validate, ok_pack, _ = _validate_and_pack(repo3, tmp_path / "bundle-comment")
    assert ok_validate and ok_pack
