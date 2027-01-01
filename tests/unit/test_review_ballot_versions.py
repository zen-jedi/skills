"""New review packets keep the released ballot version 5, byte for byte.

Packets of older versions can still be expanded. Version 6 was removed on
2027-01-01 (docs/adr/0003-blind-review.md): its packets are refused by name.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import review_packet


def _param_repo(path, wrong=False):
    """An ordinary module without doctests plus a parametrized paired test."""
    return init_git_repo(
        path,
        files={
            "invoice.py": (
                "def total(price, tax_rate):\n"
                '    """Add the tax to a price."""\n'
                "    return round(price + price * tax_rate, 2)\n"
            ),
            "tests/test_invoice.py": (
                "import pytest\n"
                "from invoice import total\n\n"
                "@pytest.mark.parametrize('price,rate,want', "
                f"[(100, 0.07, {999.0 if wrong else 107.0}), (50, 0.1, 55.0)])\n"
                "def test_total(price, rate, want):\n"
                "    assert total(price, rate) == want\n"
            ),
        },
    )


def test_plain_module_without_doctest_is_a_gap(tmp_path):
    """A paired test alone does not select a module: only documented ones are."""
    repo = _param_repo(tmp_path / "classic", wrong=True)
    call = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", str(repo), "review", "packet", "--ref", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    packet = json.loads(call.stdout)["packet"]
    assert packet["ballot_version"] == 5 and packet["selected"] == [] and packet["options"] == []
    assert packet["coverage"]["no_executable_docstring"] == 2


def test_old_v5_packet_still_expands_with_same_identity():
    """An envelope saved by the released v5 code expands unchanged: the packet
    id, prompt and findings are stable across the new release."""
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
        "topics": [], "relations": [], "clues": [],
        "coverage": {"modules_without_public_claims": [], "budget_exhausted": 0},
        "selected": ["rates.py"],
    }
    pid = review_packet.packet_id(packet)
    result = review_packet.expand(packet, json.dumps({"packet": pid, "accept": ["PUBLIC"], "gaps": []}))
    assert len(result["findings"]) == 1
    assert review_packet.packet_id(packet) == pid


def test_removed_version_6_is_refused(tmp_path):
    """A saved version 6 packet must not be read as some other version, and the option is gone."""
    packet = {"mode": "blind", "ballot_version": 6, "sha": "0" * 40, "options": [], "topics": [], "relations": []}
    saved, reply = tmp_path / "packet.json", tmp_path / "reply.json"
    saved.write_text(json.dumps({"packet": packet}))
    reply.write_text(json.dumps({"packet": review_packet.packet_id(packet), "accept": [], "gaps": []}))
    lcb = [sys.executable, LCB_ENTRYPOINT, "--repo", str(_param_repo(tmp_path / "six")), "review"]
    call = subprocess.run([*lcb, "expand", "--packet", str(saved), "--reply", str(reply)], capture_output=True, text=True)
    assert call.returncode == 2 and "Ballot version 6 is not supported" in call.stdout
    call = subprocess.run([*lcb, "packet", "--ref", "HEAD", "--ballot-version", "6"], capture_output=True, text=True)
    assert call.returncode == 2 and "--ballot-version" in call.stdout


def test_seal_is_reused_and_bound_to_its_settings(tmp_path):
    repo = _param_repo(tmp_path / "seal")
    seal = tmp_path / "seal.json"
    base = [sys.executable, LCB_ENTRYPOINT, "--repo", str(repo), "review", "packet", "--ref", "HEAD"]

    def call(*extra):
        return subprocess.run([*base, "--seal", str(seal), *extra], capture_output=True, text=True)

    first = call()
    assert first.returncode == 0, first.stderr
    before = seal.read_bytes()
    assert json.loads(before)["spec"]["ballot_version"] == 5
    again = call()
    assert again.returncode == 0 and seal.read_bytes() == before
    mismatch = call("--budget", "3")
    assert mismatch.returncode != 0 and "does not match" in mismatch.stdout
    assert seal.read_bytes() == before


# Self-contained golden produced once, offline, by the genuine released
# 848089a586872265135f66397439cb1e481cc46e implementation (git archive of that
# commit, imported in an isolated host directory) run on the identical fixture
# repo and report built below. The stored canonical SHA-256 values and full
# packet/prompt make the comparison independent of any git history or another
# checkout at test time. Regenerate only by re-running that released code and
# recording its output; never by self-validating the current implementation.
RELEASED_GOLDEN = json.loads(
    (Path(__file__).parent / "review_ballot_v5_released_golden.json").read_bytes()
)


def _released_fixture_repo(tmp_path):
    """The synthetic four-row arithmetic library of the released golden.

    The repo contents are committed with a fixed author and committer timestamp
    so the commit SHA -- and therefore the packet ID -- is stable everywhere.
    """
    rows_spec = [
        ("bad.py", "scale", "defect", "scale(10)", "20", "15", 5),
        ("bad.py", "scale", "guarded", "scale(2)", "4", "4", 9),
        ("h1.py", "f_h1", "guarded", "f(2)", "4", "4", 3),
        ("h2.py", "f_h2", "guarded", "f(2)", "4", "4", 3),
    ]
    golden = RELEASED_GOLDEN
    files = {}
    for path, name, *_rest in rows_spec:
        doc = (
            f"def {name}(x):\n    \"\"\"{name}.\n\n    >>> {name}(2)\n    4\n    \"\"\"\n    return x * 2\n"
        )
        files.setdefault(path, doc)
    repo = tmp_path / "released"
    repo.mkdir(parents=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": golden["author_date"],
        "GIT_COMMITTER_DATE": golden["author_date"],
    }
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, check=True)

    subprocess.run(["git", "init", "-b", "main", str(repo)], env=env, capture_output=True, check=True)
    git("config", "user.name", "LCB Test")
    git("config", "user.email", "lcb-test@example.com")
    git("config", "commit.gpgsign", "false")
    for rel, content in files.items():
        (repo / rel).write_text(content, encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "chore: initial commit")
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert sha == golden["repo_sha"], "fixture repo must reproduce the golden commit SHA"

    rows = []
    for path, name, status, expression, expected, observed, line in rows_spec:
        row = {
            "path": path, "name": f"{path[:-3]}.{name}", "line": line, "status": status,
            "expression": expression, "expected": expected, "observed": observed,
        }
        if status == "guarded":
            row["witness"] = f"{name}(2)"  # v6-only field the classic policy must ignore
        rows.append(row)
    report = {
        "sha": sha, "findings": rows, "selected": sorted(files),
        "review_input": {"examples": [], "static_leads_to_verify": [], "omitted_examples": 0, "gap_counts": {}},
    }
    return repo, report


def _canonical_sha256(value):
    """Canonical SHA-256: sorted-key JSON bytes for structures, UTF-8 for text."""
    payload = value.encode() if isinstance(value, str) else (
        value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    )
    return hashlib.sha256(payload).hexdigest()


def test_v5_default_is_byte_identical_to_the_released_projection(tmp_path):
    """The v5 default equals the released 848089a projection exactly on the
    synthetic four-row arithmetic library: canonical packet bytes and prompt
    are compared against the golden that the pre-change implementation itself
    produced on the identical fixture repo. The probe rows carry unknown
    witness fields, which must be ignored, and the selected
    controls stay within the released selection rules."""
    repo, report = _released_fixture_repo(tmp_path)
    golden = RELEASED_GOLDEN
    assert golden["source_commit"] == "848089a586872265135f66397439cb1e481cc46e"
    packet = review_packet.blind(str(repo), json.loads(json.dumps(report)))
    assert packet["ballot_version"] == 5
    assert packet["sha"] == golden["repo_sha"]
    assert _canonical_sha256(packet) == golden["packet_canonical_sha256"]
    assert json.dumps(packet, sort_keys=True) == json.dumps(golden["packet"], sort_keys=True)
    assert review_packet.prompt(packet) == golden["prompt"]
    assert _canonical_sha256(review_packet.prompt(packet)) == golden["prompt_sha256"]
    assert review_packet.packet_id(packet) == golden["packet_id"]

    # Helpful explicit option/behavior assertions on the released projection.
    behaviors = [o["behavior"] for o in packet["options"]]
    assert behaviors == [
        "scale(10) | expected '20' | observed '15'",
        "scale(2) | expected '4' | observed '4'",
    ]
    # Classic shape only: "expression | expected | observed", no v6 witness prefix
    # (which would make "scale(2) | " the leading segment) and no spare-control fill.
    assert all(len(b.split(" | ")) == 3 for b in behaviors)
    assert len(packet["options"]) == 2  # one defect plus its guarded control, both on bad.py
    assert {o["component"] for o in packet["options"]} == {"bad.py::scale"}
    statuses = [o["status"] for o in packet["options"]]
    assert statuses == ["defect", "guarded"]
    # The guarded rows on unrelated healthy modules are not promoted as fill.
    assert "h1.py::f_h1" not in {o["component"] for o in packet["options"]}
    assert "h2.py::f_h2" not in {o["component"] for o in packet["options"]}
    # The topic carries the cited implementation of the defective component only.
    assert [t["component"] for t in packet["topics"]] == ["bad.py::scale"]
    assert packet["relations"] == []
    # Prompt is the neutral v5 decision contract bound to this packet ID.
    assert golden["prompt"].startswith("Review the independent repeated checks below.")
    assert f'"packet":"{golden["packet_id"]}"' in golden["prompt"]
    assert "Independent filesystem access is unavailable in this review." in golden["prompt"]
