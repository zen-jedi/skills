"""The installed entry point must lead to the same diagnostic evidence as the source."""

import hashlib
import json
import re

import pytest

from conftest import REPO_ROOT


@pytest.mark.parametrize("target", ["bare", "antigravity", "claude", "codex", "gemini", "opencode", "zcode", "all"])
def test_installed_diagnostics(run_lcb, tmp_path, target):
    bundle = tmp_path / target
    result = run_lcb("--repo", str(REPO_ROOT), "pack", "--target", target,
                     "--allow-unverified", "--output", str(bundle))
    assert result.returncode == 0, result.stdout
    manifest = json.loads((bundle / "pack_manifest.json").read_bytes())
    hashes = {row["path"]: row["sha256"] for row in manifest["files"]}
    skills = sorted((bundle / "skills").glob("*/SKILL.md"))
    assert len(skills) == 7
    for entry in skills:
        links = re.findall(r"\]\((references/[^)#]+\.md)\)", entry.read_text(encoding="utf-8"))
        assert links, entry
        for link in links:
            card = entry.parent / link
            assert card.resolve().is_relative_to(entry.parent / "references")
            rel = card.relative_to(bundle).as_posix()
            data = card.read_bytes()
            assert data.strip() and data == (REPO_ROOT / rel).read_bytes()
            assert hashes[rel] == hashlib.sha256(data).hexdigest()


def test_proof_diagnostics_cover_the_receipt_schema():
    schema = json.loads((REPO_ROOT / "schemas/prove_receipt.schema.json").read_bytes())
    reasons = set(schema["properties"]["reason"]["enum"]) - {None}
    guide = REPO_ROOT / "skills/lcb-characterize-refactor/references/prove-test.md"
    identifiers = set(re.findall(r"`([a-z_]+)`", guide.read_text(encoding="utf-8")))
    assert reasons and reasons <= identifiers
