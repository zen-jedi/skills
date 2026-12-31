# Blind R1 and a function exported as its module

Experimental ballot v6 recovered the [previous miss](r1-rootcase.md)
on all four seeds. Both new constructed examples transferred. Only the
historical project uses this pattern in a real codebase. The new public
controls stayed at 2/6. **General R1 qualification remains open.**
All edits were introduced in isolated copies for measurement.

## Where the evidence was lost

[truncate](https://github.com/pombredanne/truncate/blob/402ab41ca32c829c51add38a61c050e3f4a1e1be/truncate.py#L3-L6)
assigns its only function to `sys.modules[__name__]`. The
[unittest checks](https://github.com/pombredanne/truncate/blob/402ab41ca32c829c51add38a61c050e3f4a1e1be/test.py#L7-L12)
were visible at lines 7, 8, 11 and 12. The call edges ended at the
module. The baseline selected no file. In a separate unscored diagnostic,
forcing the pair reproduced two test failures. The ballot still discarded
the rows. A bare module name can also come from a module doctest, and
the call omitted a default argument needed by the positional witness.

The [static check](../../scripts/lib/contract_probe.py) recognizes one
specific declaration. After an optional docstring it requires an import
of sys, one undecorated public function named for the file and the final
direct export. [Pairing](../../scripts/lib/discovery.py) resolves that
hint only for a literal check. In the [pytest worker](../../profiles/python-public-api/pytest_probe.py)
the traced function code, globals, test binding and module entry must
agree. A local replacement or a competing export cannot establish that
identity. [The ballot](../../scripts/lib/review_packet.py) accepts this
independent evidence of ownership on a repeated test observation. It
never fills in missing arguments. The separate documentation worker
still reports `module_origin_mismatch` for a function without a module
file attribute. Its gap earns no credit. The released ballot, general
call graph and test path classification are unchanged.

The edit extended a slice by one character. The assertion on line 11
expects `heqin...` and got `heqing...`. Single-edit replay located
the function at line 3. Reverting the edit removed the failure. The
external scorer used a different input, expecting `rep...` and getting
`repl...`, with a short unchanged string as control. Two failing tests
of one function count as one primary per vote.

## Registered comparison

[Plan and inputs](../../tests/scenarios/results/r1_callmodule_20261230/plan.json)
for `skills-r1-blind-callmodule-v1` were registered in the agreed chat
on 2026-12-30 at 21:40:23 UTC+05 with SHA-256
`c5af64987c742c84bcbef4e1eb9e0acb0cea7e1ab650336eb1d27ec705e8bc24`.
The baseline was `c027224a3fc76f53245f2cc792e2af4ab80ffa3a` and the
candidate was `58e9bf529e03aa48da9bad0de0427475bb87b09c`. The candidate
was committed before inspecting the new projects.

Both versions received the same 21 single-commit roots. Each project had
clean, edited and neutral copies without a remote, history, reference,
patch or scoring key in the review input. The scorer ran outside review.
Two matched seeds per tree and two additional seeds on the historical
trees measured stability. Repeated votes are correlated. The prior
A1notation neutral replay failure remains unknown and was excluded from
this new population.

| Subset | Recall before → after | Precision before → after | Explicit control agreement before → after |
| --- | --- | --- | --- |
| Historical truncate | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
| Three new public projects | 2/6 → 2/6 | 2/2 → 2/2 | 4/12 → 4/12 |
| Three constructed projects | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
| Fresh panel combined | 4/12 → 8/12 | 4/4 → 8/8 | 8/24 → 16/24 |

A hit required a replayed primary component inside the edited function
span. Precision counts claims on all roots. No claims leaves it undefined.
There were no lost paired hits, unmatched primaries, false demotions,
invalid votes, model errors or unverified credits. The candidate recovered
both edgepad and rotalabel on both seeds. Both arms left the competing
sidelamp export unselected and found the independent minutes defect.
This meets the local criteria. Fresh recall failed the 85% threshold both
overall and on public projects despite precision above 90%.

- Both versions found [base62](https://github.com/suminb/base62/tree/9da4139db5adb1d8cca824ca2186e90543f2a706).
  Four native failures appeared only with the edit.
- Both selected [python-stringcase](https://github.com/okunishinishi/python-stringcase/tree/57aae96649f5cf7fc98e50b1d62479456d492715)
  but produced no candidate. The suite aliases assertEqual. The same two
  tests already failed on both controls. Native failures alone cannot
  establish a new cause.
- Neither selected [python-titlecase](https://github.com/ppannuto/python-titlecase/tree/42f43e2de55bf003b286c6f8e8d8b2d26676a167).
  Seven tests failed only on the edited copy. One test was skipped on
  each copy. Both outstanding misses precede voting.

## Cost and independent checks

The 42 fresh packets used up to eight modules and 20 seconds per probe.
Pi 1.12.0 ran serially without Ponytail, tools, extensions or saved
sessions in a bubblewrap client with loopback only. A broker verified
deepseek-v4.1-flash on shared vLLM 0.35.0 and checked load before each
submission. Temperature was 0.2, top-p 1, thinking off, maximum 2,048
output tokens per call. At dispatch k3s CPU peaked at 44% and memory at
11%. Host load stayed below 48. There was at most one other active
request, no queue or preemptions and less than 1% KV occupancy.

| Arm | Input + output tokens | Packet seconds | Client seconds | Included endpoint seconds | Empty votes | Gaps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 29,344 + 2,262 | 241.38 | 133.68 | 10.51 | 36/48 | 36 |
| After | 36,178 + 2,374 | 354.22 | 149.16 | 10.21 | 12/48 | 20 |

First-to-last dispatch spanned 8,419 seconds. Packet preparation overlapped
voting. Inner dispatch checks took 388 seconds outside client time. Other
delays include waiting for capacity and a session interruption. The
endpoint check stopped before submission 53. All 52 earlier receipts and
the endpoint were verified before resumption. No submission was retried.
Exact idle time and monetary cost are unknown. Of 24 identical packet and
request pairs, eight replies differed in bytes and zero in confirmed hits.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k callable_module`
to recount the published evidence. The local evidence archive
`skills-r1-callmodule-58e9bf5-20261230.zip` has SHA-256
`9173a4181c69a9b1957b09643bc0650b1d78920a5ffd7d9efd6f79cb2bf6f01a`.
Extract it separately and run `python3 -I -B verify.py`. Supply the paths
to trusted checkouts of the two registered revisions as positional arguments
to regenerate prompts and expand all replies without contacting the model.
