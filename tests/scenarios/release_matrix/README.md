# OpenCode release matrix

The candidate, baseline, thresholds, upstream revisions, owner-label digest, concurrency and budgets were pinned in [protocol.json](protocol.json) before sampling. All arms use the OpenCode 2.4.3 plan-session API with the same model and read/glob/grep permissions. The plain baseline submits file contents through that API. Main adds LCB inventory or triage and wave verification. The candidate uses the packed coordinator, its build and discovery commands, and external review and build receipts.

## Reproduce the original live run

Use Linux with Git, Python 3.11+, Bubblewrap, OpenCode 2.4.3 and the configured vLLM endpoint. Start in this repository with the pinned commits available locally. The model server and the live checkouts must reside on the same host filesystem as the OpenCode session server. The upstream tags are fetched over HTTPS. The judge executes application code in an isolated snapshot.

```sh
export MATRIX_ROOT="$(mktemp -d)"
export MATRIX_SERVER=http://127.0.0.1:17653
export OPENCODE_SERVER_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
runner="$PWD/tests/scenarios/release_matrix"
mkdir -p "$MATRIX_ROOT/control/config/opencode" "$MATRIX_ROOT/work"
for arm in main candidate; do
    rev="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$runner/protocol.json" "$arm")"
    git clone -q --no-local . "$MATRIX_ROOT/control/$arm"
    git -C "$MATRIX_ROOT/control/$arm" checkout -q --detach "$rev"
done
python3 "$runner/prepare.py" "$MATRIX_ROOT/sources" "$MATRIX_ROOT/owners"
python3 "$MATRIX_ROOT/control/candidate/scripts/lcb.py" --repo "$MATRIX_ROOT/control/candidate" pack --target bare --format dir --output "$MATRIX_ROOT/control/package"
```

Write the following OpenCode 2.4.3 settings to `$MATRIX_ROOT/control/config/opencode/opencode.json`, substituting the local vLLM base URL. Start the private server on an available loopback port. Set `MATRIX_SERVER` to the same address.

```json
{
  "model": "vllm/glm-5.3",
  "providers": {
    "vllm": {
      "name": "vLLM Frontend",
      "package": "aisdk:@ai-sdk/openai-compatible",
      "settings": {"baseURL": "http://MODEL_SERVER:8002/v1"},
      "models": {"glm-5.3": {"name": "GLM-5.3", "limit": {"context": 262144, "output": 32768}, "capabilities": {"tools": true}}}
    }
  },
  "agents": {"plan": {"model": "vllm/glm-5.3", "request": {"body": {"temperature": 0.7}}, "steps": 12}}
}
```

```sh
XDG_CONFIG_HOME="$MATRIX_ROOT/control/config" XDG_DATA_HOME="$MATRIX_ROOT/control/data" XDG_STATE_HOME="$MATRIX_ROOT/control/state" opencode serve --hostname 127.0.0.1 --port 17653 > "$MATRIX_ROOT/server.log" 2>&1 &
server_pid=$!
python3 "$runner/matrix.py" build --workers 6 > "$MATRIX_ROOT/build.log" &
build_pid=$!
python3 "$runner/matrix.py" review --workers 3 --historical-ids > "$MATRIX_ROOT/review.log"
python3 "$runner/repair_ids.py" "$MATRIX_ROOT"
MATRIX_ROOT="$MATRIX_ROOT/correction" python3 "$runner/matrix.py" review --workers 3 --corrected-boltons
wait "$build_pid"
python3 "$runner/audit.py"
kill "$server_pid"
```

Allow the server to begin listening before submitting work. Every cell gets its own directory and sessions. Seed numbers select black-box acceptance data. Inference at temperature 0.7 can produce different submissions on replay. Keep the 300 s host budget, separate 300 s assessment budget, one attempt per wave, and held-out owner material outside the model repository.

## Read the results

The first fixture assigned two Boltons identifiers to both `ceil` and `floor`. The addendum changes only colliding identifiers and derived identity fields. All three original named Boltons attempts retain their metering and are in `invalid-fixture.jsonl`. All three fresh attempts with unambiguous IDs enter the 63-cell quality denominator. Blind rows are matched by component, cited line and behavior. Two independently reproduced unseeded Boltons defects are recorded separately.

Inspect the observed blind proposals against the pinned source and held-out probes. Record a decision by cell ID and zero-based proposal index with `case`, `classification`, and `basis`. Use the IDs from the corrected owner manifest. Reuse the published decisions **only for the published submissions**. Run `python3 report.py WORKSPACE OUTPUT DECISIONS.json` to produce the per-cell results, compressed submissions and aggregate summary. Run `audit.py` while the private server is still active. It reconciles final session IDs against the server database, reads terminal step counters and checks the destination history against the coordinator journal for every candidate build.

The named route gives the model the public behavior and numbered function body for each case. Raw status requires an in-function citation. LCB's final status comes from independently running the owner observation. Strict blind recall uses all 20 held-out defects as denominator. Precision includes verified out-of-set findings and treats unverified defect predictions as incorrect. Full review requires resolving all 40 required behaviors across the three repositories. The build route tests one application profile with three storage formats. Each passing candidate also has to replay its release receipt and leave its wave journal unchanged on another drive.

During the published run, writing the JSONL seed 809 candidate result failed with ENOSPC. The saved OpenCode messages and Git journal provided its usage and destination history. The runner charged this cell as a failure, then continued only never-allocated jobs via `matrix.py build --workers 6 --unscheduled-only`. A read-only inspection reconstructed its terminal row via `recover_row.py`. This cell has a lower bound on workflow time and is excluded from latency percentiles.

The published data (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix/`) include the original and corrected labels, decisions, model submissions, cell-level time and usage, and replay of historical H answers. Missing provider counters on interrupted steps are unknown. Only reported input, output, reasoning, cache and dollar figures are summed.

### Same-budget repeat after the reliability changes

Use the candidate in [repeat.json](repeat.json) and the main revision from the original protocol.
Run `python3 "$runner/prepare.py" --repeat "$MATRIX_ROOT/sources" "$MATRIX_ROOT/owners"` in place of the original preparation command.
This preserves case order and writes the corrected labels, briefs and contracts together.
The review runner checks these files against the frozen digest before scheduling work.
Omit `--historical-ids` and both addendum commands on repeat runs.
Use a fresh workspace on a volume with enough space for the checkouts and server data. Set `MATRIX_PUBLIC_API=1` for the candidate's public-API discovery. Run the same build and review commands with six and three workers respectively. Each of the 63 cells runs once. After the audit, adjudicate the new blind proposals and run `report.py WORKSPACE OUTPUT DECISIONS.json --repeat`. (Earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_repeat/`.)

### Same-budget review coverage run

Use the candidate in [coverage.json](coverage.json) with the corrected owners and the same main revision, sources, private server settings, concurrency and commands as the reliability repeat. Set both `MATRIX_PUBLIC_API=1` and `MATRIX_REVIEW_PACKET=1`. The latter selects a bounded single-turn review for the candidate. Controls retain their original prompts and tools. Run `audit.py` with the server active. After adjudicating the blind submissions run `report.py WORKSPACE OUTPUT DECISIONS.json --coverage`. The evidence includes packet contents and coordinator results in `packets.jsonl.gz`, with raw model replies and expanded submissions in `submissions.jsonl.gz`. To replay a candidate review, write its packet record to `packet.json`, its `workflow` field to `workflow.json`, then call `lcb review expand --packet packet.json --run-result workflow.json`. Compare the returned `text` to the archived submission. This verification requires no model call. (Earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_coverage/`.)

### Full blind acceptance qualification

Use the candidate in [complete.json](complete.json) with the same corrected owner files, protocol, environment flags, worker counts and budgets as the coverage run. The blind route receives only the source snapshot and its public observations. Give the named route the public case brief. Run the private-server audit and adjudicate each blind claim by its component, line and concrete behavior against the frozen cases. Run `report.py WORKSPACE OUTPUT DECISIONS.json --complete`. The strict denominator is three repositories and 40 behaviors. Distinct working inputs on one API count toward a held-out control only when they exercise that control’s behavior.

The default-effort compact run uses the `compact_candidate` commit from the manifest. For the later candidate, add the manifest’s `blind_variant` entry to `providers.vllm.models["glm-5.3"].variants` in the isolated server configuration, then export `MATRIX_BLIND_VARIANT=packet-low`. This changes vLLM’s chat-template reasoning effort from High to Low for the candidate’s blind packets. Session creation and reply ingestion verify the variant. Named review, builds and control arms use the original settings. Keep temperature, token ceilings, concurrency and both time limits fixed for both matrices.

After all candidate blind submissions are sealed, run `python3 verify_boundaries.py WORKSPACE OUTPUT/boundaries.json --owner-output OUTPUT/owner-replay.json`. This replays endorsed boundary samples and the 40 frozen owner probes on the snapshot and pristine revisions in Bubblewrap. The owner replay validates the fixtures. Credit for a case requires a matching claim in the original submission. (Earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_complete/` and `release_matrix_complete/compact/`.)

### Flat ballot qualification

Use the candidate in [ballot.json](ballot.json) and the preceding full-acceptance configuration. Set `MATRIX_PUBLIC_API=1`, `MATRIX_REVIEW_PACKET=1` and `MATRIX_BLIND_VARIANT=packet-low`. Run the three arms in fresh directories against the frozen snapshots and owner manifest. Inspect each blind submission against its cited location and exercised input before running `report.py WORKSPACE OUTPUT DECISIONS.json --ballot`. The scorer uses the original acceptance and precision rules. The cell records and model replies (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_ballot/`) retain failed attempts. Replay the archived journal with the candidate revision pinned in the manifest.

The subsequent [contract-first candidate](contracts.json) uses the same settings and 63 cells. It runs documented graph properties on fresh tiny fixtures and asks for separate boundary votes on functions that still lack an independent working control. Use `--contracts` for its report. (Earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_contracts/`.)

The [transcript candidate](transcript.json) retains an explicitly endorsed ballot when a supplemental claim cannot be bound to a source location. Its prompt includes expected and observed results for public mismatches and the documented context for relation or boundary decisions. Use the same procedure with `--transcript`. The scored submissions (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_transcript/`) belong to fresh sessions.

### Same-SHA packet and structured verdict qualification

Use [stable.json](stable.json) to check out the candidate. Add [structured-variant.json](structured-variant.json) to the isolated OpenCode server's model variants and set `MATRIX_BLIND_VARIANT=packet-structured`. The variant retains Low reasoning and constrains the final JSON shape. It allows explicit gaps and findings outside the supplied claims. Run the same 63 cells with fresh directories and six build and three review workers. Each blind cell builds its own packet from source. Run the ordinary independent audit, then use `report.py WORKSPACE OUTPUT DECISIONS.json --stable`.

To check cold reproducibility, run the pinned candidate's `review packet` command against the same snapshot in a fresh process with `--budget 8 --timeout 8 --expect-id ID`. The ID is the first 16 hexadecimal digits of SHA-256 over the sorted packet JSON, using the same serialization as `packet_id`. Compare the prompt as well. To retain a specific packet for another process, pass `--seal FILE` on the first invocation and `--seal FILE --expect-id ID` on the next. The independent process results (earlier matrices: commit `0be12d3`, `codex/review-stable`, `git show 0be12d3:tests/scenarios/results/release_matrix_stable/same-sha.json`) distinguish cold generation from seal reuse.

The [forward-caller candidate](caller.json) uses the same model variant and limits. It tests function-to-class name generation by publishing classes into a Python module and looking them up by their generated names. The lookup trial exercises only the forward converter. One ordinary control distinguishes a collision from a caller that always fails. A reviewer may endorse or dispute the resulting hypothesis. Run the scorer with `--caller`. [Final qualification records](../results/release_matrix_caller/)

When a public polynomial example shows an explicit monomial expansion alongside its coefficient vector, the final candidate checks evaluation at unity against the coefficient sum and checks a constant derivative for nonzero coefficients. It also checks repetition of an empty sequence when the docstring specifies repetition. These observations use the existing two module replays. They go into the ballot alongside ordinary public examples.
