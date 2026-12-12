#!python3
"""Offline verifier for the H blind freehand release evidence (2026-12-12).

Run from the repository root (or anywhere inside it):

    python3 tests/scenarios/results/blind_h_freehand_20261212/verify.py

Standard library only; no network, no product dependencies. It re-derives every
number from the packaged public evidence instead of trusting the compact report:

- package integrity: exact file set, gzip prefix, byte-deterministic re-encode,
  recomputed sha256 of each public prompt / raw reply / answer;
- fresh per-proposal decisions are read from the compressed evidence and each
  expanded finding is read from the public answer, then scored through the
  repository's frozen ``report.matched()`` semantics; invalid workflow rows
  stay unresolved (matched() is never called for them, denominators unchanged);
- recomputed per-arm and per-corpus counters are cross-checked against
  compact-report.json (zero-valued ``additional`` entries ignored);
- all 20 seeded defects and all 20 working controls are present exactly once,
  and the 40 owner replays are unique, all agreeing, with recorded behavior
  before/after on one pinned upstream and snapshot revision per corpus.

Exit 0 accepts the evidence. ``--self-test`` additionally copies this directory
to a temp fixture, accepts the true copy and rejects a tampered copy.
"""

import argparse
import collections
import gzip
import hashlib
import io
import json
import shutil
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent
ARMS = ("h-base-01", "h-candidate-01", "h-candidate-02")
GZ_PREFIX = b"\x1f\x8b\x08"
REQUIRED_CASES = 40
DEFECTS_TOTAL = 20
CONTROLS_TOTAL = 20
CORPORA = ("boltons", "more", "networkx")


class Reject(Exception):
    pass


def sha(b):
    return hashlib.sha256(b).hexdigest()


def canon_gz(obj):
    blob = (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, filename="") as g:
        g.write(blob)
    return buf.getvalue()


def load_arm(path, arm):
    raw = path.read_bytes()
    if raw[:3] != GZ_PREFIX:
        raise Reject(f"{path.name}: bad gzip prefix")
    if raw[4:8] != b"\0\0\0\0":
        raise Reject(f"{path.name}: gzip mtime not zero (not the deterministic format)")
    if canon_gz(json.loads(gzip.decompress(raw))) != raw:
        raise Reject(f"{path.name}: not byte-identical to its deterministic re-encoding")
    d = json.loads(gzip.decompress(raw))
    if d.get("arm") != arm or d.get("measured_commit") != d["compact"]["measured_commit"]:
        raise Reject(f"{path.name}: arm/measured_commit mismatch inside the archive")
    return d


def load_repo_report(repo):
    sys.dont_write_bytecode = True
    runner = Path(repo) / "tests" / "scenarios" / "release_matrix"
    if not runner.is_dir():
        raise Reject(f"no release_matrix under {repo}")
    sys.path.insert(0, str(runner))
    try:
        import report as REPORT
    finally:
        sys.path.pop(0)
    return REPORT


def check_owner_replay(orp, arm_snapshots):
    results = orp.get("results") or []
    ids = [r["case"] for r in results]
    if len(ids) != len(set(ids)) or len(set(ids)) != REQUIRED_CASES:
        raise Reject(f"owner replay: expected {REQUIRED_CASES} unique cases, got {len(set(ids))}")
    if not orp.get("all_agree") or any(not r.get("agrees") for r in results):
        raise Reject("owner replay: not all cases agree")
    corpora = {}
    for r in results:
        for k in ("before", "after", "snapshot", "upstream", "case", "component", "truth", "project"):
            if k not in r:
                raise Reject(f"owner replay case {r.get('case')}: missing {k}")
        p = r["project"]
        if p not in CORPORA:
            raise Reject(f"owner replay: unknown project {p}")
        if r["snapshot"] != orp["snapshots"][p] or r["upstream"] != orp["upstreams"][p]:
            raise Reject(f"owner replay case {r['case']}: revision drift inside the replay")
        for arm, snaps in arm_snapshots.items():
            if snaps[p] != r["snapshot"]:
                raise Reject(f"owner replay {p}: snapshot differs from arm {arm}")
        corpora.setdefault(p, {"cases": []})["cases"].append(
            {"id": r["case"], "component": r["component"], "truth": r["truth"]})
    truths = [r["truth"] for r in results]
    if truths.count("defect") != DEFECTS_TOTAL or truths.count("guarded") != CONTROLS_TOTAL:
        raise Reject(f"owner replay: expected {DEFECTS_TOTAL}+{CONTROLS_TOTAL} cases, got "
                     f"{truths.count('defect')}+{truths.count('guarded')}")
    return corpora


def verify(dirpath, repo):
    dirpath = Path(dirpath)
    report = json.loads((dirpath / "compact-report.json").read_text())
    present = sorted(p.name for p in dirpath.iterdir())
    expected = sorted(["compact-report.json", "owner-replay.json", *(f"{a}.json.gz" for a in ARMS)])
    for name in ("README.md", "verify.py"):
        if name not in present:
            raise Reject(f"missing {name}")
    for name in present:
        if name == "__pycache__":
            continue
        if name not in expected + ["README.md", "verify.py"]:
            raise Reject(f"unexpected extra file {name}")
    if sorted(report["arms"]) != sorted(ARMS):
        raise Reject("compact-report arms mismatch")

    REPORT = load_repo_report(repo)
    arms = {a: load_arm(dirpath / f"{a}.json.gz", a) for a in ARMS}
    for a in ARMS:
        if arms[a]["compact"] != report["arms"][a]:
            raise Reject(f"{a}: compact block inside archive differs from compact-report.json")

    # snapshot revision per corpus, identical across arms
    arm_snapshots = {}
    for a, d in arms.items():
        snaps = {}
        for c in d["cells"]:
            corpus = c["id"].split("-")[1]
            if corpus != c["task"]:
                raise Reject(f"{a}/{c['id']}: task does not match cell id")
            sha_here = (c.get("expanded") or {}).get("sha") or (c.get("packet", {}).get("packet", {}) or {}).get("sha")
            if not sha_here:
                raise Reject(f"{a}/{c['id']}: no snapshot sha in expanded answer or packet")
            if snaps.setdefault(corpus, sha_here) != sha_here:
                raise Reject(f"{a}: snapshot drift across cells of {corpus}")
        if sorted(snaps) != sorted(CORPORA):
            raise Reject(f"{a}: expected one cell per corpus")
        arm_snapshots[a] = snaps
    base = arm_snapshots[ARMS[0]]
    for a, snaps in arm_snapshots.items():
        if snaps != base:
            raise Reject(f"{a}: snapshots differ from {ARMS[0]}")

    orp = json.loads((dirpath / "owner-replay.json").read_text())
    corpora = check_owner_replay(orp, arm_snapshots)

    summary = {}
    for a, d in arms.items():
        per_corpus, extra_all, labels = {}, collections.Counter(), {}
        for c in d["cells"]:
            corpus = corpora[c["task"]]
            if sha(c["prompt"].encode()) != c["prompt_sha256"]:
                raise Reject(f"{a}/{c['id']}: prompt sha mismatch")
            if sha(c["raw_reply"].encode()) != c["raw_reply_sha256"]:
                raise Reject(f"{a}/{c['id']}: raw reply sha mismatch")
            valid = c.get("execution") == "completed" and not c.get("failure_stage")
            if valid:
                if sha(c["answer"].encode()) != c["answer_sha256"]:
                    raise Reject(f"{a}/{c['id']}: answer sha mismatch")
                if c["answer"] != c["expanded"]["text"]:
                    raise Reject(f"{a}/{c['id']}: answer text differs from expanded finding text")
                findings = json.loads(c["answer"]).get("findings")
                if not isinstance(findings, list):
                    raise Reject(f"{a}/{c['id']}: answer has no findings list")
                row = {"id": c["id"],
                       "proposals": [{"component": f.get("component"), "status": f.get("status")}
                                     for f in findings]}
                try:
                    vals, extra = REPORT.matched(row, corpus, {c["id"]: d["decisions"][c["id"]]})
                except (ValueError, KeyError) as e:
                    raise Reject(f"{a}/{c['id']}: frozen matched() rejected the decisions: {e}") from e
                extra_all.update(extra)
                lab = {x["id"]: {"truth": x["truth"], "final": vals.get(x["id"], "unresolved")}
                       for x in corpus["cases"]}
            else:
                # invalid row: every frozen case stays unresolved, matched() never called
                lab = {x["id"]: {"truth": x["truth"], "final": "unresolved"} for x in corpus["cases"]}
            labels[c["id"]] = lab
            cells = list(lab.values())
            per_corpus[c["task"]] = {
                "seeded_defects_found": sum(v["final"] == "defect" and v["truth"] == "defect" for v in cells),
                "seeded_defects_total": sum(v["truth"] == "defect" for v in cells),
                "good_controls": sum(v["final"] == "guarded" and v["truth"] == "guarded" for v in cells),
                "controls_total": sum(v["truth"] == "guarded" for v in cells),
                "false_positives": sum(v["final"] == "defect" and v["truth"] == "guarded" for v in cells),
                "unresolved": sum(v["final"] == "unresolved" for v in cells),
            }
        allv = [v for lab in labels.values() for v in lab.values()]
        tp = sum(v["final"] == "defect" and v["truth"] == "defect" for v in allv)
        fp = sum(v["final"] == "defect" and v["truth"] == "guarded" for v in allv)
        compact = report["arms"][a]
        if per_corpus != compact["per_corpus"]:
            raise Reject(f"{a}: recomputed per-corpus counters differ from the compact report\n"
                         f"  recomputed: {json.dumps(per_corpus, sort_keys=True)}\n"
                         f"  compact:    {json.dumps(compact['per_corpus'], sort_keys=True)}")
        blind = compact["blind"]
        checks = {
            "seeded_defects": tp,
            "false_alarms_on_controls": fp,
            "good_controls": sum(v["final"] == "guarded" and v["truth"] == "guarded" for v in allv),
            "resolved": sum(v["final"] in ("defect", "guarded") for v in allv),
        }
        for k, v in checks.items():
            if blind[k] != v:
                raise Reject(f"{a}: recomputed {k} = {v}, compact says {blind[k]}")
        add_c = {k: v for k, v in (blind.get("additional") or {}).items() if v}
        add_r = {k: v for k, v in extra_all.items() if v}
        if add_c != add_r:
            raise Reject(f"{a}: recomputed additional counters differ from the compact report\n"
                         f"  recomputed: {json.dumps(add_r, sort_keys=True)}\n"
                         f"  compact:    {json.dumps(add_c, sort_keys=True)}")
        confirmed = tp + extra_all.get("other_true_defect", 0)
        predicted = confirmed + fp + extra_all.get("false_defect", 0) + extra_all.get("unverified_defect", 0)
        if abs(blind["recall"] - tp / DEFECTS_TOTAL) > 1e-9:
            raise Reject(f"{a}: recall mismatch")
        if predicted and abs((blind["precision"] or 0) - confirmed / predicted) > 1e-9:
            raise Reject(f"{a}: precision mismatch")
        summary[a] = {
            "valid_corpora": sum(1 for c in d["cells"]
                                 if c.get("execution") == "completed" and not c.get("failure_stage")),
            "seeded_defects": f"{tp}/{DEFECTS_TOTAL}",
            "working_controls": f"{checks['good_controls']}/{CONTROLS_TOTAL}",
            "false_positives": fp,
            "recall": blind["recall"], "precision": blind["precision"],
            "additional": {k: v for k, v in extra_all.items() if v},
        }
    return summary


def self_test(repo):
    # fixture must live inside the repo tree so the repository root resolves
    root = Path(repo)
    fixture = root / "tests" / "scenarios" / "results" / ".h-verify-selftest-fixture"
    if fixture.exists():
        shutil.rmtree(fixture)
    try:
        shutil.copytree(DIR, fixture, ignore=shutil.ignore_patterns("verify.py", "__pycache__"))
        shutil.copy2(Path(__file__), fixture / "verify.py")
        verify(fixture, root)  # true copy must be accepted
        print("self-test: true copy accepted (ok)")
        # tamper the decompressed content but keep the deterministic encoding
        target = fixture / "h-candidate-02.json.gz"
        d = json.loads(gzip.decompress(target.read_bytes()))
        c = next(x for x in d["cells"] if x.get("execution") == "completed" and not x.get("failure_stage"))
        cid = c["id"]
        first = min(d["decisions"][cid])
        d["decisions"][cid][first]["case"] = "0000000000"
        target.write_bytes(canon_gz(d))
        try:
            verify(fixture, root)
        except Reject:
            print("self-test: tampered copy rejected (ok)")
            return
        raise Reject("self-test: tampered copy was ACCEPTED") from None
    finally:
        shutil.rmtree(fixture, ignore_errors=True)


def main():
    sys.dont_write_bytecode = True
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test", action="store_true",
                   help="also verify a temp fixture copy and reject a tampered variant")
    args = p.parse_args()
    repo = None
    for parent in DIR.parents:
        if (parent / "tests" / "scenarios" / "release_matrix" / "report.py").is_file():
            repo = parent
            break
    if repo is None:
        raise SystemExit("verify: cannot locate a repository root containing "
                         "tests/scenarios/release_matrix/report.py above the evidence dir")
    if repo != DIR.parents[3]:
        print(f"verify: note: repository root resolved to {repo.name}", file=sys.stderr)
    if args.self_test:
        self_test(repo)
    summary = verify(DIR, repo)
    print(json.dumps({"accepted": True, "arms": summary}, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Reject as e:
        print(f"verify: REJECTED: {e}", file=sys.stderr)
        raise SystemExit(1) from e
