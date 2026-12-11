"""Unit regression for `review expand`: recorded coverage and probe_diagnostics travel with the ballot (h-gap, 2026-12-11)."""

from __future__ import annotations

import json
import subprocess
import sys

from conftest import LCB_ENTRYPOINT
from lib import review_packet

PACKET = {
    "mode": "blind",
    "ballot_version": 5,
    "sha": "7b0070ed0c03f44b080492226f1ce4ca01f207cf",
    "options": [
        {
            "component": "format.py::label",
            "line": 4,
            "status": "guarded",
            "behavior": "label(\"x\") | expected \"'[x]'\" | observed \"'[x]'\"",
        }
    ],
    "topics": [],
    "relations": [],
    "clues": [],
    "coverage": {"modules_without_public_claims": ["compose.py"], "budget_exhausted": 0},
    "selected": ["compose.py", "format.py"],
}
DIAGNOSTICS = {"no_source_analyzer": 2, "unconfirmed_mismatch": 1}


def _expand_cli(repo, *args):
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "review", "expand", *args],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_expand_carries_recorded_limits_on_both_reply_routes(tmp_path):
    """The blind expand CLI result carries packet coverage and envelope probe_diagnostics
    next to sha and text, on both the --reply and --run-result routes, so an empty ballot
    gaps list cannot be read as complete inspection. The limits are recorded mechanical
    facts, copied verbatim and never invented."""
    packet_file = tmp_path / "packet.json"
    packet_file.write_text(
        json.dumps({"packet": PACKET, "prompt": review_packet.prompt(PACKET), "probe_diagnostics": DIAGNOSTICS})
    )
    reply = json.dumps({"packet": review_packet.packet_id(PACKET), "accept": ["PUBLIC"], "gaps": []})
    reply_file = tmp_path / "reply.json"
    reply_file.write_text(reply)
    prompt = review_packet.prompt(PACKET)
    run_file = tmp_path / "workflow.json"
    run_file.write_text(
        json.dumps(
            {
                "run": {
                    "base_sha": PACKET["sha"],
                    "plan": {"mode": "review", "tasks": [{"id": "audit", "prompt": prompt}]},
                    "completed": {"audit": {"attempts": [{"status": "answered", "reply_id": "msg",
                                                          "prompt": "Task: " + prompt, "text": reply}]}},
                }
            }
        )
    )
    for route in (("--reply", str(reply_file)), ("--run-result", str(run_file))):
        out = _expand_cli(tmp_path, "--packet", str(packet_file), *route)
        assert out["sha"] == PACKET["sha"]
        assert out["coverage"] == PACKET["coverage"]
        assert out["probe_diagnostics"] == DIAGNOSTICS
        # The ballot stays nested JSON text with the votes and gaps preserved.
        text = json.loads(out["text"])
        assert text["gaps"] == [] and [f["component"] for f in text["findings"]] == ["format.py::label"]

    # The reply is bound to the packet id: a reply for a different packet is rejected.
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps({"packet": "0" * 16, "accept": ["PUBLIC"], "gaps": []}))
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(tmp_path), "review", "expand",
         "--packet", str(packet_file), "--reply", str(tampered)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0 and "different review packet" in proc.stdout


def test_expand_without_recorded_limits_keeps_the_original_shape(tmp_path):
    """A legacy envelope without coverage or probe_diagnostics keeps the original {sha, text} result."""
    packet = {"sha": "abc", "mode": "blind", "options": [], "clues": []}
    packet_file = tmp_path / "legacy.json"
    packet_file.write_text(json.dumps({"packet": packet, "prompt": review_packet.prompt(packet)}))
    reply_file = tmp_path / "legacy-reply.json"
    reply_file.write_text(
        json.dumps({"packet": review_packet.packet_id(packet), "keep": "all", "extra": [], "gaps": []})
    )
    out = _expand_cli(tmp_path, "--packet", str(packet_file), "--reply", str(reply_file))
    assert set(out) == {"sha", "text"} and json.loads(out["text"])["gaps"] == []
