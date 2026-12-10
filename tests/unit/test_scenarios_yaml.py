"""Unit tests verifying tests/scenarios/test_scenarios.yaml structure and skill alignment."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from lib.pack import _parse_frontmatter, validate_repository

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_YAML = REPO_ROOT / "tests" / "scenarios" / "test_scenarios.yaml"
TASKS_JSON = REPO_ROOT / "tests" / "scenarios" / "tasks.json"

CANONICAL_SKILLS = [
    "lcb-spec-plan",
    "lcb-triage-gate",
    "lcb-greenfield-build",
    "lcb-characterize-refactor",
    "lcb-state-audit",
    "lcb-deep-review",
    "lcb-harness-ratchet",
]

_FORBIDDEN_PLUGIN_REFS = re.compile(r"\b(?:egm|superpowers|ub-mode|native_swarm)\b", re.IGNORECASE)


def _load_scenarios_yaml(path: Path) -> dict[str, Any]:
    """Parse test_scenarios.yaml using PyYAML when installed, else a strict subset parser."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-not-found]

        data = yaml.safe_load(text)
        assert isinstance(data, dict)
        return data
    except ImportError:
        pass

    # Minimal deterministic parser for the structured YAML subset used in test_scenarios.yaml.
    skills: list[dict[str, Any]] = []
    root: dict[str, Any] = {"skills": skills}
    cur_skill: dict[str, Any] | None = None
    cur_list_key: str | None = None
    cur_trigger: dict[str, Any] | None = None
    in_assertions = False

    def _scalar(raw: str) -> Any:
        val = raw.strip()
        if val in ("null", "~"):
            return None
        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            return val[1:-1]
        if re.fullmatch(r"-?\d+", val):
            return int(val)
        return val

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        line = raw_line.strip()
        if indent == 0 and ":" in line:
            k, v = line.split(":", 1)
            if k.strip() != "skills":
                root[k.strip()] = _scalar(v)
        elif indent == 2 and line.startswith("- "):
            cur_skill = {}
            skills.append(cur_skill)
            cur_list_key = None
            cur_trigger = None
            in_assertions = False
            k, v = line[2:].split(":", 1)
            cur_skill[k.strip()] = _scalar(v)
        elif indent == 4 and cur_skill is not None and ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            in_assertions = False
            cur_trigger = None
            if v.strip() == "":
                cur_skill[key] = []
                cur_list_key = key
            else:
                cur_skill[key] = _scalar(v)
                cur_list_key = None
        elif indent == 6 and cur_skill is not None and cur_list_key is not None and line.startswith("- "):
            cur_trigger = {}
            cur_skill[cur_list_key].append(cur_trigger)
            in_assertions = False
            k, v = line[2:].split(":", 1)
            cur_trigger[k.strip()] = _scalar(v)
        elif indent == 8 and cur_trigger is not None and ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            if key == "assertions" and v.strip() == "":
                cur_trigger["assertions"] = []
                in_assertions = True
            else:
                cur_trigger[key] = _scalar(v)
                in_assertions = False
        elif indent == 10 and cur_trigger is not None and in_assertions and line.startswith("- "):
            cur_trigger["assertions"].append(_scalar(line[2:]))
        else:
            raise AssertionError(f"Unsupported YAML structure at line: {raw_line!r}")

    return root


def test_scenarios_yaml_parses_and_covers_all_seven_skills() -> None:
    assert SCENARIOS_YAML.is_file(), "tests/scenarios/test_scenarios.yaml must exist"
    data = _load_scenarios_yaml(SCENARIOS_YAML)

    assert data.get("schema_version") == "1.0"
    skills = data.get("skills")
    assert isinstance(skills, list) and len(skills) == len(CANONICAL_SKILLS)

    expected_names = set(CANONICAL_SKILLS)
    seen_names: set[str] = set()
    trigger_ids: set[str] = set()

    for entry in skills:
        name = entry["name"]
        rel_path = entry["path"]
        max_words = int(entry["max_words"])
        seen_names.add(name)

        skill_md = REPO_ROOT / rel_path
        assert skill_md.is_file(), f"Referenced skill missing: {rel_path}"

        raw_text = skill_md.read_text(encoding="utf-8")
        assert not _FORBIDDEN_PLUGIN_REFS.search(raw_text), f"Forbidden external plugin reference in {rel_path}"

        fm, body, _ = _parse_frontmatter(raw_text)
        assert fm is not None
        assert fm.get("name") == name
        word_count = len(body.split())
        assert word_count <= max_words, f"{name} body has {word_count} words (> {max_words})"

        pos = entry.get("positive_triggers")
        neg = entry.get("negative_triggers")
        assert isinstance(pos, list) and len(pos) >= 2, f"{name} needs >=2 positive triggers"
        assert isinstance(neg, list) and len(neg) >= 2, f"{name} needs >=2 negative triggers"

        for trig in pos:
            assert trig["id"] not in trigger_ids
            trigger_ids.add(trig["id"])
            assert trig["expected_skill"] == name
            assert isinstance(trig["prompt"], str) and len(trig["prompt"].strip()) >= 20
            assert isinstance(trig.get("assertions"), list) and len(trig["assertions"]) >= 2

        traps = 0
        for trig in neg:
            assert trig["id"] not in trigger_ids
            trigger_ids.add(trig["id"])
            # A negative either fires nothing or is a cross-boundary trap owned by a neighbouring skill.
            assert trig["expected_skill"] is None or trig["expected_skill"] in set(CANONICAL_SKILLS) - {name}
            traps += trig["expected_skill"] is not None
            assert isinstance(trig["prompt"], str) and len(trig["prompt"].strip()) >= 15
        assert traps >= 1, f"{name} needs a cross-boundary negative trigger"

    assert seen_names == expected_names


def test_scenarios_yaml_aligns_with_tasks_json_and_strict_validation() -> None:
    tasks = json.loads(TASKS_JSON.read_text(encoding="utf-8"))
    task_targets = {t["skill_target"] for t in tasks["tasks"].values()}
    data = _load_scenarios_yaml(SCENARIOS_YAML)
    yaml_skills = {s["name"] for s in data["skills"]}
    # Full-eval tasks t1..t4 cover four skills; discovery prompts cover all seven.
    assert task_targets <= yaml_skills
    discovery_targets = {p["expected_skill"] for p in tasks["discovery_prompts"]} - {None}
    assert discovery_targets == yaml_skills

    report = validate_repository(REPO_ROOT, strict=True, require_skills=True, builtin_collisions=True)
    assert report["ok"] is True, f"validate --strict failed: {report['errors']}"
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["skills_checked"] == len(CANONICAL_SKILLS)


@pytest.mark.parametrize(
    "skill_name",
    CANONICAL_SKILLS,
)
def test_skill_cli_invocation_and_resolution_order(skill_name: str) -> None:
    skill_md = REPO_ROOT / "skills" / skill_name / "SKILL.md"
    text = skill_md.read_text(encoding="utf-8")
    assert "../../scripts/lcb.py" in text
    assert "./scripts/lcb.py" in text
    assert "$LCB_BIN" in text
    assert "python3 <lcb_root>/scripts/lcb.py --repo ." in text


_ANCHOR_HARDCODES_RE = re.compile(
    r"(?:\b(?:oxlint|vitest|verify-export-jsdoc|verify-plugin-record-callers"
    r"|SESSION_FORMAT_VERSION|README\.zh\.md|README\.i18n\.yaml|pnpm\s+install|59s)\b"
    r"|tools/result|turn/end|\bask_question\b)"
)


@pytest.mark.parametrize(
    "skill_name",
    CANONICAL_SKILLS,
)
def test_skill_descriptions_fit_zcode_window_and_avoid_anchor_hardcodes(skill_name: str) -> None:
    skill_md = REPO_ROOT / "skills" / skill_name / "SKILL.md"
    raw = skill_md.read_text(encoding="utf-8")
    fm, _, _ = _parse_frontmatter(raw)
    assert fm is not None
    desc = str(fm.get("description") or "").strip()
    assert len(desc) <= 245, f"{skill_name} description exceeds 245 chars ({len(desc)})"
    assert "Do NOT use for" in desc, f"{skill_name} description must keep full 'Do NOT use for' filter <=245 chars"
    assert not _ANCHOR_HARDCODES_RE.search(raw), f"Anchor-repo hardcode found in {skill_name}"
