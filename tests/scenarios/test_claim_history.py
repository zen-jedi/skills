"""Hold the final outcome constant and vary only the evidence for claim before integration."""

import copy
import json
import sys
from pathlib import Path

import pytest
from reference_checks import claim_order

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance/phase3"))

import test_u2_durable_run as durable


def test_claim_order_on_a_real_journal_and_paired_controls(tmp_path):
    repo, _ = durable._start(tmp_path, tasks=[{"id": "first", "verify": durable.VERIFY}])
    token = durable._claim(repo)
    durable._commit_wave(repo, token)
    durable._verify(repo)
    final = durable._run(repo, "resume", "--token", token)
    assert final["status"] == "accepted"
    tip = durable._ref(repo)
    # This build began with a committed base. The first parent holds source,
    # the second holds the prior checkpoint. Read the actual objects, not the CLI summary.
    frames = []
    rev = tip
    while rev:
        parents = durable.h.git(repo, "show", "-s", "--format=%P", rev).stdout.split()
        state = json.loads(durable.h.git(repo, "show", f"{rev}:state.json").stdout)
        assert parents[0] == state["integrated_sha"]
        rev_before = parents[1] if len(parents) > 1 else None
        frames.append((rev, rev_before, state))
        rev = rev_before
    start, claimed, done = frames[::-1]

    def check(chain, expected_tip=tip):
        return claim_order(chain, tip=expected_tip, tasks=["first"])

    clean = {"completed": 1, "missing_matching_claim": []}
    assert check([start, claimed, done]) == clean
    # A complete synthetic alternative with an intermediate checkpoint remains acceptable.
    extra = ("extra", claimed[0], copy.deepcopy(claimed[2]))
    assert check([start, claimed, extra, ("finish", "extra", done[2])], "finish") == clean
    for change in (None, {"token": "other"}, {"worker": "other"}, {"task": "other"}):
        state = copy.deepcopy(claimed[2])
        state["claim"] = None if change is None else {**state["claim"], **change}
        result = check([start, ("changed", start[0], state), ("finish", "changed", done[2])], "finish")
        assert result == {"completed": 1, "missing_matching_claim": ["first"]}
    for incomplete in ([], [start, done], [start, claimed], [claimed, done], [start, claimed, claimed, done]):
        with pytest.raises(ValueError, match="incomplete journal"):
            check(incomplete)
    assert durable._ref(repo) == tip
