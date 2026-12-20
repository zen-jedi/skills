# P13.U11 — Release an unanswered Antigravity Stop on a confirmed repeat

Approved 2026-12-20 after [Human check 3](../../SUPPORT.md#antigravity-stop-on-2026-12-20).

Keep the existing command through the branch that forwards a nonempty guard
reply. Keep PreToolUse byte for byte. Change only the last Stop fallback in
`adapters/antigravity/hooks.json`. The packed file must match the adapter.

When the guard produces no output, inspect only the input left on stdin.
An object with a single top-level `continuationActive` field whose value
is the JSON boolean `true` confirms a repeat. Print exactly
`{"decision": "allow"}` followed by one newline and exit zero.
Apply this rule with no guard, an invalid root, a missing Python interpreter
or a guard that exits before reading. Support the captured host payload
with ordinary POSIX tools even when Python is absent.

For a first call or any unconfirmed repeat, preserve the existing
`continue` reply including its cause and the `Next:` guidance.
An empty or consumed stream, invalid JSON, ambiguous repeat fields,
a nested flag alone, a quoted example, another key, a number and a
string cannot authorize release. Never rerun a guard or reconstruct
consumed input. A guard that already read stdin can still fail repeatedly.

## Human check 3

Run the original and candidate packages in isolated real agy sessions.
Check strict validation, hook hashes, working directory, stdin completion,
elapsed time, the first and subsequent Stop payloads, the transcript and
the terminal result. Test a complete install in a foreign project, then
force the fallback with the installed scripts withheld and with an invalid
root. Cap each run at five calls or ten minutes. Record which limit fired.
A candidate must retain the initial warning, receive boolean false then true,
and finish at the second call without a forced stop.

Run `tests/acceptance/phase13/test_u11_agy_stop_release.py` alongside
the P11.U4 pack checks and the adapter parity tests.
