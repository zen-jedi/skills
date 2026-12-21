---
name: lcb-spec-plan
description: Use when turning an ambiguous brief into a checked specification and small build waves, resolving open decisions before coding. Do NOT use for brainstorming options, implementing an approved spec or changing existing code.
---

# LCB Spec Plan

**Iron Law:** `NO CODE UNTIL EVERY TBD IS ANSWERED AND EVERY WAVE HAS A VERIFICATION ORACLE.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Interview, One Question at a Time:** List every TBD (inputs, outputs, errors, persistence, limits, concurrency). Ask exactly one question per turn, highest-risk first, and record each answer as a numbered decision. Preserve the owner’s reason for exceptions, rejected alternatives and one-way choices. Never fill a TBD with a guess.
2. **Mark Doors:** Label each decision `two_way` (cheap to reverse: internal names, file layout) or `one_way` (schemas, public APIs, persisted formats, migrations), the labels `triage` reports as `door_kind` for existing code. Plan every `one_way` change as `Expand -> Migrate -> Contract` across separate waves, never in one.
3. **Write and Check the Spec:** For a records CLI, write the project spec JSON and run `lcb.py --repo . project spec-check --spec <file>` until it reports no errors. Emit a conversation-free critic packet with `lcb.py --repo . project align-pack --spec <file>` (or `lcb.py --repo . goldfish pack --spec <file>`), hand it to a fresh-context reviewer, and check the returned review with `lcb.py --repo . project align-verify --spec <file> --review <review.json>`; an unaligned claim returns to step 1. [Check examples before signing and diagnose alignment failures](references/alignment.md). Any other brief: write the decisions and waves as a Markdown spec and get the owner's approval.
4. **Slice Waves:** Each wave holds `<=10` non-test files and exactly one verification command. Compile an approved project spec into a manual plan with `lcb.py --repo . project slice --spec <file>`.

## Required Plan Report

`Open_TBDs: 0`, `Decisions` (each `two_way|one_way`), `Waves` (`Wave_ID`, files, oracle command), `Spec_Check: PASS|FAIL|NOT_APPLICABLE`, `Alignment: aligned|unaligned|NOT_RUN`.

## Red Flags

`"Assume the missing requirement"`, `"Ask five questions at once"`, `"Ship a one_way change in a single wave"`.
