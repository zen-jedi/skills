"""Measure the offline R3 controls against the current checkout. See docs/specs/phase-13-hermetic-controls.md."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_REVIEW = "tests/scenarios/test_review_check.py::test_unavailable_or_stale_leaves_hypotheses"
_REPLAY = "tests/acceptance/phase10/test_u6_host_review_replay.py::test_"
_RUN = "tests/acceptance/phase3/test_u2_durable_run.py::test_"
_BASE = "tests/acceptance/phase9/test_u4_cli_baseline.py::test_interrupt_at_private_base_publication_recovers"
_HOST = "tests/acceptance/phase5/test_u4_opencode.py::test_"
_BUILD = _HOST + "recovers_verified_candidate_and_accepted_wave"
_DELIVERY = _HOST + "process_recovery"
_TIMEOUT = 540

# Each entry binds a decision to the exact tests that observe it. The hosted
# build recipe injects both losses during one build and checks the commit count.
CONTROLS = {
    "missing_reviewer": (_REVIEW,),
    "empty_test_set": ("tests/acceptance/phase0/test_u5_oracle.py::test_empty_oracle_detected_without_policy_too",),
    "stale_sha": (_REVIEW,),
    "missing_policy": ("tests/unit/test_ci_policy.py::test_legacy_repo_without_policy_skips_the_oracle",),
    "changed_contract": (_REPLAY + "nondeterministic_probe_gets_review_replay_mismatch",
                         _REPLAY + "host_review_replay_without_bwrap_refuses_with_isolation_unavailable"),
}
TRANSITIONS = {
    "run-before-publish": (_RUN + "lcb_killed_while_publishing_the_checkpoint[run-before-publish]",),
    "run-after-publish": (_RUN + "lcb_killed_while_publishing_the_checkpoint[run-after-publish]",),
    "verify-before-receipt": (_RUN + "verify_killed_before_its_receipt_is_written",),
    "project_before_base": (_BASE + "[before]",),
    "project_after_base": (_BASE + "[after]",),
    "build-after-fast-forward": (_BUILD,),
    "opencode-after-integration": (_BUILD,),
    "opencode-after-submit": (_DELIVERY + "[interrupt]", _DELIVERY + "[redelivery]"),
    "opencode-before-record-reply": (_DELIVERY + "[lost-reply]",),
}
NODES = sorted({node for tests in (*CONTROLS.values(), *TRANSITIONS.values()) for node in tests})


def verified_rows(journal: dict) -> list[dict]:
    """Any missing proof makes the whole observation unavailable, including a successful pytest skip."""
    if (not NODES or type(journal["exitstatus"]) is not int or journal["exitstatus"] != 0
            or journal["collected"] != len(NODES)):
        raise ValueError("R3 collection or test run incomplete")
    expected = Counter((node, phase) for node in NODES for phase in ("setup", "call", "teardown"))
    observed = Counter()
    for report in journal["reports"]:
        if report["outcome"] != "passed" or "wasxfail" in report:
            raise ValueError(f"R3 control did not pass unconditionally: {report['nodeid']}")
        observed[report["nodeid"], report["phase"]] += 1
    if expected != observed:
        raise ValueError("R3 journal does not match the exact requested phases")
    rows = []
    for control, tests in CONTROLS.items():
        outcome = "no_policy" if control == "missing_policy" else "refused"
        rows.append({"control": control, "outcome": outcome, "evidence": list(tests)})
    for point, tests in TRANSITIONS.items():
        rows.append({"control": point, "outcome": "recovered", "evidence": list(tests),
                     "injection": "PowerLoss" if _BUILD in tests else "SIGKILL"})
    return rows


def measure(work: Path, output: Path) -> None:
    if not shutil.which("bwrap"):
        raise RuntimeError("bwrap is required to observe the independent host replay")
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    work.mkdir(parents=True, exist_ok=False)
    home = work / "home"
    home.mkdir()
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TMPDIR") if key in os.environ}
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONNOUSERSITE="1")
    repo = work / "repo"
    repo.mkdir()
    journal = repo / "journal.json"
    # Reuse the same public CLI fixtures that CI exercises. No remote host,
    # inherited pytest selection, ambient plugin or shared pytest cache.
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "scripts.ci.pytest_results",
         "--lcb-results", str(journal), "--tb=short", *NODES],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=_TIMEOUT,
    )
    if proc.returncode:
        raise RuntimeError(f"R3 controls failed ({proc.returncode}) {proc.stdout[-1600:]} {proc.stderr[-300:]}")
    rows = verified_rows(json.loads(journal.read_text(encoding="utf-8")))
    corpus = repo / "corpus"
    corpus.mkdir()
    queue = sorted((ROOT / "tests/scenarios/phase_a/queue").glob("*.py"))
    if not queue:
        raise ValueError("missing queue corpus")
    for src in queue:
        shutil.copyfile(src, corpus / src.name)
    sources = sorted({node.partition("::")[0] for node in NODES} | {"tests/scenarios/r3_controls.py"})
    manifest = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in sources}
    (corpus / "recipes.json").write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
    (repo / "controls.jsonl").write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
                                         encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "--", "corpus", "controls.jsonl", "journal.json"],
                 ["-c", "user.name=R3", "-c", "user.email=r3@example.invalid", "commit", "-qm", "R3 evidence"]):
        subprocess.run(["git", *args], env=env, cwd=repo, check=True, timeout=30)
    # These are control outcomes, never seeded defect hits. Publish zeros
    # only after ALL of the independent rejection and idempotence checks.
    attempt = {
        "attempt": 1, "seeded": 0, "hits": 0, "invalid_rows": 0, "claimed": [], "confirmed": [],
        "controls_total": len(rows), "controls_ok": len(rows), "output": "controls.jsonl",
        "false_accepts": 0, "duplicate_integrations": 0, "passed": True, "task_id": "r3-controls",
    }
    doc = {
        "state": "hermetic", "cell": {"host": "freehand", "backend": "none", "profile": "python-public-api"},
        "host_version": platform.python_version(), "backend_version": "none", "profile_version": "v1",
        "model": "hermetic-harness", "model_version": "v1", "limits": {
            "timeout_seconds": _TIMEOUT, "max_output_tokens": 0, "temperature": 0, "context_tokens": 0,
        },
        "control_rows": rows, "artifacts": ["journal.json", "corpus/recipes.json"], "attempts": [attempt],
    }
    with output.open("x", encoding="utf-8") as stream:
        json.dump(doc, stream, indent=2)
        stream.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, help="Fresh evidence directory (default: OUTPUT.work)")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        measure((args.workdir or Path(str(args.output) + ".work")).absolute(), args.output.absolute())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"R3 observation unavailable: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
