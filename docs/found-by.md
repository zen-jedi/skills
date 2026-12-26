# Found-by trailer

Every commit whose subject starts with `fix`, `hotfix` or `revert` ends with one trailer line:

    Found-by: <value>

The value names what first showed the defect. Use exactly one value from this list.

| Value | Use it when |
| --- | --- |
| `review` | A review of a diff reported it: the `reviewer` subagent, another model or a person. |
| `tests` | A local run failed or showed it: tests, lint, `validate`, the Stop hook, an eval or a planted control. |
| `ci` | A GitHub Actions run failed and local runs had passed. |
| `audit` | A sweep that was not tied to one diff reported it: an audit, a red-team run, a drift report or debt triage. |
| `owner` | The owner noticed it and told you. |
| `live` | It showed in real use of an installed bundle or in a live check on a host. |
| `author` | You noticed it yourself while working on something else, and no check pointed at it. |
| `other` | None of the above. Say what found it in the commit body. |

- Pick the first detector. A defect that CI caught and a reviewer later confirmed is `ci`.
- For a fix taken from [the follow-up log](FOLLOWUPS.md), use the source that put the line there, not the log. A line added after a review gives `review`. A line the implementing agent added on its own gives `author`.
- Put the trailer in the last paragraph of the message, next to any `Co-Authored-By` line.
- Other commit types do not need the trailer.

Example:

    fix(guard): check the command after a pipe

    Found-by: review

`python3 -I scripts/ci/found_by.py` prints the share of fix commits in `origin/main` that carry the trailer, by value. It only reports. No gate reads it.
