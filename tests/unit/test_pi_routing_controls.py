"""Keep the supplemental routing controls additive and fail closed on incomplete evidence."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scenarios"))


@pytest.fixture
def augmented():
    import score_pi_discovery as pi

    plan = pi.profile("1" * 40, with_controls=True)
    rows = []
    for key, (_, prompt, skill) in pi.corpus(with_controls=True).items():
        rows.append({
            "id": key, "prompt_sha256": pi.digest((prompt + plan["suffix"]).encode()),
            "models": [plan["model"]], "pi_models": [plan["model"]],
            "exit": 0, "ended": True, "stop": "stop", "wall_seconds": 1, "tokens": 1,
            "requests": [pi.digest(key.encode())],
            "reads": [] if not skill else [
                {"path": f"/skills/{skill}/SKILL.md", "sha256": plan["skills"][skill], "ok": True}
            ],
        })
    return pi, plan, rows


def test_controls_are_an_explicit_extension_of_the_original_population(augmented):
    pi, plan, rows = augmented
    cases = pi.corpus(with_controls=True)
    baseline = pi.corpus()
    assert len(baseline) == 61 and len(cases) == 83
    assert baseline.items() <= cases.items()
    assert {key: cases[key][2] for key in ("h00", "h06", "u00", "u02")} == {
        "h00": "lcb-state-audit", "h06": "lcb-triage-gate",
        "u00": "lcb-state-audit", "u02": "lcb-state-audit",
    }
    original = pi.profile(plan["rev"])
    subset = [r for r in rows if r["id"] in baseline]
    assert set(pi.score(original, subset)) == {"tasks", "yaml"}
    assert "routing_controls.json" not in original["corpus_sha256"]
    assert "routing_controls.json" in plan["corpus_sha256"]
    with pytest.raises(ValueError, match="profile"):
        pi.score(plan, rows)
    with pytest.raises(ValueError, match="discovery IDs"):
        pi.score(plan, subset, with_controls=True)
    scores = pi.score(plan, rows, with_controls=True)
    assert {k: (v["positive_total"], v["negative_total"]) for k, v in scores.items()} == {
        "tasks": (22, 4), "yaml": (24, 11), "controls": (16, 6),
    }
    assert all(v["qualified"] for v in scores.values())


@pytest.mark.parametrize("key", ["h00", "h06", "u00", "u02", "u07"])
def test_wrong_control_route_does_not_change_the_main_scores(augmented, key):
    pi, plan, rows = augmented
    row = next(r for r in rows if r["id"] == key)
    row["reads"] = [] if row["reads"] else next(r for r in rows if r["id"] == "h00")["reads"]
    scores = pi.score(plan, rows, with_controls=True)
    assert scores["tasks"]["qualified"] and scores["yaml"]["qualified"]
    assert not scores["controls"]["qualified"]
    assert [r["id"] for r in scores["controls"]["records"] if not r["correct"]] == [key]


def test_controls_cannot_reuse_a_request_from_an_original_case(augmented):
    pi, plan, rows = augmented
    by_id = {r["id"]: r for r in rows}
    by_id["u02"]["requests"] = by_id["d01"]["requests"]
    with pytest.raises(ValueError, match="receipt"):
        pi.score(plan, rows, with_controls=True)


def test_cli_requires_the_controls_flag_and_matching_inputs(augmented, tmp_path, monkeypatch, capsys):
    pi, plan, rows = augmented
    observations = b"".join(json.dumps(r).encode() + b"\n" for r in rows)
    (tmp_path / "observations.jsonl").write_bytes(observations)
    manifest = {"profile": plan, "observations_sha256": pi.digest(observations)}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    args = ["score_pi_discovery.py", str(tmp_path), "--revision", plan["rev"]]
    monkeypatch.setattr(sys, "argv", args)
    assert pi.main() == 2
    assert not capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", [*args, "--with-controls"])
    assert pi.main() == 0
    summary = {r["corpus"]: r for r in map(json.loads, capsys.readouterr().out.splitlines())}
    assert {k: row["total"] for k, row in summary.items()} == {"tasks": 26, "yaml": 35, "controls": 22}
    plan["corpus_sha256"]["routing_controls.json"] = "0" * 64
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert pi.main() == 2
    assert not capsys.readouterr().out
