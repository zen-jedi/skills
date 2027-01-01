"""After the verdict: does R1 see the bug when it is handed the right file and the author's failing test?"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import packets

sys.path.insert(0, str(packets.ENGINE / "scripts"))
from lib import discovery


def one(case):
    rows, gaps, found = [], [], []
    for test in case["tests"]:
        tree = packets.W / "cases" / case["id"]
        discovery._observe(tree / "tested", case["file"], 60, rows, gaps, True, test, boundary=True, witness=True)
        bad = [r for r in rows if r["status"] == "defect"]
        if bad and not found:
            left = []
            discovery._observe(tree / "fixed", case["file"], 60, left, [], True, test, boundary=True, witness=True)
            keep = {(r["name"], r["expression"]) for r in left if r["status"] == "defect"}
            found = [r for r in bad if (r["name"], r["expression"]) not in keep]
    spans = case["functions"].values()
    return {
        "id": case["id"],
        "right": any(r["path"] == case["file"] and any(a <= r["line"] <= b for a, b in spans) for r in found),
        "right_anywhere": bool(found),
        "observed": len(rows),
        "defects": len(bad),
        "gaps": sorted({g["reason"] for g in gaps}),
        "shown": [[r["name"], r["line"], r["expression"][:120]] for r in found[:2]],
    }


if __name__ == "__main__":
    cases = json.loads((Path(__file__).parent / "cases.json").read_text())
    with ThreadPoolExecutor(6) as ex:
        out = list(ex.map(one, cases))
    (packets.W / "out").mkdir(exist_ok=True)
    (packets.W / "out/forced.jsonl").write_text("".join(json.dumps(r) + "\n" for r in out))
    print(len(out), "bugs, right", sum(r["right"] for r in out), "anywhere", sum(r["right_anywhere"] for r in out))
