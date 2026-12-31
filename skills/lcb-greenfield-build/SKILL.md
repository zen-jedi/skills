---
name: lcb-greenfield-build
description: Use when building an approved records CLI project spec from an empty directory with project init, check and accept. Do NOT use for vague briefs, other new modules, standalone helpers or legacy rewrites.
---

# LCB Greenfield Build

These commands check a records CLI against its approved spec from the outside. For any other new code this skill adds nothing: build it as usual.

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Confirm the spec.** `lcb.py --repo . project spec-check --spec <file> --require-approval` must exit 0. Without an approved spec, stop; never invent requirements.
2. **Initialize.** In the empty directory run `lcb.py --repo . project init --spec <file>`. It captures the first behavioral check, RED for every claim.
3. **Build and check.** Commit each step and run `lcb.py --repo . project check --spec <file>`. Fix the named problem before the next step.
4. **Accept.** Run `lcb.py --repo . project accept --spec <file>`. A `partial` receipt is a failure, never a pass: fix the named problem and accept again. [Diagnose partial receipts](references/acceptance.md).
