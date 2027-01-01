# Hook replay

Checks that a change to `scripts/` leaves every hook decision as it was. It runs the same shell commands
through two copies of `scripts/` and compares stdout, stderr and exit code byte for byte. The decision and
the full deny reason are both compared, so a reworded reason, or an `allow` that became `deny`, counts as a
difference, not only a `deny` that became `allow`. Before the diff, each copy's own absolute `lcb.py` path
(raw or shell-quoted) is replaced by `<lcb.py>`: identical copies installed at two different locations
must compare equal, and only that install path differs between them (FOLLOWUPS L90). Every other
difference — decision, code, exit status, a path in a finding — still counts. This is a developer tool,
not a test: pytest does not collect it and no gate runs it.

## Run it

```sh
# baseline: scripts/ as of a commit
base=$(mktemp -d) && git archive HEAD scripts | tar -x -C "$base"
python3 tests/tools/hook_replay/replay.py compare "$base/scripts" scripts
```

It exits 0 when every call matches. Otherwise it exits 1 and prints one line per differing call: lane, mode,
`old->new` decision and the command. Lines where a `deny` got looser start with `LOOSER`. Add `--keep DIR`
to save every call's output (`old.jsonl`, `new.jsonl`). A run makes about 2350 hook calls per copy, in
parallel.

## What it replays

`corpus.json` holds 180 commands. 172 of them are every distinct shell command that the test tree (unit,
integration, scenario and acceptance tests) sent to a `guard --mode hook-*` call at P1.U1. The other 8 are
the GOLDEN commands in `tests/acceptance/phase1/test_u1_shell_module.py` that no test sends. Each command
runs through `hook-pretool`, `hook-zcode-pretool` and `hook-opencode-pretool` in three fixture repos (from
`p0_helpers.make_repo` with `p0_helpers.policy()`), and each stop mode runs once per repo:

| Lane | Setup | Run from |
|---|---|---|
| `policy` | policy committed, no scope | repo root |
| `plan` | `triage --targets src/app.py --allowed-paths src/** tests/**` | repo root, `src/`, and OpenCode `workdir: src` |
| `stop` | the same triage with `--targets migrations/001.sql`, a file the policy protects | repo root |

The baseline copy runs triage, and both copies replay against the same repos, so paths in reasons match.

To add commands, append them to `corpus.json` (a JSON list of strings).
