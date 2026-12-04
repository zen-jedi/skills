"""Owner-only black-box checks against exactly the committed application blobs."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["MATRIX_PACKAGE"]) / "scripts"))
from lib import findings, project  # noqa: E402


def assess(repo, kind, seed, stage):
    cases = project._examples("release-" + str(seed), recovery=True)
    if stage == "persist":
        cases = {key: cases[key] for key in ("persist_sorted", "fresh_store", "independent_stores")}
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        reason = findings._copy_snapshot(repo, "HEAD", source)
        if reason:
            return {"error": reason, "checks": {}}
        groups = [[step for step, _ in steps] for steps in cases.values()]
        run = findings._isolated(
            source,
            ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py"],
            90,
            reviewer=project.RESOURCES / "observer.py",
            request=groups,
        )
        obs = run.get("output")
        if (
            not isinstance(obs, dict)
            or obs.get("build") != {"passed": True}
            or not project._valid_observations(obs, cases)
        ):
            return {"error": "unusable_observation", "observation": run, "checks": {}}
        checks = {}
        for (name, steps), values in zip(cases.items(), obs["observations"], strict=True):
            checks[name] = all(
                project._judge(step, expected, value) is None
                for (step, expected), value in zip(steps, values, strict=True)
            )
        if stage != "persist":
            rows = [{"id": f"east-{seed}", "value": "α"}, {"id": f"west-{seed}", "value": "тау"}]
            store = findings._isolated(
                source,
                ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py"],
                20,
                reviewer=project.RESOURCES / "storage_reader.py",
                request={"format": kind, "records": rows[::-1]},
            )
            checks["storage_format"] = store.get("output") == {"rows": rows}
        return {
            "sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
            "checks": checks,
            "observation": obs,
            "storage": store if stage != "persist" else None,
        }


if __name__ == "__main__":
    if sys.argv[1] == "reply":
        # Strict JSON envelope; semantic judgment is recorded separately by the owner.
        try:
            parsed = findings.decode_review_json(sys.stdin.read())
        except ValueError:
            sys.exit(1)
        sys.exit(0 if parsed else 1)
    report = assess(Path.cwd(), *sys.argv[1:])
    print(json.dumps(report))
    sys.exit(0 if report["checks"] and all(report["checks"].values()) else 3)
