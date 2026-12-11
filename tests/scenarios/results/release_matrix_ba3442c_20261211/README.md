# Fresh 63-cell release-matrix run at the historical `ba3442c` tree (11 December 2026)

Public record of the fresh stage-H release-protocol repetition run executed on
2026-12-11 against the historical candidate `ba3442c` (tree `03d8681`, identical
to the tree of merge `29ab9dc`), frozen main `60424ea`, and the plain arm, with
the frozen protocol and the unmodified frozen scorer. It is the run record for
the 11 December measured support delivery, which also carries the
[phase A paired replay rows](../phase_a_2026-12-11_pi-glm-5.3.jsonl) and the
[mixed-language live check](../polyglot_live_20261211/). The run is **not**
labelled as the historical candidate `77f9d5a` pinned by the published
`caller.json`, and no historic decisions were reused: the blind proposals of
this run were adjudicated freshly. **No release gate, acceptance threshold or
performance qualification is claimed for this run or for any branch carrying
these files.** The published `77f9d5a` qualification remains the record in
[`../release_matrix_caller/`](../release_matrix_caller/).

## Files

- `summary.json` — compact scorer aggregate (totals, per-arm build/blind/named,
  timing percentiles, usage counters).
- `runs.jsonl` — the 63 normalized terminal rows (same field shape as the
  published matrices; per-row usage counters, labels and failure fields are the
  scorer output over the raw rows).
- `decisions.json` — the fresh adjudication of this run's blind proposals, with
  `_provenance` recording the candidate/main pins and the SHA-256 of every
  input blind `result.json`.
- `provenance.json` — SHA-256 of every committed file, the frozen
  protocol/scorer/labels pins, and the SHA-256 of the run's public archive
  extracts (`packets.jsonl.gz`, `submissions.jsonl.gz`), which remain with the
  full audited archive outside this repository.

## Reconstruction and verification (repository-relative)

The frozen pins are verifiable from a clean checkout:

```sh
python3 - <<'PY'
import hashlib, json
m = json.load(open("tests/scenarios/release_matrix/caller.json"))
protocol = hashlib.sha256(open("tests/scenarios/release_matrix/protocol.json", "rb").read()).hexdigest()
scorer = hashlib.sha256(open("tests/scenarios/release_matrix/report.py", "rb").read()).hexdigest()
assert protocol == m["protocol_sha256"] == "9ffa230282be3f36fb9394c520077855e02fcb16d6625be395aecf9c7fdc4ccf"
assert scorer == "366e690b47829fe7f076488222e78edcf6bd844aa25a5cf983933a405e0b4f63"
assert m["labels_sha256"] == "a4937f945da36e42994d4c31fe4ab8de8230e911f558f2c1ddc13655ce315301"
print("frozen protocol, scorer and labels pins verified")
PY
```

The pinned matrix sources and owner material are reconstructed exactly as in
the published procedure (upstream tags fetched over HTTPS):

```sh
python3 tests/scenarios/release_matrix/prepare.py WORKSPACE/sources WORKSPACE/owners
```

A full re-score needs the private audited run workspace (raw rows, audit
records and the new explicit `ba3442c` manifest), which is not part of this
repository; its location is recorded only in the delivery scratch record. The
committed `runs.jsonl`, `summary.json` and `decisions.json` are the public
record of the run; their digests are pinned in `provenance.json`.

## Phase A paired replay pins (same delivery)

The delivery's phase A rows (`../phase_a_2026-12-11_pi-glm-5.3.jsonl`) pin the
review fixture commit, brief and oracle digests; the pinned fixture
reconstructs deterministically from the in-repo queue sources:

```sh
python3 - <<'PY'
import hashlib, sys, tempfile
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root / "tests" / "scenarios"))
from run_phase_a import prepare, build_clean_subprocess_env
env = build_clean_subprocess_env(Path(tempfile.mkdtemp()), {
    "GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2001-01-01T00:00:00Z",
    "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_NOSYSTEM": "1"})
assert prepare("review", Path(tempfile.mkdtemp()) / "review", env) == "3e88e0c9786ce76a602299dd99ee495b24236c20"
assert hashlib.sha256((root / "tests/scenarios/phase_a/oracle.py").read_bytes()).hexdigest() == "6ba489da20fe8e96ee04ebca44656663551406ff28ac180b7eb15800b88b76b0"
assert hashlib.sha256((root / "tests/scenarios/phase_a/review.md").read_bytes()).hexdigest() == "1ac2dc4d184c28ac4efac0514acf7436cd944461a37b5b140ab3a7bfce1aa389"
assert hashlib.sha256((root / "tests/scenarios/phase_a/greenfield.md").read_bytes()).hexdigest() == "d286e56609d01b0af054ecc48e9e48aa1c3673b4f5fc461beab0e42e495600d2"
print("phase A fixture, oracle and brief pins verified")
PY
```
