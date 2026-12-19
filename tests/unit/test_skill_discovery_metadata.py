"""The discovery surface must survive a host's metadata-only scan."""

import re

import pytest
import yaml

from conftest import REPO_ROOT

SKILLS = sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))


def test_catalog_is_complete_and_unambiguous():
    expected = yaml.safe_load((REPO_ROOT / "tests/scenarios/test_scenarios.yaml").read_bytes())["skills"]
    assert len(SKILLS) == len(expected) == 7
    assert {p.parent.name for p in SKILLS} == {s["name"] for s in expected}
    descriptions = [yaml.safe_load(p.read_text().split("---", 2)[1])["description"] for p in SKILLS]
    assert len(set(descriptions)) == len(SKILLS)


@pytest.mark.parametrize("entry", SKILLS, ids=lambda path: path.parent.name)
def test_portable_discovery_description(entry):
    meta = yaml.safe_load(entry.read_text(encoding="utf-8").split("---", 2)[1])
    assert meta["name"] == entry.parent.name
    text = meta["description"]
    assert not re.search(r"[<>]", text), "host skill validation rejects angle brackets"
    include, exclude = text.removeprefix("Use when ").split("Do NOT use for ")
    assert include.strip() and exclude.strip()
