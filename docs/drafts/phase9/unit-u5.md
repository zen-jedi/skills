# P9.U5 — Compile approved waves into an ordinary manual run

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** U2. The unit test supplies its own project policy and public test files.

**May touch.** `scripts/lib/project_spec.py`.

## Contract

Add `project slice --spec FILE`. Validate structure, wave ownership, dependencies and the signature. Emit one bare JSON plan which can be saved directly as the input to `run start --plan`. Set `goal` to the source text, `mode` to `build` and `budget` to the number of tasks. Emit only `id`, `depends_on` and `verify` per task. Order waves by dependency layers, sorting IDs lexically within each layer. Sort each dependency list. Use the fixed unittest selector for the wave. All output is deterministic for the same approved input.

Exactly one declared wave owns each claim. Every wave owns at least one claim and declares one to ten distinct flat Python implementation paths. Multiple waves may name the same path. An unknown dependency, duplicate dependency, missing owner, duplicate ID, duplicate path or cycle exits 2 before issuing a plan. The declaration cap concerns intended work. The phase-8 CI gate remains responsible for actual changed paths.

Acceptance covers the ten-path boundary, rejects eleven and drives a real two-wave run with the emitted file, claim tokens, committed trailers, local verification and host integration. The later test still fails during the first wave.

## Evidence and acceptance

`scripts/lib/run.py:117` validates the plan. `scripts/lib/run.py:148` restricts manual task members and `scripts/lib/run.py:325` computes the next transition. The existing CI path cap is in `scripts/lib/guard.py:1140`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u5_project_slice.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 7 failed, 0 passed, 0 skipped |
| With dependencies and `p9u5-prototype.diff` | 7 passed, 0 skipped |
| Prototype size | 12 added and 0 removed lines |

The compiler is 12 added lines because U2 already validates the wave graph and provides the selector shared with bootstrap.
