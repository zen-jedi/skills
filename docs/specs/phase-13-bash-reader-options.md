# P13.U18 — Two Bash option sequences for a single literal read

Approved by the owner on 2026-12-21 against
`8945a97530f5fcbba3965139b5642ef5b7db6b0e`. This is the contract commit.
Leave P13.U18 unchecked until implementation and independent regression checks pass.
The parked `3289d03` wrapper grammar and its proposed line limit remain outside this unit.

## Decision

Only the following two exact sequences of argv words may remove the existing
`shell option cluster` refusal. Each starts immediately after the executable.
`SCRIPT` is one final word. The third column is a compatibility control,
never a command to execute or a replacement string to parse.

| ID | Exact words following Bash | Existing separate spelling |
| --- | --- | --- |
| mid | `-eou` `pipefail` `-c` `SCRIPT` | `-e -u -o pipefail -c SCRIPT` |
| twice | `-oo` `pipefail` `errexit` `-c` `SCRIPT` | `-o pipefail -o errexit -c SCRIPT` |

The [P1.U1](phase-1.md) and [U25 section 4](phase-13-shell-tokenizer.md)
exception is the intersection of this table and **all** conditions below.
Every other existing refusal keeps its decision and any pinned reason.
The P1.U1 recorded corpus remains binding in full.

1. A committed policy alone, a valid scope alone, or both apply. Eligible
   scope lanes are `direct`, `plan` and `wave`. Keep the refusal under
   `stop_for_human`, including a stopped or tampered scope. Without either
   layer preserve existing unenrolled behaviour. All enrollment, root,
   policy and scope checks still run first.
2. Use the existing direct-command boundary from the original U25 token
   stream. The executable is `bash`, `/bin/bash` or `/usr/bin/bash` at depth
   zero. The prefix words must be literal. No wrapper, assignment, pipeline,
   extra command, redirection, substitution, compound frame or trailing argument
   qualifies. Case, word order and option values are exact.
3. The final word is entirely enclosed in ordinary single or double quotes.
   Require one complete, nonempty, static simple command within it. Apply
   the existing Bash pipefail reader restrictions from the baseline, including
   the same set of permitted reader names. Reject dynamic or unresolved words,
   active glob expansion, redirections, pipelines, compound syntax and command
   lists, even lists of reads. No new reader, option family or shell is added.
4. The script must pass the existing recursive guard at the actual working
   directory, under the same policy, scope, state protections, depth and
   remaining work limits. Parse each occurrence once. Any other refusal wins.
   Uncertainty, failed tokenization or exhausted work cannot produce an allow.
   Preserve existing host protocols. Never run the submitted command.

A matching prefix alone cannot authorize a read. The existing `-eo`, `-euo`
and `-euxo` forms keep their own behaviour, including the two-reader spacing
checks from U23. Do not apply U18's single-command restriction to those forms.

## Acceptance and regression gates

Run the following on both supported CI interpreters with the test dependencies
installed. The fixtures commit the policy, create real scopes through `triage`
and submit JSON to `guard --mode hook-zcode-pretool` in disposable repositories.

```sh
python -m pytest -q -p no:cacheprovider tests/acceptance/phase13/test_u18_bash_reader_options.py
```

| Independent pytest items | Count | On the contract base |
| --- | ---: | --- |
| `test_reader_exception` | 10 | Both options refused in each of five enrolled configurations |
| `test_direct_paths_and_double_quotes` | 4 | Both options refused with both standard absolute Bash paths |
| `test_recursive_check_and_shared_budget` | 2 | Refusal before the required recursive read can succeed |
| Separate forms and unmanaged or stopped repositories | 18 | All pass |
| Source, argv and child boundaries | 34 | All pass |
| Single-layer writes, state precedence and other option sequences | 9 | All pass |

The expected baseline is 61 passing and exactly 16 failing items. The first
14 failures must be valid hook refusals for the option cluster. The other
two must fail on the initial read under a full budget. Neither a collection
error nor a crash, timeout, skip or malformed reply counts as a refusal.
After implementation require all 77 items green. The two internal checks
also require exactly one outer and one child scan and a refusal with no
remaining work. No skips, expected failures or conditional acceptance modes.

Compare by test ID and repository configuration on the integration base and
candidate. Within the 75 public hook cases only the 14 named reads may change
decision, each from refusal to allow. Preserve the other 61 results. If the
base moves, remeasure before attributing any change to this unit.

Run the unmodified P1.U1, P12.U5 and P13.U25 suites, the shell-token, cwd and
work-bound checks, the wrapper suites and the full CI matrix. Compare the
pre-existing collection, outcomes and skip reasons on each Python version.
Retain the protected-write checks for all 20 U23 prefixes. A green aggregate
cannot replace these checks.

## Implementation boundary

The subsequent implementation may change `scripts/lib/shell_guard.py` and
only the conflicting expectations in two existing unit files.

- In `tests/unit/test_bash_pipefail.py`, move only the `-eou pipefail` literal
  `ls src` row to a positive assertion. Keep all other refusal cases.
- In `tests/unit/test_bash_reader_spelling.py`, change the two attached
  `ls src` expectations in each of the three active modes. Preserve the
  Bash comparisons, separate forms, spacing matrix and response validation.

Keep these existing tests intact in the contract commit. Do not change the
tokenizer, acceptance files of other units, command budgets, adapter output,
CI selection or skill instructions. Tick the unit only with the implementation.
