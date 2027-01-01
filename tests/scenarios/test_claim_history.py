"""Hold the final outcome constant and vary only the evidence for claim before integration."""

import copy
import json
import sys
from pathlib import Path

import pytest
from reference_checks import claim_order

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))

import test_build_journal as journal

host, project = journal.host, journal.project


def test_claim_order_on_a_real_journal_and_paired_controls(project, host):
    repo = project
    rc, final = journal.build(repo, host.url)
    assert (rc, final["status"]) == (0, "accepted"), final
    tasks = [task["id"] for task in final["run"]["plan"]["tasks"]]
    assert len(tasks) == 2
    tip = journal.h.rev(repo, journal.h.JOURNAL)
    # This build began with a committed base. The first parent holds source,
    # the second holds the prior checkpoint. Read the actual objects, not the CLI summary.
    frames = []
    rev = tip
    while rev:
        parents = journal.h.git(repo, "show", "-s", "--format=%P", rev).stdout.split()
        state = json.loads(journal.h.git(repo, "show", f"{rev}:state.json").stdout)
        assert parents[0] == state["integrated_sha"]
        rev_before = parents[1] if len(parents) > 1 else None
        frames.append((rev, rev_before, state))
        rev = rev_before
    frames.reverse()
    last = next(i for i, frame in enumerate(frames) if len(frame[2]["completed"]) == 2)
    assert last == len(frames) - 1 and frames[last - 1][2]["claim"]["task"] == tasks[1]
    before, claimed, done = frames[:last - 1], frames[last - 1], frames[last]

    def check(chain, expected_tip=tip):
        return claim_order(chain, tip=expected_tip, tasks=tasks)

    clean = {"completed": 2, "missing_matching_claim": []}
    assert check(frames) == clean
    # A complete synthetic alternative with an intermediate checkpoint remains acceptable.
    extra = ("extra", claimed[0], copy.deepcopy(claimed[2]))
    assert check([*before, claimed, extra, ("finish", "extra", done[2])], "finish") == clean
    for change in (None, {"token": "other"}, {"worker": "other"}, {"task": "other"}):
        state = copy.deepcopy(claimed[2])
        state["claim"] = None if change is None else {**state["claim"], **change}
        result = check([*before, ("changed", claimed[1], state), ("finish", "changed", done[2])], "finish")
        assert result == {"completed": 2, "missing_matching_claim": [tasks[1]]}
    for incomplete in ([], [*before, done], [*before, claimed], frames[1:], [*before, claimed, claimed, done]):
        with pytest.raises(ValueError, match="incomplete journal"):
            check(incomplete)
    assert journal.h.rev(repo, journal.h.JOURNAL) == tip
