# lcb Support Matrix

> Initial baseline: all host-specific Tier 1 / Tier 2 integrations are marked `UNVERIFIED` until Phase 3 clean-room live probes execute and pass.

## Tier 0 Runtime Baseline

| Component | Target Requirement | Status | Notes |
|---|---|---|---|
| `scripts/lcb.py` | Python 3.10+ stdlib only, `git`, POSIX `sh` | In Progress | Bootstrap layout; subsystems implemented in Stage 2 |

## Host Matrix

| Host / Harness | Tier 1 (Goldfish Spawn) | Tier 2 (Host Hooks / Bundle) | Version | Status | Notes |
|---|---|---|---|---|---|
| `agy` (Antigravity CLI) | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Pending Phase 3 clean-room `$HOME` probe |
| `opencode` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Pending Phase 3 clean-room XDG probe |
| `gemini` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Pending Phase 3 clean-room probe |
| `pi` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Pending Phase 3 probe |
| `claude` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Binary absent on host |
| `codex` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Binary absent on host |
| `cursor` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Binary absent on host |
| `aider` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Binary absent on host |
| `omp` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Binary absent on host |
| `muse` | `UNVERIFIED` | `UNVERIFIED` | — | `UNVERIFIED` | Binary absent on host |
