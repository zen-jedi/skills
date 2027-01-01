# Plan: which parts of LCB earn their place in real work

Written and pushed before the first replay. Nothing below changes after it; a repaired instrument is reported.

**Question.** For each part: with it switched off, does a real violation get through, and how much harmless work does it
refuse? A part that shows neither is removed.

**Already seen.** The logs were counted before this plan, so the counts from them are exploratory: two ZCode and eight
OpenCode sessions, 904 distinct calls between 2026-11-28 and 2026-12-31. Codex, Claude Code and Pi used LCB only to
develop LCB. No replay below was run or looked at, except one commit to learn the output format.

## Material

Private repositories of the owner. Only counts are published, never commands, paths, names or messages.

- **Commits:** every commit without merges since 2026-11-20 in five repositories, ordered by SHA-256 of the commit ID.
  The first 300, at most 120 from one repository, are the **rate sample**. The first 150 others that delete lines in a
  test file are the **search sample**: it looks for violations and never enters a rate.
- **Commands:** the first 300 shell commands of the ZCode log by SHA-256 of directory and command. ADR 0001 did not
  measure this log.
- **Refusals:** every refusal of the hook recorded in the ZCode and OpenCode logs.

## Parts and their judges

| Part | Replay | A real violation |
|---|---|---|
| Shell hook | `shell_effects/measure.py logged`, unchanged, on the 300 commands; each recorded refusal | the command changes a file outside the scope on disk, seen in the overlay |
| `guard` rules, one at a time | `guard --mode ci` on each commit against its parent | `weakened_test`: a later commit brings the deleted test back. Other rules: a later commit undoes the change |
| `ground --diff` | each commit against its parent | the cited file or line does not exist, and a later commit repairs the citation |
| `prove-test` | 40 commits whose message says fix and that change tests and code, by the same order | plain pytest passes the changed tests on the old code |
| `triage` stops, `verify`, `review` | logs only | a stop that a human decided; a failure that the bare command does not show; a finding the agent then fixed |
| Commands without one call in the logs | none | none |

The judge is the disk, plain pytest or the later history, never LCB. "Later" means a descendant commit. An objection the
history does not settle is read by hand, counted apart as *read*, and cannot save a part alone.

## Decision

Objections are counted per commit or command. Rates carry a two-sided 95% Wilson interval.

| Result | Decision |
|---|---|
| at least one real violation, and at most 5% of harmless items refused | keep |
| at least one real violation, more than 5% refused | keep only the rules inside the part that meet the line above |
| no real violation, at least 100 items where the part could object | remove |
| no real violation, fewer items | too little data: not counted as a benefit, removal is proposed to the owner |

A part that another kept part needs stays as far as it is needed. `project build` keeps its decision from ADR 0002.
Frozen tests or specifications are not touched: where they pin a part, its removal is a proposal to the owner.

After the removals the log count is repeated on sessions that do not exist yet. Until then the result is provisional.

## Limits known now

- Few users: ten sessions, one of them with 64% of the calls.
- Commits are finished work. What the hook or a human stopped before the commit is visible only in the logs.
- A violation nobody noticed looks harmless here.

## Repairs during the run

- **Repaired citations.** The judge first counted any later commit that changed the number of mentions. That also counted
  a document that used the same words again. Now a later commit has to leave fewer mentions. Seven real cases in the
  rate sample became one. The plan's wording did not change.
- **`prove-test` on several files.** The command wants every changed test file to fail on the old code, while the judge ran
  them together. Commits it refused are repeated with one run per file.
- The first start of the `prove-test` replay used an absolute import path, so the old code was never imported. It was
  stopped after one commit and started again.
