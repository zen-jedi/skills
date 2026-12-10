"""Unit tests for the P11.U7 service profiles: per-profile pin sets, generated files and the two drivers.

The drivers run on the host here (no Bubblewrap), so their protocol is checked without a namespace; the
acceptance file covers the pinned, namespaced path end to end.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from lib import project_cli, project_seed, project_spec

ROOT = Path(__file__).resolve().parents[2]
HTTP_DRIVER = ROOT / "profiles/http-sqlite-v1/driver.py"
QUEUE_DRIVER = ROOT / "profiles/queue-worker-v1/driver.py"
SERVICE_PROFILES = ("http-sqlite-v1", "queue-worker-v1")
APPROVAL = {"tag": "owner/x", "id": "0" * 64, "signer_fingerprint": "SHA256:fixture"}


def _spec(profile: str) -> dict:
    step = {"argv": ["cli", "query"], "exit": 0, "expect": "json", "value": {"total": 0}}
    return {
        "version": "2.0", "profile": profile, "entrypoint": "app.py", "approval_tag": "owner/x", "source": "q",
        "decisions": [], "assumptions": [], "waves": [{"id": "core", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": "c", "quote": "q", "wave": "core", "positive": [step], "counterexample": [step]}],
    }


def _drive(driver: Path, entry: Path, *argv: str, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([sys.executable, "-I", "-S", "-B", str(driver), str(entry), *argv], cwd=cwd,
                          capture_output=True, timeout=60, check=False)


# --- pin sets -------------------------------------------------------------------------------------------------


def test_cli_profile_keeps_its_pin_file_and_paths() -> None:
    assert project_cli.pins_file() == project_cli.pins_file("cli-json-v1") == "observer-pins.json"
    assert project_cli.checker_paths(True) == project_cli.checker_paths(True, "cli-json-v1")
    assert project_cli.OBSERVER in project_cli.checker_paths(False)
    assert len(project_cli.checker_paths(True)) == 15 and len(project_cli.checker_paths(False)) == 14


@pytest.mark.parametrize("profile", SERVICE_PROFILES)
def test_service_profile_pins_its_own_observer_and_driver(profile: str) -> None:
    assert project_cli.pins_file(profile) == f"observer-pins.{profile}.json"
    paths = project_cli.checker_paths(True, profile)
    base = project_spec.INSTALL / "profiles" / profile
    assert base / "observer.py" in paths and base / "driver.py" in paths
    assert project_cli.OBSERVER not in paths
    assert len(paths) == 16 and len(project_cli.checker_paths(False, profile)) == 15


def test_unknown_profile_raises() -> None:
    with pytest.raises(ValueError, match="unknown_profile"):
        project_cli.checker_paths(False, "grpc-v1")


@pytest.mark.parametrize("profile", SERVICE_PROFILES)
def test_service_pin_key_set_is_closed(profile: str) -> None:
    keys = {p.name for p in project_cli.checker_paths(True, profile)}
    cli_keys = {p.name for p in project_cli.checker_paths(True)}
    assert project_cli._valid_pins(dict.fromkeys(keys, "a" * 64), True, profile)
    assert not project_cli._valid_pins(dict.fromkeys(cli_keys, "a" * 64), True, profile)
    assert not project_cli._valid_pins({**dict.fromkeys(keys, "a" * 64), "records.py": "a" * 64}, True, profile)
    assert not project_cli._valid_pins({**dict.fromkeys(keys, "a" * 64), "driver.py": "A" * 64}, True, profile)


def test_checker_digests_hands_back_the_hashed_bytes() -> None:
    contents: dict[str, bytes] = {}
    digests, source, missing = project_cli.checker_digests(False, "http-sqlite-v1", contents)
    assert missing == [] and set(contents) == set(digests)
    assert contents["driver.py"] == HTTP_DRIVER.read_bytes()
    assert source == (ROOT / "profiles/http-sqlite-v1/observer.py").read_bytes()


# --- generated files ------------------------------------------------------------------------------------------


def test_cli_profile_generates_no_driver_copy() -> None:
    outputs = project_seed.files(_spec("cli-json-v1"), APPROVAL)
    assert project_seed.DRIVER_COPY not in outputs
    assert json.loads(outputs[".lcb-policy.json"])["protected_paths"] == ["project/contract.json"]
    assert "lcb_profile_driver" not in outputs["tests/test_wave_core.py"]


@pytest.mark.parametrize("profile", SERVICE_PROFILES)
def test_service_profile_vendors_its_driver_as_protected(profile: str) -> None:
    outputs = project_seed.files(_spec(profile), APPROVAL)
    driver = project_spec.INSTALL / "profiles" / profile / "driver.py"
    assert outputs[project_seed.DRIVER_COPY].encode() == driver.read_bytes()
    policy = json.loads(outputs[".lcb-policy.json"])
    assert policy["protected_paths"] == ["project/contract.json", project_seed.DRIVER_COPY]
    assert policy["locked_tests"] == ["tests/test_wave_core.py"]
    assert "lcb_profile_driver.py" in outputs["tests/test_wave_core.py"]


# --- http-sqlite-v1 driver ------------------------------------------------------------------------------------

SERVICE = '''import json, sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = json.dumps({"ok": True}).encode() if self.path == "/health" else b"plain"
        self.send_response(200 if self.path == "/health" else 418)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


conn = sqlite3.connect("app.sqlite3")
conn.execute("CREATE TABLE IF NOT EXISTS t (x)")
conn.execute("PRAGMA user_version = 3")
conn.commit()
HTTPServer(("127.0.0.1", int(sys.argv[2])), H).serve_forever()
'''


def test_http_driver_exchanges_once_and_reports_schema(tmp_path: Path) -> None:
    entry = tmp_path / "src/service.py"
    entry.parent.mkdir()
    entry.write_text(SERVICE, encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    assert json.loads(_drive(HTTP_DRIVER, entry, "schema", cwd=state).stdout) == {"database": "missing"}
    out = _drive(HTTP_DRIVER, entry, "request", "GET", "/health", cwd=state)
    assert (out.returncode, json.loads(out.stdout)) == (0, {"status": 200, "body": {"ok": True}})
    out = _drive(HTTP_DRIVER, entry, "request", "GET", "/teapot", cwd=state)
    assert json.loads(out.stdout)["status"] == 418
    assert set(json.loads(out.stdout)["body"]) == {"non_json_sha256"}
    out = _drive(HTTP_DRIVER, entry, "schema", cwd=state)
    assert json.loads(out.stdout) == {"tables": ["t"], "user_version": 3}


def test_http_driver_reports_an_exited_service_as_not_ready(tmp_path: Path) -> None:
    entry = tmp_path / "service.py"
    entry.write_text("raise SystemExit(0)\n", encoding="utf-8")
    out = _drive(HTTP_DRIVER, entry, "request", "GET", "/health", cwd=tmp_path)
    assert (out.returncode, json.loads(out.stdout)) == (0, {"ready": False, "reason": "exited"})


def test_http_driver_rejects_bad_usage(tmp_path: Path) -> None:
    assert _drive(HTTP_DRIVER, tmp_path / "service.py", "request", "GET", cwd=tmp_path).returncode == 2


# --- queue-worker-v1 driver -----------------------------------------------------------------------------------

WORKER = '''import json, sys
if sys.argv[1:] == ["work"]:
    msg = json.loads(sys.stdin.readline())
    print(json.dumps({"ack": msg["id"] + ACK_SUFFIX}), flush=True)
    assert json.loads(sys.stdin.readline()) == {"confirmed": msg["id"]}
elif sys.argv[1:] == ["query"]:
    print(json.dumps({"total": 0}))
    sys.exit(7)
'''


def _worker(tmp_path: Path, suffix: str = "") -> Path:
    entry = tmp_path / "worker.py"
    entry.write_text(f"ACK_SUFFIX = {suffix!r}\n" + WORKER, encoding="utf-8")
    return entry


@pytest.mark.parametrize(
    ("kind", "suffix", "expected"),
    [
        ("deliver", "", {"acked": True, "exit": 0}),
        ("crash-on-ack", "", {"acked": True, "crashed": True}),
        ("deliver", "-other", {"acked": False, "reason": "wrong_ack"}),
    ],
)
def test_queue_driver_delivers_and_checks_the_ack(tmp_path: Path, kind: str, suffix: str, expected: dict) -> None:
    out = _drive(QUEUE_DRIVER, _worker(tmp_path, suffix), kind, "m1", '{"n": 1}', cwd=tmp_path)
    assert (out.returncode, json.loads(out.stdout)) == (0, expected)


def test_queue_driver_reports_a_worker_that_never_acks(tmp_path: Path) -> None:
    entry = tmp_path / "worker.py"
    entry.write_text("import sys\nsys.stdin.readline()\n", encoding="utf-8")
    out = _drive(QUEUE_DRIVER, entry, "deliver", "m1", "{}", cwd=tmp_path)
    assert json.loads(out.stdout) == {"acked": False, "reason": "no_ack"}


def test_queue_driver_cli_relays_exit_and_stdout(tmp_path: Path) -> None:
    out = _drive(QUEUE_DRIVER, _worker(tmp_path), "cli", "query", cwd=tmp_path)
    assert (out.returncode, json.loads(out.stdout)) == (7, {"total": 0})


def test_queue_driver_rejects_a_non_json_payload(tmp_path: Path) -> None:
    out = _drive(QUEUE_DRIVER, _worker(tmp_path), "deliver", "m1", "not json", cwd=tmp_path)
    assert out.returncode == 2 and out.stdout == b""
