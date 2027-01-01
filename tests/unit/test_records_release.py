"""Release checks for records-cli-v1 must validate before discarding duplicates."""

import hashlib
import json

import pytest

from lib import project


def test_release_probes_leave_the_approved_baseline_unchanged():
    encoded = project._json(project._examples("baseline")).encode()
    assert hashlib.sha256(encoded).hexdigest() == "7080140a88820b50bb71787aa736510a6840f61cb0a7b4bdf003cb326d04ef9e"


@pytest.mark.parametrize("duplicate", ["batch", "store"])
@pytest.mark.parametrize("fields", [{}, {"value": ""}, {"value": 7}], ids=["missing", "empty", "number"])
def test_invalid_duplicate_rejects_the_batch_and_preserves_the_store(duplicate, fields):
    steps = project._examples("fresh-seed", recovery=True)["invalid_record"]
    initial, ok = steps[0]
    assert initial["op"] == "import" and ok
    stored = json.loads(initial["input"])

    for index, (request, success) in enumerate(steps):
        if request["op"] != "import" or success:
            continue
        prefix, invalid = map(json.loads, request["input"].splitlines())
        prior = prefix if duplicate == "batch" else stored
        if invalid != {"id": prior["id"], **fields}:
            continue
        assert prefix["id"] != stored["id"] and prefix["value"]
        assert request["store"] == initial["store"]
        assert steps[index + 1] == ({"op": "list", "store": initial["store"]}, [stored])
        break
    else:
        pytest.fail("No rejected import with this kind of invalid duplicate")
