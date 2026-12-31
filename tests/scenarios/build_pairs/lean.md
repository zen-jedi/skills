---
name: lcb-greenfield-build
description: Use when building an approved spec in an empty directory or implementing a new module in waves, including project init, strict types, database constraints and acceptance. Do NOT use for vague briefs, standalone helpers or legacy rewrites.
---

# LCB Greenfield Build

1. **Test first.** Before the code, write a test file for what the approved specification promises. Run it and see it fail.
2. **Build.** Implement the specification; never invent requirements.
3. **Verify.** Run `python3 "$LCB_ROOT/scripts/lcb.py" --repo . verify -- <test command>`. Only `"ok": true` counts. When a test fails, decide from the specification whether the code or the test is wrong, fix that one and run it again.
