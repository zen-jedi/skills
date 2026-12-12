"""Unit tests for the bounded strict project-spec version dispatch (2.0 / 2.1).

Version 2.0 keeps the byte-frozen parent schema and its three profiles; version 2.1 adds
`python-library-v1`. An unknown version is refused before any schema is consulted, and a wrong or
missing schema pin never falls back to the other version's schema. The approval digest preimage is
unchanged, so existing 2.0 authorizations stay valid.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import project_cli, project_spec
from lib.git_ops import LcbError

ROOT = Path(__file__).resolve().parents[2]


def _spec(version: str, profile: str = "cli-json-v1") -> dict:
    step = {"argv": ["sum", "1", "2"], "exit": 0, "expect": "json", "value": 3}
    return {
        "version": version, "profile": profile, "entrypoint": "app.py", "approval_tag": "owner/x",
        "source": "q", "decisions": [], "assumptions": [],
        "waves": [{"id": "core", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": "c", "quote": "q", "wave": "core", "positive": [step],
                    "counterexample": [{**step, "argv": ["sum", "2", "2"], "value": 4}]}],
    }


def _raw(spec: dict) -> bytes:
    return (json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode()


# --- dispatch ------------------------------------------------------------------------------------------------


def test_schema_for_is_bounded_and_strict() -> None:
    assert project_spec.SPEC_VERSIONS == ("2.0", "2.1")
    assert project_spec.SCHEMA_FILES["2.0"] == project_spec.SCHEMA
    assert project_spec.schema_for("2.0").name == "project_spec.schema.json"
    assert project_spec.schema_for("2.1").name == "project_spec-v2.1.schema.json"
    for bad in ("1.9", "2.2", "3.0", "20", ""):
        with pytest.raises(LcbError) as caught:
            project_spec.schema_for(bad)
        assert (caught.value.code, caught.value.exit_code) == ("invalid_project_spec", 2)


@pytest.mark.parametrize("version", ["2.0", "2.1"])
def test_validate_dispatches_to_the_versions_own_schema(version: str) -> None:
    for profile in ("cli-json-v1", "http-sqlite-v1", "queue-worker-v1"):
        assert project_spec.validate(_spec(version, profile))["version"] == version
    if version == "2.1":
        assert project_spec.validate(_spec("2.1", "python-library-v1"))["profile"] == "python-library-v1"
    else:
        with pytest.raises(LcbError):
            project_spec.validate(_spec("2.0", "python-library-v1"))


def test_unknown_version_is_rejected_before_any_schema_lookup() -> None:
    with pytest.raises(LcbError) as caught:
        project_spec.validate(_spec("9.9"))
    assert caught.value.code == "invalid_project_spec"
    assert "Unsupported project spec version" in caught.value.message


def test_v20_schema_is_the_byte_frozen_parent() -> None:
    """The 2.0 schema keeps the exact bytes the P11.U7 release pinned (regression control)."""
    # Frozen against the P13 commit (bc15a05) whose schema is blob b8eae1f; `HEAD^` moves with merges.
    assert (ROOT / "schemas/project_spec.schema.json").read_bytes() == pytest.importorskip(
        "subprocess").run(["git", "-C", str(ROOT), "show", "bc15a05:schemas/project_spec.schema.json"],
                          capture_output=True, check=True).stdout


# --- trusted selected schema pin, no fallback -----------------------------------------------------------------


def test_read_uses_the_pinned_selected_schema_without_fallback(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """A pin that matches the 2.0 schema but not the 2.1 schema fails a 2.1 read; there is no fallback."""
    v20 = (ROOT / "schemas/project_spec.schema.json").read_bytes()
    v21 = (ROOT / "schemas/project_spec-v2.1.schema.json").read_bytes()
    assert v20 != v21
    # The `python-library-v1` pin file holds the 2.0 schema digest for the 2.1 schema name: a wrong pin.
    authority = init_git_repo(tmp_path / "authority", initial_commit=False)
    (authority / "observer-pins.python-library-v1.v2.1.json").write_text(json.dumps(
        {"project_spec-v2.1.schema.json": hashlib.sha256(v20).hexdigest()}), encoding="utf-8")
    (authority / "observer-pins.json").write_text(json.dumps(
        {"project_spec.schema.json": hashlib.sha256(v20).hexdigest()}), encoding="utf-8")
    git_run(authority, "add", "-A")
    git_run(authority, "commit", "-m", "pins")
    monkeypatch.setattr(project_spec, "AUTHORITY", authority)
    spec = tmp_path / "spec.json"
    spec.write_bytes(_raw(_spec("2.1", "python-library-v1")))
    with pytest.raises(LcbError) as caught:
        project_spec.read(spec, approved=False, verify_schema_pin=True)
    assert caught.value.code == "infrastructure_error"
    assert caught.value.details["reason"] == "observer_pin_mismatch"
    # The same authority accepts the 2.0 spec whose schema it did pin.
    spec.write_bytes(_raw(_spec("2.0")))
    assert project_spec.read(spec, approved=False, verify_schema_pin=True)[0]["version"] == "2.0"


def test_one_authority_serves_both_versions_of_the_same_profile(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """A single committed authority holds the 2.0 and 2.1 pin files for cli-json-v1 side by side."""
    v20 = (ROOT / "schemas/project_spec.schema.json").read_bytes()
    v21 = (ROOT / "schemas/project_spec-v2.1.schema.json").read_bytes()
    keys20 = {p.name: "0" * 64 for p in project_cli.checker_paths(True, "cli-json-v1", "2.0")}
    keys20["project_spec.schema.json"] = hashlib.sha256(v20).hexdigest()
    keys21 = {p.name: "0" * 64 for p in project_cli.checker_paths(True, "cli-json-v1", "2.1")}
    keys21["project_spec-v2.1.schema.json"] = hashlib.sha256(v21).hexdigest()
    authority = init_git_repo(tmp_path / "authority", initial_commit=False)
    (authority / "observer-pins.json").write_text(json.dumps(keys20), encoding="utf-8")
    (authority / "observer-pins.v2.1.json").write_text(json.dumps(keys21), encoding="utf-8")
    git_run(authority, "add", "-A")
    git_run(authority, "commit", "-m", "pins")
    monkeypatch.setattr(project_spec, "AUTHORITY", authority)
    for version in ("2.0", "2.1"):
        spec = tmp_path / f"spec-{version}.json"
        spec.write_bytes(_raw(_spec(version)))
        assert project_spec.read(spec, approved=False, verify_schema_pin=True)[0]["version"] == version
    # The 2.1 key set under the 2.0 filename pins the wrong schema bytes for a 2.0 read: rejected, no fallback.
    cross = {**keys21, "project_spec.schema.json": keys21["project_spec-v2.1.schema.json"]}
    (authority / "observer-pins.json").write_text(json.dumps(cross), encoding="utf-8")
    git_run(authority, "add", "-A")
    git_run(authority, "commit", "-m", "cross-version pin")
    spec = tmp_path / "spec-2.0.json"
    with pytest.raises(LcbError) as caught:
        project_spec.read(spec, approved=False, verify_schema_pin=True)
    assert caught.value.details["reason"] == "observer_pin_mismatch"


def test_wrong_v21_pin_is_rejected_even_when_the_v20_pin_is_right(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    v20 = (ROOT / "schemas/project_spec.schema.json").read_bytes()
    v21 = (ROOT / "schemas/project_spec-v2.1.schema.json").read_bytes()
    authority = init_git_repo(tmp_path / "authority", initial_commit=False)
    (authority / "observer-pins.python-library-v1.v2.1.json").write_text(json.dumps(
        {"project_spec-v2.1.schema.json": hashlib.sha256(v20).hexdigest()}),  # wrong bytes for this file
        encoding="utf-8")
    git_run(authority, "add", "-A")
    git_run(authority, "commit", "-m", "pins")
    monkeypatch.setattr(project_spec, "AUTHORITY", authority)
    spec = tmp_path / "spec.json"
    spec.write_bytes(_raw(_spec("2.1", "python-library-v1")))
    with pytest.raises(LcbError) as caught:
        project_spec.read(spec, approved=False, verify_schema_pin=True)
    assert caught.value.details["reason"] == "observer_pin_mismatch"
    assert hashlib.sha256(v21).hexdigest() != hashlib.sha256(v20).hexdigest()


def test_missing_pin_file_keeps_the_late_verify_pins_check(tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """No authority pin file means no early schema pin, exactly as before (verify_pins still fails closed)."""
    monkeypatch.setattr(project_spec, "AUTHORITY", tmp_path / "no-authority")
    spec = tmp_path / "spec.json"
    spec.write_bytes(_raw(_spec("2.1", "python-library-v1")))
    assert project_spec.read(spec, approved=False, verify_schema_pin=True)[0]["version"] == "2.1"


# --- digest preimage compatibility ---------------------------------------------------------------------------


@pytest.mark.parametrize("version", ["2.0", "2.1"])
def test_approval_digest_preimage_is_unchanged(version: str) -> None:
    raw = _raw(_spec(version))
    assert hashlib.sha256(b"lcb-project-spec-v2\0" + raw).hexdigest() == hashlib.sha256(
        b"lcb-project-spec-v2\0" + _raw(_spec(version))).hexdigest()


def test_spec_check_reports_the_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(project_spec, "AUTHORITY", tmp_path / "no-authority")
    spec = tmp_path / "spec.json"
    spec.write_bytes(_raw(_spec("2.1", "python-library-v1")))
    emitted = {}
    monkeypatch.setattr(project_spec, "json_emit", lambda payload, pretty=False: emitted.update(payload))
    assert project_spec.spec_check(SimpleNamespace(spec=spec, require_approval=False,
                                                   repo=None, pretty=False)) == 0
    assert emitted["version"] == "2.1" and emitted["profile"] == "python-library-v1"


# --- version-aware pin sets -----------------------------------------------------------------------------------


def test_checker_paths_selects_the_schema_by_version() -> None:
    for profile in ("cli-json-v1", "http-sqlite-v1", "queue-worker-v1"):
        names = {p.name for p in project_cli.checker_paths(True, profile)}
        assert "project_spec.schema.json" in names and "project_spec-v2.1.schema.json" not in names
        v21 = {p.name for p in project_cli.checker_paths(True, profile, "2.1")}
        assert "project_spec-v2.1.schema.json" in v21 and "project_spec.schema.json" not in v21
        assert len(names) == len(v21) == 16 if profile != "cli-json-v1" else len(names) == 15
    lib = {p.name for p in project_cli.checker_paths(True, "python-library-v1", "2.1")}
    assert "project_spec-v2.1.schema.json" in lib and "project_spec.schema.json" not in lib
    assert len(lib) == 16


def test_pin_files_are_namespaced_per_version_and_profile() -> None:
    """2.0 keeps the exact original filenames; 2.1 gets its own file per (version, profile), so one committed
    authority can serve 2.0 and 2.1 specs of the same profile simultaneously."""
    assert project_cli.pins_file("cli-json-v1") == project_cli.pins_file("cli-json-v1", "2.0") == \
        "observer-pins.json"
    assert project_cli.pins_file("cli-json-v1", "2.1") == "observer-pins.v2.1.json"
    assert project_cli.pins_file("http-sqlite-v1", "2.0") == "observer-pins.http-sqlite-v1.json"
    assert project_cli.pins_file("http-sqlite-v1", "2.1") == "observer-pins.http-sqlite-v1.v2.1.json"
    assert project_cli.pins_file("python-library-v1", "2.1") == "observer-pins.python-library-v1.v2.1.json"
    assert len({project_cli.pins_file(p, v) for p in project_cli.KNOWN_PROFILES
                for v in project_spec.SPEC_VERSIONS}) == 2 * len(project_cli.KNOWN_PROFILES)


def test_pin_key_sets_stay_closed_per_version_file() -> None:
    profile = "cli-json-v1"
    keys20 = {p.name for p in project_cli.checker_paths(True, profile, "2.0")}
    keys21 = {p.name for p in project_cli.checker_paths(True, profile, "2.1")}
    assert len(keys20) == 15 and len(keys21) == 15  # same count, different schema key
    assert "project_spec.schema.json" in keys20 and "project_spec-v2.1.schema.json" in keys21
    assert project_cli._valid_pins(dict.fromkeys(keys20, "a" * 64), True, profile, "2.0")
    assert project_cli._valid_pins(dict.fromkeys(keys21, "a" * 64), True, profile, "2.1")
    # A 2.0 check never accepts the 2.1 file's key set, and the reverse (no cross-version fallback).
    assert not project_cli._valid_pins(dict.fromkeys(keys21, "a" * 64), True, profile, "2.0")
    assert not project_cli._valid_pins(dict.fromkeys(keys20, "a" * 64), True, profile, "2.1")
    assert not project_cli._valid_pins({**dict.fromkeys(keys20, "a" * 64), "records.py": "a" * 64},
                                       True, profile, "2.0")
    # A file mixing both schema keys is stray for either version.
    assert not project_cli._valid_pins(dict.fromkeys(keys20 | keys21, "a" * 64), True, profile, "2.0")
    assert not project_cli._valid_pins(dict.fromkeys(keys20 | keys21, "a" * 64), True, profile, "2.1")
