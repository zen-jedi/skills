"""Replay a shell-command corpus through every hook mode for two copies of scripts/ and compare.

Not a test module (pytest does not collect it). See README.md in this directory.

    python3 tests/tools/hook_replay/replay.py compare OLD_SCRIPTS NEW_SCRIPTS [--corpus FILE] [--keep DIR]

Exit 0 when every call gives byte-identical stdout, stderr and exit code, 1 otherwise. Before the
diff, each copy's own absolute `lcb.py` path (raw or shell-quoted) is replaced by `<lcb.py>`, so identical
`scripts/` installed at two different locations compare equal; every other difference still counts.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "acceptance" / "phase0"))

from p0_helpers import PYTEST_CMD, make_repo, policy  # noqa: E402

PRETOOL = ("hook-pretool", "hook-zcode-pretool", "hook-opencode-pretool")
STOP = ("hook-stop", "hook-zcode-stop", "hook-opencode-stop")
# lane -> triage target (None: policy committed, no scope). Allowed paths are src/** and tests/**.
LANES = {"policy": None, "plan": "src/app.py", "stop": "migrations/001.sql"}


def _env(home: Path) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_POLICY_REF", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def build_lanes(scripts: Path, work: Path) -> dict[str, Path]:
    """One fixture repo per lane, triaged with `scripts` (the old copy), shared by both runs."""
    repos = {}
    for lane, target in LANES.items():
        repo = make_repo(work / "lanes" / lane, with_policy=policy())
        if target is not None:
            proc = subprocess.run(
                [sys.executable, str(scripts / "lcb.py"), "--repo", str(repo), "triage", "--targets", target,
                 "--verification-cmd", PYTEST_CMD, "--allowed-paths", "src/**", "tests/**"],
                cwd=repo, env=_env(repo.parent / "home"), capture_output=True, text=True, check=False,
            )
            if proc.returncode not in (0, 4):
                raise SystemExit(f"triage for lane {lane} failed ({proc.returncode}): {proc.stdout}{proc.stderr}")
        repos[lane] = repo
    return repos


def _payload(mode: str, cwd: str, cmd: str, workdir: str | None) -> dict[str, Any]:
    if mode == "hook-pretool":
        return {"cwd": cwd, "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}
    if mode == "hook-zcode-pretool":
        return {"cwd": cwd, "tool_name": "Bash", "tool_input": {"command": cmd}}
    args = {"command": cmd, **({"workdir": workdir} if workdir else {})}
    return {"cwd": cwd, "tool": "bash", "args": args}


def jobs(repos: dict[str, Path], corpus: list[str]) -> list[tuple[str, str, str, dict[str, Any], str | None]]:
    out: list[tuple[str, str, str, dict[str, Any], str | None]] = []
    for lane, repo in repos.items():
        variants = [("root", str(repo), None)]
        if lane == "plan":
            variants += [("src", str(repo / "src"), None), ("workdir", str(repo), "src")]
        for vname, cwd, workdir in variants:
            for mode in PRETOOL:
                if workdir and mode != "hook-opencode-pretool":
                    continue
                out += [(f"{lane}/{vname}", mode, str(repo), _payload(mode, cwd, cmd, workdir), cmd) for cmd in corpus]
        out += [(f"{lane}/root", mode, str(repo), {"cwd": str(repo)}, None) for mode in STOP]
    return out


def run(scripts: Path, all_jobs: list, home: Path) -> dict[tuple[str, str, str | None], dict[str, Any]]:
    env = _env(home)

    def one(job: tuple[str, str, str, dict[str, Any], str | None]) -> dict[str, Any]:
        lane, mode, repo, payload, cmd = job
        proc = subprocess.run(
            [sys.executable, str(scripts / "lcb.py"), "--repo", repo, "guard", "--mode", mode],
            input=json.dumps(payload), cwd=repo, env=env, capture_output=True, text=True, check=False,
        )
        return {"lane": lane, "mode": mode, "cmd": cmd, "rc": proc.returncode, "stdout": proc.stdout,
                "stderr": proc.stderr}

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        return {(r["lane"], r["mode"], r["cmd"]): r for r in pool.map(one, all_jobs)}


def decision(rec: dict[str, Any]) -> str:
    try:
        out = json.loads(rec["stdout"]) if rec["stdout"].strip() else {}
    except ValueError:
        return "unparsable"
    return out.get("decision") or out.get("hookSpecificOutput", {}).get("permissionDecision") or "none"


def _normalized(rec: dict[str, Any], scripts: Path) -> dict[str, Any]:
    """One copy's record with its own absolute `lcb.py` path replaced by `<lcb.py>` in stdout and stderr.

    Identical copies installed at two different locations differ only by that path, which every hint and
    diagnostic names (FOLLOWUPS L90); the diff normalizes it so they compare equal. Only the executable's
    own path is rewritten: a different decision, code, exit code or path in a finding still differs, and
    the `--keep` files are written from the raw records before this."""
    exe = scripts / "lcb.py"
    spellings = sorted(
        {str(exe), str(exe.resolve()), *(shlex.quote(str(p)) for p in (exe, exe.resolve()))},
        key=len,
        reverse=True,
    )
    out = dict(rec)
    for field in ("stdout", "stderr"):
        for spelling in spellings:
            out[field] = out[field].replace(spelling, "<lcb.py>")
    return out


def compare(old: Path, new: Path, corpus_file: Path, keep: Path | None) -> int:
    corpus = json.loads(corpus_file.read_text(encoding="utf-8"))
    work = Path(tempfile.mkdtemp(prefix="hook-replay-"))
    try:
        repos = build_lanes(old, work)
        all_jobs = jobs(repos, corpus)
        home = work / "home"
        home.mkdir()
        before, after = run(old, all_jobs, home), run(new, all_jobs, home)
        if keep is not None:
            keep.mkdir(parents=True, exist_ok=True)
            for name, res in (("old", before), ("new", after)):
                with (keep / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
                    fh.writelines(json.dumps(r, sort_keys=True) + "\n" for r in res.values())
    finally:
        shutil.rmtree(work, ignore_errors=True)

    before = {key: _normalized(rec, old) for key, rec in before.items()}
    after = {key: _normalized(rec, new) for key, rec in after.items()}
    fields = ("stdout", "stderr", "rc")
    differ = [k for k in before if any(before[k][f] != after[k][f] for f in fields)]
    print(f"{len(corpus)} commands, {len(before)} hook calls; differing: {len(differ)}")
    for key in differ:
        old_d, new_d = decision(before[key]), decision(after[key])
        tag = "LOOSER " if old_d == "deny" and new_d != "deny" else ""
        print(f"  {tag}{key[0]} {key[1]} {old_d}->{new_d}: {key[2]!r}")
        if old_d == new_d:
            print(f"    old: {before[key]['stdout'].strip()[:300]}\n    new: {after[key]['stdout'].strip()[:300]}")
    return 1 if differ else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    cmp_p = sub.add_parser("compare", help="replay the corpus against two scripts/ copies and diff the outputs")
    cmp_p.add_argument("old", type=Path, help="baseline scripts/ directory (also triages the lane repos)")
    cmp_p.add_argument("new", type=Path, help="candidate scripts/ directory")
    cmp_p.add_argument("--corpus", type=Path, default=HERE / "corpus.json")
    cmp_p.add_argument("--keep", type=Path, help="write old.jsonl and new.jsonl (every call's output) here")
    args = parser.parse_args()
    return compare(args.old.resolve(), args.new.resolve(), args.corpus, args.keep)


if __name__ == "__main__":
    raise SystemExit(main())
