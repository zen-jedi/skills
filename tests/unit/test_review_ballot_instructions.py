"""Ballot v5 decision-contract prompt and expand round-trips (accessibility refinement, 2026-12-12).

The v5 prompt must be self-contained and neutral: a schema-valid sample answer,
guidance only for the row types actually present, equal endorsement and
dispute/abstain paths, and expected/observed evidence with a stable component
and line. Relation-specific discussion and the "name conversion" corpus hint are
dropped from P-only packets. The examples are ordinary, benign and independently
invented (a numeric clamp rule and a title-to-slug converter).
"""

from __future__ import annotations

import json

from lib import review_packet


def _packet(**overrides):
    packet = {
        "mode": "blind",
        "ballot_version": 5,
        "sha": "0" * 40,
        "options": [
            {
                "component": "rates.py::clamp",
                "line": 3,
                "status": "defect",
                "behavior": "clamp(11, 0, 10) | expected 10 | observed 11",
            }
        ],
        "topics": [
            {
                "component": "slug.py::slugify",
                "line": 2,
                "contract": "Join words of a title with single hyphens.\n\n    >>> slugify('Hello World')\n    'hello-world'",
                "code": "2: def slugify(title):\n3:     return '-'.join(title.lower().split())",
                "samples": [("slugify('Hello World')", "'hello-world'")],
            }
        ],
        "relations": [
            {
                "component": "slug.py::slugify",
                "line": 3,
                "status": "defect",
                "behavior": "slugify('a  b') -> 'a--b' | caller expectation: 'a-b' | distinct title collapsed",
            }
        ],
        "clues": [],
        "coverage": {"modules_without_public_claims": [], "budget_exhausted": 0},
        "selected": ["rates.py", "slug.py"],
    }
    packet.update(overrides)
    return packet


def test_v5_mixed_packet_prompt_sample_and_positive_vote():
    """A mixed P/R/W packet states each decision rule once, keeps the executable
    expected/observed evidence with its component and line, and its printed
    Shape line is a literal, schema-valid answer that itself passes expand."""
    packet = _packet()
    text = review_packet.prompt(packet)
    shape = next(line for line in text.splitlines() if line.startswith("Shape:"))
    sample = json.loads(shape.removeprefix("Shape: ").rstrip("."))
    assert sample["packet"] == review_packet.packet_id(packet)
    # The sample itself is a valid, if empty, ballot: it expands without error.
    assert review_packet.expand(packet, json.dumps(sample)) == {
        "findings": [],
        "unverified_extra": [],
        "gaps": [],
    }
    assert "P1 rates.py::clamp line 3: defect clamp(11, 0, 10) -> 11 (expected 10)" in text
    assert "R1 slug.py::slugify line 3:" in text
    assert "W3 slug.py::slugify line 2: slugify('Hello World') -> 'hello-world'" in text
    assert "adding its ID to accept" in text and "leave it out" in text  # both paths stated
    reply = {"packet": review_packet.packet_id(packet), "accept": ["PUBLIC", "R1", "W3"], "gaps": []}
    out = review_packet.expand(packet, json.dumps(reply))
    assert [f["component"] for f in out["findings"]] == [
        "rates.py::clamp",
        "slug.py::slugify",
        "slug.py::slugify",
    ]
    assert all(f["provenance"] == review_packet.PROVENANCE_REPLAYED for f in out["findings"])
    assert out["gaps"] == []


def test_v5_dispute_and_abstain_paths_expand():
    """Omitting an unsupported P with a reason, and declining an R while recording
    a substantive hold-out in gaps, both expand without inventing evidence, and
    the reply stays bound to the packet id."""
    packet = _packet()
    pid = review_packet.packet_id(packet)
    reply = {
        "packet": pid,
        "accept": ["R1"],
        "omit": ["P1"],
        "gaps": ["W3: no oracle output for slugify('Hello World') in the packet evidence"],
    }
    out = review_packet.expand(packet, json.dumps(reply))
    assert [f["component"] for f in out["findings"]] == ["slug.py::slugify"]
    assert out["gaps"] == ["W3: no oracle output for slugify('Hello World') in the packet evidence"]
    # A bare dispute without a stated reason still expands, but the empty-ballot
    # route is the honest answer when the evidence is insufficient.
    out = review_packet.expand(packet, json.dumps({"packet": pid, "accept": [], "gaps": ["insufficient evidence"]}))
    assert out["findings"] == [] and out["gaps"] == ["insufficient evidence"]
    try:
        review_packet.expand(packet, json.dumps({**reply, "packet": "0" * 16}))
        raised = False
    except ValueError as error:
        raised = "different review packet" in str(error)
    assert raised


def test_v5_p_only_packet_drops_relation_guidance():
    """With only public assertions the packet asks no question about functional
    loss, mentions no R or W rules, and omits the corpus-specific name-conversion
    hint while keeping the expected/observed evidence and the omit path."""
    packet = _packet(
        options=[
            {
                "component": "rates.py::clamp",
                "line": 3,
                "status": "guarded",
                "behavior": "clamp(-1, 0, 10) | expected 0 | observed 0",
            }
        ],
        topics=[],
        relations=[],
        selected=["rates.py"],
    )
    text = review_packet.prompt(packet)
    assert "functional loss" not in text and "name conversion" not in text
    assert "R rows are" not in text and "W rows are" not in text
    assert "name its ID in omit" in text  # the P dispute path survives
    assert "P1 rates.py::clamp line 3: guarded clamp(-1, 0, 10) -> 0 (expected 0)" in text
    reply = {"packet": review_packet.packet_id(packet), "accept": ["PUBLIC"], "omit": ["P1"], "gaps": ["unreplayed"]}
    out = review_packet.expand(packet, json.dumps(reply))
    assert out["findings"] == [] and out["gaps"] == ["unreplayed"]


def test_v5_empty_packet_and_legacy_versions_unchanged():
    """An empty v5 packet prints no row-type rules at all, and v1/v4 prompts keep
    their previous wording, including the legacy relation guide and hint."""
    empty = _packet(options=[], topics=[], relations=[], selected=[])
    text = review_packet.prompt(empty)
    assert "P rows are" not in text and "R rows are" not in text and "W rows are" not in text
    assert review_packet.packet_id(empty) in text
    out = review_packet.expand(empty, json.dumps({"packet": review_packet.packet_id(empty), "accept": [], "gaps": []}))
    assert out == {"findings": [], "unverified_extra": [], "gaps": []}

    v4 = _packet()
    v4["ballot_version"] = 4
    legacy = review_packet.prompt(v4)
    assert "including name conversion" in legacy
    assert "PUBLIC endorses all P checks" in legacy

    v1 = _packet()
    v1.pop("ballot_version")
    plain = review_packet.prompt(v1)
    assert "keep" in plain and "PUBLIC" not in plain
