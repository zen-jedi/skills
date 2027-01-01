"""The journal operations of `project build` (`start`, `status` and `claim`) as a command. Frozen: do not edit.

`project build` performs them in its own process, around its checks and its OpenCode turns. Tests of what stops or
moves a journal (the sandbox's denies and mount points, a tampered scope, a planted ref) run them one at a time here,
in a repository that is no records project: only the red baseline, which needs one and bubblewrap, is stubbed. The
repository checks are those `lcb.main` makes for `project`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from lib import build, git_ops, run, sandbox  # noqa: E402

build.baseline = lambda root, sha, spec: {"sha": sha, "public": {}, "first_failure": "persist_sorted",
                                          "reason": "behavior_mismatch"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("operation", choices=["start", "status", "claim"])
    parser.add_argument("--id", default="default")
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    try:
        sandbox.require_safe_git_config(args.repo)
        sandbox.require_own_git_dir(args.repo)
        git_ops.require_files_ref_storage(args.repo)
        out = run.transition(args, json.loads(args.plan.read_text(encoding="utf-8")) if args.plan else None)
        code = 0 if out["ok"] else 4
    except git_ops.LcbError as exc:
        out, code = exc.to_dict(), exc.exit_code
    print(json.dumps(out, separators=(",", ":")))
    return code


if __name__ == "__main__":
    sys.exit(main())
