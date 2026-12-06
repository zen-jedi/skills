"""P7.U6: `scripts/lib/README.md` describes `next_command`, `journal_denied` and the argument-file reader.
See docs/specs/phase-7.md.

`validate --strict` does not resolve `[scripts/lib/<file>.py:<name>]` references; `lcb ground --citations` does
(an AST lookup), so the references are checked with it.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402

README = h.LCB_ROOT / "scripts" / "lib" / "README.md"
REF = re.compile(r"\[(scripts/lib/[A-Za-z0-9_]+\.py:[A-Za-z0-9_.]+)\]")

SENTENCES = [
    # next_command
    "`run status` and `run resume` add `next_command`, the exact shell command for the next step, when "
    "`[scripts/lib/run.py:next_command]` can build one; it is printed only, never stored in the journal and never "
    "inside `next`.",
    "For an OpenCode plan it is `run drive --id <id>` for every step in `[scripts/lib/run.py:HOSTED_ACTIONS]`; "
    "otherwise it is `run resume --id <id> --worker <worker>` for a claim (only when the call was given `--worker`), "
    "`run resume --id <id> --token <token>` for an integration and `verify -- <argv>` for a verification.",
    "It is absent for any other step, and whenever `[scripts/lib/run.py:command_prefix]` finds lcb's path or the "
    "repository's unsafe to paste unquoted.",
    # journal_denied
    "When the `update-ref` in `[scripts/lib/run.py:_save]` fails and `[scripts/lib/git_ops.py:ref_write_denied]` "
    "finds the ref's nearest existing directory on a read-only mount (`EROFS`) or not writable by this process "
    "(`EACCES`), `[scripts/lib/run.py:JournalDenied]` exits 3 `journal_denied` instead of `run_changed`, and the "
    "journal is unchanged.",
    "Its message names the command to repeat outside the sandbox when there is one (`next_command`, "
    "`run resume --id <id>` for a manual verification, `[scripts/lib/run.py:drive_command]` for `run drive`, the "
    "full command for `project build`), and for `run drive` and `project build` it says to use a host shell.",
    # argument files
    "`run start --plan` and the `--brief` of every `project` subcommand are read with "
    "`[scripts/lib/git_ops.py:read_argument_file]`: a regular file with one link and at most "
    "`[scripts/lib/git_ops.py:ARGUMENT_FILE_LIMIT]` bytes, opened with `O_NOFOLLOW | O_NONBLOCK`, checked again "
    "with `fstat`, and decoded as UTF-8.",
    "`[scripts/lib/git_ops.py:parse_argument_json]` parses the plan, and a brief that is not the installed records "
    "CLI brief.",
    "Any failure exits 2 with the command's code (`invalid_run_plan`, `invalid_project_brief`), and the message "
    "names the path and the reason, never a byte of the file.",
]

NAMES = {"next_command", "HOSTED_ACTIONS", "command_prefix", "_save", "ref_write_denied", "JournalDenied",
         "drive_command", "read_argument_file", "ARGUMENT_FILE_LIMIT", "parse_argument_json"}


def _text() -> str:
    return README.read_text(encoding="utf-8")


@pytest.mark.parametrize("sentence", SENTENCES, ids=[s[:40] for s in SENTENCES])
def test_the_sentence_is_in_the_readme(sentence: str) -> None:
    assert sentence in _text()


def test_the_sentences_name_what_the_followup_listed() -> None:
    named = {ref.split(":", 1)[1] for sentence in SENTENCES for ref in REF.findall(sentence)}
    assert named == NAMES
    assert "`journal_denied`" in " ".join(SENTENCES) and "`next_command`" in " ".join(SENTENCES)


def _resolve(refs: list[str]) -> dict:
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(h.LCB_ROOT), "ground", "--no-tsc", "--citations", *refs],
                          cwd=h.LCB_ROOT, env=h.clean_env(Path(h.LCB_ROOT) / ".no-home"), capture_output=True,
                          text=True, timeout=300, check=False)
    out = json.loads(proc.stdout)
    assert [c["target"] for c in out["citations"]] == refs, out
    return {**out, "_rc": proc.returncode}


def test_every_reference_in_the_new_sentences_resolves() -> None:
    refs = sorted({ref for sentence in SENTENCES for ref in REF.findall(sentence)})
    out = _resolve(refs)
    assert out["_rc"] == 0 and out["ok"] is True and out["errors"] == [], out
    assert all(c["exists"] for c in out["citations"]), out


def test_every_reference_in_the_readme_resolves() -> None:
    refs = sorted(set(REF.findall(_text())))
    assert len(refs) > 250
    out = _resolve(refs)
    assert out["ok"] is True and out["errors"] == [], out["errors"]


def test_the_resolver_refuses_a_missing_name() -> None:
    """The check above is not vacuous: a reference to a name that does not exist fails."""
    out = _resolve(["scripts/lib/run.py:next_command", "scripts/lib/run.py:no_such_name"])
    assert out["_rc"] == 3 and out["ok"] is False, out
    assert out["errors"] == [{"kind": "citation", "target": "scripts/lib/run.py:no_such_name",
                              "reason": "symbol_not_found"}], out
