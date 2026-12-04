"""P5.U5: the final qualification record (new; checks U5's Contract against files U5 ports from 0be12d3)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote

import pytest
from p5_helpers import REPO_ROOT

MATRIX = REPO_ROOT / "tests" / "scenarios" / "release_matrix"
FINAL = REPO_ROOT / "tests" / "scenarios" / "results" / "release_matrix_caller"
NETWORKX_PACKET = "05ae712be26a53fd"
# caller.json pins the final candidate, its blind variant and the protocol; frozen with phase 5.
CALLER_SHA256 = "b2d6b553ec04a8779f97df926389fe9ebbbbe4fc6cb26d318baacc27e0295f04"
COLD_RUNS = ("live matrix, cold", "independent cold", "publish seal")

_FENCE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.MULTILINE | re.DOTALL)
_CODE = re.compile(r"`[^`\n]+`")
_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*)?\)")
_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:")


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _runs() -> list[dict]:
    return [json.loads(line) for line in (FINAL / "runs.jsonl").read_text(encoding="utf-8").splitlines() if line]


def _relative_links(doc: Path) -> list[str]:
    text = _CODE.sub("", _FENCE.sub("", doc.read_text(encoding="utf-8")))
    targets = (m.group(1) for m in _LINK.finditer(text))
    return [t for t in targets if not t.lower().startswith(_SCHEMES) and not t.startswith("#")]


def test_support_carries_the_frozen_section_before_the_tier_tables() -> None:
    support = (REPO_ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    section = (REPO_ROOT / "docs" / "specs" / "phase-5-support.md").read_text(encoding="utf-8").rstrip("\n")
    assert section.startswith("## GLM-5.3 same-SHA review qualification")
    assert support.count(section) == 1, "SUPPORT.md does not contain docs/specs/phase-5-support.md verbatim"
    tiers = re.search(r"^## Tier ", support, re.MULTILINE)
    assert tiers, "SUPPORT.md lost its tier tables"
    assert support.index(section) + len(section) <= tiers.start(), "the section must come before the tier tables"


@pytest.mark.parametrize("name", ["SUPPORT.md", "README.md"])
def test_every_relative_link_resolves_in_the_tree(name: str) -> None:
    doc = REPO_ROOT / name
    links = _relative_links(doc)
    assert links, f"{name} has no relative links to check"
    broken = []
    for link in links:
        target = (doc.parent / unquote(link.split("#", 1)[0].split("?", 1)[0])).resolve()
        if not target.is_relative_to(REPO_ROOT) or not target.exists():
            broken.append(link)
    assert not broken, f"{name}: links that do not resolve in the tree: {sorted(set(broken))}"


def test_the_final_matrix_has_63_cells_and_its_published_scores() -> None:
    runs = _runs()
    assert len(runs) == len({r["id"] for r in runs}) == 63
    candidate = _json(FINAL / "summary.json")["arms"]["candidate"]
    for route, (passed, n) in {"blind": (3, 3), "named": (3, 3), "build": (14, 15)}.items():
        cells = [r for r in runs if r["arm"] == "candidate" and r["route"] == route]
        assert (candidate[route]["pass"], candidate[route]["n"]) == (passed, n), route
        assert (sum(r["pass"] for r in cells), len(cells)) == (passed, n), route
    blind = [r for r in runs if r["arm"] == "candidate" and r["route"] == "blind"]
    # 3/3 blind repositories: one passing cell for each pinned review repository.
    assert sorted(r["task"] for r in blind) == sorted(_json(MATRIX / "protocol.json")["reviews"])
    # 40/40 required blind behaviours: every held-out label of the three cells, resolved to its truth.
    labels = [label for r in blind for label in r["labels"].values()]
    assert len(labels) == 40
    assert sum(label["truth"] == "defect" for label in labels) == 20
    wrong = [label for label in labels if label["final"] != label["truth"]]
    assert not wrong, wrong
    assert candidate["blind"]["final"]["resolved"] == len(labels) - len(wrong) == 40


def test_the_final_results_match_the_ported_protocol_and_caller() -> None:
    protocol_bytes = (MATRIX / "protocol.json").read_bytes()
    assert hashlib.sha256((MATRIX / "caller.json").read_bytes()).hexdigest() == CALLER_SHA256
    caller = _json(MATRIX / "caller.json")
    assert caller["protocol_sha256"] == hashlib.sha256(protocol_bytes).hexdigest()
    runs = _runs()
    assert caller["fresh_cells"] == len(runs)
    assert _json(FINAL / "candidate-tests.json")["candidate"] == caller["candidate"]
    variants = {
        step["model"].get("variant")
        for r in runs
        if r["arm"] == "candidate" and r["route"] == "blind"
        for session in r["usage"]
        for step in session["steps"]
    }
    assert variants == {caller["blind_variant"]["id"]}


def test_the_networkx_same_sha_record_names_one_packet_for_three_fresh_executions() -> None:
    snapshot = _json(MATRIX / "protocol.json")["reviews"]["networkx"]["snapshot"]
    records = _json(FINAL / "same-sha.json")
    cold = [r for r in records if r["mode"] in COLD_RUNS]
    assert sorted(r["mode"] for r in cold) == sorted(COLD_RUNS), "one record for each fresh execution"
    for record in cold:
        assert record["sha"] == snapshot, record["mode"]
        assert record["packet_sha256"][:16] == NETWORKX_PACKET, record["mode"]
