# Follow-ups

One line each: date, unit, what, why it was not done now.

- 2026-12-01 P0.U1: README "System Verification" should start with `python3 -m pip install -r requirements-dev.txt`; README is outside U1's may-touch list.
- 2026-12-01 P0.U3: shell directory targets are expanded to their tracked files for protected checks, so `cp x .` is denied in a repo whose root holds `.lcb-policy.json`; telling copy-into-dir from delete-dir needs per-command target kinds (fits U8 false-block work).
- 2026-12-01 P0.U3: without an active scope, policy-only hook checks resolve shell targets against the last known cwd and do not deny after a dynamic `cd $X`; denying would block ordinary no-scope sessions. CI (U7) is the backstop.
