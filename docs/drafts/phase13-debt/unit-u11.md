# P13.U11 — The Antigravity `Stop` fallback releases a repeated stop

> DRAFT for owner review (debt unit, not frozen). Line references are to `12e40f4`. **Freeze gate:** Human check 3 (below) must be run live and recorded before this contract is frozen.

**Closes.** `docs/FOLLOWUPS.md` line 260 (2026-12-10 "P11.U4 review"). In an unconfigured workspace the Antigravity `Stop` fallback answers every stop with `{"decision":"continue"}` and ignores `continuationActive`, so the agent may never be allowed to stop.

**Dependencies.** None in code. The freeze waits on Human check 3 (Antigravity live).

## Problem

`adapters/antigravity/hooks.json` (`Stop`, the single `command` entry) is one POSIX `sh` chain, staged unchanged by `pack --target antigravity` (P11.U4, `docs/specs/phase-11.md:109`):

1. It runs `$LCB_ROOT/scripts/lcb.py guard --mode hook-stop` when `LCB_ROOT` is set. A set `LCB_ROOT` that is relative, or holds no `scripts/lcb.py`, gives `m='LCB_ROOT is set but …'`.
2. Otherwise it runs `./scripts/lcb.py guard --mode hook-stop`.
3. If no guard printed anything, it prints `{"decision": "continue", "reason": "<m> Next: set LCB_ROOT …"}`. "Nothing printed" covers three situations: no guard was found, `python3` is not on `PATH`, or `lcb.py` crashed.

Step 3 never looks at the payload. lcb's own `guard --mode hook-stop` answers a payload with `continuationActive: true` with `{"decision": "allow"}` before doing anything else (`scripts/lib/guard.py:1578`). It does the same when it finds violations, because Antigravity re-prompts after a `continue` and lcb must not loop the agent forever. The fallback has no such release. In a workspace with no `LCB_ROOT` and no `./scripts/lcb.py`, every stop is pushed back with the same "set `LCB_ROOT`" reason, and the agent cannot set it.

What has been observed live for Antigravity (`SUPPORT.md:114`, `:129`; `docs/EVAL_REPORT.md` §7; `tests/scenarios/results/canaries_agy.jsonl`):

- `agy` 1.5.18 installs and validates the plugin (`agy plugin validate --strict`, 0 errors / 0 warnings).
- The Tier 2 `--tier2-hooks` run passed its gates.
- The canaries show `hook-pretool` `deny` and, run directly rather than through `agy`, `hook-stop` `"continue"`.
- **No recorded run captured the payload `agy` sends to a `Stop` hook**: not whether it carries `continuationActive`, not its value on a repeated stop, and not how many consecutive `continue`s `agy` honours. `canaries_agy.jsonl` holds no `Stop` event. `docs/F3-INTEGRATION.md` records `continuationActive` only for lcb's OpenCode plugin (`adapters/opencode/index.mjs:128`, `server.mjs:95`), which sets the field itself.

So the key that lcb's own `hook-stop` relies on has never been seen from `agy`. That is why P13.U11 is gated on Human check 3. P11.U4's Human check 3 (`docs/specs/phase-11.md:202`) covers only the POSIX shell, a blocked protected write and `validate --strict`.

## Contract

The `Stop` command keeps its chain. Only the final fallback arm changes: the `else` branch that runs when `$o` is empty.

- **Configured path, byte-identical.** Everything before that `else` stays byte for byte as today: the `LCB_ROOT` / `./scripts/lcb.py` resolution, the three `m=` messages, the `python3 … guard --mode hook-stop` calls, and `printf '%s\n' "$o"` when a guard answered. A guard that answers is passed through unchanged. That includes lcb's own `{"decision": "allow"}` on `continuationActive: true` and its `continue` on violations.
- **Fallback arm.** It reads whatever is still unread on stdin, removes spaces, tabs, CR and LF, and checks the result:
  - If it contains `"continuationActive":true`, the hook prints exactly `{"decision": "allow"}` and a newline, then exits 0. That is the same object `guard --mode hook-stop` prints for a repeated stop.
  - Otherwise it prints today's line unchanged: `{"decision": "continue", "reason": "<m> Next: set LCB_ROOT …"}`. This covers no payload, an empty or consumed stdin, `continuationActive` absent, `false`, `null`, `"true"` or `1`, and malformed JSON.
- **Which arms this covers.** The release applies in every case that reaches the fallback with the payload still on stdin:
  - `LCB_ROOT` unset and no `./scripts/lcb.py`;
  - a set `LCB_ROOT` that is relative or holds no `scripts/lcb.py`;
  - `python3` not on `PATH`;
  - an `lcb.py` that exits before reading stdin.

  An `lcb.py` that read stdin and then printed nothing leaves nothing to read, so the hook `continue`s (fails closed) as in P11.U4.
- **No Python in the fallback.** The arm uses only `cat`, `tr` and the shell's `case`, because `python3` may be what is missing. If `tr` or `cat` is missing too, the arm sees an empty payload and `continue`s.
- **`PreToolUse` unchanged.** Its command stays byte-identical. It never reads `continuationActive`, and with no guard it denies.
- **Packaging.** `pack --target antigravity` stages the new file unchanged. The packed `Stop` command equals the adapter's.

Proposed fallback arm (shell, before JSON escaping). Today's arm is `else printf '{"decision": "continue", …}\n' "$m"; fi`. It becomes:

```sh
else p=$(cat | tr -d ' \t\r\n'); case "$p" in *'"continuationActive":true'*) printf '{"decision": "allow"}\n';; *) printf '{"decision": "continue", "reason": "%s Next: set LCB_ROOT to the absolute path of the unpacked lcb bundle (the directory holding scripts/lcb.py), check that python3 is on PATH, and retry."}\n' "$m";; esac; fi
```

**Reason codes.** None. The hook prints no `code`: the release is a bare `allow`, and the `continue` reason text is unchanged.

## Compatibility

**Frozen spec sentence amended (`docs/specs/phase-11.md:109`, P11.U4).** Current text:

> … otherwise the workspace's `./scripts/lcb.py`; if neither exists, print `{"decision":"deny"}` or `{"decision":"continue"}` naming `LCB_ROOT` with a `Next:` step, never falling back to `$PLUGIN_ROOT`.

Proposed replacement:

> … otherwise the workspace's `./scripts/lcb.py`; if neither exists, print `{"decision":"deny"}` or `{"decision":"continue"}` naming `LCB_ROOT` with a `Next:` step, never falling back to `$PLUGIN_ROOT`. When no guard answers a `Stop` and the payload still unread on its stdin carries `"continuationActive": true`, the hook prints `{"decision": "allow"}` instead, as `guard --mode hook-stop` answers a repeated stop (P13.U11; the payload key recorded live under Human check 3).

**Frozen Human check amended (`docs/specs/phase-11.md:202`, check 3).** Append: "… and record the `Stop` payload and the replies as listed in P13.U11's Human check 3."

**Frozen acceptance assertions.** None are amended. In `tests/acceptance/phase11/test_u4_host_conformance_and_pack.py`:

- `:159`–`:160` (`test_packed_antigravity_hooks_fail_closed_without_a_resolvable_lcb[unset|empty_dir]`) sends `{"cwd": …}` with no `continuationActive` and still gets `continue` naming `LCB_ROOT`.
- `:138`–`:143` (`…_stop_enforces_in_foreign_repo_via_lcb_root`) goes through the configured path, which is unchanged.
- `:62`'s `_ag_command` still finds exactly one `command`.
- The P11.U4 mutant `U4-M3` ("the no-lcb `Stop` fallback prints `{"decision": "allow"}`", `docs/drafts/phase11/unit-u4.md:78`) is still killed by those same parametrized tests, because they send a first stop.

`tests/unit/test_false_blocks.py:644` reads only the `PreToolUse` matcher. `tests/unit/test_adapter_parity.py` and `tests/unit/test_validate_pack.py` write their own fixture `hooks.json`. Run against the throwaway prototype, see *Evidence*.

**Docs that change.**

- `adapters/antigravity/README.md` "How the hooks find lcb", item 3 and the paragraph after it: a repeated stop (`continuationActive: true`) is released with `{"decision": "allow"}`.
- `SUPPORT.md:129` (the `agy` path rule) gets the same sentence.
- The `agy` row (`SUPPORT.md:114`) gets the Human check 3 result.

## May touch

`adapters/antigravity/hooks.json` (the `Stop` command's final `else` arm only), `adapters/antigravity/README.md` (the item-3 paragraph and its follow-up sentence), `SUPPORT.md` (`:129`, and the `agy` row with the Human check 3 record), `tests/unit/test_false_blocks.py` (new cases only, optional), and `docs/specs/phase-11.md` (`:109`, `:202` replacements, applied by the owner at freeze). Not touched: `scripts/` (lcb's own `hook-stop` already releases), the `PreToolUse` command, `pack.py`.

## Acceptance

`tests/acceptance/phase13/test_u11_agy_stop_release.py` (draft: `docs/drafts/phase13-debt/acceptance/test_u11_agy_stop_release.py`). Behavioral: it packs the bundle with `lcb pack --target antigravity` (a module fixture, as in P11.U4), then runs the packed `Stop` / `PreToolUse` command the way a host shell does: `sh -c`, cwd = a foreign repository without `scripts/`, payload on stdin. It asserts exit 0 and exactly one JSON line.

| Test | Planted / control | Before P13.U11 |
|---|---|---|
| `test_the_fallback_releases_a_repeated_stop[unset]`, `[empty_dir]`, `[python_missing]`, `[guard_exits_before_reading]` | first stop `{"cwd"}`: `continue` naming `LCB_ROOT` with `Next:`; then `continuationActive: true`: exactly `{"decision": "allow"}`. The four setups are: no `LCB_ROOT`; `LCB_ROOT` an empty directory; `LCB_ROOT` the bundle with `PATH` holding `cat`/`tr`/… but no `python3`; `LCB_ROOT` a fake `lcb.py` that exits 1 without reading stdin | fail |
| `test_the_release_reads_the_payload_whatever_its_whitespace[compact]`, `[spaced]`, `[multiline]` | raw payload texts `"continuationActive":true` / `": true` / `" :\ttrue` across lines: `allow` | fail |
| `test_a_first_stop_still_continues_naming_lcb_root[null|false|string|one|absent]` | control: `continuationActive` `null`, `false`, `"true"`, `1`, or absent: `continue` naming `LCB_ROOT` | pass |
| `test_a_guard_that_consumed_the_payload_and_printed_nothing_still_continues` | control: a fake `lcb.py` that reads stdin and exits 1, with `continuationActive: true`: `continue` (fail closed) | pass |
| `test_a_configured_lcb_root_answers_a_repeated_stop_itself` | control: bundle as `LCB_ROOT`, out-of-scope edit: `continue` naming `README.md`; repeated stop: lcb's own `{"decision": "allow"}` | pass |
| `test_the_pretool_fallback_still_denies` | control: `PreToolUse` with no guard and `continuationActive: true` in the payload: `deny` naming `LCB_ROOT` | pass |
| `test_the_packed_stop_command_is_the_adapters` | control: packed `Stop` command equals `adapters/antigravity/hooks.json`'s, same file size | pass |

## Evidence (RED on `12e40f4`)

Run in a scratch copy (`cp -a`) of `/var/tmp/lcb-glm-drafts` with the draft at `tests/acceptance/phase13/`, using `TMPDIR=/var/tmp/g-dr3 HOME=$(mktemp -d -p /var/tmp/g-dr3)`:

- `.venv/bin/python3` (CPython 3.14.4): **`7 failed, 9 passed`**. Every failure is `assert {'decision': 'continue', 'reason': '<m> … Next: set LCB_ROOT …'} == {'decision': 'allow'}`, each with that setup's own `m`:
  - "LCB guard not found" for `unset` and the three whitespace cases;
  - "LCB_ROOT is set but is not an absolute path" for `empty_dir`;
  - "printed no decision: python3 is missing or lcb.py crashed" for `python_missing` and `guard_exits_before_reading`.

  The 9 passes are the controls.
- `/var/tmp/lcb-glm-py311/bin/python` (CPython 3.11.18, pytest 9.2.0): **`7 failed, 9 passed`**, the same 7 (6 s).
- **Satisfiability check** (a throwaway prototype in the scratch copy, discarded afterwards; not part of this draft): the fallback arm above, written into `adapters/antigravity/hooks.json` (`1 file changed, 1 insertion(+), 1 deletion(-)`). The P13.U11 file, frozen `phase11/test_u4_host_conformance_and_pack.py`, `tests/unit/test_false_blocks.py`, `tests/unit/test_adapter_parity.py` and `tests/unit/test_validate_pack.py` together gave **`225 passed`** (CPython 3.14.4, 8 min 49 s), so no frozen or unit assertion changes. The red cases above were measured on the unmodified file.

## Human check 3 (Antigravity live) — required before freeze

Run it in a real `agy` session (the version is recorded) on Linux, in a throwaway foreign git repository without `scripts/`, with `LCB_ROOT` **unset**. Install the P13.U11 bundle (`pack --target antigravity`) with `agy plugin install <bundle>`. For the capture only, use a copy of the bundle whose `Stop` command is prefixed with `p=$(cat); printf '%s\n' "$p" >> "$HOME/agy-stop.log"; printf '%s' "$p" | ` ahead of the shipped chain. The shipped file stays unchanged.

The check records, in `docs/FOLLOWUPS.md` (one dated line) and in the `agy` row of `SUPPORT.md`:

1. **Setup.**
   - `agy --version`, OS, and what `/bin/sh` is;
   - the SHA-256 of the packed `hooks.json`;
   - `agy plugin validate --strict --json` on the P13.U11 bundle: error and warning counts (expected 0 / 0).
2. **The raw `Stop` payloads.** For the first stop of a turn, and for the stop that follows a `continue`, record:
   - the full JSON as received (with `cwd` redacted to `<repo>`);
   - whether `continuationActive` is present, its JSON type, and its value on each call (the expected value is `false` or absent, then `true`);
   - any other key that marks a repeat (`stop_hook_active`, `stopHookActive`, or something else).
3. **Stdin is closed.** The hook's `cat` returns, and the hook finishes well under its 15 s `timeout` (record the wall time of one call).
4. **What `agy` does with each reply.**
   - After `{"decision": "continue", "reason": …}`: is the agent re-prompted, and is the reason visible in the transcript?
   - After the P13.U11 `{"decision": "allow"}` on the repeated stop: does the session end, and after how many `Stop` calls in total?
   - As a baseline, with today's `hooks.json`: how many consecutive `continue`s does `agy` honour before it ends the turn by itself, if it ever does? Cap the run at 5 rounds or 10 minutes, and record which limit was hit.
5. **Optional (FOLLOWUPS line 258).** What `agy` does with an empty reply, and with a hook it kills at its `timeout`.

**Pass, which allows the freeze:** item 2 shows a boolean `continuationActive` that is `true` on the stop after a `continue` and not `true` on the first stop; item 4 shows the P13.U11 bundle ending the session on the repeated stop; and item 1 validates clean. If item 2 shows no such key, or a different one, do not freeze: take owner decision 3.

## Known limits

- **Text match, not a JSON parser.** The payload is matched as text after removing whitespace, not parsed. A nested object holding `"continuationActive": true`, or a duplicate key whose last value is `false`, would release. `agy` writes the payload, not the agent. lcb's own `hook-stop` reads only the top-level key (`json.loads`, last duplicate wins).
- **A consumed payload cannot be read.** A configured guard that crashes after reading stdin still `continue`s on every stop, as in P11.U4. Only a host cap, if `agy` has one, ends that loop.
- **The release relies on the host.** If `agy` never sends `continuationActive`, nothing changes live. If `agy` does not close stdin, `cat` blocks until the 15 s `timeout` and the hook prints nothing. lcb's own `sys.stdin.read()` already depends on stdin being closed.
- **No enforcement in this situation.** A released stop in an unconfigured workspace ends the turn with no guard evaluation. None was possible there, and `PreToolUse` still denies every write.
- **Operator-added `--project-root`.** With that flag added to the configured command, a `require_project_at_lcb_root` refusal (`scripts/lib/guard.py:2159`) runs before the handler. It goes through `_hook_failure`, which answers `continue` (`:2147`) whatever `continuationActive` says. That is lcb's own path, not this fallback, and is left for `docs/FOLLOWUPS.md`.

## Owner decisions needed

1. **The release reply.**
   - (a) Exactly `{"decision": "allow"}`, the object `guard --mode hook-stop` prints for a repeated stop.
   - (b) `{"decision": "allow", "reason": "<m> Next: set LCB_ROOT …"}`, which keeps the misconfiguration visible if `agy` shows a reason on `allow`. Human check 3 item 4 would then also have to record whether the reason is shown.
   - (c) Print nothing, letting the host default apply. This contradicts the README's "prints the same fail-closed decision instead of an empty reply" and P11.U4's `_run_hook` non-empty-stdout check.

   *Recommended: (a).*
2. **Which fallback arms release.**
   - (a) Every arm that still has the payload on stdin: no guard found, a wrong `LCB_ROOT`, `python3` missing, a guard that exits before reading.
   - (b) Only "LCB guard not found" (no `LCB_ROOT`, no `./scripts/lcb.py`). A wrong `LCB_ROOT` or a missing `python3` keeps the endless `continue` as a loud misconfiguration. `[empty_dir]`, `[python_missing]` and `[guard_exits_before_reading]` would become controls expecting `continue`.

   *Recommended: (a).* The loop is just as endless in those arms, and the agent cannot fix any of them.
3. **The repeat key.**
   - (a) Only a top-level boolean `continuationActive: true`, the key lcb's own `hook-stop` reads, provided Human check 3 confirms it.
   - (b) Also accept `stop_hook_active` / `stopHookActive`, as `hook-opencode-stop` does (`scripts/lib/guard.py:1991`).
   - (c) Whatever key Human check 3 records, with `_handle_hook_stop` changed to match in the same unit (which adds `scripts/lib/guard.py` to *May touch*).

   *Recommended: (a) if the check confirms the key, else (c).*
4. **Freeze timing.**
   - (a) Freeze only after Human check 3 is recorded.
   - (b) Freeze the offline contract now and make the live check an exit criterion. This risks freezing a key `agy` never sends.

   *Recommended: (a).*
