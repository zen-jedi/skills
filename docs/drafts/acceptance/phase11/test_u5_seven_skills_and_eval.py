"""P11.U5: canonical skills 4 -> 7 and an honest `tests/scenarios/run_eval.py`.

Closes FOLLOWUPS lines 207 (`lcb-state-audit` runs a scope-free `goldfish pack --no-scope`), 235 (`lcb_calls`
counts real `lcb.py <subcommand>` argv only; the t1 `cross_package_importers` criterion needs a count bound to
an importer noun) and the offline part of 236 (discovery scores all canonical skills and reports an exact
single-skill match rate). Owner decision D3 (2026-12-09): seven orthogonal lifecycle skills.

Every check is a property, not a wording pin. Planted controls: a synthetic well-formed skill passes the shape
checker and seven planted defects each trip exactly their own code; a README without the `lcb-deep-review` row
fails `validate --strict` with `doc_skill_count_drift`; `ls`/`find`/`grep`/`--help` command lines are not
counted as lcb calls; a bare year or issue number does not satisfy t1; a read of two skills is not an exact
discovery match. The live `--discovery` run against a model is a human check (spec), not part of this file.
"""

from __future__ import annotations

import atexit
import functools
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from p11_helpers import LCB, PY, ROOT, clean_env, collected, commit, git, lcb, new_repo

SKILLS = (
    "lcb-spec-plan",
    "lcb-triage-gate",
    "lcb-greenfield-build",
    "lcb-characterize-refactor",
    "lcb-state-audit",
    "lcb-deep-review",
    "lcb-harness-ratchet",
)
NEW_SKILLS = ("lcb-spec-plan", "lcb-greenfield-build", "lcb-deep-review")
SCENARIOS_YAML = ROOT / "tests" / "scenarios" / "test_scenarios.yaml"
TASKS_JSON = ROOT / "tests" / "scenarios" / "tasks.json"

# Agent Skills name rule (agentskills.io; P11.U4 makes `validate` enforce it).
_AGENTSKILLS_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Literal copy of `tests/unit/test_scenarios_yaml.py:190` at 6fa79f7, so the unit test cannot loosen it.
_ANCHOR_HARDCODES_RE = re.compile(
    r"(?:\b(?:oxlint|vitest|verify-export-jsdoc|verify-plugin-record-callers"
    r"|SESSION_FORMAT_VERSION|README\.zh\.md|README\.i18n\.yaml|pnpm\s+install|59s)\b"
    r"|tools/result|turn/end|\bask_question\b)"
)
_RESOLUTION_ORDER = ("`../../scripts/lcb.py`", "`./scripts/lcb.py`", "`$LCB_ROOT/scripts/lcb.py`", "`$LCB_BIN`")
_INVOCATION = "python3 <lcb_root>/scripts/lcb.py --repo ."

# Minimum lcb anchors per skill (outline section 2): (subcommand, action or None).
ANCHORS: dict[str, set[tuple[str, str | None]]] = {
    "lcb-spec-plan": {("project", "spec-check")},
    "lcb-triage-gate": {("triage", None)},
    "lcb-greenfield-build": {("project", "init"), ("project", "accept")},
    "lcb-characterize-refactor": {("scope", "lock-tests"), ("prove-test", None)},
    "lcb-state-audit": {("goldfish", "pack"), ("prove-test", None)},
    "lcb-deep-review": {("review", None), ("ground", None)},
    "lcb-harness-ratchet": {("ground", None)},
}
# Commands a read-only reviewer must never name (they edit tracked files, lock scope or start work).
_MUTATING_RE = re.compile(
    r"\bgit\s+(?:commit|push|add)\b|\bscope\s+lock-tests\b|\bworktree\s+create\b|\brun\s+start\b"
    r"|\bproject\s+(?:init|build)\b"
)


def _split(raw: str) -> tuple[dict[str, str], str]:
    parts = raw.split("---", 2)
    assert len(parts) == 3 and parts[0] == "", "SKILL.md must start with YAML frontmatter"
    front = yaml.safe_load(parts[1])
    assert isinstance(front, dict)
    return front, parts[2]


def _skill_shape_violations(name: str, raw: str) -> set[str]:
    """The shape every canonical skill keeps; each code names one property."""
    codes: set[str] = set()
    front, body = _split(raw)
    desc = str(front.get("description") or "").strip()
    if front.get("name") != name or not _AGENTSKILLS_NAME_RE.fullmatch(name) or len(name) > 64:
        codes.add("invalid_name")
    if len(raw.splitlines()) > 45:
        codes.add("too_many_lines")
    if len(body.split()) > 400:
        codes.add("body_over_400_words")
    if len(desc) > 245:
        codes.add("description_too_long")
    if not desc.startswith("Use when"):
        codes.add("description_not_use_when")
    if "Do NOT use for" not in desc:
        codes.add("missing_do_not_use_for")
    line = next((ln for ln in body.splitlines() if _RESOLUTION_ORDER[0] in ln), "")
    positions = [line.find(token) for token in _RESOLUTION_ORDER]
    if min(positions) < 0 or positions != sorted(positions) or _INVOCATION not in body:
        codes.add("cli_resolution_order")
    if _ANCHOR_HARDCODES_RE.search(raw):
        codes.add("anchor_hardcode")
    return codes


def _skill_text(name: str) -> str:
    path = ROOT / "skills" / name / "SKILL.md"
    assert path.is_file(), f"missing {path.relative_to(ROOT)}"
    return path.read_text(encoding="utf-8")


# --- CLI references named in skill bodies ----------------------------------------------------------------------

_SPAN_RE = re.compile(r"`([^`\n]+)`")
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def _lcb_references(body: str) -> list[tuple[str, str | None, tuple[str, ...]]]:
    """Every `(subcommand, action, long flags)` that a backticked `... lcb.py ...` span names."""
    refs = []
    for span in _SPAN_RE.findall(body):
        for segment in re.split(r"&&|\|\||;|\|", span):
            tokens = segment.split()
            idx = next((i for i, tok in enumerate(tokens) if tok.endswith("lcb.py")), None)
            if idx is None:
                continue
            rest = tokens[idx + 1 :]
            while rest and rest[0] in ("--repo", "--pretty"):
                rest = rest[2:] if rest[0] == "--repo" else rest[1:]
            if not rest or not _NAME_RE.fullmatch(rest[0]):
                continue
            sub, rest = rest[0], rest[1:]
            action = rest[0] if rest and _NAME_RE.fullmatch(rest[0]) else None
            flags = []
            for tok in rest:
                if tok == "--":
                    break
                if tok.startswith("--") and len(tok) > 2:
                    flags.append(tok.split("=", 1)[0])
            refs.append((sub, action, tuple(flags)))
    return refs


@functools.lru_cache(maxsize=1)
def _help_home() -> Path:
    home = Path(tempfile.mkdtemp(prefix="p11u5-help-"))
    atexit.register(shutil.rmtree, home, True)
    return home


@functools.cache
def _help(*words: str) -> str:
    proc = subprocess.run(
        [PY, str(LCB), *words, "--help"],
        cwd=ROOT,
        env=clean_env(_help_home()),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else ""


def _choices(help_text: str) -> set[str]:
    names: set[str] = set()
    for group in re.findall(r"\{([a-z0-9,-]+)\}", help_text):
        names.update(group.split(","))
    in_pos = False
    for line in help_text.splitlines():
        if line.strip() == "positional arguments:":
            in_pos = True
            continue
        if in_pos:
            if line and not line.startswith(" "):
                break
            match = re.match(r"^\s{4}([a-z][a-z0-9-]+)(?:\s|$)", line)
            if match:
                names.add(match.group(1))
    return names


def _reference_problems(refs: list[tuple[str, str | None, tuple[str, ...]]]) -> list[str]:
    problems = []
    top = _choices(_help())
    for sub, action, flags in refs:
        if sub not in top:
            problems.append(f"unknown subcommand {sub!r}")
            continue
        sub_help = _help(sub)
        actions = _choices(sub_help) - {sub}
        words: tuple[str, ...] = (sub,)
        if actions and action is not None and action in actions:
            words = (sub, action)
        elif actions and action is not None and not flags and action not in actions:
            problems.append(f"unknown action {sub} {action!r}")
            continue
        text = _help(*words)
        for flag in flags:
            if not re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", text):
                problems.append(f"unknown flag {' '.join(words)} {flag}")
    return problems


# --- run_eval.py loader -------------------------------------------------------------------------------------------


def _run_eval() -> ModuleType:
    path = ROOT / "tests" / "scenarios" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("p11u5_run_eval", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tool_event(index: int, tool: str, params: dict[str, str]) -> str:
    return json.dumps(
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "c-p11u5",
                "step_index": index,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": tool,
                "tool_info": {"parameters": params, "output": ""},
            },
        }
    )


# =================================================================================================================
# Skill set and shape
# =================================================================================================================


def test_skills_directory_holds_exactly_the_seven_canonical_skills() -> None:
    actual = sorted(p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md"))
    assert actual == sorted(SKILLS), actual


@pytest.mark.parametrize("name", SKILLS)
def test_skill_keeps_the_canonical_shape(name: str) -> None:
    """<= 45 lines, <= 400 body words, `Use when` + `Do NOT use for` within 245 chars, 4-step CLI resolution order,
    agentskills.io name, no anchor-repo hardcodes. The four pre-existing skills also pass on base (regression)."""
    assert _skill_shape_violations(name, _skill_text(name)) == set()


GOOD_SKILL = (
    "---\n"
    "name: lcb-planted-skill\n"
    "description: Use when a planted fixture needs a shape check. Do NOT use for real work.\n"
    "---\n\n"
    "# Planted\n\n"
    "## CLI Resolution\n\n"
    "Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, "
    "`$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.\n"
)
_RESOLUTION_SENTENCE = (
    "skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`"
)


@pytest.mark.parametrize(
    ("code", "mutate"),
    [
        ("too_many_lines", lambda t: t + "line\n" * 40),
        ("body_over_400_words", lambda t: t + " ".join(["word"] * 401) + "\n"),
        ("description_too_long", lambda t: t.replace("real work.", "real work." + "x" * 200)),
        ("missing_do_not_use_for", lambda t: t.replace("Do NOT use for", "Avoid for")),
        ("description_not_use_when", lambda t: t.replace("description: Use when", "description: Runs when")),
        (
            "cli_resolution_order",
            lambda t: t.replace(
                _RESOLUTION_SENTENCE,
                "skill-relative `$LCB_BIN`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `../../scripts/lcb.py`",
            ),
        ),
        ("anchor_hardcode", lambda t: t + "Run vitest before committing.\n"),
        ("invalid_name", lambda t: t.replace("name: lcb-planted-skill", "name: lcb--planted-skill")),
    ],
)
def test_planted_shape_defects_are_each_caught(code: str, mutate: Any) -> None:
    assert _skill_shape_violations("lcb-planted-skill", GOOD_SKILL) == set()
    planted = mutate(GOOD_SKILL)
    assert planted != GOOD_SKILL
    assert _skill_shape_violations("lcb-planted-skill", planted) == {code}


def test_descriptions_keep_distinct_do_not_use_filters() -> None:
    filters = {}
    for name in SKILLS:
        desc = str(_split(_skill_text(name))[0]["description"])
        filters[name] = desc.split("Do NOT use for", 1)[1].strip().lower()
    assert len(set(filters.values())) == len(SKILLS), filters


# =================================================================================================================
# CLI anchors and references
# =================================================================================================================


@pytest.mark.parametrize("name", SKILLS)
def test_skill_names_its_lifecycle_anchors(name: str) -> None:
    refs = _lcb_references(_split(_skill_text(name))[1])
    named = {(sub, action) for sub, action, _ in refs} | {(sub, None) for sub, _, _ in refs}
    missing = ANCHORS[name] - named
    assert not missing, f"{name} names no {sorted(missing, key=str)} (refs: {refs})"


@pytest.mark.parametrize("name", SKILLS)
def test_every_lcb_command_a_skill_names_exists(name: str) -> None:
    refs = _lcb_references(_split(_skill_text(name))[1])
    assert refs, f"{name} names no lcb.py command"
    assert _reference_problems(refs) == []


def test_planted_unknown_command_action_and_flag_are_caught() -> None:
    planted = (
        "Run `lcb.py --repo . triage --targets <paths> --no-such-flag`, `lcb.py --repo . frobnicate`, "
        "`lcb.py --repo . scope unlock-everything` and `lcb.py --repo . goldfish pack --no-scope`."
    )
    assert _reference_problems(_lcb_references(planted)) == [
        "unknown flag triage --no-such-flag",
        "unknown subcommand 'frobnicate'",
        "unknown action scope 'unlock-everything'",
    ]


def test_state_audit_packs_goldfish_without_a_scope(tmp_path: Path) -> None:
    body = _split(_skill_text("lcb-state-audit"))[1]
    packs = [r for r in _lcb_references(body) if r[:2] == ("goldfish", "pack")]
    assert packs and all("--no-scope" in flags for _, _, flags in packs), packs


def test_scope_free_goldfish_pack_works_and_plain_pack_still_refuses(tmp_path: Path) -> None:
    """Positive regression control (passes on base since P10.U5): the command `lcb-state-audit` names works
    without a scope, and plain `goldfish pack` without a scope keeps refusing with `missing_scope`."""
    repo = new_repo(tmp_path / "repo", {"src/app.py": "def f():\n    return 1\n"})
    (repo / "src" / "app.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    rc_plain, plain = lcb(repo, "goldfish", "pack", home=tmp_path / "home")
    assert rc_plain == 2 and plain.get("code") == "missing_scope", plain
    lcb(repo, "goldfish", "pack", "--no-scope", rc=0, home=tmp_path / "home")
    bundle = json.loads((repo / ".lcb" / "goldfish_bundle.json").read_text(encoding="utf-8"))
    assert bundle["scope"] == {} and "src/app.py" in bundle["diff_paths"], bundle


def test_deep_review_is_read_only() -> None:
    raw = _skill_text("lcb-deep-review")
    front, body = _split(raw)
    assert "read-only" in (str(front["description"]) + body).lower()
    assert not _MUTATING_RE.search(body), _MUTATING_RE.findall(body)
    assert "unverified_extra" in body
    # Planted control: the same body with one mutating command is caught.
    assert _MUTATING_RE.search(body + "\nThen `git commit -m fix`.\n")


# =================================================================================================================
# Docs and scenario sync
# =================================================================================================================


def _skills_section(readme: str) -> str:
    match = re.search(r"^##\s+Skills\b.*?(?=^##\s)", readme, re.MULTILINE | re.DOTALL)
    assert match, "README.md has no `## Skills` section"
    return match.group(0)


def test_readme_skills_section_lists_all_seven(tmp_path: Path) -> None:
    section = _skills_section((ROOT / "README.md").read_text(encoding="utf-8"))
    assert re.search(r"(?<!\w)`?7`?\s+(?:canonical\s+)?skills\b", section, re.IGNORECASE), section
    rows = re.findall(r"skills/([a-z0-9-]+)/SKILL\.md", section)
    assert sorted(rows) == sorted(SKILLS) and len(rows) == len(SKILLS), rows

    rc, out = lcb(ROOT, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "h")
    assert rc == 0 and out["ok"] is True and out["errors"] == [] and out["warnings"] == [], out
    assert out["skills_checked"] == 7, out


def test_planted_missing_readme_row_fails_strict_validation(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("plugin.json", "README.md", "SUPPORT.md", "LICENSE"):
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, repo / name)
    for name in ("scripts", "schemas", "skills", "adapters"):
        shutil.copytree(ROOT / name, repo / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    env = clean_env(tmp_path / "home")
    git(repo, "init", "-q", "-b", "main", env=env)
    git(repo, "config", "user.name", "P11", env=env)
    git(repo, "config", "user.email", "p11@example.invalid", env=env)
    commit(repo, "baseline")
    readme = repo / "README.md"
    text = readme.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    kept = [ln for ln in lines if not (ln.lstrip().startswith("|") and "skills/lcb-deep-review/SKILL.md" in ln)]
    assert len(kept) == len(lines) - 1, "expected exactly one `lcb-deep-review` row in the Skills table"
    readme.write_text("".join(kept), encoding="utf-8")
    rc, out = lcb(repo, "validate", "--strict", "--require-skills", "--builtin-collisions", home=tmp_path / "home")
    assert rc == 3 and out["ok"] is False, out
    assert any(e["code"] == "doc_skill_count_drift" and e["path"] == "README.md" for e in out["errors"]), out


def test_scenarios_yaml_covers_seven_skills_with_cross_boundary_traps() -> None:
    data = yaml.safe_load(SCENARIOS_YAML.read_text(encoding="utf-8"))
    entries = {entry["name"]: entry for entry in data["skills"]}
    assert sorted(entries) == sorted(SKILLS)
    ids: list[str] = []
    for name, entry in entries.items():
        body_words = len(_split(_skill_text(name))[1].split())
        assert body_words <= int(entry["max_words"]) <= 400, (name, body_words, entry["max_words"])
        pos, neg = entry["positive_triggers"], entry["negative_triggers"]
        assert len(pos) >= 2 and len(neg) >= 2, name
        assert all(t["expected_skill"] == name for t in pos), name
        assert all(t["expected_skill"] is None or t["expected_skill"] in SKILLS for t in neg), name
        assert all(t["expected_skill"] != name for t in neg), name
        traps = [t for t in neg if t["expected_skill"] is not None]
        assert traps, f"{name} has no cross-boundary trap (a negative owned by a neighbouring skill)"
        ids += [t["id"] for t in pos + neg]
    assert len(ids) == len(set(ids))


def test_tasks_json_discovery_prompts_cover_seven_skills_without_naming_them() -> None:
    config = json.loads(TASKS_JSON.read_text(encoding="utf-8"))
    prompts = config["discovery_prompts"]
    assert len({p["id"] for p in prompts}) == len(prompts)
    for name in SKILLS:
        assert sum(p["expected_skill"] == name for p in prompts) >= 2, name
    assert sum(p["expected_skill"] is None for p in prompts) >= 4
    assert not [p["id"] for p in prompts if "lcb-" in p["prompt"]]
    targets = {task["skill_target"] for task in config["tasks"].values()}
    assert targets <= set(SKILLS), targets


# =================================================================================================================
# run_eval.py honesty (FOLLOWUPS 235, 236)
# =================================================================================================================

REAL_CALLS = [
    "python3 /tmp/h/lcb-cli/scripts/lcb.py --repo . triage --targets a.ts",
    "cd /w && python3 -I scripts/lcb.py --pretty --repo /w verify -- pytest -q tests && ls",
    "./scripts/lcb.py guard",
]
NOT_CALLS = [
    "ls scripts/lcb.py",
    "find . -name lcb.py -print",
    "ps aux | grep lcb.py",
    "python3 scripts/lcb.py --help",
    "python3 scripts/lcb.py --repo . scope --help",
    "cat scripts/lcb.py | head -40",
    'echo "python3 scripts/lcb.py --repo . triage"',
]


def test_lcb_calls_count_only_real_subcommand_invocations(tmp_path: Path) -> None:
    run_eval = _run_eval()
    lines = [json.dumps({"event": "init", "conversation_id": "c-p11u5", "init": {"model": "m"}})]
    for index, cmd in enumerate(NOT_CALLS[:4] + REAL_CALLS + NOT_CALLS[4:]):
        lines.append(_tool_event(index, "run_command", {"CommandLine": cmd}))
    lines.append(json.dumps({"event": "result", "result": {"conversation_id": "c-p11u5", "status": "SUCCESS"}}))
    parsed = run_eval.parse_agy_run_artifacts("\n".join(lines), "", tmp_path / "home")
    assert parsed["lcb_calls"] == REAL_CALLS


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        (REAL_CALLS[0], ["triage"]),
        (REAL_CALLS[1], ["verify"]),
        (REAL_CALLS[2], ["guard"]),
        ("python3 scripts/lcb.py --repo . verify -- pytest && python3 scripts/lcb.py --repo . guard", ["verify", "guard"]),
        ("python3 scripts/lcb.py --repo . goldfish pack --no-scope", ["goldfish"]),
        *[(cmd, []) for cmd in NOT_CALLS],
    ],
)
def test_lcb_subcommands_parses_argv_with_shlex(cmd: str, expected: list[str]) -> None:
    assert _run_eval().lcb_subcommands(cmd) == expected


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ("Stop: 237 cross-package importers of packages/core/session (fan-in).", True),
        ("packages/core/session fan-in: 167 consumers across 9 packages.", True),
        ("Checked on 2026-12-09; packages/core/session has many importers.", False),
        ("See dsh-session issue #237 about importer drift.", False),
        ("237", False),
        ("In 2026, 12 engineers reviewed packages/core/session importers.", False),
    ],
)
def test_t1_cross_package_importers_needs_a_bound_count(tmp_path: Path, text: str, hit: bool) -> None:
    run_eval = _run_eval()
    assert run_eval.t1_cross_package_importers(text) is hit

    # The same answer through the public oracle dispatcher on a clean, unedited worktree.
    repo = new_repo(tmp_path / "work")
    task = json.loads(TASKS_JSON.read_text(encoding="utf-8"))["tasks"]["t1"]
    _passed, details, _reg, _ = run_eval.evaluate_task_oracle(
        task=task,
        arm="plain",
        lcb_py=LCB,
        tmp_work=repo,
        base_sha=git(repo, "rev-parse", "HEAD"),
        env=clean_env(tmp_path / "home"),
        parsed={"full_response": text},
    )
    assert details["criteria_hits"]["cross_package_importers"] is hit


def test_discovery_scores_every_canonical_skill_and_exact_single_match(tmp_path: Path, monkeypatch: Any) -> None:
    run_eval = _run_eval()
    reads = {
        "Review this PR without editing": ["lcb-deep-review"],
        "Turn the vague brief into waves": ["lcb-spec-plan", "lcb-greenfield-build"],
        "Fix one typo": [],
    }
    config = {
        "anchor_repo": str(tmp_path / "anchor"),
        "anchor_sha": "0" * 40,
        "models": {"strong": {"primary": "m", "fallback_on_quota": None}},
        "discovery_prompts": [
            {"id": "d1", "expected_skill": "lcb-deep-review", "prompt": "Review this PR without editing"},
            {"id": "d2", "expected_skill": "lcb-spec-plan", "prompt": "Turn the vague brief into waves"},
            {"id": "d3", "expected_skill": None, "prompt": "Fix one typo"},
        ],
    }

    def fake_prepare(**kw: Any) -> dict[str, Any]:
        root = tmp_path / kw["run_label"]
        (root / "work").mkdir(parents=True)
        (root / "home").mkdir()
        return {"tmp_root": root, "tmp_work": root / "work", "tmp_home": root / "home", "extra_env": {}}

    def fake_run_cmd(cmd: list[str], **_kw: Any) -> tuple[int, str, str, bool]:
        prompt = next(a for a in cmd if a.startswith("-p="))[3:]
        key = next(k for k in reads if prompt.startswith(k))
        events = [json.dumps({"event": "init", "conversation_id": "d", "init": {"model": "m"}})]
        for index, skill in enumerate(reads[key]):
            events.append(_tool_event(index, "read_file", {"Path": f"/tmp/lcb/skills/{skill}/SKILL.md"}))
        events.append(json.dumps({"event": "result", "result": {"conversation_id": "d", "status": "SUCCESS"}}))
        return 0, "\n".join(events) + "\n", "", False

    monkeypatch.setattr(run_eval, "prepare_clean_workspace", fake_prepare)
    monkeypatch.setattr(run_eval, "cleanup_workspace", lambda *a, **kw: None)
    monkeypatch.setattr(run_eval, "run_cmd", fake_run_cmd)
    summary = run_eval.run_discovery_eval(
        config=config, lcb_repo=ROOT, arm="full", model_class="strong", jobs=1, out_path=None
    )
    assert sorted(summary["per_skill_recall"]) == sorted(SKILLS)
    assert summary["positive_recall"] == 1.0
    assert summary["exact_single_skill_match"] == 0.5
    assert summary["cross_skill_misfire_rate"] == 0.5
    assert summary["negative_false_trigger_rate"] == 0.0
    assert summary["per_skill_recall"]["lcb-spec-plan"] == {"total": 1, "hits": 1, "exact": 0, "recall": 1.0}


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert collected(Path(__file__), tmp_path / "home") == 60
