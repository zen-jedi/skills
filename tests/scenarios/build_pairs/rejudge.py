"""Judge attempts that were set aside for a judge timeout again: `rejudge.py RUNDIR`. Does the code itself hang?"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import box
import run

every = {t["id"]: t for r in (1, 2) for t in box.tasks(r)}
for out in sorted(Path(sys.argv[1]).glob("infra-*")):
    row = json.loads((out / "row.json").read_text())
    with tempfile.TemporaryDirectory(dir=box.W / "tmp") as tmp:
        work = Path(tmp) / "work"
        base = run.prepare(every[row["task"]], work)
        subprocess.run(["git", "apply", str(out / "patch.diff")], cwd=work, check=True)
        again = run.judge(every[row["task"]], work, base)
    print(json.dumps({"attempt": out.name, "harness": again["harness"], "passed": again["passed"]}), flush=True)
