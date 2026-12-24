# When the drift check flags a document

**Range** — Use the commit before the first in-scope change as `<base>` and the reviewed commit as `<tip>`. For a branch review, use its merge base with the target branch. Use `HEAD~1..HEAD` only for a single-commit task. To include pending edits, compare the working tree to the same base. If the base is unknown, report the missing range before claiming a clean check.

**Evidence** — Inspect `links` and `diff_drift.stale_mentions` for the exact range in step 2. Identify the document, line, target and changed symbol. A link that resolves can still describe a removed export.

**Diagnosis** — On `missing_file`, check for a rename or deletion in the range. For a stale symbol, compare the exported name and its caller before rewriting the mention. For a broken anchor, check the destination heading. Keep unrelated documents out of the patch and report unresolved out-of-scope drift separately. Check required localized siblings in the affected package.

**Decision** — Repeat the scoped check against a range containing the correction. A clean range covers only the inspected mentions and links. Report sensor rejection on the planted defect, recovery after repair, budget headroom, full verification and guard independently. A skipped or unavailable check stays explicit.

## When code changes but the requirement text stays the same

For an approved project spec, run `lcb.py --repo . project observe-changes --spec <file> --base-ref <base> --ref <tip>`.
Supply `--previous-spec <old>` if the requirements also changed. Read each affected
claim's ordered examples against the reported commit. On a mismatch, compare the
observed result with the signed requirement before suggesting any edit. Check for
undeclared paths and dependencies. An empty selection leaves behavior unobserved.
Keep the full project check and acceptance run independent of this report.
