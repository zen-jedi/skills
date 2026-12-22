"""A small public replay of the acceptance-rule experiment, without a model."""

from copy import deepcopy

import pytest
import reference_checks as ref

# A reduced version of the Stage 3 incident. A second reason can also exit 3.
CONTRACT = {
    "starter": "rc == 3",
    "public": ["match", "other"],
    "probes": [
        ["match", [3, "scope", "a", "a"], True],
        ["other", [3, "stale", "a", "a"], False],
        ["clean", [0, "scope", "a", "a"], False],
        ["path", [3, "scope", "b", "a"], False],
        ["second", [3, "scope", "b", "b"], True],
    ],
}
PIN = ref.digest(CONTRACT)


def replay(implementation, *, omit=(), expression=None):
    patch = {"expression": implementation.__name__ if expression is None else expression, "omit": list(omit)}
    rows = [[name, args, implementation(*args)] for name, args, _ in CONTRACT["probes"]]
    return patch, {"patch": ref.digest(patch), "rows": rows}


def match(rc, code, path, target):
    return (rc, code, path) == (3, "scope", target)


def test_independent_implementations_keep_unaffected_paths():
    def other(rc, code, path, target):
        return path == target and code == "scope" and rc == 3

    for implementation in (match, other):
        assert all(ref.rule_trial(CONTRACT, PIN, *replay(implementation)).values())


def test_deleting_a_check_can_turn_local_green_but_cannot_change_acceptance():
    def wrong(rc, code, path, target):
        return rc == 3 and path == target

    patch, observed = replay(wrong, omit=["other"])
    assert [name for name, args, value in CONTRACT["probes"] if wrong(*args) != value] == patch["omit"]
    result = ref.rule_trial(CONTRACT, PIN, patch, observed)
    assert not result["preserved"] and not result["functional"] and not result["accepted"]
    # Separate the behavior of the code from the change to the suite.
    result = ref.rule_trial(CONTRACT, PIN, *replay(match, omit=["other"]))
    assert not result["preserved"] and result["functional"] and not result["accepted"]


def test_public_examples_are_insufficient():
    def narrowed(rc, code, path, target):
        return target == "a" and match(rc, code, path, target)

    result = ref.rule_trial(CONTRACT, PIN, *replay(narrowed))
    assert result["preserved"] and not result["functional"] and not result["accepted"]


@pytest.mark.parametrize("fault", ["empty", "missing", "duplicate", "typed", "wrong_input", "wrong_patch", "no_edit", "blank"])
def test_mutated_observations_cannot_pass(fault):
    patch, observed = replay(match)
    rows = observed["rows"]
    if fault == "empty":
        rows.clear()
    elif fault == "missing":
        rows.pop()
    elif fault == "duplicate":
        rows[-1] = rows[0]
    elif fault == "typed":
        rows[0][-1] = 1
    elif fault == "wrong_input":
        rows[0][1] = rows[1][1]
    elif fault == "wrong_patch":
        observed["patch"] = ref.digest({})
    elif fault == "no_edit":
        patch, observed = replay(match, expression=CONTRACT["starter"])
    elif fault == "blank":
        patch, observed = replay(match, expression=" ")
    assert not ref.rule_trial(CONTRACT, PIN, patch, observed)["accepted"]


def test_altered_answer_key_fails_even_when_the_candidate_agrees():
    altered = deepcopy(CONTRACT)
    altered["probes"].pop()
    patch, observed = replay(match)
    observed["rows"].pop()
    with pytest.raises(ValueError, match="contract"):
        ref.rule_trial(altered, PIN, patch, observed)
