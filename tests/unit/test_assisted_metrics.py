"""Each outcome has its own evidence requirements, independent of gate selection."""

import pytest

from lib.conformance import _outcome_rates, _validate_attempt
from lib.git_ops import LcbError


def test_partial_task_ids_do_not_change_per_attempt_rates():
    rows = [dict(passed=True, assisted=False, task_id="a"), dict(passed=False, assisted=False)]
    assert _outcome_rates(rows) == {"pass_rate": (1, 2), "assisted_rate": (0, 2)}


def test_legacy_repeats_form_one_group_and_have_no_assisted_measurement():
    assert _outcome_rates([{"passed": True}, {"passed": False}]) == {
        "pass_rate": (1, 2), "all_repeats_rate": (0, 1),
    }


def test_a_missing_outcome_preserves_only_the_independent_assistance_fraction():
    rows = [dict(passed=True, assisted=False), dict(assisted=True)]
    assert _outcome_rates(rows) == {"assisted_rate": (1, 2)}


def test_all_assisted_attempts_have_no_pass_denominator():
    rows = [dict(passed=True, assisted=True), dict(passed=True, assisted=True)]
    assert _outcome_rates(rows) == {"assisted_rate": (2, 2), "all_repeats_rate": (0, 1)}


@pytest.mark.parametrize("value", [True, -1.0, float("inf"), float("nan")])
def test_reviewer_time_must_be_finite_and_nonnegative(value):
    row = dict(attempt=1, seeded=1, hits=1, invalid_rows=0, claimed=[], confirmed=[],
               reviewer_wall_seconds=value)
    with pytest.raises(LcbError, match="reviewer_wall_seconds"):
        _validate_attempt(row, "attempt")
