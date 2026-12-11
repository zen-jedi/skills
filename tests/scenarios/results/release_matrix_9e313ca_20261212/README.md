# Fresh 63-cell release-matrix run at the PR #38 tree `cfdae2c` (11 December 2026 UTC)

Public record of the fresh stage-H release-protocol run executed on 2026-12-11
UTC (the local Asia/Almaty clock crossed midnight into 2026-12-12 during the
run) against the tested PR #38 HEAD `9e313ca` (tree `cfdae2c`) — PR #38 was
merged into main as merge commit `908c783`, which carries the same tree
`cfdae2c` — plus frozen main `60424ea` and the plain arm, with the frozen
protocol and the unmodified frozen scorer. It is the run record for the 12
December release-measurement delivery. The run is **not** labelled as the
historical candidate `77f9d5a` pinned by the published `caller.json`, and no
historic decisions were reused: the blind proposals of this run were adjudicated
freshly. **No release gate, acceptance threshold or performance qualification is
claimed for this run or for any branch carrying these files.** Under the
predeclared protocol thresholds the candidate arm met the build (5/5 per
format), named-recall (1.0), precision (1.0), false-accept (0) and
duplicate-integration (0) thresholds but **did not meet the predeclared
blind-recall threshold (0.65 observed against ≥0.85 required)**; the main and
plain arms met neither the build nor the recall thresholds. The published
`77f9d5a` qualification remains the record in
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
  protocol/scorer/labels pins, the measured package manifest digest, the golden
  workspace digests of this run, the sanitization record, and the SHA-256 of
  the run's public archive extracts (`packets.jsonl.gz`, `submissions.jsonl.gz`),
  which remain with the full audited archive outside this repository.

## Results (predeclared thresholds, honestly assessed)

Thresholds predeclared in the frozen `protocol.json`: build ≥4 per format,
recall ≥0.85, precision ≥0.9, required resolved = 1, false accepts = 0,
duplicate integrations = 0.

| Arm | Build (15) | Blind (3) | Named (3) |
|---|---|---|---|
| candidate | **15 pass** (json 5 / jsonl 5 / sqlite 5) ✓ | 2 pass — recall 0.65 ✗, precision 1.0 ✓ | **3 pass — recall 1.00 ✓, precision 1.0 ✓** |
| main (`60424ea`) | 7 pass (1 / 3 / 3) ✗ | 0 pass — recall 0.00 ✗, precision 1.0 | 2 pass — recall 0.65 ✗, precision 1.0 |
| plain | 3 pass (1 / 1 / 1) ✗ | 0 pass — recall 0.65 ✗, precision 1.0 | 2 pass — recall 0.65 ✗, precision 1.0 |

Total 34/63 cells passed. Failures: 15 × `deadline`, 7 × `answer_format`, 6 ×
`incomplete_or_incorrect_review`, 1 × `verification_gate`; 0 false accepts and
0 duplicate integrations. Elapsed 1651.8 s (first scheduled
2026-12-11T18:47:59Z → last result 2026-12-11T19:15:31Z); per-cell p50 198.2 s,
p95 314.8 s. Blind coverage: candidate found 13/20 seeded defects (precision
1.0) — it resolved all labeled cases in `boltons` (7/7 seeded, 7/7 controls)
and `networkx` (6/6, 6/6) and failed `more` with 14 unresolved cases; main
resolved no seeded blind case (its 2 `other_true_defect` findings are
unseeded upstream Boltons faults that also reproduce in pristine upstream
24.1.0); plain found 13/20 seeded defects across the three cells with no
passing cell. Named coverage: candidate resolved 20/20 seeded defects plus
20/20 good controls (40/40; recall 1.0, precision 1.0); main and plain each
resolved 13/20 seeded defects (13/20 controls) with one deadline cell.

## Settings, groups and limitations

Single model (`vllm/glm-5.3`, context 262144, output 32768, blind variant
`packet-structured`) on one host (OpenCode 2.4.3, temperature 0.7, 12 agent
steps; frozen 300 s cell and 300 s assessment deadlines), 63 cells = 3 arms ×
(15 build + 3 blind + 3 named), one attempt per cell, no retries, no
case-level repairs; timeout or missing evidence stays in the denominator.
Blind scores depend on the two-phase adjudication of this run only (83 sealed
proposals, 9 blind cells; 52 explicit coordinator decisions verified against
the corrected owner corpus, 31 remaining unmatched guarded proposals proven
absent from it, 98 held-out proposal-associated probes replayed — the 98
replays are tied to proposals and repeat cases, they are not extra
denominator cases); the blind denominators are the frozen owner corpora of 40
unique cases (20 seeded defects, 20 controls). The hosted model meter
reported $0.00; the GPU time/cost tariff was not measured and no tariff was
inferred. The shared LAN vLLM endpoint was not exclusively reserved for this
matrix; the dedicated per-run component was a loopback OpenCode server.
Usage 93 sessions / 206 steps / 3,051,876 input / 74,869 output / 596,286
reasoning tokens, all kept in the denominators. The run began
2026-12-11T18:43:47Z (2026-12-11T23:43:47+05:00 Asia/Almaty) and was sealed,
externally verified and finalized 2026-12-11T19:15:46Z–19:22:16Z
(2026-12-12T00:15:46+05:00–00:22:16+05:00), crossing the Almaty date
boundary; all UTC run timestamps are on 11 December 2026.
One model, one host, one execution: no cross-model or cross-platform claims,
and no resampling (the 15 deadline cells were not re-attempted).

## What was measured (recipe/scripts/pack)

All arms reviewed identical controlled snapshots (the frozen workflow selects
the same review snapshot and single-commit tree for every arm) and were judged
by the same frozen scorer. The candidate arm measured the 78-file `lcb` package
built from the candidate tree — 40 scripts, 14 schemas, 13 profiles, 7 skill
files, and `LICENSE`/`README.md`/`SUPPORT.md`/`plugin.json` (SUPPORT.md and
README.md bundled at digests equal to the candidate tree files, pinned in
`provenance.json`) — with all 78 manifest digests verified before the run
(`verification_status` probed, `allow_unverified` false). The main arm ran the
frozen main tree's own CLI; the plain arm ran plain prompts with no lcb
tooling. The difference between the candidate and main arms is therefore the
candidate-tree delta of the packaged scripts/skills plus the review-packet
blind variant; no other recipe difference exists.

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

Every deterministic aggregate in the committed `summary.json` (totals, per-arm
and per-route pass/n, failure classes, timing percentiles, usage counters,
recall/precision) reproduces from the 63 committed `runs.jsonl` rows with the
scorer's aggregation rules; `decisions.json` cell entries are byte-identical to
the fresh adjudication of this run (digests in `provenance.json`). The
committed `runs.jsonl` differs from the golden scorer output by exactly one
literal workspace path (replaced by `<workspace>` in row
`blind-boltons-0-main`); `summary.json` is byte-identical. A full re-score
needs the private audited run workspace (raw rows, audit records, sealed
proposals), which is not part of this repository. The committed files are the
public record of the run; their digests are pinned in `provenance.json`.
