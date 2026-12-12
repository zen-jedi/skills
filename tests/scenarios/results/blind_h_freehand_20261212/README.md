# H blind freehand evidence — 12 December 2026

Evidence for the independent H blind review measurement: three arms (base,
candidate 1, candidate 2), one attempt per cell, three cells per arm, one per
pinned corpus (boltons, more-itertools, networkx). Measurement configuration:
Freehand 0.1.5, provider openai-chat serving model glm-5.3, client and server
context 262144 tokens, 32768 max output tokens, temperature 0.7, low effort,
no tools in the review turn, 300 s workflow budget per cell, one terminal
attempt. The sample has one observation per corpus and arm. Product
differences: baseline is the reference series, candidate 1 retained completed
public checks across probe timeouts, candidate 2 changed the neutral v5 ballot
instructions and presentation. Cells that made two model calls against the
one-call limit are invalid rows and stay unresolved.

- `compact-report.json` — per-arm and per-corpus metrics, measured commit SHAs,
  call counts, timings.
- `h-base-01.json.gz`, `h-candidate-01.json.gz`, `h-candidate-02.json.gz` —
  deterministic gzipped evidence (mtime 0, sorted keys): exact public prompt,
  packet, raw reply and expanded answer, each with sha256, plus per-proposal
  decisions and per-cell labels.
- `owner-replay.json` — 40 provenanced owner replays (case, component, pinned
  upstream and snapshot revisions, behavior before/after, agreement).
- `verify.py` — offline verifier (standard library only).

## Offline repeat

From the repository root:

    python3 tests/scenarios/results/blind_h_freehand_20261212/verify.py

Self-test (creates a temp fixture copy inside this directory, accepts the true
copy and rejects a tampered variant, then removes the fixture):

    python3 tests/scenarios/results/blind_h_freehand_20261212/verify.py --self-test

The verifier checks package integrity (file set, gzip prefix, byte-identical
deterministic re-encoding, sha256 of each public prompt, raw reply and answer),
scores fresh per-proposal decisions from the compressed evidence against each
expanded finding from the public answer through the repository's frozen
`report.matched()` semantics, keeps workflow-invalid rows unresolved with
unchanged denominators, and cross-checks every counter, recall and precision
against `compact-report.json`. It also confirms 20 seeded defects and 20 working
controls across 40 unique, all-agreeing owner replays on one pinned snapshot
per corpus, identical across arms. Exit 0 accepts and any mismatch exits 1.
