# P11.U7 — Clean-room `http-sqlite-v1` and `queue-worker-v1` profiles

Draft for owner review. Read the shared contracts in `docs/drafts/phase-11.md`. Repository evidence below refers to `fdb0ca7` (code identical to `6fa79f7`) with the P11.U0 replacements applied. Closes the requirement in `docs/specs/phase-9.md:214` to grow from one `cli-json-v1` topology to three.

**Dependencies.** `P11.U0` (the 15-key `cli-json-v1` pin set that this unit must leave unchanged) and `P11.U4` (U4 owns `scripts/lib/pack.py`, which U7 extends by five lines so the bundle ships the new profile files; order `U4 -> U7`). The outline's dependencies on `P11.U3` (`prove-test`) and `P11.U6` (coordinator) are **not real**: the prototype uses neither, and no U7 file overlaps their `May touch` lists. Recommended order: `U0 -> U4 -> U7`; U7 can land in parallel with U3, U5 and U6.

**May touch.** `profiles/http-sqlite-v1/` (new: `observer.py`, `driver.py`), `profiles/queue-worker-v1/` (new: `observer.py`, `driver.py`), `scripts/lib/project_cli.py`, `scripts/lib/project_seed.py`, `scripts/lib/project.py` (one call site), `scripts/lib/release.py` (one call site), `scripts/lib/pack.py` (the profile file list only, after U4), `schemas/project_spec.schema.json` (the `profile` keyword only), and new unit tests. Not touched: `scripts/lib/guard.py` (`+0`, 2,433 lines), `scripts/lib/project_spec.py`, `profiles/cli-json-v1/observer.py`, `scripts/lcb.py`, `README.md`, `SUPPORT.md`, `scripts/lib/README.md` (all `+0` words; no schema, subcommand or skill count changes).

## Contract

1. **Profile selection.** `schemas/project_spec.schema.json` replaces `"profile": {"const": "cli-json-v1"}` (line 21) with `{"enum": ["cli-json-v1", "http-sqlite-v1", "queue-worker-v1"]}`. The rest of the v2 spec is unchanged: claims, waves, `positive`/`counterexample` cases and steps `{argv, exit, expect, value}` keep their shape and `project_spec.validate` rules. Any other profile stays exit `2` `invalid_project_spec`. A service profile gives a step's `argv` to that profile's driver instead of the entrypoint.

2. **Per-profile pin contract (keeps `cli-json-v1` byte-identical).**
   - `checker_paths(seed=False, profile="cli-json-v1")` in `scripts/lib/project_cli.py`: for `cli-json-v1` it returns exactly the P11.U0 list (14 paths for `seed=False`, 15 for `seed=True`); the default argument keeps every existing caller unchanged. For a service profile it returns the same eleven or twelve `scripts/lib/*.py` files, then `profiles/<profile>/observer.py` and `profiles/<profile>/driver.py`, then `schemas/project_spec.schema.json` and `schemas/alignment_review.schema.json` (15 paths for `seed=False`, 16 for `seed=True`). Any other profile raises `ValueError("unknown_profile")`.
   - `pins_file(profile)` is `observer-pins.json` for `cli-json-v1` and `observer-pins.<profile>.json` otherwise. Every profile file is read with `git cat-file blob <authority_commit>:<pins_file>` and is a closed key set: `{p.name for p in checker_paths(seed, profile)} <= set(pins) <= {p.name for p in checker_paths(True, profile)}`, with `^[0-9a-f]{64}$` values. Because each file holds one profile, basenames such as `observer.py` never collide, and a `cli-json-v1` spec never reads a service pin file (and the reverse).
   - Failures: a missing, malformed, cli-shaped, stray-key or mismatched service pin file gives exit `5` `infrastructure_error` with reason `observer_pin_mismatch`; a missing pinned file gives `missing_checker:<basename>` (for example `missing_checker:driver.py`); `checks` is `[]`. `project init --spec` (`scripts/lib/project.py:474`) and `project accept --spec` (`scripts/lib/release.py:213`) pass `profile=spec["profile"]` to `verify_pins`; the pre-spec failure path at `scripts/lib/release.py:196` keeps the `cli-json-v1` default because no spec was read.
   - `project_spec._pinned_schema_sha` keeps reading only `observer-pins.json`. A service-profile owner who has no such file gets no early schema pin check, but the schema is still pinned in the profile file that `verify_pins` checks before anything runs.
   - **Owner upgrade:** an installation that adopts a service profile commits `observer-pins.<profile>.json` in `project-approvals` with the 16 digests. `observer-pins.json` is untouched.

3. **Pinned bytes reach the namespace.** `checker_digests` and `verify_pins` gain an optional `contents` dict that receives the bytes they hashed. `check()` writes the pinned `driver.py` bytes to a separate host-owned temporary directory (never into the snapshot) and adds `--ro-bind <tmp>/driver.py /profile/driver.py` to the `findings._bwrap_command` namespace (`scripts/lib/project_cli.py:129`). The installed file is not read again after the pin check. Step samples run `python3 -I -S -B /profile/driver.py /snapshot/<entrypoint> <step argv...>`; the build sample (`-c <compile loop>`) and the `cli-json-v1` step launch (`scripts/lib/project_cli.py:147`) are unchanged.

4. **`http-sqlite-v1` driver protocol** (`profiles/http-sqlite-v1/driver.py`, cwd `/state`, stdlib `http.client`, `socket`, `sqlite3`):
   - `request METHOD PATH [JSON_BODY]`: picks a free loopback port, starts `python3 -I -S -B <entry> serve <port>`, polls `GET /health` every 50 ms until it returns `200`, sends one request, prints `{"body": <decoded JSON or null>, "status": <int>}`, then **SIGKILLs** the service. A non-JSON body is `{"non_json_sha256": <hex>}`.
   - `schema`: prints `{"tables": [...], "user_version": <int>}` of `app.sqlite3` (opened read-only), or `{"database": "missing"}`.
   - Readiness failures are subject failures, never infrastructure: `{"ready": false, "reason": "exited"}` (the service exited first) or `"health_timeout"` (no `200` within 20 s); a dropped connection after readiness is `{"ready": true, "reason": "no_response"}`. Each step ends in a hard kill, so a later step sees only committed state: restart persistence and durable migration are checked on every multi-step case.

5. **`queue-worker-v1` driver protocol** (`profiles/queue-worker-v1/driver.py`):
   - `deliver ID JSON_PAYLOAD`: starts `<entry> work`, writes `{"id": ID, "payload": ...}` and one newline, and waits up to 20 s for the line `{"ack": ID}`. It then writes `{"confirmed": ID}`, closes stdin, and prints `{"acked": true, "exit": <code>}`. Otherwise it prints `{"acked": false, "reason": "no_ack" | "timeout" | "wrong_ack"}`.
   - `crash-on-ack ID JSON_PAYLOAD`: the same, but it SIGKILLs the worker the moment the ack arrives and prints `{"acked": true, "crashed": true}`. **Protocol rule:** after an ack the worker must block until it reads `{"confirmed": ID}`, so an ack is a promise that the effect is durable. This makes "acks before persisting" deterministic to detect.
   - `cli ARG...`: runs `<entry> ARG...` (for example `query`) as a bounded child (`fe12340`): a 10 s deadline, at most 64 KiB of stdout relayed, and a process-group kill at the end, so a healthy subject's exit code and stdout are observed as in `cli-json-v1`, while a hung, over-chatty, killed or out-of-range subject is red `{"cli": false, "reason": "timeout" | "output_limit" | "killed" | "exit_out_of_range"}` with exit 0.
   - Delivering the same `ID` twice is a duplicate delivery; idempotency and no loss across a crash are expressed as ordinary claims over `deliver`, `crash-on-ack` and `cli query`.

6. **Deadlines that do not depend on load.** A driver's own bounds (readiness 20 s, exchange 10 s, ack 20 s) only turn a dead subject red. The service observers (`profiles/<profile>/observer.py`, the `cli-json-v1` observer with `DEADLINE = 60` in place of the fixed 5 s at `profiles/cli-json-v1/observer.py:14`) treat a hung driver as exit `5` `infrastructure_error` `timeout`, never as red. FOLLOWUPS line 200's observer-timeout false block cannot turn into a false red here, and the `cli-json-v1` observer is not changed.

7. **Generated public tests.** `project_seed.files()` keeps the `cli-json-v1` output byte-identical (the frozen P10.U3 SHA-256 pins). For a service profile it uses a `SERVICE_PUBLIC` template that runs `python3 -I -S -B tests/lcb_profile_driver.py <entry> <argv>` on the host with a 60 s timeout. It writes the profile driver's bytes to `tests/lcb_profile_driver.py`, and that path joins `protected_paths` in the generated `.lcb-policy.json` (`locked_tests` still lists only `tests/test_wave_<id>.py`). `project accept --spec` compares the driver copy like any other generated file (`protected_input_changed:tests/lcb_profile_driver.py` if edited). The receipt records `inputs.profile` and `checker_files` with the 16 service keys.

## Existing evidence (at HEAD)

- `scripts/lib/project_cli.py:17` (`checker_paths`), `scripts/lib/project_cli.py:verify_pins`, `scripts/lib/project_cli.py:sampler`, `scripts/lib/project_cli.py:check`; the per-step launch at `scripts/lib/project_cli.py:147`.
- `schemas/project_spec.schema.json:21` (`profile` const), `scripts/lib/project_seed.py:84` (`PUBLIC`), `scripts/lib/project_seed.py:120` (`files`), `scripts/lib/project.py:474`, `scripts/lib/release.py:196`, `scripts/lib/release.py:213`, `scripts/lib/pack.py:1560` (only `profiles/cli-json-v1/observer.py` is shipped today), `profiles/cli-json-v1/observer.py:14` (fixed 5 s deadline), `scripts/lib/findings.py:_bwrap_command` (`--unshare-all` includes the network namespace, so the HTTP client must run inside it).
- Frozen constraints: `tests/acceptance/phase9/p9_helpers.py:Owner` and `tests/acceptance/phase10/test_u3_p9_hardening.py:_Owner` write exactly the `cli-json-v1` key set into `observer-pins.json`. Adding a key to that set, or changing the `cli-json-v1` `checker_paths`, would break every Phase 9 and Phase 10 owner test (closed key set, P10.U3 `L191`).

## Acceptance (`test_u7_http_and_queue_profiles.py`, 21 items)

- Shape: the schema enum lists exactly three profiles and both profile directories ship `observer.py` and `driver.py`; the `cli-json-v1` sets stay at 15/14 keys (**regression control**); each service profile has its own pin file name and 16/15 keys, and an unknown profile raises `unknown_profile`; `grpc-v1` is exit `2` `invalid_project_spec` (**regression control**).
- `http-sqlite-v1`: the reference service is green with 8 executed steps (the observed count equals the spec's step count). Planted mutants `drop_on_start` (re-migrates destructively) and `no_commit` are red with exactly `persist` failing, and the second positive step observes `{"status": 404, "body": null}`. A service that exits at once is red (`{"ready": false, "reason": "exited"}`), not infrastructure.
- `queue-worker-v1`: the reference worker is green with 14 executed steps and `crash-on-ack` observes `{"acked": true, "crashed": true}`. Planted mutants: `double_apply` is red on exactly `["crash", "dedupe"]`, `ack_first` on exactly `["crash"]`.
- Pins: deleting the profile pin file, a stray key, a cli-shaped key set and a tampered driver each give `(5, "infrastructure_error", "observer_pin_mismatch", [])`; a deleted driver gives `missing_checker:driver.py`. A `cli-json-v1` spec stays green with broken service pin files and fails `observer_pin_mismatch` only when `observer-pins.json` goes (**regression control**).
- `init`/`accept`: `init` publishes a red baseline (exit `3`) with the driver copy byte-identical and protected; the generated public test runs 1 test and passes on the reference service, and fails on `no_commit`; `accept` returns `accepted` with `inputs.profile == "http-sqlite-v1"` and the 16 service `checker_files`.
- Pin order: with a tampered pinned driver, `accept` is exit `5` `partial` with problems exactly `incomplete_oracle` and `observer_pin_mismatch` and observation `{"status": "infrastructure_error", "reason": "observer_pin_mismatch", "checks": []}`; `init` is exit `5` `infrastructure_error` (`details.reason == "observer_pin_mismatch"`) and the target directory is not created.
- The file collects exactly 21 items. bwrap-dependent cases skip only when `bwrap --unshare-all --ro-bind / / /bin/true` fails.

## Mutants (run on the prototype)

| ID | Mutation | Killed by |
|---|---|---|
| `U7-M1` | `pins_file` returns `observer-pins.json` for every profile | 15 of 21 failed (every service-profile end-to-end and pin case, `test_service_profiles_have_their_own_closed_pin_sets`) |
| `U7-M2` | drop `driver.py` from the service `checker_paths` | 15 of 21 failed (`test_service_profiles_have_their_own_closed_pin_sets`, every pin case, every end-to-end case) |
| `U7-M3` | launch service steps like `cli-json-v1` (ignore the driver) | 13 of 21 failed (`test_http_reference_service_is_green`, `test_queue_reference_worker_is_green`, both mutant tests, pin cases) |
| `U7-M4` | `crash-on-ack` confirms instead of killing | 1 of 21 failed (`test_queue_reference_worker_is_green`: observes `{"acked": true, "exit": 0}`) |
| `U7-M5` | HTTP driver reports an exited service as healthy | 3 of 21 failed (`test_http_service_that_never_becomes_ready_is_red_not_infrastructure`; both `init` tests, `invalid_red_baseline`) |
| `U7-M6` | service profiles reuse the `cli-json-v1` public template | 1 of 21 failed (`test_init_and_accept_http_profile`) |
| `U7-M7` | an unknown profile falls back to the cli observer | 1 of 21 failed (`test_service_profiles_have_their_own_closed_pin_sets`) |
| `U7-M8` | `project init` verifies the `cli-json-v1` pins for a service spec | `test_init_and_accept_verify_the_service_pins_first` (survived the 20-item draft; the item was added for it) |
| `U7-M9` | `project accept` verifies the `cli-json-v1` pins for a service spec | `test_init_and_accept_verify_the_service_pins_first` (`protected_input_changed:tests/lcb_profile_driver.py` instead of `observer_pin_mismatch`; survived the 20-item draft) |

## Measured evidence

Measured in standalone clones of `fdb0ca7` with the four P11.U0 replacements committed first, the draft copied to `tests/acceptance/phase11/`, repo `.venv` (Python 3.14.4, pytest 9.2.0), `TMPDIR` under `/tmp`, `-n 8`, `bwrap` working.

| Run | Collected | Failed | Passed | Skipped |
|---|---:|---:|---:|---:|
| Base (`fdb0ca7` + U0) | 21 | 17 | 4 | 0 |
| Prototype (`docs/drafts/phase11/p11u7-prototype.diff`, +477 / -27 in 10 files) | 21 | 0 | 21 | 0 |
| Prototype with `CLAUDE_PROJECT_DIR` set to the main checkout | 21 | 0 | 21 | 0 |
| Python 3.11.15 `--collect-only` | 21 | | | |

- The 4 base passes are the intended regression controls: `test_unknown_profile_is_refused_as_invalid_spec`, `test_cli_json_v1_pin_set_is_unchanged`, `test_cli_spec_never_reads_service_pin_files` and `test_this_file_collects_expected_count`. All 17 base failures are assertion failures: an `invalid_project_spec` envelope (`/profile: is not "cli-json-v1"`), the schema `const`, or the missing `pins_file`. There are no fixture errors.
- Frozen suites on the prototype (with U0): `tests/acceptance/phase9`, `tests/acceptance/phase10/test_u1_doc_ratchet.py`, `test_u3_p9_hardening.py`, `test_u5_statement_alignment.py`, `test_u7_epistemic_provenance.py`, `tests/unit/test_project_spec.py`, `tests/unit/test_validate_pack.py` and `tests/unit/test_git_ops.py` gave 372 passed and 1 failed. The failure was `test_u1_doc_ratchet.py::test_ci_workflow_runs_ground_check_links_and_diff`, a `TimeoutExpired` at its 120 s bound while six other drafting runs loaded the host; re-run alone sequentially it passed (`14 passed`). The P10.U3 `project_seed.files()` SHA-256 pins pass, so the `cli-json-v1` generated tests are byte-identical.
- `validate --strict --require-skills --builtin-collisions` on the prototype: `ok: true`, `0` errors, `0` warnings. `scripts/lib/guard.py` is untouched at 2,433 lines. `README.md`, `SUPPORT.md` and `scripts/lib/README.md` are unchanged (`+0` words; still 13 schemas and 13 subcommands).
- Mutants: all nine (`U7-M1` to `U7-M9`) are killed by the 21-item file. `U7-M8` and `U7-M9` survived the first 20-item draft because `check()` re-verifies the service pins later. `test_init_and_accept_verify_the_service_pins_first` was added for them and kills both.
- Not prototype-verified: nothing in the acceptance file. Load behaviour of the 60 s outer deadline was not measured beyond the busy-host runs above.

