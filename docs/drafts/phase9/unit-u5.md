# P9.U5 — Compile approved waves into an ordinary manual run

Round 5 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** U2. The unit test supplies its own project policy and public test files.

**May touch.** `scripts/lib/project_spec.py`.

## Contract

Add `project slice --spec FILE`. Validate structure, wave ownership, dependencies and the signature. Emit one bare JSON plan which can be saved directly as the input to `run start --plan`. Set `goal` to the source text, `mode` to `build` and `budget` to the number of tasks. Emit only `id`, `depends_on` and `verify` per task. Order waves by dependency layers, sorting IDs lexically within each layer. Sort each dependency list. Use the fixed unittest selector for the wave. All output is deterministic for the same approved input.

Exactly one declared wave owns each claim. Every wave owns at least one claim and declares one to ten distinct flat Python implementation paths. Multiple waves may name the same path. An unknown dependency, duplicate dependency, missing owner, duplicate ID, duplicate path or cycle exits 2 before issuing a plan. The declaration cap concerns intended work. The phase-8 CI gate remains responsible for actual changed paths.

Acceptance covers the ten-path boundary, rejects eleven and drives a real two-wave run with the emitted file, claim tokens, committed trailers, local verification and host integration. The later test still fails during the first wave. For independent waves `a` and `c` and a wave `b` depending on `a`, the published order is `a, c, b`.

## Evidence and acceptance

`scripts/lib/run.py:117` validates the plan. `scripts/lib/run.py:148` restricts manual task members and `scripts/lib/run.py:325` computes the next transition. The existing CI path cap is in `scripts/lib/guard.py:1140`.

Reviews 4 and 14. The plan is verified with two waves in one dependency layer, unsorted and duplicate dependencies, an isolated duplicate wave ID case (appending a copy of `first` without introducing ownership or dependency faults), both ownership errors and a failing later selector during the first wave. Independent `a` and `c` must both precede `b`, which depends on `a`. A greedy lexical traversal returns the distinguishable order `a, b, c`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u5_project_slice.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 14 failed, 0 passed, 0 skipped |
| With dependencies and `p9u5-prototype.diff` | 14 passed, 0 skipped |
| Prototype size | 12 added and 0 removed lines |
