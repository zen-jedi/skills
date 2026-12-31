"""Score paired runs. Written before the first counted run."""

import itertools
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path


def pairs(rows, a, b, key):
    cells = defaultdict(list)
    for r in rows:
        if r["arm"] in (a, b):
            cells[r["task"], r["arm"]].append(key(r))
    tasks = sorted({t for t, _ in cells if (t, a) in cells and (t, b) in cells})
    return {t: sum(cells[t, b]) / len(cells[t, b]) - sum(cells[t, a]) / len(cells[t, a]) for t in tasks}


def test(diff, repo, rounds=20000):
    """Mean difference, 95% repository bootstrap interval and two-sided sign-flip p over repositories."""
    group = defaultdict(list)
    for t, d in diff.items():
        group[repo[t]].append(d)
    sums = [(sum(v), len(v)) for _, v in sorted(group.items())]
    total = sum(n for _, n in sums)
    seen = sum(s for s, _ in sums) / total
    rng = random.Random(4)
    boot = []
    for _ in range(rounds):
        pick = [rng.choice(sums) for _ in sums]
        boot.append(sum(s for s, _ in pick) / sum(n for _, n in pick))
    boot.sort()
    if len(sums) <= 14:
        flips = [
            sum(s * f for (s, _), f in zip(sums, x, strict=True)) for x in itertools.product((1, -1), repeat=len(sums))
        ]
        p = sum(abs(v) >= abs(seen * total) - 1e-9 for v in flips) / len(flips)
    else:
        hits = sum(
            abs(sum(s * rng.choice((1, -1)) for s, _ in sums)) >= abs(seen * total) - 1e-9 for _ in range(rounds)
        )
        p = (hits + 1) / (rounds + 1)
    return {"diff": seen, "low": boot[int(rounds * 0.025)], "high": boot[int(rounds * 0.975)], "p": p, "tasks": total}


def summary(rows, tasks, a="plain", b="lcb"):
    repo = {t["id"]: t["repo"] for t in tasks}
    out = {"crashes": [r for r in rows if "crash" in r]}
    rows = [r for r in rows if "crash" not in r]
    for arm in (a, b):
        mine = [r for r in rows if r["arm"] == arm]
        out[arm] = {
            "runs": len(mine),
            "passed": sum(r["passed"] for r in mine),
            "exhausted": sum(r["exhausted"] for r in mine),
            "tokens": sum(r["prompt"] + r["completion"] for r in mine),
            "completion": sum(r["completion"] for r in mine),
            "requests": sum(r["requests"] for r in mine),
            "model_seconds": round(sum(r["model_seconds"] for r in mine)),
            "runs_calling_lcb": sum(bool(r["lcb_calls"]) for r in mine),
        }
    out["primary"] = test(pairs(rows, a, b, lambda r: float(r["passed"])), repo)
    out["share_of_target_tests"] = test(pairs(rows, a, b, lambda r: 1 - r["f2p_failed"] / r["f2p"]), repo)
    return out


def driver(rows):
    """Part B. A pass needs both judges."""
    good = {(r["fmt"], r["seed"], r["arm"]): r["passed"] and not r["second"] for r in rows if "crash" not in r}
    keys = sorted({k[:2] for k in good if (*k[:2], "plain") in good and (*k[:2], "lcb") in good})
    plain = [good[(*k, "plain")] for k in keys]
    lcb = [good[(*k, "lcb")] for k in keys]
    b = sum(x and not y for x, y in zip(plain, lcb, strict=True))
    c = sum(y and not x for x, y in zip(plain, lcb, strict=True))
    n = len(keys)
    p = min(1.0, 2 * sum(math.comb(b + c, i) for i in range(min(b, c) + 1)) / 2 ** (b + c))
    (l1, u1), (l2, u2) = wilson(sum(lcb), n), wilson(sum(plain), n)
    p1, p2 = sum(lcb) / n, sum(plain) / n
    # Newcombe's interval without the correlation term, which can only make it wider here.
    low = p1 - p2 - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    high = p1 - p2 + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    tokens = {a: sum(r["prompt"] + r["completion"] for r in rows if r["arm"] == a) for a in ("plain", "lcb")}
    return {
        "pairs": n,
        "plain": sum(plain),
        "lcb": sum(lcb),
        "plain_only": b,
        "lcb_only": c,
        "p": p,
        "low": low,
        "high": high,
        "tokens": tokens,
    }


def wilson(k, n, z=1.959964):
    mid = (k + z * z / 2) / (n + z * z)
    half = z / (n + z * z) * math.sqrt(k * (n - k) / n + z * z / 4)
    return mid - half, mid + half


def load(roots, strict=False):
    """Final rows. `strict` takes the first attempt where the judge timed out, so a hang of the agent's code counts."""
    out = []
    for root in map(Path, roots):
        for p in sorted(root.glob("*/row.json")):
            if not p.parent.name.startswith("infra-"):
                first = sorted(root.glob(f"infra-{p.parent.name}-0-*/row.json")) if strict else []
                out.append(json.loads((first or [p])[0].read_text()))
    return out


if __name__ == "__main__":
    strict = "--strict" in sys.argv
    sys.argv = [a for a in sys.argv if a != "--strict"]
    found = load(sys.argv[3:], strict)
    if sys.argv[1] == "driver":
        print(json.dumps(driver(found), indent=1))
        sys.exit()
    every = json.loads((Path(__file__).parent / "tasks.json").read_text())
    print(json.dumps(summary(found, every, *sys.argv[1:3]), indent=1))
