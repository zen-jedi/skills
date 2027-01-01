"""Scores R1 and the plain agent by the authors' fixes. No model output decides anything here."""

import json
import math
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import packets
import turns

W = packets.W
SEEDS = (20270101, 20270102)


def wilson(k, n, z=1.959964):
    mid, half = k / n + z * z / (2 * n), z * math.sqrt(k / n * (1 - k / n) / n + z * z / (4 * n * n))
    return [round(x / (1 + z * z / n), 4) for x in (mid - half, mid + half)]


def script(cid, tree, text):
    """Exit code of a proof on a fresh copy, in the sandbox the agent had."""
    with tempfile.TemporaryDirectory(dir=W / "tmp") as tmp:
        work = Path(tmp) / "w"
        shutil.copytree(packets.repo(cid, tree), work, symlinks=True)
        return turns.sandboxed(work, ["/usr/bin/python3", "-c", text], 60)


def claim(f):
    """What a finding says, without the observed value: the function and the checked expression."""
    return f["component"], f["behavior"].split(" | observed ")[0]


def inside(f, case):
    path, _, name = f["component"].partition("::")
    spans = [s for n, s in case["functions"].items() if n.split(".")[-1] == name.split(".")[-1]]
    return path == case["file"] and any(a <= f["line"] <= b for a, b in spans)


def r1(case, tree, seed):
    """Accepted defects of one vote, split by whether the author's fix makes them go away."""
    row = json.loads((W / "votes" / f"{case['id']}.{tree}.{seed}" / "row.json").read_text())
    fixed = packets.packet(case["id"], "fixed")["envelope"] or {"packet": {"options": []}}
    left = {claim(o) for o in fixed["packet"]["options"] if o["status"] != "guarded"}
    rows = [f for f in (row["expanded"] or {}).get("findings", []) if f["status"] not in ("guarded", "working")]
    gone = [f for f in rows if tree != "fixed" and claim(f) not in left]
    return {
        "claims": sorted({f["component"] for f in rows}),
        "right": sorted({f["component"] for f in gone}),
        "hit": any(inside(f, case) for f in gone),
        "hit_anywhere": bool(gone),
        "offered": offered(case, tree, left),
        "shown": gone[:2] or rows[:2],
    }


def offered(case, tree, left):
    """Would a perfect vote have found the bug?"""
    e = packets.packet(case["id"], tree)["envelope"] or {"packet": {"options": []}}
    rows = [o for o in e["packet"]["options"] if o["status"] != "guarded" and claim(o) not in left]
    return tree != "fixed" and any(inside(o, case) for o in rows)


def plain(case, tree):
    row = json.loads((W / "plain" / f"{case['id']}.{tree}" / "row.json").read_text())
    try:
        report = json.loads(row["report"])[:3]
        report = [r for r in report if isinstance(r, dict) and isinstance(r.get("proof"), str)]
    except (ValueError, TypeError):
        return {"claims": 0, "right": 0, "hit": False, "hit_anywhere": False, "unreadable": row["report"] is not None}
    right = []
    for r in report:
        before = script(case["id"], "fault", r["proof"])
        after = script(case["id"], "fixed", r["proof"])
        if before not in (0, 124) and after == 0:
            right.append(r)
    names = {n.split(".")[-1] for n in case["functions"]}
    hit = any(
        str(r.get("file", "")).removeprefix("./").removeprefix("/work/") == case["file"]
        and str(r.get("function", "")).split("(")[0].split(".")[-1] in names
        for r in right
    )
    found = tree != "fixed"
    return {
        "claims": len(report),
        "right": len(right) * found,
        "hit": hit and found,
        "hit_anywhere": bool(right) and found,
    }


def table(rows, tree):
    n = len(rows)
    size = (lambda v: len(v)) if isinstance(rows[0][tree]["claims"], list) else (lambda v: v)
    claims = sum(size(r[t]["claims"]) for r in rows for t in (tree, "fixed"))
    right = sum(size(r[tree]["right"]) for r in rows)
    out = {"bugs": n}
    for k in ("offered", "hit", "hit_anywhere"):
        if k in rows[0][tree]:
            got = sum(r[tree][k] for r in rows)
            out[k] = [got, *wilson(got, n)]
    out["claims"], out["right"] = claims, right
    out["precision"] = [right / claims, *wilson(right, claims)] if claims else None
    out["fixed_trees_with_a_claim"] = sum(bool(r["fixed"]["claims"]) for r in rows)
    return out


if __name__ == "__main__":
    cases = json.loads((Path(__file__).parent / "cases.json").read_text())
    report, lines = {}, []
    for seed in SEEDS:
        rows = [{"id": c["id"], **{t: r1(c, t, seed) for t in packets.TREES}} for c in cases]
        report[f"r1_{seed}"] = {"as_found": table(rows, "fault"), "with_authors_test": table(rows, "tested")}
        lines += [{"arm": "r1", "seed": seed, **r} for r in rows]
    if (W / "plain").is_dir():
        with ThreadPoolExecutor(6) as ex:
            rows = list(ex.map(lambda c: {"id": c["id"], **{t: plain(c, t) for t in ("fault", "fixed")}}, cases))
        report["plain_agent"] = {"as_found": table(rows, "fault")}
        lines += [{"arm": "plain", "seed": SEEDS[0], **r} for r in rows]
    main = report[f"r1_{SEEDS[0]}"]["with_authors_test"]
    report["qualified"] = main["hit"][1] >= 0.85 and bool(main["precision"]) and main["precision"][0] >= 0.9
    out = Path(sys.argv[1])
    (out / "report.json").write_text(json.dumps(report, indent=1) + "\n")
    (out / "runs.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    print(json.dumps(report, indent=1))
