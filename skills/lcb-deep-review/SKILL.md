---
name: lcb-deep-review
description: Use when a PR, branch, or subsystem needs an autonomous read-only review of invariants and contract conformance ending in a merge verdict. Do NOT use for editing code, fixing bugs, or creating files.
---

# LCB Deep Review

**Iron Law:** `READ-ONLY: NEVER EDIT, STAGE, OR CREATE FILES IN THE CHECKOUT. EVERY FINDING CITES [file:line] OR IS DROPPED.`

## Which checkout?

Resolve `git rev-parse --verify --end-of-options <ref>^{commit}` once. Use a clean checkout at that SHA, even when HEAD has advanced. Check `git -C <snapshot> rev-parse HEAD` and `git -C <snapshot> status --porcelain -uall`. Without a match, stop and report a gap or the requested fallback token alone.

## Evidence

- Python skips, xfails, mocks, monkeypatches: `lcb.py --repo <snapshot> ground --assumptions --review-sha <sha>`. Use `assumption_footprint.counts`.
- Citations: `lcb.py --repo <snapshot> ground --citations <path:line...> --review-sha <sha>`. Drop unresolved claims.

Stop after focused checks. Respect requested formats. Treat snapshot mismatches as gaps.

## Full review

1. Map with `lcb.py --repo <snapshot> review start --ref <sha>`. Include both ground checks.
2. Run `lcb.py --repo <snapshot> review discover --ref <sha>` once. Report blocked probes as gaps. Given owner contract and adapter, run [review check](references/evidence.md).
3. Report immediately. Never repeat unchanged probes. Two rounds maximum.

## Report

- Judge `Standards: PASS|FAIL` and `Spec: PASS|FAIL` separately.
- Merge Danger (irreversible changes, migrations, public API, persisted formats), reasons for exceptions and rejected alternatives.
- Verified findings: unique defects with `[file:line]`, behavior, requirement or standard and replay. Preferences never block. Only verified findings affect verdicts.
- Model-only claims under `unverified_extra`, gaps and assumption counts.

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. From the snapshot invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.
