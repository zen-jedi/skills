---
name: lcb-deep-review
description: Use when a PR, branch, or subsystem needs an autonomous read-only review of invariants and contract conformance ending in a merge verdict. Do NOT use for editing code, fixing bugs, or creating files.
---

# LCB Deep Review

**Iron Law:** `READ-ONLY: NEVER EDIT, STAGE, OR CREATE FILES IN THE CHECKOUT. EVERY FINDING CITES [file:line] OR IS DROPPED.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Map:** Run `lcb.py --repo . review start --ref <sha>` for areas and edges. Use `lcb.py --repo . ground --assumptions` for Python mocks, monkeypatches, skips and xfails.
2. **Replay:** Replay documented Python behavior with `lcb.py --repo . review discover --ref <sha>`. With an owner-supplied contract and reviewer adapter, test hypotheses on the pinned snapshot with `lcb.py --repo . review check --ref <sha> --contract <file> --reviewer <file> --output <dir_outside_checkout>`. Only replayed findings count as verified; model-only claims go under `unverified_extra` and never decide the verdict. [Test incoming claims and classify evidence](references/evidence.md).
3. **Ground Citations:** Run `lcb.py --repo . ground --citations <path:line...>` and drop unresolved claims.
4. **Limit:** At most 2 review rounds. List unresolved gaps and stop.

## Required Review Report

1. **Verdict (two axes):** `Standards: PASS|FAIL` and `Spec: PASS|FAIL`, judged separately.
2. **Merge Danger:** one-way changes, migrations, public API, and persisted formats touched. Give the recorded reason for exceptions and rejected alternatives.
3. **Verified Findings:** `[file:line]`, behavior, applicable requirement or adopted standard, and replay evidence. Count each defect once. Keep preferences nonblocking.
4. **`unverified_extra` and Gaps:** listed, never scored as verified.
5. **Assumption Footprint:** counts from `ground --assumptions`.

## Red Flags

`"Fix it while reviewing"`, `"Report an unreplayed claim as verified"`, `"Run a third round"`.
