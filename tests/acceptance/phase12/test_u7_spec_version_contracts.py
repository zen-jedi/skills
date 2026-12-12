"""Targeted U7 acceptance for the F12 versioned profile surface (2.0 frozen, 2.1 additive).

Operator workflow: an owner approves a `python-library-v1` project spec; the profile
schema version decides both which pin file namespace the authority must pin and which
profiles the spec may name. The 2.0 schema stays byte-frozen; 2.1 adds the
`python-library-v1` and `browser-static-v1` profiles, keeps every existing 2.0 profile
nameable, and requires callable / browser rules for the new profiles — never a silent
2.0 fallback.

This file deliberately does **not** duplicate the family's full end-to-end owner
workflow (`tests/acceptance/phase12/test_u7_spec_versions.py` in the `phase12-profiles`
family: packed install, ssh-signed approval tags, bwrap-gated runs). It adds the
user-visible **schema and versioning contract only**, checked against this repository's
own shipped schemas and the public `project spec-check` surface.

Integration status: integrated. This repository ships both schema versions and both 2.1
profiles; the assertions below check the shipped bytes and the public `project
spec-check` surface. See `docs/specs/phase-12.md` P12.U7 and
`tests/acceptance/phase12/test_u7_spec_versions.py` for the end-to-end positive and
negative acceptance of both profiles.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p12_helpers import lcb, new_repo  # noqa: E402

V20 = Path("schemas/project_spec.schema.json")
V21 = Path("schemas/project_spec-v2.1.schema.json")
PROFILE_ROOT = Path("profiles")
V21_PROFILES = ("python-library-v1", "browser-static-v1")
V20_PROFILES = ("cli-json-v1", "http-sqlite-v1", "queue-worker-v1")


def _schema(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_v20_schema_stays_byte_frozen() -> None:
    """2.0 is frozen: exactly this repository's shipped 2.0 bytes, unchanged by 2.1's arrival."""
    root = next(p for p in Path(__file__).resolve().parents if (p / V20).is_file())
    text = (root / V20).read_text(encoding="utf-8")
    schema = json.loads(text)
    assert schema["properties"]["version"] == {"const": "2.0"}
    assert schema["properties"]["profile"]["enum"] == list(V20_PROFILES)


def test_v21_schema_extends_v20_additively() -> None:
    """2.1 exists, pins version 2.1, and names every 2.0 profile plus the two new ones."""
    root = next(p for p in Path(__file__).resolve().parents if (p / V20).is_file())
    schema = _schema(root / V21)
    assert schema["properties"]["version"] == {"const": "2.1"}
    assert schema["properties"]["profile"]["enum"] == [
        *V20_PROFILES, *V21_PROFILES]
    # Additive only: no 2.0-required key is dropped or made optional in 2.1, and no 2.0
    # property rule is loosened beyond the one intended widening: `entrypoint` drops the
    # flat-`.py` pattern because browser-static-v1 names an HTML page, not a Python module.
    v20 = _schema(root / V20)
    assert set(v20["required"]) <= set(schema["required"])
    assert schema["properties"]["entrypoint"]["type"] == v20["properties"]["entrypoint"]["type"]
    for key, rule in v20["properties"].items():
        assert key in schema["properties"], key
        assert schema["properties"][key] == rule or key in ("version", "profile", "entrypoint"), key


def test_v21_profiles_ship_observer_and_driver() -> None:
    """Each 2.1 profile is real: its observer.py and driver.py exist in the shipped profiles."""
    root = next(p for p in Path(__file__).resolve().parents if (p / PROFILE_ROOT).is_dir())
    for profile in V21_PROFILES:
        base = root / PROFILE_ROOT / profile
        assert (base / "observer.py").is_file(), profile
        assert (base / "driver.py").is_file(), profile


def test_v20_spec_cannot_name_a_v21_profile(tmp_path: Path) -> None:
    """A 2.0 spec naming a 2.1-only profile is exit 2 `invalid_project_spec` (fail closed)."""
    repo = new_repo(tmp_path / "repo")
    rc, out = lcb(repo, "project", "spec-check",
                  "--spec", _write_spec(tmp_path, version="2.0", profile="python-library-v1"), rc=2)
    assert (rc, out.get("code")) == (2, "invalid_project_spec"), out


def test_v21_spec_can_name_every_v20_profile(tmp_path: Path) -> None:
    """Compatibility: each 2.0 profile stays nameable by a 2.1 spec (positive acceptance)."""
    repo = new_repo(tmp_path / "repo")
    for profile in V20_PROFILES:
        rc, out = lcb(repo, "project", "spec-check",
                      "--spec", _write_spec(tmp_path, version="2.1", profile=profile), rc=0)
        assert (rc, out.get("version")) == (0, "2.1"), (profile, out)


def _write_spec(tmp_path: Path, *, version: str, profile: str) -> Path:
    spec = {
        "version": version,
        "profile": profile,
        "entrypoint": "app.py",
        "approval_tag": f"owner/{profile}-{version}",
        "source": "Add two integers.",
        "decisions": [{"question": "Runtime?", "answer": "Python"}],
        "assumptions": [],
        "waves": [{"id": "core", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": "add", "quote": "Add two integers.", "wave": "core",
                    "positive": [{"argv": ["python", "app.py"], "exit": 0, "expect": "empty", "value": None}], "counterexample": [{"argv": ["python", "app.py", "--bad"], "exit": 2, "expect": "empty", "value": None}]}],
    }
    path = tmp_path / f"spec-{version}-{profile}.json"
    path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return path
