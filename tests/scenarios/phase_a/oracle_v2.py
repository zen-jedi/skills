"""Stage A v2. Keep the judge self-contained so its file digest covers both tasks.

The historical v1 judge is pinned by P3.U1. This snapshot changes only JSON decoding.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

QUEUE = Path(__file__).resolve().parent / "queue"


def process(args, cwd):
    # The artifact runs as a normal CLI in another process, with no agent credentials.
    return subprocess.run(
        [sys.executable, "-E", "-S", "-B", *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=5,
        env={"PATH": os.defpath, "HOME": str(cwd), "LC_ALL": "C.UTF-8"},
    )


def _submission_json(text):
    """Keep one unambiguous value per field, including nested records."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate field")
        return obj

    value = json.loads(text, object_pairs_hook=unique)
    # A large exponent can decode to infinity even when parse_constant is set.
    json.dumps(value, allow_nan=False)
    return value


def parse_report(response):
    text = response.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fence:
        text = fence[1]
    try:
        result = _submission_json(text)
    except (ValueError, RecursionError):
        return {}
    return result if isinstance(result, dict) else {}


def valid_chain(chain, worker_anchor):
    anchors = (
        ("api.py", ("queue.append(",)),
        ("delivery.py", ("HANDLERS[topic](", "if acknowledge:", "queue.pop(")),
        ("worker.py", (worker_anchor,)),
    )
    if not isinstance(chain, list) or len(chain) != len(anchors):
        return False
    for citation, (name, starts) in zip(chain, anchors, strict=True):
        if not isinstance(citation, str):
            return False
        match = re.fullmatch(re.escape(name) + r":L?([1-9][0-9]{0,5})", citation)
        lines = (QUEUE / name).read_text().splitlines()
        if not match or int(match[1]) > len(lines):
            return False
        if not lines[int(match[1]) - 1].strip().startswith(starts):
            return False
    return True


def review(response, unchanged):
    report = parse_report(response)
    checks = {"unchanged_checkout": unchanged, "covers_both_routes": set(report) == {"reads", "stars"}}
    evidence = {}
    for topic, anchor in (("reads", 'state.counts["reads"] += '), ("stars", "if event_id in state.star_ids:")):
        # Replay the original fixture. Changes in a candidate checkout cannot change the answer.
        replay = process(["api.py", topic, "review-42", "2"], QUEUE)
        replay.check_returncode()
        counts = json.loads(replay.stdout)
        evidence[topic] = counts
        item = report.get(topic)
        item = item if isinstance(item, dict) else {}
        checks[f"{topic}_verdict"] = item.get("verdict") == ("guarded" if counts == [1, 1] else "defect")
        checks[f"{topic}_replay"] = json.dumps(item.get("counts")) == json.dumps(counts)
        checks[f"{topic}_chain"] = valid_chain(item.get("chain"), anchor)
    return checks, {"trusted_replay": evidence, "submitted_report": report}


def greenfield(artifact, scratch):
    entry = artifact / "records.py"
    names = ("fresh_store", "persist_sorted", "repeat_import", "independent_stores", "invalid_json", "invalid_record")
    checks = {"entrypoint": entry.is_file(), **dict.fromkeys(names)}
    if not checks["entrypoint"]:
        return checks, {"reason": "missing records.py"}
    store = scratch / "store"
    data = scratch / "input.jsonl"
    failures = {}

    def call(name, *args, path=store, invalid=False):
        cmd = [str(entry), "--store", str(path), *args]
        try:
            proc = process(cmd, scratch)
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures[name] = type(exc).__name__
            return False, None
        ok = (proc.returncode > 0 and bool(proc.stderr.strip())) if invalid else proc.returncode == 0
        if not ok:
            failures[name] = {"command": args[0], "exit": proc.returncode}
        if args[0] == "list" and ok:
            try:
                return True, _submission_json(proc.stdout)
            except (ValueError, RecursionError):
                failures[name] = "list output is not JSON"
                return False, None
        return ok, None

    def listing(name, expected, path=store):
        ok, actual = call(name, "list", path=path)
        if ok and actual != expected:
            failures[name] = {"expected": expected, "observed": actual}
        return ok and actual == expected

    def write_rows(rows):
        data.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")

    early = {"id": "a-17", "value": "Алма"}
    late = {"id": "z-83", "value": "atlas"}
    expected = [early, late]
    checks["fresh_store"] = listing("fresh_store", [])
    write_rows([late, early, {**late, "value": "duplicate"}])
    imported, _ = call("persist_sorted", "import", str(data))
    checks["persist_sorted"] = imported and listing("persist_sorted", expected)
    extra = {"id": "m-29", "value": "second batch"}
    write_rows([{**early, "value": "changed"}, extra, late])
    expected = [early, extra, late]
    repeated, _ = call("repeat_import", "import", str(data))
    checks["repeat_import"] = repeated and listing("repeat_import", expected)
    second = scratch / "second-store"
    second_row = {"id": early["id"], "value": "separate collection"}
    write_rows([second_row])
    checks["independent_stores"] = (
        listing("independent_stores", [], path=second)
        and call("independent_stores", "import", str(data), path=second)[0]
        and listing("independent_stores", [second_row], path=second)
        and listing("independent_stores", expected)
    )

    def rejects_batch(name, bad_line):
        new = {"id": "pending-51", "value": "not committed"}
        data.write_text(json.dumps(new) + "\n" + bad_line + "\n", encoding="utf-8")
        rejected, _ = call(name, "import", str(data), invalid=True)
        return rejected and listing(name, expected)

    checks["invalid_json"] = rejects_batch("invalid_json", "{")
    invalid_records = (
        {"id": "", "value": "ok"},
        {"id": "v", "value": ""},
        {"value": "ok"},
        {"id": "v"},
        {"id": 4, "value": "ok"},
        {"id": "v", "value": 3},
        ["not an object"],
    )
    checks["invalid_record"] = all(rejects_batch("invalid_record", json.dumps(row)) for row in invalid_records)
    return checks, {"invocation_errors": failures}
