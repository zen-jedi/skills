"""The Stage A judges must reject ambiguous evidence before comparing values."""

import json

import pytest
from phase_a import oracle_v2 as oracle
from test_phase_a import CONTROL_CLI, report


def grade_cli(tmp_path, script):
    artifact, scratch = tmp_path / "candidate", tmp_path / "scratch"
    artifact.mkdir()
    scratch.mkdir()
    (artifact / "records.py").write_text(script)
    return oracle.greenfield(artifact, scratch)[0]


def test_v2_accepts_real_working_cli(tmp_path):
    assert all(grade_cli(tmp_path, CONTROL_CLI).values())


@pytest.mark.parametrize(
    ("marker", "prefix"),
    [
        ('"reads":', '"reads":{"verdict":"guarded"},'),
        ('"stars":', '"st\\u0061rs":{},'),
        ('"verdict":', '"verdict":"guarded",'),
        ('"counts":', '"counts":[1,1],'),
        ('"chain":', '"chain":[],'),
        ('"verdict":', '"weight":NaN,'),
        ('"verdict":', '"weight":Infinity,'),
        ('"verdict":', '"weight":1e9999,'),
        ('"verdict":', '"weight":-Infinity,'),
    ],
)
def test_conflicting_or_non_json_reports_never_pass(marker, prefix):
    text = json.dumps(report())
    candidate = text.replace(marker, prefix + marker, 1)
    assert json.loads(candidate)["reads"]["verdict"] == "defect"
    checks, evidence = oracle.review(candidate, True)
    assert evidence["trusted_replay"] == {"reads": [1, 2], "stars": [1, 1]}
    assert not all(checks.values())


def test_repeated_fields_in_distinct_objects_and_code_fences_still_pass():
    text = json.dumps(report(), sort_keys=True, indent=2)
    assert all(oracle.review(f"```json\n{text}\n```", True)[0].values())


@pytest.mark.parametrize("key", ["id", "value"])
def test_real_cli_cannot_shadow_a_record_field(tmp_path, key):
    base = "print(json.dumps([rows[k] for k in sorted(rows)]))"
    bad = """print(json.dumps([rows[k] for k in sorted(rows)]).replace('{', '{"KEY":"wrong",'))""".replace("KEY", key)
    mutated = CONTROL_CLI.replace(base, bad)
    assert mutated != CONTROL_CLI
    checks = grade_cli(tmp_path, mutated)
    assert checks["fresh_store"]
    assert not checks["persist_sorted"]


def test_decoder_recursion_limit_is_a_rejection(monkeypatch):
    # The nesting that exhausts the decoder varies between Python versions.
    def fail(*args, **kwargs):
        raise RecursionError

    monkeypatch.setattr(oracle.json, "loads", fail)
    assert oracle.parse_report("{}") == {}
