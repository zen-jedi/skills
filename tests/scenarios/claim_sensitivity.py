"""Bounded public controls for the installed project observer. No model or persistent signing authority."""

from __future__ import annotations

import hashlib
import json
import math
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance/phase9"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import p9_helpers as p9
from reference_checks import digest

ROOT = Path(__file__).resolve().parents[2]

# Change exactly the new product expression. The sum operation is an unaffected control.
PRODUCT = "int(a) * int(b)"
VARIANTS = {
    "original": PRODUCT,
    "equivalent": "int(b) * int(a)",
    "constant": "-12",
    "sign": "abs(int(a) * int(b))",
    "zero": "int(a) * int(b) if int(a) else 1",
    "negative_multiplier": "int(a) * abs(int(b))",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def contract():
    spec = p9.fixture_spec()
    spec["claims"][1]["positive"].append(p9.step(["product", "2", "4"], 8))
    return spec


def check_evidence(raw, commit, rc, report):
    """Rebuild the full verdict from typed observations. A refusal is never a counterexample."""
    spec = json.loads(raw)
    expected = []
    mismatches = []
    require(isinstance(report, dict) and report.get("commit") == commit, "snapshot")
    checks = report.get("checks")
    require(checks and isinstance(checks, list) and len(checks) == len(spec["claims"]), "missing checks")
    for claim, actual in zip(spec["claims"], checks, strict=True):
        item = {"id": claim["id"]}
        start = len(mismatches)
        for case in ("positive", "counterexample"):
            steps = claim[case]
            rows = actual.get(case) if isinstance(actual, dict) else None
            require(steps and isinstance(rows, list) and len(rows) == len(steps), "missing steps")
            item[case] = []
            for i, (step, row) in enumerate(zip(steps, rows, strict=True), 1):
                obs = row.get("observed") if isinstance(row, dict) else None
                require(isinstance(obs, dict) and set(obs) == {"expect", "exit", "value"}, "missing observation")
                # The fixture varies integer results only. A crash at a planted index is not a hit.
                require(type(obs["exit"]) is int and obs["exit"] == step["exit"], "unexpected exit")
                require(
                    obs["expect"] == step["expect"] and type(obs["value"]) is type(step["value"]),
                    "unexpected response type",
                )
                passed = digest(obs["value"]) == digest(step["value"])
                if not passed:
                    mismatches.append([claim["id"], case, i])
                item[case].append({"passed": passed, "observed": obs})
        item["passed"] = len(mismatches) == start
        expected.append(item)
    require(digest(checks) == digest(expected), "checks")
    require((rc, report.get("status")) == ((3, "red") if mismatches else (0, "green")), "verdict")
    return mismatches


def child_seconds():
    cost = resource.getrusage(resource.RUSAGE_CHILDREN)
    return cost.ru_utime + cost.ru_stime


def observe(owner, repo, sha, raw):
    require(owner.path.read_bytes() == raw, "changed spec")
    started = time.monotonic()
    cpu = child_seconds()
    try:
        result = subprocess.run(
            [
                sys.executable,
                str(owner.bin),
                "--repo",
                str(repo),
                "project",
                "check",
                "--spec",
                str(owner.path),
                "--ref",
                sha,
            ],
            capture_output=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("controller timeout") from exc
    elapsed, charged = time.monotonic() - started, child_seconds() - cpu
    data = json.loads(result.stdout)
    require(owner.path.read_bytes() == raw, "changed spec")
    if result.returncode == 5 and data.get("status") == "infrastructure_error" and data.get("checks") == []:
        outcome = "timeout" if data["reason"] == "timeout" else "infrastructure_error"
        detail = {"outcome": outcome, "reason": data["reason"]}
    else:
        errors = check_evidence(raw, sha, result.returncode, data)
        detail = {"outcome": "mismatch" if errors else "matched", "mismatches": errors, "checks": data["checks"]}
    return {
        "commit": sha,
        "spec_id": hashlib.sha256(b"lcb-project-spec-v2\0" + raw).hexdigest(),
        "wall_seconds": elapsed,
        "child_cpu_seconds": charged,
        **detail,
    }


def sign(owner, spec):
    owner.sign(spec)
    return owner.path.read_bytes()


def revisions(repo):
    path = repo / "app.py"
    require(p9.MATH.count(PRODUCT) == 1, "ambiguous product")
    path.write_text(p9.MATH.replace(PRODUCT, "None"))
    p9.commit(repo, "Before product implementation")
    revisions = {}
    for name, expr in VARIANTS.items():
        path.write_text(p9.MATH.replace(PRODUCT, expr))
        revisions[name] = p9.commit(repo, name)
    return revisions


def summarize(rows):
    """Reject incomplete arms before counting detections. Assert the exact failing steps."""
    arms = ("two_answers", "zero_control", "negative_control")
    require(rows.keys() == set(arms), "incomplete comparison")
    expected = {"original": [], "equivalent": [], "sign": [1], "constant": [2], "zero": [], "negative_multiplier": []}
    faults = expected.keys() - {"original", "equivalent"}
    seen, summaries = set(), {}
    spec_ids = set()
    for arm in arms:
        results = rows[arm]
        require(results.keys() == expected.keys(), "incomplete variants")
        require(len({r["commit"] for r in results.values()}) == len(expected), "reused revision")
        identities = {r["spec_id"] for r in results.values()}
        require(len(identities) == 1 and not identities & spec_ids, "unpaired specification")
        spec_ids.update(identities)
        if arm == "zero_control":
            expected.update(constant=[2, 3], zero=[3])
        elif arm == "negative_control":
            expected.update(constant=[2, 3, 4], sign=[1, 4], negative_multiplier=[4])
        for name, indices in expected.items():
            row = results[name]
            require(row["commit"] == rows["two_answers"][name]["commit"], "unpaired variant")
            require(
                row["outcome"] == ("mismatch" if indices else "matched")
                and row.get("mismatches") == [["product", "positive", i] for i in indices],
                f"{arm}/{name}: unexpected {row['outcome']}",
            )
        detected = {name for name in faults if results[name]["outcome"] == "mismatch"}
        charges = [row["child_cpu_seconds"] for row in results.values()]
        require(all(type(x) in (float, int) and math.isfinite(x) and x > 0 for x in charges), "missing CPU evidence")
        cpu = sum(charges)
        summaries[arm] = {
            "detected": sorted(detected),
            "surviving_faults": sorted(faults - detected),
            "new_detections": sorted(detected - seen),
            "replay_cpu_seconds": cpu,
            "new_detections_per_replay_cpu_second": len(detected - seen) / cpu,
        }
        seen.update(detected)
    return summaries


def run(owner, repo):
    commits = revisions(repo)
    spec = contract()
    rows = {}
    for arm, step in (
        ("two_answers", None),
        ("zero_control", p9.step(["product", "0", "4"], 0)),
        ("negative_control", p9.step(["product", "2", "-4"], -8)),
    ):
        if step:
            spec["claims"][1]["positive"].append(step)
        raw = sign(owner, spec)
        rows[arm] = {}
        for name, sha in commits.items():
            row = observe(owner, repo, sha, raw)
            rows[arm][name] = row
            if name == "original":
                require(row["outcome"] == "matched", f"{arm}: baseline {row['outcome']}")
    return {"informational_only": True, "observations": rows, "equivalent": ["equivalent"], "arms": summarize(rows)}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # The standalone driver must never inherit a repository, signer, agent or user hooks.
        for key in list(os.environ):
            if key.startswith("GIT_") or key in {"SSH_AUTH_SOCK", "XDG_CONFIG_HOME"}:
                del os.environ[key]
        os.environ.update(HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        bundle = root / "controller"
        p9.invoke(ROOT / "scripts/lcb.py", ROOT, "pack", "--target", "bare", "--format", "dir", "--output", bundle)
        owner = p9.Owner(root, bundle)
        print(json.dumps(run(owner, p9.new_repo(root / "app")), sort_keys=True))


if __name__ == "__main__":
    main()
