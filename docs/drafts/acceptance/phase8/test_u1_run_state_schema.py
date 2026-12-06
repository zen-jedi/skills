"""P8.U1: a run checkpoint that does not match its schema is refused cleanly. See docs/specs/phase-8.md.

Every reader is driven through the CLI (`run status`, `run resume`, `run drive`, `project build`); checkpoints are
planted from the host as `p6_helpers.rewrite_journal` does, but with raw bytes. The validator's own cases call
`lib.schema_check` in-process and compare it with `jsonschema` (a test-only dependency). Loopback networking only:
phase 6's fake OpenCode server and phase 5's stubbed host, no live server or model.
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import jsonschema
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase5"))

import p6_helpers as h  # noqa: E402
from p5_helpers import CONTROL  # noqa: E402

SCHEMA_PATH = h.LCB_ROOT / "schemas" / "run.schema.json"
README = h.LCB_ROOT / "scripts" / "lib" / "README.md"
VERIFY = [h.PY, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]
PASSWORD = "p8-secret-password"
IDENTITY = {"GIT_AUTHOR_NAME": "LCB", "GIT_AUTHOR_EMAIL": "lcb@localhost",
            "GIT_COMMITTER_NAME": "LCB", "GIT_COMMITTER_EMAIL": "lcb@localhost"}
SENTENCES = [
    "Every command that reads a run checkpoint (`run status`, `run resume`, `run drive` and a resumed "
    "`project build`) checks its `state.json` against `schemas/run.schema.json` with "
    "`[scripts/lib/schema_check.py:first_failure]` before anything else; a checkpoint that is not one strict JSON "
    "document in UTF-8, or does not match, is exit 3 `invalid_run_state` with the JSON pointer of the first failure "
    "in `details.pointer`, and nothing is written.",
    "`[scripts/lib/schema_check.py:check_schema]` refuses a schema that uses any keyword outside "
    "`[scripts/lib/schema_check.py:KEYWORDS]` and `[scripts/lib/schema_check.py:ANNOTATIONS]` before it looks at "
    "a checkpoint: at load time that is exit 1 `run_schema_unsupported`, and `validate` reports the same code.",
]


def _schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _git(repo: Path, *args: str, data: bytes | None = None, env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, check=True,
                          env={**h.clean_env(repo.parent / "home"), **(env or {})})
    return proc.stdout.decode().strip()


def _plant(repo: Path, data: bytes, *, name: str = "state.json") -> str:
    """Publish a journal commit whose tree holds `data` at `name`, with the current checkpoint's parents."""
    old = h.rev(repo, h.JOURNAL)
    assert old
    blob = _git(repo, "hash-object", "-w", "--stdin", data=data)
    tree = _git(repo, "mktree", data=f"100644 blob {blob}\t{name}\n".encode())
    parents = [arg for sha in _git(repo, "show", "-s", "--format=%P", old).split() for arg in ("-p", sha)]
    commit = _git(repo, "commit-tree", tree, *parents, "-m", "LCB run checkpoint", env=IDENTITY)
    _git(repo, "update-ref", h.JOURNAL, commit, old)
    return commit


def _state(repo: Path, sha: str | None = None) -> dict[str, Any]:
    return json.loads(h.git(repo, "show", f"{sha or h.rev(repo, h.JOURNAL)}:state.json").stdout)


def _mutate(repo: Path, change: Callable[[dict[str, Any]], Any]) -> str:
    state = _state(repo)
    replaced = change(state)
    return _plant(repo, json.dumps(state if replaced is None else replaced).encode())


def _checkpoints(repo: Path) -> list[str]:
    """Every journal commit reachable from the journal ref, oldest first."""
    shas = _git(repo, "rev-list", "--reverse", h.JOURNAL).split()
    return [sha for sha in shas if _git(repo, "ls-tree", "--name-only", sha).split() == ["state.json"]]


def _written(repo: Path) -> tuple[Any, ...]:
    """What a command could write: refs, HEAD, the work tree, `.lcb/` and the object store."""
    objects = repo / ".git" / "objects"
    lcb_dir = repo / ".lcb"
    return (
        _git(repo, "for-each-ref", "--format=%(refname) %(objectname)"),
        h.rev(repo, h.JOURNAL),
        _git(repo, "rev-parse", "HEAD"),
        _git(repo, "status", "--porcelain=v1", "--ignored", "--untracked-files=all"),
        sorted((p.relative_to(lcb_dir).as_posix(), p.read_bytes()) for p in lcb_dir.rglob("*") if p.is_file())
        if lcb_dir.is_dir() else None,
        sorted(p.relative_to(objects).as_posix() for p in objects.rglob("*") if p.is_file()),
    )


def _refused(rc: int, out: dict[str, Any], repo: Path, commit: str, pointer: str, keyword: str | None) -> str:
    """The refusal's fixed parts; returns the problem after the reason's fixed prefix."""
    assert rc == 3, out
    assert (out["ok"], out["code"], out["exit_code"]) == (False, "invalid_run_state", 3), out
    details = out["details"]
    assert set(details) == {"run_id", "journal_ref", "journal_commit", "pointer", "keyword", "reason", "next"}, out
    assert (details["run_id"], details["journal_ref"], details["journal_commit"]) == ("default", h.JOURNAL, commit)
    assert (details["pointer"], details["keyword"]) == (pointer, keyword), details
    prefix = f"run default's checkpoint {commit} does not match schemas/run.schema.json: "
    assert details["reason"].startswith(prefix), details
    assert details["next"] == (
        f"stop and ask a human to check how {h.JOURNAL} changed (`git show {commit}:state.json` shows it); restore "
        f"a checkpoint lcb wrote with `git update-ref {h.JOURNAL} <commit> {commit}`, then run the lcb command again"
    )
    assert out["error"] == f"{details['reason']}. lcb wrote nothing. Next: {details['next']}."
    assert h.rev(repo, h.JOURNAL) == commit, "the journal is unchanged"
    return details["reason"][len(prefix):]


# Two runs to edit, made once per worker and copied for each case.


@pytest.fixture(scope="module")
def bases(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """`build`: a manual two-wave build run with `first` integrated and `second` claimed (plan order: `second`,
    `first`). `review`: an OpenCode review run just started (no host contacted)."""
    build = tmp_path_factory.mktemp("build")
    repo = h.make_repo(build)
    plan = {"goal": "Deliver two verified waves", "mode": "build", "budget": 2,
            "tasks": [{"id": "second", "depends_on": ["first"], "verify": VERIFY}, {"id": "first", "verify": VERIFY}]}
    (build / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    assert h.lcb(repo, "run", "start", "--plan", str(build / "plan.json"))[0] == 0
    rc, out = h.lcb(repo, "run", "resume", "--worker", "alice")
    assert rc == 0 and out["event"] == "claimed", out
    token = out["run"]["claim"]["token"]
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    assert h.lcb(repo, "verify", "--", *VERIFY)[0] == 0
    rc, out = h.lcb(repo, "run", "resume", "--token", token)
    assert rc == 0 and out["event"] == "integrated", out
    rc, out = h.lcb(repo, "run", "resume", "--worker", "alice")
    assert rc == 0 and out["event"] == "claimed" and out["run"]["claim"]["task"] == "second", out

    review = tmp_path_factory.mktemp("review")
    repo = h.make_repo(review, with_policy=h.review_policy())
    rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(review / "review.json", "http://127.0.0.1:9")))
    assert rc == 0 and out["event"] == "started", out
    return {"build": build, "review": review}


def _copy(bases: dict[str, Path], name: str, tmp_path: Path) -> Path:
    shutil.copytree(bases[name], tmp_path / name, symlinks=True)
    repo = tmp_path / name / "repo"
    h.git(repo, "status", "--porcelain")  # refresh the copied index once, so later reads do not rewrite it
    return repo


# Real journals still read back.


def _replay(repo: Path, status: Callable[[], tuple[int, dict[str, Any]]]) -> list[str]:
    """Point the journal at each checkpoint lcb wrote, oldest first, and read it with `status`."""
    schema = _schema()
    final = h.rev(repo, h.JOURNAL)
    checkpoints = _checkpoints(repo)
    for sha in checkpoints:
        jsonschema.validate(_state(repo, sha), schema)
        _git(repo, "update-ref", h.JOURNAL, sha)
        rc, out = status()
        assert rc in (0, 4) and "code" not in out, (sha, out)
        assert h.rev(repo, h.JOURNAL) == sha, "status never writes"
    _git(repo, "update-ref", h.JOURNAL, final)
    return checkpoints


def test_every_checkpoint_of_a_manual_build_run_reads_back(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    plan = {"goal": "Deliver two verified waves", "mode": "build", "budget": 2,
            "tasks": [{"id": "second", "depends_on": ["first"], "verify": VERIFY}, {"id": "first", "verify": VERIFY}]}
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    assert h.lcb(repo, "run", "start", "--plan", str(tmp_path / "plan.json"))[0] == 0
    for name in ("value", "second.txt"):
        rc, out = h.lcb(repo, "run", "resume", "--worker", "alice")
        assert rc == 0 and out["event"] == "claimed", out
        token = out["run"]["claim"]["token"]
        assert h.lcb(repo, "run", "resume", "--worker", "alice")[1]["next"]["action"] == "commit"
        h.write(repo, name, "one")
        h.git(repo, "add", name)
        h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
        assert h.lcb(repo, "verify", "--", *VERIFY)[0] == 0
        rc, out = h.lcb(repo, "run", "resume", "--token", token)
        assert rc == 0 and out["event"] == "integrated", out
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 0 and out["status"] == "accepted", out
    checkpoints = _replay(repo, lambda: h.lcb(repo, "run", "status"))
    assert len(checkpoints) == 5, checkpoints  # started, claimed, integrated, claimed, integrated


def test_every_checkpoint_of_an_opencode_review_run_reads_back(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["pending"] = True
        repo = h.make_repo(tmp_path, with_policy=h.review_policy())
        rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0, out
        env = {"OPENCODE_SERVER_PASSWORD": PASSWORD}
        rc, out = h.drive(repo, "--wait-seconds", "2", env=env)
        assert rc == 4 and out["reason"] == "wait_timeout", out
        host.options["pending"] = False
        rc, out = h.drive(repo, env=env)
        assert rc == 0 and out["status"] == "accepted", out
    attempt = out["run"]["completed"]["only"]["attempts"][0]
    assert attempt["last_wait"] == "wait_timeout" and attempt["text"] == "73", attempt
    checkpoints = _replay(repo, lambda: h.lcb(repo, "run", "status"))
    assert len(checkpoints) >= 5, checkpoints


def _invoke(repo: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, Any]]:
    import lcb

    code = lcb.main(["--repo", str(repo), *args])
    return code, json.loads(capsys.readouterr().out)


def test_every_checkpoint_of_a_hosted_build_reads_back_and_a_resumed_build_refuses_an_edit(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 5's stubbed host (`test_u4_opencode.py::install_host`): two waves land through `project build`."""
    from lib import coordinator

    deliveries = [
        {"records.py": "import storage\n", "storage.py": CONTROL},
        {"storage.py": '"""Reject malformed batches and keep the first record."""\n' + CONTROL},
    ]
    deliveries[0]["storage.py"] = CONTROL.replace(
        "records.setdefault(row['id'], {k:row[k] for k in ('id','value')})",
        "records[row['id']] = {k:row[k] for k in ('id','value')}",
    )
    sessions: list[str] = []

    def receive(server: str, root: Path, attempt: dict[str, Any], deadline: float) -> tuple[str, dict[str, Any]]:
        sessions.append(attempt["session"])
        return "answered", {"text": json.dumps({"files": deliveries[len(sessions) - 1]}), "reply_id": "msg_answer"}

    monkeypatch.setattr(coordinator, "_receive", receive)
    (tmp_path / "home").mkdir()
    repo = tmp_path / "new"
    build = ["project", "build", "--server", "http://127.0.0.1:8080"]
    rc, final = _invoke(repo, capsys, *build)
    assert rc == 0 and final["status"] == "accepted", final
    repo = repo.resolve()
    assert "baseline_evidence" in final["run"] and "build_receipt" in final["run"]["completed"]["validate"]
    checkpoints = _replay(repo, lambda: _invoke(repo, capsys, "run", "status"))
    candidates = [sha for sha in checkpoints if (_state(repo, sha)["claim"] or {}).get("candidate")]
    assert candidates, "a checkpoint holds a verified candidate"

    commit = _mutate(repo, lambda s: s["completed"]["persist"]["build_receipt"].update(revision="zz"))
    before = _written(repo)
    rc, out = _invoke(repo, capsys, *build)
    problem = _refused(rc, out, repo, commit, "/completed/persist/build_receipt/revision", "pattern")
    assert problem == ("`/completed/persist/build_receipt/revision` does not match ^([0-9a-f]{40}|[0-9a-f]{64})$ "
                       "(pattern)")
    assert _written(repo) == before and len(sessions) == 2


# One edit per keyword: exit 3 `invalid_run_state` at the value the keyword was applied to.


def _task(state: dict[str, Any], index: int) -> dict[str, Any]:
    return state["plan"]["tasks"][index]


KEYWORD_CASES: list[tuple[str, str, Callable[[dict[str, Any]], Any], str, str]] = [
    ("type", "build", lambda s: s.update(remaining_budget="1"), "/remaining_budget", "type"),
    ("type, a list", "build", lambda s: s["completed"]["first"]["verification"].update(tests_executed="3"),
     "/completed/first/verification/tests_executed", "type"),
    ("type, the top level", "build", lambda s: [], "", "type"),
    ("const", "build", lambda s: s["completed"]["first"]["verification"].update(passed=False),
     "/completed/first/verification/passed", "const"),
    ("enum", "build", lambda s: s["plan"].update(mode="deploy"), "/plan/mode", "enum"),
    ("pattern", "build", lambda s: s.update(branch="main"), "/branch", "pattern"),
    ("$ref", "build", lambda s: s.update(run_id="-x"), "/run_id", "pattern"),
    ("minLength", "build", lambda s: s["plan"].update(goal=""), "/plan/goal", "minLength"),
    ("maxLength", "review", lambda s: s["plan"]["opencode"].update(packet_variant="v" * 65),
     "/plan/opencode/packet_variant", "maxLength"),
    ("minimum", "build", lambda s: s.update(remaining_budget=-1), "/remaining_budget", "minimum"),
    ("maximum", "review", lambda s: s["plan"]["opencode"].update(max_attempts=21), "/plan/opencode/max_attempts",
     "maximum"),
    ("minItems", "build", lambda s: _task(s, 1).update(verify=[]), "/plan/tasks/1/verify", "minItems"),
    ("uniqueItems", "build", lambda s: _task(s, 0).update(depends_on=["first", "first"]),
     "/plan/tasks/0/depends_on", "uniqueItems"),
    ("required", "build", lambda s: s["plan"].__delitem__("goal"), "/plan", "required"),
    ("required, the top level", "build", lambda s: s.__delitem__("stop_reason"), "", "required"),
    ("properties", "build", lambda s: s["claim"].update(worker=""), "/claim/worker", "minLength"),
    ("additionalProperties: false", "build", lambda s: s.update(owner="x"), "", "additionalProperties"),
    ("additionalProperties: a schema", "build", lambda s: s["completed"]["first"].update(commit="zz"),
     "/completed/first/commit", "pattern"),
    ("propertyNames", "build", lambda s: s["completed"].update({"bad id": s["completed"].pop("first")}),
     "/completed", "pattern"),
    ("items", "build", lambda s: _task(s, 1)["verify"].append(7), "/plan/tasks/1/verify/3", "type"),
    ("prefixItems", "build", lambda s: _task(s, 1)["verify"].__setitem__(0, ""), "/plan/tasks/1/verify/0",
     "minLength"),
    ("allOf, if, then", "review", lambda s: _task(s, 0).__delitem__("prompt"), "/plan/tasks/0", "required"),
    ("allOf, if, else, not", "build", lambda s: _task(s, 1).update(prompt="x"), "/plan/tasks/1", "not"),
    ("anyOf", "build", lambda s: s.update(base_sha=5), "/base_sha", "anyOf"),
    ("anyOf, one form takes the type", "build", lambda s: s.update(base_sha="abc"), "/base_sha", "pattern"),
]


@pytest.mark.parametrize(("base", "change", "pointer", "keyword"), [c[1:] for c in KEYWORD_CASES],
                         ids=[c[0] for c in KEYWORD_CASES])
def test_an_edit_against_each_keyword_is_refused_at_its_pointer(
        bases: dict[str, Path], tmp_path: Path, base: str, change: Callable[[dict[str, Any]], Any], pointer: str,
        keyword: str) -> None:
    repo = _copy(bases, base, tmp_path)
    commit = _mutate(repo, change)
    before = _written(repo)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    _refused(rc, out, repo, commit, pointer, keyword)
    assert _written(repo) == before


def test_the_whole_message_names_the_value_and_the_repair(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s["plan"].update(goal=""))
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    _refused(rc, out, repo, commit, "/plan/goal", "minLength")
    assert out["error"] == (
        f"run default's checkpoint {commit} does not match schemas/run.schema.json: `/plan/goal` is shorter than "
        f"the minimum length 1 (minLength). lcb wrote nothing. Next: stop and ask a human to check how {h.JOURNAL} "
        f"changed (`git show {commit}:state.json` shows it); restore a checkpoint lcb wrote with "
        f"`git update-ref {h.JOURNAL} <commit> {commit}`, then run the lcb command again."
    )


# Bytes that are not one strict JSON document.


def _duplicate(state: dict[str, Any]) -> bytes:
    return json.dumps(state)[:-1].encode() + b', "claim": null}'


def _not_utf8(state: dict[str, Any]) -> bytes:
    return json.dumps(state).encode().replace(b'"Deliver', b'"\xffDeliver')


DECODE_CASES: list[tuple[str, Callable[[dict[str, Any]], bytes], str]] = [
    ("a repeated member", _duplicate, 'state.json repeats the member name "claim"'),
    ("NaN", lambda s: json.dumps({**s, "remaining_budget": float("nan")}).encode(),
     "state.json holds NaN, which is not JSON"),
    ("Infinity", lambda s: json.dumps({**s, "remaining_budget": float("-inf")}).encode(),
     "state.json holds -Infinity, which is not JSON"),
    ("a lone surrogate", lambda s: json.dumps({**s, "stop_reason": "x\ud800"}).encode(),
     "state.json holds a lone surrogate (U+D800), so it is not UTF-8 text"),
    ("deep nesting", lambda s: b"[" * 200_000 + b"]" * 200_000, "state.json nests too deeply"),
]


@pytest.mark.parametrize(("build", "problem"), [c[1:] for c in DECODE_CASES], ids=[c[0] for c in DECODE_CASES])
def test_bytes_that_are_not_one_strict_json_document_are_refused(
        bases: dict[str, Path], tmp_path: Path, build: Callable[[dict[str, Any]], bytes], problem: str) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, build(_state(repo)))
    before = _written(repo)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == problem
    assert _written(repo) == before


def test_bytes_that_are_not_utf8_are_refused_at_their_offset(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    data = _not_utf8(_state(repo))
    offset = data.index(b"\xff")
    commit = _plant(repo, data)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == f"state.json is not UTF-8 text (byte {offset})"


@pytest.mark.parametrize("data", [b'{"schema_version": "1.0",', b"", b"{} {}", b"\xef\xbb\xbf{}"],
                         ids=["truncated", "empty", "two documents", "a byte order mark"])
def test_text_that_is_not_json_is_refused(bases: dict[str, Path], tmp_path: Path, data: bytes) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, data)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None).startswith("state.json is not one JSON document (")


def test_a_checkpoint_without_state_json_is_refused(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, json.dumps(_state(repo)).encode(), name="other.json")
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == "the commit has no state.json"


# Nothing is written, whichever command reads the checkpoint.


def test_no_reader_writes_anything_on_a_refusal(bases: dict[str, Path], tmp_path: Path) -> None:
    """The build run made idle with `remaining_budget: -1`: without the check, `run resume --worker` would claim
    `second` and save a budget of -2."""
    repo = _copy(bases, "build", tmp_path)
    token = _state(repo)["claim"]["token"]
    commit = _mutate(repo, lambda s: s.update(claim=None, remaining_budget=-1))
    before = _written(repo)
    answers = []
    for args in (["run", "status"], ["run", "resume"], ["run", "resume", "--worker", "bob"],
                 ["run", "resume", "--token", token], ["run", "drive", "--wait-seconds", "1"]):
        rc, out = h.lcb(repo, *args)
        out.pop("_stderr")
        _refused(rc, out, repo, commit, "/remaining_budget", "minimum")
        answers.append(out)
        assert _written(repo) == before, args
    assert all(answer == answers[0] for answer in answers)


# What does not change.


def test_another_schema_version_is_still_unsupported_run_version(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s.update(schema_version="2.0", owner="a newer lcb"))
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 3 and out["code"] == "unsupported_run_version", out
    assert out["error"] == "Unsupported run state version." and h.rev(repo, h.JOURNAL) == commit


def test_run_start_on_an_existing_run_is_still_run_exists(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s["plan"].update(goal=""))
    (tmp_path / "plan.json").write_text(json.dumps(h.PLAN), encoding="utf-8")
    rc, out = h.lcb(repo, "run", "start", "--plan", str(tmp_path / "plan.json"))
    assert rc == 3 and out["code"] == "run_exists", out
    assert h.rev(repo, h.JOURNAL) == commit


def test_a_rewrite_the_schema_allows_still_reads(bases: dict[str, Path], tmp_path: Path) -> None:
    """The schema is the contract: a value it allows reads back, even one lcb would not write."""
    repo = _copy(bases, "review", tmp_path)
    commit = _mutate(repo, lambda s: s.update(stop_reason="anything", remaining_budget=7))
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 0 and out["run"]["remaining_budget"] == 7, out
    assert h.rev(repo, h.JOURNAL) == commit


# The validator itself, in-process.


def _keywords(schema: Any) -> set[str]:
    found: set[str] = set()
    pending = [schema]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            found.add(key)
            if key in ("properties", "$defs"):
                pending.extend(value.values())
            elif key in ("anyOf", "allOf", "prefixItems"):
                pending.extend(value)
            elif isinstance(value, dict):
                pending.append(value)
    return found


def test_the_validator_implements_exactly_the_keywords_the_schema_uses() -> None:
    from lib import schema_check

    assert schema_check.ANNOTATIONS == {"$schema", "$id", "$defs", "$comment", "title", "description"}
    assert schema_check.KEYWORDS == {
        "type", "const", "enum", "pattern", "minLength", "maxLength", "minimum", "maximum", "minItems",
        "uniqueItems", "required", "properties", "additionalProperties", "propertyNames", "items", "prefixItems",
        "anyOf", "allOf", "not", "if", "then", "else", "$ref",
    }
    assert _keywords(_schema()) - schema_check.ANNOTATIONS == schema_check.KEYWORDS
    schema_check.check_schema(_schema())


UNSUPPORTED = [
    ("format", "date-time"), ("patternProperties", {"^x": {}}), ("unevaluatedProperties", False),
    ("dependentRequired", {"a": ["b"]}), ("exclusiveMinimum", 0), ("$dynamicRef", "#meta"), ("default", None),
    ("contains", {"type": "string"}), ("multipleOf", 2),
]


@pytest.mark.parametrize(("keyword", "value"), UNSUPPORTED, ids=[k for k, _ in UNSUPPORTED])
def test_a_schema_with_another_keyword_is_refused_before_any_checkpoint(keyword: str, value: Any) -> None:
    from lib import schema_check

    schema = _schema()
    schema["$defs"]["proof"]["properties"]["verification"]["properties"]["finished_at"][keyword] = value
    location = f"#/$defs/proof/properties/verification/properties/finished_at/{keyword}"
    idle = {**BUILD_STATE, "completed": {}}  # never reaches the keyword
    with pytest.raises(schema_check.SchemaError) as exc:
        schema_check.first_failure(idle, schema)
    assert exc.value.location == location
    with pytest.raises(schema_check.SchemaError):
        schema_check.check_schema(schema)


@pytest.mark.parametrize(("where", "change"), [
    ("#/$defs/task/properties/id/$ref", lambda s: s["$defs"]["task"]["properties"]["id"].update({"$ref": "#/$defs/x"})),
    ("#/$defs/id/pattern", lambda s: s["$defs"]["id"].update(pattern="(")),
    ("#/$defs/plan/properties/goal/minLength", lambda s: s["$defs"]["plan"]["properties"]["goal"].update(minLength="1")),
    ("#/$defs/oid/type", lambda s: s["$defs"]["oid"].update(type="text")),
    ("#", lambda s: s.update({"$schema": "http://json-schema.org/draft-07/schema#"})),
], ids=["unresolved $ref", "bad pattern", "string minLength", "unknown type", "another dialect"])
def test_a_keyword_value_the_validator_cannot_use_is_refused(where: str, change: Callable[[dict], Any]) -> None:
    from lib import schema_check

    schema = _schema()
    change(schema)
    with pytest.raises(schema_check.SchemaError) as exc:
        schema_check.check_schema(schema)
    assert exc.value.location == where


def test_validate_reports_an_unsupported_keyword(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    h.write(repo, "plugin.json", (h.LCB_ROOT / "plugin.json").read_text(encoding="utf-8"))
    h.write(repo, "schemas/run.schema.json", SCHEMA_PATH.read_text(encoding="utf-8"))
    rc, out = h.lcb(repo, "validate")
    assert rc == 0 and out["errors"] == [], out
    schema = _schema()
    schema["$defs"]["attempt"]["properties"]["tokens"]["format"] = "json"
    h.write(repo, "schemas/run.schema.json", json.dumps(schema, indent=2))
    rc, out = h.lcb(repo, "validate")
    assert rc == 3 and out["ok"] is False, out
    location = "#/$defs/attempt/properties/tokens/format"
    assert out["errors"] == [{
        "code": "run_schema_unsupported", "path": "schemas/run.schema.json", "location": location,
        "message": f"schemas/run.schema.json: {location} is the keyword 'format', which lcb's validator does not "
                   "implement",
    }], out["errors"]


def _lcb_copy(tmp_path: Path, schema: dict[str, Any] | None) -> Path:
    """lcb's `scripts/` and `schemas/` side by side, as in every bundle `pack` builds."""
    root = tmp_path / "lcb-copy"
    shutil.copytree(h.LCB_ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "schemas").mkdir()
    if schema is not None:
        (root / "schemas" / "run.schema.json").write_text(json.dumps(schema), encoding="utf-8")
    return root / "scripts" / "lcb.py"


@pytest.mark.parametrize("case", ["unchanged", "format", "missing"])
def test_lcb_reads_the_schema_next_to_its_scripts_and_refuses_one_it_cannot_use(
        bases: dict[str, Path], tmp_path: Path, case: str) -> None:
    repo = _copy(bases, "build", tmp_path)
    schema: dict[str, Any] | None = _schema()
    if case == "format":
        assert schema is not None
        schema["properties"]["branch"]["format"] = "uri-reference"
    elif case == "missing":
        schema = None
    script = _lcb_copy(tmp_path, schema)
    before = _written(repo)
    proc = subprocess.run([h.PY, str(script), "--repo", str(repo), "run", "status"], cwd=repo,
                          env=h.clean_env(repo.parent / "home"), capture_output=True, text=True, check=False)
    out = json.loads(proc.stdout)
    if case == "unchanged":
        assert proc.returncode == 0 and out["run"]["claim"]["task"] == "second", out
        return
    assert proc.returncode == 1 and out["code"] == "run_schema_unsupported", out
    assert str(script.parents[1] / "schemas" / "run.schema.json") in out["error"], out
    assert _written(repo) == before


BUILD_STATE: dict[str, Any] = {
    "schema_version": "1.0", "run_id": "default", "branch": "refs/heads/main",
    "base_sha": "a" * 40, "integrated_sha": "b" * 40,
    "plan": {"goal": "Deliver two verified waves", "mode": "build", "budget": 2, "tasks": [
        {"id": "second", "depends_on": ["first"], "verify": ["python3", "-m", "pytest"]},
        {"id": "first", "depends_on": [], "verify": ["python3", "-m", "pytest", "tests/test_app.py"]}]},
    "plan_version": "c" * 64, "policy_version": None, "remaining_budget": 0,
    "claim": {"task": "second", "worker": "alice", "token": "d" * 32, "prior_receipt": "e" * 64},
    "completed": {"first": {
        "commit": "b" * 40, "tree_hash": "f" * 40, "receipt_sha256": "e" * 64, "worker": "alice", "token": "1" * 32,
        "verification": {"cmd": ["python3", "-m", "pytest", "tests/test_app.py"], "passed": True,
                         "tests_executed": 3, "finished_at": "2026-12-06T00:00:00+00:00"}}},
    "stop_reason": None,
}
_ATTEMPTS = [
    {"status": "failed", "session": "ses_1", "message": "msg_1", "prompt": "p", "reason": "session_failed",
     "error": {"name": "UnknownError"}, "last_wait": "wait_timeout"},
    {"status": "answered", "session": "ses_2", "message": "msg_2", "prompt": "p", "text": "{}", "reply_id": "r",
     "tokens": {"input": 1, "output": 2}, "verification": {"passed": True}},
]
_RECEIPT = {"revision": "9" * 40, "public": {"tests": 3}, "observation": {"status": "accepted"}}
HOSTED_STATE: dict[str, Any] = {
    **BUILD_STATE,
    "plan": {"goal": "Build the records CLI", "mode": "build", "budget": 2,
             "opencode": {"server": "http://127.0.0.1:8080", "max_attempts": 3},
             "tasks": [{"id": "persist", "depends_on": [], "verify": ["python3", "-m", "unittest"], "prompt": "Do."},
                       {"id": "validate", "depends_on": ["persist"], "verify": ["python3"], "prompt": "Then."}]},
    "baseline_evidence": {"sha": "8" * 64, "public": {"tests": 0}, "first_failure": "persist_sorted",
                          "reason": "behavior_mismatch"},
    "claim": {"task": "validate", "worker": "opencode", "token": "2" * 32, "prior_receipt": None,
              "attempts": _ATTEMPTS, "candidate": _RECEIPT},
    "completed": {"persist": {**BUILD_STATE["completed"]["first"], "attempts": _ATTEMPTS, "build_receipt": _RECEIPT}},
    "stop_reason": "host_budget_exhausted",
}
REVIEW_STATE: dict[str, Any] = {
    **BUILD_STATE,
    "plan": {"goal": "Review", "mode": "review", "budget": 1,
             "opencode": {"server": "http://127.0.0.1:9", "max_attempts": 1, "packet_only": True,
                          "packet_variant": "v1"},
             "tasks": [{"id": "only", "depends_on": [], "verify": ["python3", "-c", "pass"], "prompt": "Reply 73."}]},
    "claim": {"task": "only", "worker": "opencode", "token": "3" * 32, "prior_receipt": None,
              "attempts": [{"status": "pending", "session": "s", "message": "m", "prompt": "p"}]},
    "completed": {},
}
REPLACEMENTS: list[Any] = [None, True, False, 0, -1, 21, 1.5, 2.0, "", " ", "x", "-x", "v" * 65, "0" * 40, "a" * 64,
                           [], [""], ["a", "a"], {}, {"x": 1}]


def _pointer(path: Any) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path)


def _nodes(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Any]]:
    yield path, value
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _nodes(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _nodes(item, (*path, index))


def _replace(state: dict[str, Any], path: tuple[Any, ...], new: Any) -> Any:
    if not path:
        return new
    doc = copy.deepcopy(state)
    node = doc
    for part in path[:-1]:
        node = node[part]
    if new is _DELETE:
        del node[path[-1]]
    else:
        node[path[-1]] = new
    return doc


_DELETE = object()


def _corpus() -> Iterator[Any]:
    for base in (BUILD_STATE, HOSTED_STATE, REVIEW_STATE):
        yield base
        for path, value in list(_nodes(base)):
            for new in REPLACEMENTS:
                yield _replace(base, path, new)
            if path and isinstance(path[-1], str):
                yield _replace(base, path, _DELETE)
            if isinstance(value, dict):
                yield _replace(base, path, {**value, "zz_extra": 1})
                if value:
                    yield _replace(base, path, {**value, "bad id": next(iter(value.values()))})
            if isinstance(value, list) and value:
                yield _replace(base, path, [*value, copy.deepcopy(value[-1])])
                yield _replace(base, path, [*value, 7])


def _all_errors(errors: list[Any]) -> Iterator[Any]:
    for error in errors:
        yield error
        yield from _all_errors(list(error.context or ()))


def test_the_validator_agrees_with_jsonschema_on_a_corpus() -> None:
    """Valid exactly when `jsonschema` finds no error; each failure is one `jsonschema` reports (at the top level
    or inside an `anyOf`), with the same instance location and keyword."""
    from lib import schema_check

    schema = _schema()
    validator = jsonschema.Draft202012Validator(schema)
    valid = invalid = 0
    for doc in _corpus():
        failure = schema_check.first_failure(doc, schema)
        errors = list(validator.iter_errors(doc))
        assert (failure is None) == (not errors), (doc, failure, [e.message for e in errors])
        if failure is None:
            valid += 1
            continue
        invalid += 1
        reported = {(_pointer(e.absolute_path), e.validator) for e in _all_errors(errors)}
        assert failure[:2] in reported, (failure, sorted(reported))
    for base in (BUILD_STATE, HOSTED_STATE, REVIEW_STATE):
        jsonschema.validate(base, schema)
    assert valid >= 500 and invalid >= 3000, (valid, invalid)


# The docs.


@pytest.mark.parametrize("sentence", SENTENCES, ids=["the check", "the keywords"])
def test_the_sentence_is_in_the_readme(sentence: str) -> None:
    assert sentence in README.read_text(encoding="utf-8")


def test_every_reference_in_the_sentences_resolves() -> None:
    refs = sorted({part.split("]")[0] for sentence in SENTENCES for part in sentence.split("[")[1:]})
    assert refs == ["scripts/lib/schema_check.py:ANNOTATIONS", "scripts/lib/schema_check.py:KEYWORDS",
                    "scripts/lib/schema_check.py:check_schema", "scripts/lib/schema_check.py:first_failure"]
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(h.LCB_ROOT), "ground", "--no-tsc", "--citations", *refs],
                          cwd=h.LCB_ROOT, env=h.clean_env(Path(h.LCB_ROOT) / ".no-home"), capture_output=True,
                          text=True, timeout=300, check=False)
    out = json.loads(proc.stdout)
    assert proc.returncode == 0 and out["ok"] is True and all(c["exists"] for c in out["citations"]), out
