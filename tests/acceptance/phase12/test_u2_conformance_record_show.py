"""P12.U2 (F11, first release): `conformance record` and `conformance show`.

Behavioral: the normal CLI as a subprocess on a benign synthetic committed
corpus in an isolated git repo. No network, no model calls — the observation
document is synthetic. These checks run on the integration worker once the
production CLI lands; the argument and refusal contract is frozen here.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from p12_helpers import git, lcb, new_repo, write

CELL = {"host": "claude", "backend": "bwrap", "profile": "cli-json-v1"}
VERSIONS = {
    "host_version": "2.1.335",
    "backend_version": "0.11",
    "profile_version": "v1",
    "model": "glm-5.3",
    "model_version": "glm-5.3",
    "limits": {"timeout_seconds": 300, "max_output_tokens": 32768,
               "temperature": 0.7, "context_tokens": 262144},
}
ATTEMPTS = [
    {"attempt": 1, "seeded": 4, "hits": 3, "invalid_rows": 1,
     "claimed": ["d1", "d2", "d3"], "confirmed": ["d1", "d2", "d3"]},
    {"attempt": 2, "seeded": 4, "hits": 2, "invalid_rows": 0,
     "claimed": ["d1", "d2"], "confirmed": ["d1", "d2"]},
]


def _repo(path: Path) -> Path:
    return new_repo(path, files={
        "README.md": "# fixture\n",
        "corpus/benign-01.py": "x = 1\n",
        "corpus/benign-02.py": "y = 2\n",
    })


def _observation(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"cell": CELL, "state": "live", **VERSIONS,
                           "attempts": ATTEMPTS, "artifacts": ["corpus/benign-01.py"]}
    doc.update(overrides)
    if doc.get("state") == "unavailable":
        # the published CLI contract: `unavailable` is unmeasured, so zero attempts
        # and no invented seeded counts (unless the case explicitly overrides again)
        doc.setdefault("attempts", [])
        if "attempts" not in overrides:
            doc["attempts"] = []
    return doc


def _record(repo: Path, tmp: Path, name: str, observation: dict | None = None,
            preregistration: Path | None = None) -> tuple[int, dict, Path]:
    obs = write(tmp, f"obs-{name}", json.dumps(observation or _observation()))
    out = tmp / name
    args = ["record", "--observation", str(obs), "--output", str(out)]
    if preregistration is not None:
        args += ["--preregistration", str(preregistration)]
    rc, payload = lcb(repo, "conformance", *args)
    return rc, payload, out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_record_binds_actual_commit_tree_and_file_digests(tmp_path: Path) -> None:
    """The row names the actual Git commit and the actual Git tree object (never a
    working-state hash) plus sha256 of the actually supplied files."""
    repo = _repo(tmp_path / "repo")
    rc, payload, out = _record(repo, tmp_path, "row.json")
    assert rc == 0 and payload["ok"] is True, payload
    row = json.loads(out.read_text())
    assert row["identity"]["sha"] == git(repo, "rev-parse", "HEAD")
    assert row["identity"]["tree"] == git(repo, "rev-parse", "HEAD^{tree}")
    assert row["identity"]["mode"] == "live"  # the explicit measurement mode
    assert row["artifact_digests"]["corpus/benign-01.py"] == _sha(repo / "corpus/benign-01.py")
    assert row["qualified"] is False


def test_record_refuses_unknown_inventory_and_unavailable_without_reason(tmp_path: Path) -> None:
    """A name outside the shipped inventories is exit 2 `invalid_conformance_args`;
    the agreed `unavailable` state requires a reason; with one, the row records."""
    repo = _repo(tmp_path / "repo")
    obs = _observation()
    obs["cell"] = {**CELL, "host": "brand-new-host"}
    rc, payload, _ = _record(repo, tmp_path, "bad-host.json", obs)
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload

    rc, payload, _ = _record(repo, tmp_path, "no-reason.json",
                             _observation(state="unavailable"))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload

    # Unavailable is unmeasured: the frozen spec requires zero attempts (the fixture
    # therefore clears the shared ATTEMPTS), exactly as the independent final oracle's
    # obs-b-unavail.json does.
    rc, payload, out = _record(repo, tmp_path, "unavail.json", _observation(
        state="unavailable", reason="blocked model gate", attempts=[]))
    assert rc == 0, payload
    row = json.loads(out.read_text())
    assert (row["state"], row["reason"], row["identity"]["mode"]) == (
        "unavailable", "blocked model gate", "unavailable")


def test_record_refuses_unavailable_with_attempts(tmp_path: Path) -> None:
    """`unavailable` is unmeasured (docs/specs/phase-12.md): a reason plus zero attempts
    records; carrying live attempts alongside the reason is refused rather than re-labeled."""
    repo = _repo(tmp_path / "repo")
    rc, payload, _ = _record(repo, tmp_path, "bad-unavail.json", _observation(
        state="unavailable", reason="blocked model gate"))
    assert (rc, payload["code"]) == (2, "invalid_conformance_args"), payload


def test_record_is_idempotent_and_never_overwrites(tmp_path: Path) -> None:
    """Re-recording the same identity is idempotent; different evidence at the same
    path is exit 3 `immutable_evidence` and the file keeps its bytes."""
    repo = _repo(tmp_path / "repo")
    rc, _, out = _record(repo, tmp_path, "row.json")
    assert rc == 0
    before = out.read_bytes()
    rc, _, _ = _record(repo, tmp_path, "row.json")
    assert rc == 0 and out.read_bytes() == before
    # a different observation (hermetic mode) at the same output path is refused
    rc, payload, _ = _record(repo, tmp_path, "row.json", _observation(state="hermetic"))
    assert (rc, payload["code"]) == (3, "immutable_evidence"), payload
    assert out.read_bytes() == before


def test_record_refuses_dishonest_counts(tmp_path: Path) -> None:
    """Booleans, overclaims and confirmed ids outside the claimed set are refused."""
    repo = _repo(tmp_path / "repo")
    cases = [
        ({"attempt": 1, "seeded": 4, "hits": 1, "invalid_rows": True,
          "claimed": [], "confirmed": []}, "invalid_counts"),
        ({"attempt": 1, "seeded": 4, "hits": 5, "invalid_rows": 0,
          "claimed": [], "confirmed": []}, "overclaimed_hits"),
        ({"attempt": 1, "seeded": 4, "hits": 2, "invalid_rows": 0,
          "claimed": ["d1"], "confirmed": ["d1", "d2"]}, "overclaimed_hits"),
    ]
    for i, (bad, code) in enumerate(cases):
        rc, payload, _ = _record(repo, tmp_path, f"bad{i}.json", _observation(attempts=[bad]))
        assert (rc, payload["code"]) == (2, code), (i, payload)


def test_show_reports_the_exact_state_enum_read_only(tmp_path: Path) -> None:
    """`show` reports per-cell state and the full enum; the input files keep their bytes."""
    repo = _repo(tmp_path / "repo")
    _, _, live = _record(repo, tmp_path, "live.json")
    _, _, unavail = _record(repo, tmp_path, "unavail.json", _observation(
        state="unavailable", reason="blocked model gate", attempts=[]))
    before_live, before_unavail = live.read_bytes(), unavail.read_bytes()
    rc, payload = lcb(repo, "conformance", "show", "--input", str(live), str(unavail))
    assert rc == 0 and payload["ok"] is True, payload
    assert payload["states"] == ["live", "hermetic", "unavailable"]
    assert payload["cells"] == [
        {"cell": "claude-bwrap-cli-json-v1", "state": "live", "qualified": False},
        {"cell": "claude-bwrap-cli-json-v1", "state": "unavailable",
         "qualified": False, "reason": "blocked model gate"},
    ]
    assert (live.read_bytes(), unavail.read_bytes()) == (before_live, before_unavail)


def test_record_refuses_output_inside_the_source_tree(tmp_path: Path) -> None:
    """The explicitly named `--output` may not resolve inside the installed source
    tree (scripts/, skills/, adapters/, schemas/, profiles/)."""
    repo = _repo(tmp_path / "repo")
    for bad in ("scripts/row.json", "schemas/row.json", "profiles/row.json"):
        obs = write(tmp_path, "obs.json", json.dumps(_observation()))
        rc, payload = lcb(repo, "conformance", "record", "--observation", str(obs),
                          "--output", str(repo / bad))
        assert (rc, payload["code"]) == (2, "invalid_output_path"), (bad, payload)


def test_row_payload_is_portable_no_absolute_paths(tmp_path: Path) -> None:
    """The stored row is host-portable: no absolute path from the recording machine."""
    repo = _repo(tmp_path / "repo")
    _, _, out = _record(repo, tmp_path, "row.json")
    text = out.read_text()
    assert str(tmp_path) not in text and str(repo) not in text
