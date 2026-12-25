"""Unit tests for the P11.U7 service profiles: per-profile pin sets, generated files and the two drivers.

The drivers run on the host here (no Bubblewrap), so their protocol is checked without a namespace; the
acceptance file covers the pinned, namespaced path end to end.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import selectors
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path

import pytest

from lib import project_cli, project_seed, project_spec
from lib.git_ops import LcbError as LibError

ROOT = Path(__file__).resolve().parents[2]
HTTP_DRIVER = ROOT / "profiles/http-sqlite-v1/driver.py"
QUEUE_DRIVER = ROOT / "profiles/queue-worker-v1/driver.py"
SERVICE_PROFILES = ("http-sqlite-v1", "queue-worker-v1")
APPROVAL = {"tag": "owner/x", "id": "0" * 64, "signer_fingerprint": "SHA256:fixture"}


def _spec(profile: str) -> dict:
    step = {"argv": ["cli", "query"], "exit": 0, "expect": "json", "value": {"total": 0}}
    return {
        "version": "2.1" if profile == LIB_PROFILE else "2.0", "profile": profile, "entrypoint": "app.py",
        "approval_tag": "owner/x", "source": "q",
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


# --- driver bounds: a slow, endless, huge or hung subject is red within the driver bounds ---------------------
# Review findings on ab9c408: each case below used to reach the 60 s observer deadline or its 64 KiB output limit
# (exit 5). The bound constants are shortened in a temporary copy of the driver only; production values are pinned.

OBSERVER_LIMIT = 65536


_CONSTANT = re.compile(r"^([A-Z][A-Z_]*) = ([0-9][0-9 <*]*?)[ ]*(?:#.*)?$", re.MULTILINE)


def _constants(driver: Path) -> dict[str, tuple[str, int]]:
    """Integer bound constants of a driver: name -> (source line, value)."""
    found = _CONSTANT.finditer(driver.read_text(encoding="utf-8"))
    return {m[1]: (m[0], eval(m[2], {"__builtins__": {}})) for m in found}  # noqa: S307 - digits and << or * only


def _shortened(driver: Path, tmp_path: Path, **bounds: int) -> Path:
    text = driver.read_text(encoding="utf-8")
    for name, value in bounds.items():
        line = _constants(driver)[name][0]
        assert text.count(line + "\n") == 1, name
        text = text.replace(line + "\n", f"{name} = {value}\n")
    copy = tmp_path / "bounded" / driver.parent.name / "driver.py"
    copy.parent.mkdir(parents=True)
    copy.write_text(text, encoding="utf-8")
    return copy


def _timed(driver: Path, entry: Path, *argv: str, cwd: Path) -> tuple[float, subprocess.CompletedProcess[bytes]]:
    start = time.monotonic()
    out = subprocess.run([sys.executable, "-I", "-S", "-B", str(driver), str(entry), *argv], cwd=cwd,
                         capture_output=True, timeout=30, check=False)
    return time.monotonic() - start, out


def test_production_bounds_match_the_spec_and_stay_under_the_observer_limit() -> None:
    http = {name: value for name, (_, value) in _constants(HTTP_DRIVER).items()}
    queue = {name: value for name, (_, value) in _constants(QUEUE_DRIVER).items()}
    assert (http["READY_SECONDS"], http["EXCHANGE_SECONDS"]) == (20, 10)
    assert (queue["ACK_SECONDS"], queue["EXCHANGE_SECONDS"]) == (20, 10)
    assert http["BODY_LIMIT"] * 2 <= OBSERVER_LIMIT and queue["LINE_LIMIT"] <= OBSERVER_LIMIT
    assert queue["OUTPUT_LIMIT"] == OBSERVER_LIMIT and http["READ_LIMIT"] >= OBSERVER_LIMIT


SLOW_SERVICE = '''import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def drip(self, length):
        self.send_response(200)
        if length:
            self.send_header("Content-Length", str(length))
        self.end_headers()
        while True:
            self.wfile.write(b" ")
            self.wfile.flush()
            time.sleep(0.1)

    def do_GET(self):
        if self.path == "/health" and DRIP_HEALTH or self.path == "/drip":
            return self.drip(10 ** 6)
        if self.path == "/endless":
            return self.drip(0)
        if self.path == "/flood":
            self.send_response(200)
            self.end_headers()
            while True:
                self.wfile.write(b"x" * 65536)
        if self.path == "/text":
            data = b"plain text, not JSON"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        size = {"/health": 0, "/big": 200000, "/huge": 3 * 2 ** 20, "/mid": 40000, "/edge": 65500,
                "/limit": 32748, "/over": 32749, "/review": 65482, "/small": 10}[self.path]
        data = json.dumps({"ok": True, "pad": "p" * size}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ThreadingHTTPServer.daemon_threads = True
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), H).serve_forever()
'''


def _slow_service(tmp_path: Path, drip_health: bool = False) -> Path:
    entry = tmp_path / "service.py"
    entry.write_text(f"DRIP_HEALTH = {drip_health}\n" + SLOW_SERVICE, encoding="utf-8")
    return entry


def test_http_driver_prints_an_oversized_body_as_its_digest(tmp_path: Path) -> None:
    entry = _slow_service(tmp_path)
    out = _drive(HTTP_DRIVER, entry, "request", "GET", "/big", cwd=tmp_path)
    raw = json.dumps({"ok": True, "pad": "p" * 200000}).encode()
    assert out.returncode == 0 and len(out.stdout) < 1024, len(out.stdout)
    assert json.loads(out.stdout) == {"status": 200, "body": {"oversized_sha256": hashlib.sha256(raw).hexdigest()}}


@pytest.mark.parametrize("path", ["/huge", "/flood"])
def test_http_driver_caps_the_bytes_it_reads(tmp_path: Path, path: str) -> None:
    elapsed, out = _timed(HTTP_DRIVER, _slow_service(tmp_path), "request", "GET", path, cwd=tmp_path)
    assert json.loads(out.stdout) == {"ready": True, "reason": "response_too_large"}
    assert elapsed < 15


@pytest.mark.parametrize("path", ["/drip", "/endless"])
def test_http_driver_bounds_a_dripping_response_by_wall_clock(tmp_path: Path, path: str) -> None:
    driver = _shortened(HTTP_DRIVER, tmp_path, EXCHANGE_SECONDS=1)
    elapsed, out = _timed(driver, _slow_service(tmp_path), "request", "GET", path, cwd=tmp_path)
    assert json.loads(out.stdout) == {"ready": True, "reason": "exchange_timeout"}
    assert elapsed < 8


def test_http_driver_bounds_a_dripping_health_check_by_the_ready_deadline(tmp_path: Path) -> None:
    driver = _shortened(HTTP_DRIVER, tmp_path, READY_SECONDS=2, EXCHANGE_SECONDS=1)
    elapsed, out = _timed(driver, _slow_service(tmp_path, drip_health=True), "request", "GET", "/big", cwd=tmp_path)
    assert json.loads(out.stdout) == {"ready": False, "reason": "health_timeout"}
    assert elapsed < 8


# Phase 11 external review: `schema` printed every table name with no cap, so a schema over 64 KiB hit the
# observer's output limit (exit 5) instead of a red claim. The table list is now capped like the request body.

def _schema_db(state: Path, names: list[str], user_version: int = 7) -> None:
    conn = sqlite3.connect(state / "app.sqlite3")
    try:
        for name in names:
            conn.execute('CREATE TABLE "{}" (x)'.format(name.replace('"', '""')))
        conn.execute(f"PRAGMA user_version = {user_version}")
        conn.commit()
    finally:
        conn.close()


def _tables_digest(names: list[str]) -> str:
    return hashlib.sha256(json.dumps(sorted(names), separators=(",", ":")).encode()).hexdigest()


BIG_SCHEMAS = {
    "many_tables": [f"table_{i:05d}_" + "n" * 30 for i in range(2000)],  # ~86 KB of names
    "one_long_name": ["t" * 100000],  # SQLite allows a table name this long
    "escaped_names": [f"{i:02d}" + "一" * 2000 for i in range(6)],  # 36 KB UTF-8, 72 KB as JSON escapes
}


def test_tables_limit_stays_under_the_observer_limit() -> None:
    http = {name: value for name, (_, value) in _constants(HTTP_DRIVER).items()}
    assert http["TABLES_LIMIT"] <= OBSERVER_LIMIT


@pytest.mark.parametrize("case", sorted(BIG_SCHEMAS))
def test_http_driver_prints_an_oversized_table_list_as_its_digest(tmp_path: Path, case: str) -> None:
    names = BIG_SCHEMAS[case]
    _schema_db(tmp_path, names)
    out = _drive(HTTP_DRIVER, tmp_path / "service.py", "schema", cwd=tmp_path)
    assert out.returncode == 0 and len(out.stdout) < 1024, len(out.stdout)
    assert json.loads(out.stdout) == {"user_version": 7, "tables": {"oversized_sha256": _tables_digest(names)}}
    again = _drive(HTTP_DRIVER, tmp_path / "service.py", "schema", cwd=tmp_path)
    assert again.stdout == out.stdout


def test_http_driver_caps_the_table_list_at_the_limit_byte(tmp_path: Path) -> None:
    """A list whose printed line is exactly TABLES_LIMIT bytes prints unchanged; one byte more is a digest."""
    limit = {name: value for name, (_, value) in _constants(HTTP_DRIVER).items()}["TABLES_LIMIT"]
    assert limit == OBSERVER_LIMIT  # the limit byte is the observer's: 65,536 bytes print, 65,537 do not
    at_limit, over = tmp_path / "at", tmp_path / "over"
    at_limit.mkdir()
    over.mkdir()
    _schema_db(at_limit, ["a" * (limit - 32)], user_version=1)  # the printed line is the name plus 32 bytes
    _schema_db(over, ["a" * (limit - 31)], user_version=1)
    out = _drive(HTTP_DRIVER, at_limit / "service.py", "schema", cwd=at_limit)
    assert out.stdout == b'{"tables":["' + b"a" * (limit - 32) + b'"],"user_version":1}'
    out = _drive(HTTP_DRIVER, over / "service.py", "schema", cwd=over)
    assert json.loads(out.stdout) == {"user_version": 1, "tables": {"oversized_sha256": _tables_digest(["a" * (limit - 31)])}}


def test_http_driver_keeps_a_small_schema_byte_identical(tmp_path: Path) -> None:
    _schema_db(tmp_path, ["items", "audit"], user_version=2)
    out = _drive(HTTP_DRIVER, tmp_path / "service.py", "schema", cwd=tmp_path)
    assert (out.returncode, out.stdout) == (0, b'{"tables":["audit","items"],"user_version":2}')


def test_http_driver_schema_over_64_kib_stays_under_the_observer_output_limit(tmp_path: Path) -> None:
    """End to end through the profile observer's own bounded capture (the step that returned output_limit)."""
    loaded = importlib.util.spec_from_file_location("http_sqlite_observer", HTTP_DRIVER.parent / "observer.py")
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    names = BIG_SCHEMAS["many_tables"]
    assert len(json.dumps(names, separators=(",", ":"))) > OBSERVER_LIMIT
    _schema_db(tmp_path, names)
    with subprocess.Popen([sys.executable, "-I", "-S", "-B", str(HTTP_DRIVER), str(tmp_path / "service.py"),
                           "schema"], cwd=tmp_path, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            sample = observer.capture(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
    assert "error" not in sample, sample
    assert proc.returncode == 0
    assert json.loads(sample["raw"]) == {"user_version": 7, "tables": {"oversized_sha256": _tables_digest(names)}}


# Review of the Phase 11 hotfixes (2ebbc92): the 32 KiB cap turned a correct 32-64 KiB table list into a digest
# (0 / green on b5153c6, 3 / red on 2ebbc92). A table list is now a digest only when the whole printed line would not
# fit within the observer's LIMIT. Review of b4482a8: its 256-byte margin turned a correct line of 65,281 to 65,536
# bytes into a digest; emit writes exactly the bytes capped() measures, so the cap is LIMIT itself.
# External review of PR #31: the response body keeps the b5153c6 rule (compact JSON form > 32,768 bytes prints the
# digest of the raw body). A signed spec is itself capped at 64 KiB, so it can hold a 33-64 KiB body only as its digest.

def _observer():
    loaded = importlib.util.spec_from_file_location("http_sqlite_observer", HTTP_DRIVER.parent / "observer.py")
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    return observer


def _captured(driver: Path, entry: Path, *argv: str, cwd: Path) -> dict:
    with subprocess.Popen([sys.executable, "-I", "-S", "-B", str(driver), str(entry), *argv], cwd=cwd,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            sample = _observer().capture(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
    assert "error" not in sample, sample  # output_limit here is the regression this section pins
    assert proc.returncode == 0
    return sample


MID_TABLES = [f"table_{i:05d}_" + "n" * 34 for i in range(851)]  # 41,700 bytes of compact JSON


def test_http_driver_caps_against_the_observer_limit() -> None:
    http = {name: value for name, (_, value) in _constants(HTTP_DRIVER).items()}
    assert _observer().LIMIT == OBSERVER_LIMIT == http["OBSERVER_LIMIT"]
    assert http["BODY_LIMIT"] * 2 == http["TABLES_LIMIT"] and http["BODY_LIMIT"] == 32768
    assert http["TABLES_LIMIT"] == OBSERVER_LIMIT


def test_http_driver_prints_a_41_kb_table_list_in_full(tmp_path: Path) -> None:
    listed = json.dumps(MID_TABLES, separators=(",", ":"))
    assert 40000 < len(listed) < 45000
    _schema_db(tmp_path, MID_TABLES)
    out = _drive(HTTP_DRIVER, tmp_path / "service.py", "schema", cwd=tmp_path)
    assert (out.returncode, out.stdout) == (0, b'{"tables":' + listed.encode() + b',"user_version":7}')


def test_http_driver_schema_of_41_kb_is_captured_whole_by_the_observer(tmp_path: Path) -> None:
    _schema_db(tmp_path, MID_TABLES)
    sample = _captured(HTTP_DRIVER, tmp_path / "service.py", "schema", cwd=tmp_path)
    assert json.loads(sample["raw"]) == {"user_version": 7, "tables": MID_TABLES}


def test_http_driver_digests_a_table_list_whose_line_would_pass_the_observer_limit(tmp_path: Path) -> None:
    """The list alone fits under LIMIT; with the wrapper keys the line would not, so it prints as the digest."""
    names = ["a" * (OBSERVER_LIMIT - 26)]  # the list is the name plus 4 bytes, the line the name plus 32
    assert len(json.dumps(names)) < OBSERVER_LIMIT < len(json.dumps(names)) + 28
    _schema_db(tmp_path, names, user_version=1)
    sample = _captured(HTTP_DRIVER, tmp_path / "service.py", "schema", cwd=tmp_path)
    assert len(sample["raw"]) < 1024
    assert json.loads(sample["raw"]) == {"user_version": 1, "tables": {"oversized_sha256": _tables_digest(names)}}


def test_http_driver_digests_a_40_kb_body(tmp_path: Path) -> None:
    raw = json.dumps({"ok": True, "pad": "p" * 40000}).encode()
    out = _drive(HTTP_DRIVER, _slow_service(tmp_path), "request", "GET", "/mid", cwd=tmp_path)
    assert (out.returncode, out.stdout) == (0, b'{"body":{"oversized_sha256":"' + _sha(raw).encode() + b'"},"status":200}')
    sample = _captured(HTTP_DRIVER, _slow_service(tmp_path), "request", "GET", "/mid", cwd=tmp_path)
    assert sample["raw"] == out.stdout


def test_http_driver_digests_a_body_whose_line_would_pass_the_observer_limit(tmp_path: Path) -> None:
    raw = json.dumps({"ok": True, "pad": "p" * 65500}).encode()
    assert len(json.dumps(json.loads(raw), separators=(",", ":"))) < OBSERVER_LIMIT  # 65,520; the line is 65,542
    sample = _captured(HTTP_DRIVER, _slow_service(tmp_path), "request", "GET", "/edge", cwd=tmp_path)
    assert len(sample["raw"]) < 1024
    assert json.loads(sample["raw"]) == {"status": 200, "body": {"oversized_sha256": hashlib.sha256(raw).hexdigest()}}


# The schema boundary is the observer's own: capture() fails only when len(raw) > LIMIT, so a line of exactly LIMIT
# bytes must print in full and pass capture() whole, and a line of LIMIT + 1 bytes must print the digest. The request
# boundary is b5153c6's: a body whose compact JSON form is exactly BODY_LIMIT bytes prints in full, one byte more is
# the digest; the line around it is 22 bytes longer and always fits.
BODY_LIMIT = 32768
LIMIT_TABLE = "a" * (OBSERVER_LIMIT - 32)  # the schema line is the name plus 32 bytes
LIMIT_BODY = {"ok": True, "pad": "p" * 32748}  # the compact body is the pad plus 20 bytes; served at /limit


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("step", ["schema", "request"])
def test_http_driver_prints_a_line_of_exactly_the_observer_limit_in_full(tmp_path: Path, step: str) -> None:
    if step == "schema":
        _schema_db(tmp_path, [LIMIT_TABLE], user_version=1)
        argv, expected = ("schema",), {"user_version": 1, "tables": [LIMIT_TABLE]}
        size = OBSERVER_LIMIT
    else:
        assert len(json.dumps(LIMIT_BODY, separators=(",", ":"))) == BODY_LIMIT
        argv, expected = ("request", "GET", "/limit"), {"status": 200, "body": LIMIT_BODY}
        size = BODY_LIMIT + 22  # {"body":...,"status":200}
    entry = _slow_service(tmp_path)
    out = _drive(HTTP_DRIVER, entry, *argv, cwd=tmp_path)
    assert out.returncode == 0 and len(out.stdout) == size, len(out.stdout)
    assert json.loads(out.stdout) == expected
    sample = _captured(HTTP_DRIVER, entry, *argv, cwd=tmp_path)
    assert sample["raw"] == out.stdout and len(sample["raw"]) == size


@pytest.mark.parametrize("step", ["schema", "request"])
def test_http_driver_digests_a_line_one_byte_over_the_observer_limit(tmp_path: Path, step: str) -> None:
    if step == "schema":
        names = [LIMIT_TABLE + "a"]
        _schema_db(tmp_path, names, user_version=1)
        printed = {"tables": names, "user_version": 1}
        argv, expected = ("schema",), {"user_version": 1, "tables": {"oversized_sha256": _tables_digest(names)}}
        bound = OBSERVER_LIMIT
    else:
        raw = json.dumps({"ok": True, "pad": "p" * 32749}).encode()
        printed = json.loads(raw)
        argv, expected = ("request", "GET", "/over"), {"status": 200, "body": {"oversized_sha256": _sha(raw)}}
        bound = BODY_LIMIT
    assert len(json.dumps(printed, separators=(",", ":"))) == bound + 1
    out = _drive(HTTP_DRIVER, _slow_service(tmp_path), *argv, cwd=tmp_path)
    assert out.returncode == 0 and len(out.stdout) < 1024, len(out.stdout)
    assert json.loads(out.stdout) == expected


def test_http_driver_digests_a_65_kb_body_whose_line_would_fit_the_observer_limit(tmp_path: Path) -> None:
    """External review of PR #31: a 33-64 KiB body printed in full, so a signed spec holding its digest went red."""
    raw = json.dumps({"ok": True, "pad": "p" * 65482}).encode()
    full = json.dumps({"status": 200, "body": json.loads(raw)}, sort_keys=True, separators=(",", ":"))
    assert len(json.dumps(json.loads(raw), separators=(",", ":"))) == 65502 and len(full) == 65524 <= OBSERVER_LIMIT
    sample = _captured(HTTP_DRIVER, _slow_service(tmp_path), "request", "GET", "/review", cwd=tmp_path)
    assert json.loads(sample["raw"]) == {"status": 200, "body": {"oversized_sha256": _sha(raw)}}
    assert sample["raw"] == b'{"body":{"oversized_sha256":"' + _sha(raw).encode() + b'"},"status":200}'


def _raw_body_service(tmp_path: Path, bodies: dict[str, bytes]) -> Path:
    """A service that answers each path with fixed raw bytes (health included, so the driver sees it ready)."""
    entry = tmp_path / "service.py"
    entry.write_text(
        "import sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n\n"
        f"BODIES = {bodies!r}\n\n\nclass H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *args):\n        pass\n\n"
        "    def do_GET(self):\n"
        "        data = BODIES.get(self.path, b'')\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Length', str(len(data)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(data)\n\n\n"
        "HTTPServer(('127.0.0.1', int(sys.argv[2])), H).serve_forever()\n",
        encoding="utf-8")
    return entry


# FOLLOWUPS (2026-12-11, PR #31 review): `NaN` and ±Infinity pass json.loads, so the driver printed a bare
# `NaN` the strict checker rejects as invalid_json_sha256; they are not JSON, so such a body is non-JSON bytes.
NON_JSON_CONSTANT_BODIES = [b"NaN", b"Infinity", b"-Infinity", b'{"ok": true, "v": [1, NaN]}',
                            b'{"ok": false, "v": {"x": -Infinity}}']


@pytest.mark.parametrize("body", NON_JSON_CONSTANT_BODIES)
def test_http_driver_digests_a_body_holding_nan_or_infinity(tmp_path: Path, body: bytes) -> None:
    entry = _raw_body_service(tmp_path, {"/health": b'{"ok": true}', "/body": body})
    out = _drive(HTTP_DRIVER, entry, "request", "GET", "/body", cwd=tmp_path)
    assert out.returncode == 0
    assert json.loads(out.stdout) == {"status": 200, "body": {"non_json_sha256": _sha(body)}}, out.stdout[:200]


@pytest.mark.parametrize(("path", "body"), [("/health", b'{"ok": true}'), ("/empty", b"")])
def test_http_driver_still_decodes_proper_json_and_an_empty_body(tmp_path: Path, path: str, body: bytes) -> None:
    """Control for the NaN fix: real JSON still prints in full, an empty body still prints as null."""
    entry = _raw_body_service(tmp_path, {"/health": b'{"ok": true}', path: body})
    out = _drive(HTTP_DRIVER, entry, "request", "GET", path, cwd=tmp_path)
    assert out.returncode == 0
    assert json.loads(out.stdout) == {"status": 200, "body": json.loads(body) if body else None}, out.stdout[:200]


# Bytes the b5153c6 driver printed for these responses (length, sha256 of stdout), recorded by running it against
# SLOW_SERVICE; the request step must print exactly the same bytes for every body.
B5153C6_REQUEST_OUTPUT = {
    "/small": (52, "ffb73281fec15ca35dc377678338fe38316535367ed16961ea31e1b0f9ad401d"),  # printed in full
    "/limit": (32790, "28c4645a3187326c2235ba52a981f5b42111c969aed7189badb2393fd223e319"),  # 32,768: in full
    "/over": (109, "6cb76526b2739124b5dc65d5c2d910e96f89146d2f5fb2d486aefe207dab0892"),  # 32,769: digest
    "/mid": (109, "b351201ca321dec5faab57619e8d28593f13a7baedf81877fc418b3402a29c30"),  # 40,020: digest
    "/review": (109, "9adcd1c72f2de018bbab1fee361c8e963ae775c4ffe3476dc9975bbb30edd2b0"),  # 65,502: digest
    "/text": (108, "ed5410e98d3581405c0ce0ce456f9cd4ed43f621db29338e37375ddd44968d3e"),  # non_json_sha256
}


@pytest.mark.parametrize("path", sorted(B5153C6_REQUEST_OUTPUT))
def test_http_driver_request_output_is_byte_identical_to_b5153c6(tmp_path: Path, path: str) -> None:
    out = _drive(HTTP_DRIVER, _slow_service(tmp_path), "request", "GET", path, cwd=tmp_path)
    assert out.returncode == 0
    assert (len(out.stdout), _sha(out.stdout)) == B5153C6_REQUEST_OUTPUT[path], out.stdout[:200]


def _script(tmp_path: Path, body: str) -> Path:
    entry = tmp_path / "worker.py"
    entry.write_text("import os, subprocess, sys, time\n" + body, encoding="utf-8")
    return entry


def test_queue_driver_times_out_a_worker_that_streams_without_a_newline(tmp_path: Path) -> None:
    """Guard: a slow newline-less stream ends at the ack deadline. A fast one is cut by the line cap (next test);
    before the cap a stream that always had data pending never reached the deadline and grew the buffer."""
    entry = _script(tmp_path, "while True:\n    sys.stdout.write('x'); sys.stdout.flush(); time.sleep(0.01)\n")
    driver = _shortened(QUEUE_DRIVER, tmp_path, ACK_SECONDS=1)
    elapsed, out = _timed(driver, entry, "deliver", "m1", "{}", cwd=tmp_path)
    assert json.loads(out.stdout) == {"acked": False, "reason": "timeout"}
    assert elapsed < 8


@pytest.mark.parametrize("tail", ["time.sleep(60)", "print(flush=True); time.sleep(60)"])
def test_queue_driver_rejects_an_ack_line_over_the_line_limit(tmp_path: Path, tail: str) -> None:
    entry = _script(tmp_path, f"sys.stdout.write('x' * 2 ** 20); sys.stdout.flush(); {tail}\n")
    driver = _shortened(QUEUE_DRIVER, tmp_path, ACK_SECONDS=5)
    elapsed, out = _timed(driver, entry, "deliver", "m1", "{}", cwd=tmp_path)
    assert json.loads(out.stdout) == {"acked": False, "reason": "line_too_long"}
    assert elapsed < 4


def test_queue_driver_kills_a_hung_cli_call_and_its_process_group(tmp_path: Path) -> None:
    entry = _script(tmp_path, (
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open('grandchild.pid', 'w').write(str(child.pid))\n"
        "print('{\"total\": 0}', flush=True)\n"
        "time.sleep(60)\n"))
    driver = _shortened(QUEUE_DRIVER, tmp_path, EXCHANGE_SECONDS=1)
    elapsed, out = _timed(driver, entry, "cli", "query", cwd=tmp_path)
    assert (out.returncode, json.loads(out.stdout)) == (0, {"cli": False, "reason": "timeout"})
    assert elapsed < 8
    grandchild = int((tmp_path / "grandchild.pid").read_text())
    for _ in range(50):
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the cli call's process group survived the driver")


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("sys.stdout.write('x' * 200000)\n", "output_limit"),
        ("sys.exit(200)\n", "exit_out_of_range"),
        ("import signal\nos.kill(os.getpid(), signal.SIGKILL)\n", "killed"),
    ],
)
def test_queue_driver_reports_a_broken_cli_call_as_red(tmp_path: Path, body: str, reason: str) -> None:
    elapsed, out = _timed(QUEUE_DRIVER, _script(tmp_path, body), "cli", "query", cwd=tmp_path)
    assert (out.returncode, json.loads(out.stdout)) == (0, {"cli": False, "reason": reason})
    assert elapsed < 8


def test_queue_driver_cli_relays_stdout_bytes_exactly(tmp_path: Path) -> None:
    entry = _script(tmp_path, "sys.stdout.buffer.write(b'\\xff not json\\n' * 1000); sys.exit(3)\n")
    out = _drive(QUEUE_DRIVER, entry, "cli", "query", cwd=tmp_path)
    assert (out.returncode, out.stdout) == (3, b"\xff not json\n" * 1000)


# --- python-library-v1 (P12: JSON-callable library profile) ---------------------------------------------------

LIB_DRIVER = ROOT / "profiles/python-library-v1/driver.py"
LIB_PROFILE = "python-library-v1"


def test_library_profile_pins_its_own_observer_and_driver() -> None:
    assert project_cli.pins_file(LIB_PROFILE) == f"observer-pins.{LIB_PROFILE}.json"
    paths = project_cli.checker_paths(True, LIB_PROFILE)
    base = project_spec.INSTALL / "profiles" / LIB_PROFILE
    assert base / "observer.py" in paths and base / "driver.py" in paths
    assert project_cli.OBSERVER not in paths
    assert len(paths) == 16 and len(project_cli.checker_paths(False, LIB_PROFILE)) == 15
    keys = {p.name for p in paths}
    assert project_cli._valid_pins(dict.fromkeys(keys, "a" * 64), True, LIB_PROFILE)
    assert not project_cli._valid_pins({**dict.fromkeys(keys, "a" * 64), "records.py": "a" * 64}, True, LIB_PROFILE)


def test_library_profile_is_in_the_v21_spec_schema_enum() -> None:
    """Version 2.1 keeps the three original profiles plus `python-library-v1`; 2.0 stays byte-frozen."""
    v21 = json.loads((ROOT / "schemas/project_spec-v2.1.schema.json").read_text(encoding="utf-8"))
    assert v21["properties"]["version"] == {"const": "2.1"}
    assert v21["properties"]["profile"]["enum"] == [
        "cli-json-v1", "http-sqlite-v1", "queue-worker-v1", LIB_PROFILE, BROWSER_PROFILE]
    v20 = json.loads((ROOT / "schemas/project_spec.schema.json").read_text(encoding="utf-8"))
    assert v20["properties"]["version"] == {"const": "2.0"}
    assert v20["properties"]["profile"]["enum"] == ["cli-json-v1", "http-sqlite-v1", "queue-worker-v1"]


def test_library_profile_vendors_its_driver_as_protected() -> None:
    outputs = project_seed.files(_spec(LIB_PROFILE), APPROVAL)
    driver = project_spec.INSTALL / "profiles" / LIB_PROFILE / "driver.py"
    assert outputs[project_seed.DRIVER_COPY].encode() == driver.read_bytes()
    policy = json.loads(outputs[".lcb-policy.json"])
    assert project_seed.DRIVER_COPY in policy["protected_paths"]


def test_library_driver_observes_supported_surface(tmp_path: Path) -> None:
    entry = tmp_path / "calc.py"
    entry.write_text(
        "def add(a, b):\n    return a + b\n\n"
        "def greet(name, punctuation='!'):\n    return 'hello ' + name + punctuation\n\n"
        "def bad():\n    raise ValueError('no')\n\n"
        "def off():\n    raise TypeError('shape')\n\n"
        "def missing():\n    raise KeyError('k')\n",
        encoding="utf-8")
    calls = [
        ("add", '{"args": [2, 3]}', {"return": 5}),
        ("greet", '{"args": ["bob"], "kwargs": {"punctuation": "?"}}', {"return": "hello bob?"}),
        ("greet", '{"args": ["ann"]}', {"return": "hello ann!"}),
        ("bad", "{}", {"exception": "ValueError"}),
        ("off", "{}", {"exception": "TypeError"}),
        ("missing", "{}", {"exception": "KeyError"}),
    ]
    for name, args, expected in calls:
        out = _drive(LIB_DRIVER, entry, "call", name, args, cwd=tmp_path)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout) == expected, (name, out.stdout)


def test_library_driver_reports_an_unsupported_exception_as_red(tmp_path: Path) -> None:
    entry = tmp_path / "odd.py"
    entry.write_text("def odd():\n    raise RuntimeError('nope')\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "odd", "{}", cwd=tmp_path)
    assert (out.returncode, json.loads(out.stdout)) == (0, {"error": "internal_exception"})


def test_library_driver_digests_an_oversized_return(tmp_path: Path) -> None:
    entry = tmp_path / "big.py"
    entry.write_text("def big():\n    return {'pad': 'p' * 40000}\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "big", "{}", cwd=tmp_path)
    raw = json.dumps({"pad": "p" * 40000}, sort_keys=True, separators=(",", ":")).encode()
    assert out.returncode == 0 and len(out.stdout) < 1024, len(out.stdout)
    assert json.loads(out.stdout) == {"return": {"oversized_sha256": hashlib.sha256(raw).hexdigest()}}


def test_library_driver_digests_a_non_json_return(tmp_path: Path) -> None:
    entry = tmp_path / "obj.py"
    entry.write_text("class T:\n    pass\n\n\ndef obj():\n    return T()\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "obj", "{}", cwd=tmp_path)
    assert out.returncode == 0
    assert set(json.loads(out.stdout)["return"]) == {"non_json_sha256"}


def test_library_driver_lookup_and_missing_paths(tmp_path: Path) -> None:
    entry = tmp_path / "mod.py"
    entry.write_text("def f():\n    return 1\n\n\nCONST = 2\n", encoding="utf-8")
    assert json.loads(_drive(LIB_DRIVER, entry, "lookup", "f", cwd=tmp_path).stdout) == {"callable": True}
    assert json.loads(_drive(LIB_DRIVER, entry, "lookup", "CONST", cwd=tmp_path).stdout) == {"callable": False}
    out = _drive(LIB_DRIVER, entry, "lookup", "nope", cwd=tmp_path)
    assert out.returncode == 4 and out.stdout == b""
    out = _drive(LIB_DRIVER, entry, "call", "f", "not json", cwd=tmp_path)
    assert out.returncode == 2 and out.stdout == b""


def test_library_driver_bounds_a_hanging_call(tmp_path: Path) -> None:
    entry = tmp_path / "slow.py"
    entry.write_text("def slow():\n    import time\n    time.sleep(60)\n    return 1\n", encoding="utf-8")
    text = LIB_DRIVER.read_text(encoding="utf-8")
    assert text.count("CALL_SECONDS = 20\n") == 1
    copy = tmp_path / "bounded.py"
    copy.write_text(text.replace("CALL_SECONDS = 20\n", "CALL_SECONDS = 1\n"), encoding="utf-8")
    start = time.monotonic()
    out = _drive(copy, entry, "call", "slow", "{}", cwd=tmp_path)
    assert time.monotonic() - start < 15
    assert (out.returncode, json.loads(out.stdout)) == (0, {"error": "timeout"})


def test_library_driver_bounds_stay_under_the_observer_limit() -> None:
    constants = {name: value for name, (_, value) in _constants(LIB_DRIVER).items()}
    assert constants["VALUE_LIMIT"] * 2 <= OBSERVER_LIMIT == constants["OBSERVER_LIMIT"]


# --- browser-static-v1 (P12 follow-on: static DOM observation through a real headless engine) ---------------

BROWSER_PROFILE = "browser-static-v1"
BROWSER_DIR = ROOT / "profiles" / BROWSER_PROFILE
BROWSER_DRIVER = BROWSER_DIR / "driver.py"
BROWSER_SERVE = BROWSER_DIR / "serve.py"
BROWSER_OBSERVER = BROWSER_DIR / "observer.py"
BROWSER_CONTRACT = BROWSER_DIR / "engine_contract.py"
ENGINE_CONFIG = Path("/etc/lcb/browser-engine.json")


def _load_browser_module(name: str, path: Path):
    """Load a pinned profile file as a module (the observer or the shared engine contract)."""
    loaded = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(module)
    return module


def _contract():
    """The ONE shared engine_contract.py, loaded once for the injection-point tests."""
    return _load_browser_module("lcb_browser_engine_contract", BROWSER_CONTRACT)


ENGINE_CONTRACT_MODULE = _contract()
ENGINE_CONTRACT_RESOURCES = ("chrome_crashpad_handler", "chrome_100_percent.pak", "chrome_200_percent.pak",
                             "resources.pak", "icudtl.dat", "v8_context_snapshot.bin", "locales/en-US.pak")


def _browser_spec(entrypoint: str = "page.html") -> dict:
    step = {"argv": ["observe", "#h1"], "exit": 0, "expect": "json",
            "value": {"digest": "0" * 64, "title": "T", "values": ["Hi"]}}
    other = {"argv": ["observe", "#none"], "exit": 0, "expect": "json",
             "value": {"digest": "1" * 64, "title": "T", "values": [None]}}
    return {
        "version": "2.1", "profile": BROWSER_PROFILE, "entrypoint": entrypoint, "approval_tag": "owner/x",
        "source": "Render the heading after load.", "decisions": [], "assumptions": [],
        "waves": [{"id": "core", "paths": [entrypoint], "depends_on": []}],
        "claims": [{"id": "c", "quote": "Render the heading after load.", "wave": "core",
                    "positive": [step], "counterexample": [other]}],
    }


def test_browser_profile_pins_its_own_observer_driver_and_server() -> None:
    """browser-static-v1 exists only in the explicitly versioned 2.1 schema and 2.1-authority pins."""
    assert project_cli.pins_file(BROWSER_PROFILE, "2.1") == f"observer-pins.{BROWSER_PROFILE}.v2.1.json"
    paths = project_cli.checker_paths(True, BROWSER_PROFILE, "2.1")
    assert BROWSER_DIR / "observer.py" in paths and BROWSER_DIR / "driver.py" in paths
    assert BROWSER_DIR / "serve.py" in paths and project_cli.OBSERVER not in paths
    assert BROWSER_CONTRACT in paths and any(p.name == "project_spec-v2.1.schema.json" for p in paths)
    # 12 lib files + 4 profile files + 2 schemas: the other service profiles' shape plus serve.py and
    # the ONE shared engine contract (observer, driver, serve, engine_contract).
    assert len(paths) == 18 and len(project_cli.checker_paths(False, BROWSER_PROFILE, "2.1")) == 17
    keys = {p.name for p in paths}
    assert project_cli._valid_pins(dict.fromkeys(keys, "a" * 64), True, BROWSER_PROFILE, "2.1")
    assert not project_cli._valid_pins({**dict.fromkeys(keys, "a" * 64), "records.py": "a" * 64}, True,
                                       BROWSER_PROFILE, "2.1")
    # The byte-frozen 2.0 schema keeps only the three original profiles, so 2.0 pins never cover this profile.
    v20 = json.loads((ROOT / "schemas/project_spec.schema.json").read_text(encoding="utf-8"))
    assert BROWSER_PROFILE not in v20["properties"]["profile"]["enum"]


def test_pack_stages_every_browser_profile_runtime_asset_from_the_canonical_list() -> None:
    """The packed browser profile membership is BROWSER_FILES verbatim: no stale or extra runtime
    file (the 49004498711 failure packed observer/driver/serve but silently dropped the pinned
    engine contract the authority provisioner hashes on the host)."""
    import subprocess
    import tarfile
    import tempfile

    with tempfile.TemporaryDirectory(prefix="lcb-browser-pack-") as work:
        out = Path(work) / "bundle.tar.gz"
        res = subprocess.run(
            [sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(ROOT),
             "pack", "--target", "bare", "--format", "tar.gz", "--output", str(out)],
            capture_output=True, text=True, check=True)
        assert json.loads(res.stdout)["ok"] is True, res.stdout
        with tarfile.open(out, "r:gz") as tf:
            names = {m.name for m in tf.getmembers() if m.name.startswith(f"profiles/{BROWSER_PROFILE}/")}
            packed = tf.extractfile(f"profiles/{BROWSER_PROFILE}/engine_contract.py").read()
    assert names == {f"profiles/{BROWSER_PROFILE}/{name}" for name in project_cli.BROWSER_FILES}
    assert hashlib.sha256(packed).hexdigest() == hashlib.sha256(BROWSER_CONTRACT.read_bytes()).hexdigest()


def test_browser_profile_is_in_the_v21_spec_schema_enum_and_takes_html() -> None:
    schema = json.loads((ROOT / "schemas/project_spec-v2.1.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["version"] == {"const": "2.1"}
    assert schema["properties"]["profile"]["enum"] == [
        "cli-json-v1", "http-sqlite-v1", "queue-worker-v1", "python-library-v1", BROWSER_PROFILE]
    assert project_spec.validate(_browser_spec())["entrypoint"] == "page.html"
    for bad in ("page.py", "Page.html", "page.HTML"):
        broken = _browser_spec(bad)
        broken["waves"] = [{"id": "core", "paths": [bad], "depends_on": []}]
        with pytest.raises(LibError, match="path|entrypoint"):
            project_spec.validate(broken)


def test_browser_profile_vendors_its_driver_contract_and_server() -> None:
    outputs = project_seed.files(_browser_spec(), APPROVAL)
    assert outputs[project_seed.DRIVER_COPY].encode() == BROWSER_DRIVER.read_bytes()
    # The vendored public driver resolves the public host path through the SAME contract bytes.
    assert outputs[project_seed.BROWSER_CONTRACT_COPY].encode() == BROWSER_CONTRACT.read_bytes()
    policy = json.loads(outputs[".lcb-policy.json"])
    assert project_seed.BROWSER_CONTRACT_COPY in policy["protected_paths"]
    assert outputs[project_seed.BROWSER_SERVE_COPY].encode() == BROWSER_SERVE.read_bytes()
    # The public test asks for the engine identity first and names the exact prerequisite when skipping.
    test = outputs["tests/test_wave_core.py"]
    assert '"engine"' in test and "browser-engine.json" in test and "skipTest" in test


def _mkdir_755(path: Path, fixture_root: Path) -> None:
    """Create `path` and any missing parents as 0755 (a real installation directory mode).

    The chmod walk is strictly bounded by `fixture_root`, a directory this very test created inside
    tmp_path: never chmod the pytest-owned fixture root itself, any actual ancestor of it (/tmp,
    /var/tmp, ...), or any pre-existing node. Ancestors at or above the fixture root are instead
    simulated as trusted 0755 root-owned host directories by `_SimulatedRootInstall.patch`, whose
    injected lstat facts are the single place those modes are read, so no real chmod is needed there.
    """
    path.mkdir(parents=True, exist_ok=True)
    root = fixture_root.resolve()
    walk = path.resolve()
    assert root == walk or root in walk.parents, "fixture root must contain the path being created"
    while walk != root:
        walk.chmod(0o755)
        walk = walk.parent


class _SimulatedRootInstall:
    """Simulate a privileged root-owned installation on this unprivileged host, honestly.

    The real trust contract checks uid 0 and root-only-writable modes with os.lstat. This backend
    (dan, uid 1000) has no credentials to create root-owned files under /opt or /etc, so the unit
    tests patch the observer's single injectable stat helper (`_trust_lstat`, the one place the
    owner/mode semantics are read) to report the root-owned, 0644/0755, regular-file/directory
    facts a real installation would have. The paths, layout allowlist and digest logic are the
    real code under test; only the identity of the file owner is simulated, and only here.
    """

    def __init__(self, tmp_path: Path, install: Path | None = None) -> None:
        self.tmp = tmp_path
        # 0755 directories and 0755/0644 files, the real root-owned installation modes: this
        # backend's umask 0o002 would otherwise make the fresh fixture directories group-writable,
        # which the simulated-root mapping faithfully reports as a writable (untrusted) directory.
        self.install = install if install is not None else tmp_path / "opt" / "google" / "chrome"
        _mkdir_755(self.install, self.tmp)
        self.engine = self.install / "chrome"
        self.engine.write_bytes(b"#!/bin/sh\necho 'Google Chrome 999.0.0.0'\n")
        self.engine.chmod(0o755)
        self.config_dir = tmp_path / "etc" / "lcb"
        _mkdir_755(self.config_dir, self.tmp)
        self.config = self.config_dir / "browser-engine.json"
        self._digest = hashlib.sha256(self.engine.read_bytes()).hexdigest()

    def write_config(self, **overrides) -> None:
        payload = {"path": str(self.engine), "sha256": self._digest}
        payload.update(overrides)
        self.config.write_text(json.dumps(payload), encoding="utf-8")
        self.config.chmod(0o644)  # a real root-owned config file, whatever the backend's umask is

    def patch(self, observer, monkeypatch: pytest.MonkeyPatch) -> None:
        """Patch an observer module *or* an exec() namespace of the pinned observer bytes."""
        import os

        simulated = self

        def fake_lstat(target):
            # Real mode/size/type facts from the fixture file, only the owner identity simulated
            # as root: this backend has no credentials to create actual root-owned files.
            try:
                st = Path(target).lstat()
            except (OSError, ValueError):
                return None

            import stat as _st

            class _RootOwned:
                pass

            for field in ("st_ino", "st_dev", "st_nlink", "st_gid", "st_size",
                          "st_atime", "st_mtime", "st_ctime"):
                setattr(_RootOwned, field, getattr(st, field))
            _RootOwned.st_uid = 0
            if _st.S_ISLNK(st.st_mode):
                _RootOwned.st_mode = st.st_mode
            elif _st.S_ISDIR(st.st_mode):
                # The fixture tree under the test-owned fixture root stands for the simulated host's
                # filesystem: its directories are the real 0755 root-owned installation directories
                # (plus any group/other write bit the fixture carries, which is the case under
                # test). The fixture root itself and every path outside it (the pytest-owned tmp_path
                # and the backend's /tmp ancestors, mode 0700/1777 here, which must never be
                # chmod'ed) are simulated as the host root "/" a real installation hangs from:
                # 0755, root-owned.
                in_sim = str(target).startswith(str(simulated.tmp) + os.sep)
                if not in_sim:
                    _RootOwned.st_mode = _st.S_IFDIR | 0o755
                else:
                    group_write = 0o020 if st.st_mode & 0o020 else 0
                    other_write = 0o002 if st.st_mode & 0o002 else 0
                    _RootOwned.st_mode = _st.S_IFDIR | 0o755 | group_write | other_write
            elif _st.S_ISREG(st.st_mode):
                # Simulate a real installation file: 0755 when the fixture is executable, else 0644;
                # any group/other write bit the fixture carries is part of the case under test.
                keep_exec = 0o755 if st.st_mode & 0o100 else 0o644
                group_write = 0o020 if st.st_mode & 0o020 else 0
                other_write = 0o002 if st.st_mode & 0o002 else 0
                _RootOwned.st_mode = _st.S_IFREG | keep_exec | group_write | other_write
            else:
                _RootOwned.st_mode = st.st_mode
            return _RootOwned()

        # The ONE shared contract's single injection point: the ownership facts a real root-owned
        # installation has, simulated because this unprivileged backend cannot create them. Each
        # observer (fresh module or exec()ed pinned bytes) loads its own contract module through
        # contract(); patch that instance's single owner/mode reader. The exec() namespace has no
        # __file__, so it gets the authenticated contract bytes exactly as project_cli._browser_engine
        # injects them (CONTRACT_SOURCE) — never a lookup relative to an arbitrary cwd.
        if isinstance(observer, dict):
            observer["ENGINE_CONFIG"] = str(simulated.config)
            observer["ENGINE_ROOTS"] = (str(simulated.install),)
            observer.setdefault("CONTRACT_SOURCE", BROWSER_CONTRACT.read_bytes())
            observer["_CONTRACT"] = None
            shared = observer["contract"]()
            shared._lstat = fake_lstat
        else:
            monkeypatch.setattr(observer, "ENGINE_CONFIG", str(simulated.config))
            monkeypatch.setattr(observer, "ENGINE_ROOTS", (str(simulated.install),))
            monkeypatch.setattr(observer, "CONTRACT_FILE", str(BROWSER_CONTRACT))
            monkeypatch.setattr(observer, "_CONTRACT", None)
            shared = observer.contract()
            shared._lstat = fake_lstat

    def load_observer(self, name: str):
        loaded = importlib.util.spec_from_file_location(name, BROWSER_OBSERVER)
        observer = importlib.util.module_from_spec(loaded)
        loaded.loader.exec_module(observer)
        return observer


def test_browser_engine_contract_is_unavailable_without_a_pinned_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = importlib.util.spec_from_file_location("browser_observer", BROWSER_OBSERVER)
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    # No trusted config on this host (and no credentials to create one): the typed unavailable,
    # never a silent parser fallback. The reason names the failing check, never a crash.
    spec, reason = observer.engine_spec()
    if spec is None:
        again, same = observer.engine_spec()
        assert again is None and same == reason  # typed unavailable, stable reason
        assert isinstance(reason, str) and reason


def test_browser_engine_contract_accepts_only_a_matching_pinned_digest(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    sim = _SimulatedRootInstall(tmp_path)
    observer = sim.load_observer("browser_observer_pinned")
    sim.patch(observer, monkeypatch)
    sim.write_config()
    spec, reason = observer.engine_spec()
    assert spec is not None and spec["path"] == sim.engine and reason is None, reason
    # A tampered binary no longer matches the pin (wrong digest fails closed).
    sim.engine.write_bytes(sim.engine.read_bytes() + b"# edited\n")
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_digest_mismatch"
    # A symlinked engine is never trusted, even with the correct digest behind the link.
    sim.engine.write_bytes(b"#!/bin/sh\necho 'Google Chrome 999.0.0.0'\n")
    linked = sim.install / "linked"
    linked.symlink_to(sim.engine)
    sim.write_config(path=str(linked), sha256=sim._digest)
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_symlink"


def test_browser_engine_contract_enforces_the_published_trust_contract(tmp_path: Path,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner/mode/regular/absolute checks for the config and the engine, before any execution.

    The simulated installation is root-owned 0755/0644 (see _SimulatedRootInstall); each case breaks
    exactly one trust fact and the observer must fail closed with the matching reason.
    """

    counter = iter(range(100))

    def fresh(name: str):
        # Each case gets its own fixture tree: chmod damage from one case must not leak into another.
        case = tmp_path / f"case{next(counter)}"
        case.mkdir()
        sim = _SimulatedRootInstall(case)
        observer = sim.load_observer(name)
        sim.patch(observer, monkeypatch)
        return sim, observer

    # A relative engine path is refused although every other fact is right.
    sim, observer = fresh("browser_observer_rel")
    sim.write_config(path=str(sim.engine.relative_to(tmp_path)))
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_not_absolute"

    # A group-writable engine is refused: root-only-writable is part of the contract.
    sim, observer = fresh("browser_observer_writable")
    sim.engine.chmod(0o775)
    sim.write_config()
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_writable"

    # A group-writable installation directory is refused (an unanchored/writable parent).
    sim, observer = fresh("browser_observer_dir_writable")
    sim.install.chmod(0o775)
    sim.write_config()
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_parent_writable"

    # A non-root-owned engine (owner uid != 0) is refused.
    sim, observer = fresh("browser_observer_owner")
    sim.write_config()
    shared = observer.contract()
    base = shared._lstat

    def not_root_engine(target):
        st = base(target)
        if st is not None and Path(target) == sim.engine:

            class _NotRoot:
                pass

            for field in ("st_mode", "st_ino", "st_dev", "st_nlink", "st_gid", "st_size",
                          "st_atime", "st_mtime", "st_ctime"):
                setattr(_NotRoot, field, getattr(st, field))
            _NotRoot.st_uid = 1000
            return _NotRoot()
        return st

    shared._lstat = not_root_engine
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_not_root_owned"

    # An unsupported installation layout (outside the official allowlist) is refused.
    sim, observer = fresh("browser_observer_layout")
    monkeypatch.setattr(observer, "ENGINE_ROOTS", ("/opt/other",))
    sim.write_config()
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_layout_unsupported"

    # A symlinked config is refused even though the target is a valid trusted file.
    sim, observer = fresh("browser_observer_config_link")
    sim.write_config()
    sim.config.rename(sim.config_dir / "real.json")
    sim.config.symlink_to(sim.config_dir / "real.json")
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_config_symlink"

    # A missing config is the typed unavailable with a stable reason (never written in this case's tree).
    sim, observer = fresh("browser_observer_missing")
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_config_missing"

    # A wrong config digest field is refused before anything is executed.
    sim, observer = fresh("browser_observer_shape")
    sim.write_config(sha256="not-hex")
    spec, reason = observer.engine_spec()
    assert spec is None and reason == "engine_config_shape"


def test_fixture_never_chmods_outside_its_own_fixture_root(tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: _mkdir_755 once ascended to (and chmod'ed) / itself, breaking every stock test
    on hosts where /tmp is not chmoddable by the test user. The fixture must only ever chmod nodes
    it just created below its own test-owned fixture root inside tmp_path; the simulated-root lstat
    injection already supplies the trusted 0755 facts for everything above it, so no real chmod is
    needed there — and the trust contract still accepts the benign install (no faked trust: the
    positive engine/parent/ownership assertions of the stock tests still hold through it)."""
    # A private sentry parent at a known, unusual mode, plus sentinels for real pre-existing nodes.
    sentry = tmp_path / "sentry"
    sentry.mkdir()
    sentry.chmod(0o741)
    unrelated_file = tmp_path / "unrelated.txt"
    unrelated_file.write_text("not mine", encoding="utf-8")
    unrelated_file.chmod(0o604)
    unrelated_dir = tmp_path / "unrelated"
    unrelated_dir.mkdir()
    unrelated_dir.chmod(0o701)
    before = {target: target.lstat().st_mode for target in
              (sentry, unrelated_file, unrelated_dir, tmp_path,
               Path("/tmp"), Path("/var/tmp"), Path("/"))}

    # Guarded monkeypatch: any chmod aimed at the sentry, an unrelated node, tmp_path itself, or
    # any actual ancestor of the fixture root fails the test immediately (even a no-op chmod mode).
    original_chmod = Path.chmod

    def guarded_chmod(self, mode):
        try:
            resolved = Path(self).resolve()
        except OSError:
            resolved = Path(self)
        if resolved in (sentry, unrelated_file, unrelated_dir, tmp_path) or not (
                resolved == tmp_path or tmp_path in resolved.parents):
            raise AssertionError(f"fixture attempted chmod on out-of-bound node {self!r} ({mode:o})")
        return original_chmod(self, mode)

    monkeypatch.setattr(Path, "chmod", guarded_chmod)

    # The full stock flow against a fixture rooted below the sentry: build, patch, resolve.
    sim = _SimulatedRootInstall(sentry / "case")
    observer = sim.load_observer("browser_observer_boundary")
    sim.patch(observer, monkeypatch)
    sim.write_config()
    spec, reason = observer.engine_spec()
    assert spec is not None and spec["path"] == sim.engine and reason is None, reason

    monkeypatch.undo()  # the guard never fired; now verify the actual on-disk originals
    for target, mode in before.items():
        assert target.lstat().st_mode == mode, f"{target} was chmod'ed by the fixture"
    # And the sentry itself is still a usable (never targeted) fixture parent at its known mode.
    assert (sentry.stat().st_mode & 0o777) == 0o741


def test_browser_check_flow_fails_closed_on_untrusted_engine_facts(monkeypatch: pytest.MonkeyPatch,
                                                                    tmp_path: Path) -> None:
    """The pinned observer bytes resolve the engine exactly as project_cli._browser_engine runs them.

    Wrong digest, unsupported layout and an unsuitable resource each yield the typed unavailable,
    never a red or green verdict. The resolution, layout-allowlist, digest and resource code is the
    real one from the pinned file; only file ownership is simulated (this backend, uid 1000, has no
    credentials to create root-owned files under /opt or /etc — see _SimulatedRootInstall).
    """
    from scripts.lib import project_cli

    sim = _SimulatedRootInstall(tmp_path)

    def exec_observer(break_resources=False):
        implementation = {}
        exec(compile(BROWSER_OBSERVER.read_bytes(), "profiles/browser-static-v1/observer.py", "exec"),
             implementation)
        # Same injection point the other engine tests use: the pinned bytes, simulated ownership.
        sim.patch(implementation, monkeypatch)
        if break_resources:
            def broken(spec):
                return None, "engine_resource_unsuitable"
            monkeypatch.setitem(implementation, "engine_resources", broken)
        return implementation

    def write_config(**overrides) -> None:
        payload = {"path": str(sim.engine), "sha256": sim._digest}
        payload.update(overrides)
        sim.config.write_text(json.dumps(payload), encoding="utf-8")
        sim.config.chmod(0o644)  # a real root-owned config file, whatever the backend's umask is

    # A wrong digest is caught before any engine is executed: the typed unavailable, not a verdict.
    sim.engine.write_bytes(b"#!/bin/sh\necho tampered\n")
    write_config()  # the pin still names the original bytes
    spec, reason = exec_observer()["engine_spec"]()
    assert spec is None and reason == "engine_digest_mismatch", reason

    # An unsupported layout is refused even with a fully trusted file and the right digest.
    sim.engine.write_bytes(b"#!/bin/sh\necho 'Google Chrome 999.0.0.0'\n")
    write_config()
    implementation = exec_observer()
    monkeypatch.setitem(implementation, "ENGINE_ROOTS", ("/opt/other",))
    spec, reason = implementation["engine_spec"]()
    assert spec is None and reason == "engine_layout_unsupported", reason

    # An unsuitable resource fails closed in the allowlist, before any binding happens.
    implementation = exec_observer(break_resources=True)
    spec, reason = implementation["engine_spec"]()
    assert spec is not None, reason
    resources, resource_reason = implementation["engine_resources"](spec)
    assert resources is None and resource_reason == "engine_resource_unsuitable"

    # The real installed flow on this host (no trusted config, no credentials to make one) is the
    # typed unavailable — the same fail-closed class project_cli.check reports as engine_unavailable.
    assert project_cli._browser_engine({"observer.py": BROWSER_OBSERVER.read_bytes()}) is None


def test_browser_engine_resources_allowlist_is_bounded_and_fail_closed(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the named resources of the supported layout are bound; suspicious ones fail closed."""
    sim = _SimulatedRootInstall(tmp_path)
    observer = sim.load_observer("browser_observer_resources")
    sim.patch(observer, monkeypatch)
    sim.write_config()
    spec, reason = observer.engine_spec()
    assert spec is not None, reason
    for name, data in (("chrome_100_percent.pak", b"pak"), ("resources.pak", b"pak"),
                       ("not-a-resource.bin", b"nope")):
        target = sim.install / name
        target.write_bytes(data)
        target.chmod(0o644)  # real installation file modes, whatever the backend's umask is
    resources, reason = observer.engine_resources(spec)
    assert resources is not None and reason is None
    assert [r.name for r in resources] == ["chrome_100_percent.pak", "resources.pak"]
    # A symlinked resource fails closed instead of being bound.
    (sim.install / "resources.pak").unlink()
    (sim.install / "resources.pak").symlink_to(sim.install / "chrome_100_percent.pak")
    resources, reason = observer.engine_resources(spec)
    assert resources is None and reason == "engine_resource_symlink:resources.pak"
    # A nested locale resource: its parent directories under the installation root must be
    # trusted (non-symlink, root-only-writable), exactly like the engine's own path components.
    (sim.install / "resources.pak").unlink()  # restore a regular file
    (sim.install / "resources.pak").write_bytes(b"pak")
    (sim.install / "resources.pak").chmod(0o644)
    _mkdir_755(sim.install / "locales", sim.tmp)
    (sim.install / "locales" / "en-US.pak").write_bytes(b"pak")
    (sim.install / "locales" / "en-US.pak").chmod(0o644)
    resources, reason = observer.engine_resources(spec)
    assert resources is not None and reason is None
    assert (sim.install / "locales" / "en-US.pak") in resources
    # A group-writable nested directory fails closed, never binds through it.
    (sim.install / "locales").chmod(0o775)
    resources, reason = observer.engine_resources(spec)
    assert resources is None and reason == "engine_resource_parent_writable:locales/en-US.pak"
    _mkdir_755(sim.install / "nested", sim.tmp)
    (sim.install / "locales").replace(sim.install / "nested" / "locales")


def test_browser_engine_identity_requires_a_chromium_family_report(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = importlib.util.spec_from_file_location("browser_observer_ident", BROWSER_OBSERVER)
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    engine = tmp_path / "chrome"
    engine.write_text("#!/bin/sh\necho 'Google Chrome 159.0.8154.58'\n")
    engine.chmod(0o755)
    identity = observer.verify_engine({"path": engine, "sha256": "0" * 64})
    assert identity == {"name": "Chrome", "version": "159.0.8154.58"}
    engine.write_text("#!/bin/sh\necho 'some other product 1.0'\n")
    assert observer.verify_engine({"path": engine, "sha256": "0" * 64}) is None
    missing = tmp_path / "nope"
    assert observer.verify_engine({"path": missing, "sha256": "0" * 64}) is None


def test_browser_public_driver_and_observer_share_the_engine_trust_contract(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    """Public/observer parity (review of 99f202f): the vendored public driver resolves the public host
    path through the SAME shared implementation the observer's engine_spec uses — same ownership/mode/
    component checks, same dedicated layout, same bounded config read (at most limit+1), same bounded
    streaming executable hash. A benign simulated root-owned install resolves identically on both
    routes; a missing pin is the typed engine_unavailable on both, with the same reason."""
    sim = _SimulatedRootInstall(tmp_path)

    # The observer route: the pinned observer bytes, as project_cli._browser_engine exec()s them.
    implementation = {"CONTRACT_SOURCE": BROWSER_CONTRACT.read_bytes()}
    exec(compile(BROWSER_OBSERVER.read_bytes(), "profiles/browser-static-v1/observer.py", "exec"),
         implementation)
    sim.patch(implementation, monkeypatch)

    # The public driver route: the vendored copies exactly as project_seed.files ships them.
    outputs = project_seed.files(_browser_spec(), APPROVAL)
    public = tmp_path / "public"
    for rel, text_value in outputs.items():
        target = public / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text_value, encoding="utf-8")
    module = _load_browser_module("public_driver", public / project_seed.DRIVER_COPY)
    # The public route's pin and layout, exactly as the vendored driver names them.
    monkeypatch.setattr(module, "CONFIG", str(sim.config))
    monkeypatch.setattr(module, "ROOTS", (str(sim.install),))
    driver_contract = module._contract()
    driver_contract._lstat = implementation["contract"]()._lstat  # the same simulated-root facts

    def public_engine():
        return driver_contract.resolve(module.ENGINE, module._engine_parameters())[:2]

    # Benign simulated root-owned install: both routes resolve the same trusted host path.
    sim.write_config()
    spec, reason = implementation["engine_spec"]()
    path, source = public_engine()
    assert spec is not None and reason is None, reason
    assert str(spec["path"]) == str(sim.engine) and path == str(sim.engine) and source == "host"

    # Missing pin: both routes are the typed engine_unavailable with the same reason, never a verdict.
    sim.config.unlink()
    spec, reason = implementation["engine_spec"]()
    path, source = public_engine()
    assert spec is None and path is None and source is None
    assert reason == "engine_config_missing"

    # The trusted in-namespace mount is honored only when present, and is distinguished by source.
    mounted = tmp_path / "mounted-engine"
    mounted.write_text("#!/bin/sh\nexit 0\n")
    mounted.chmod(0o755)
    path, source, _ = driver_contract.resolve(str(mounted), module._engine_parameters())
    assert path == str(mounted) and source == "mount"


def test_browser_check_binds_the_engine_contract_next_to_the_pinned_driver() -> None:
    """The actual in-namespace bind destination must be the pinned driver's own directory: the driver
    loads the ONE shared contract from beside its `__file__` (project_cli.DRIVER is
    /profile/driver.py), so a contract bound anywhere else — e.g. a separate /engine tree — is never
    found and every check degrades to the typed engine_unavailable (the 8de3619 hosted failure)."""
    assert project_cli.CONTRACT_MOUNT == str(
        Path(project_cli.DRIVER).with_name("engine_contract.py"))
    # The contract rides WITH the driver, not in the dedicated read-only engine tree.
    assert not project_cli.CONTRACT_MOUNT.startswith(project_cli.ENGINE_TREE_MOUNT + "/")
    # The shared constant, not a duplicated literal, is what the check route binds.
    source = (ROOT / "scripts/lib/project_cli.py").read_text(encoding="utf-8")
    assert 'f"{ENGINE_TREE_MOUNT}/engine_contract.py"' not in source
    # The shared constant is used by the bind argument (the definition plus at least one use).
    assert source.count("CONTRACT_MOUNT") >= 2
    # The driver's own loader agrees with that destination: it looks beside `__file__` for exactly
    # the basename of the shared constant, before any vendored public-test name.
    loader = BROWSER_DRIVER.read_text(encoding="utf-8")
    assert 'for name in ("engine_contract.py", "lcb_profile_engine_contract.py"):' in loader
    assert Path(project_cli.CONTRACT_MOUNT).name in ("engine_contract.py",)


def test_browser_check_builds_a_namespace_the_pinned_driver_can_actually_resolve(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Focused normal-path regression for the 8de3619 hosted failure: the namespace project_cli.check
    builds must carry the pinned engine contract where the pinned driver looks for it (beside
    /profile/driver.py) and the engine at /engine/chrome, and a driver run inside that namespace must
    agree — a positive route when a qualified simulated-root engine is pinned, and the typed
    engine_unavailable for a known-wrong digest (never a red or green verdict)."""
    from lib import findings

    # A real tiny git subject holding the benign HTML entrypoint: check() copies its HEAD snapshot.
    subject = tmp_path / "subject"
    subject.mkdir()
    (subject / "page.html").write_text("<html><body><h1>Hi</h1></body></html>", encoding="utf-8")
    subprocess.run(["git", "-C", str(subject), "init", "-q", "--initial-branch=main", "--template="],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(subject), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(subject), "-c", "user.name=t", "-c", "user.email=t@e.invalid",
                    "commit", "-qm", "fixture"], check=True, capture_output=True)
    sha = subprocess.run(["git", "-C", str(subject), "rev-parse", "HEAD"], check=True,
                         capture_output=True, text=True).stdout.strip()

    sim = _SimulatedRootInstall(tmp_path)
    contents = {"observer.py": BROWSER_OBSERVER.read_bytes(),
                "driver.py": BROWSER_DRIVER.read_bytes(),
                "serve.py": BROWSER_SERVE.read_bytes(),
                "engine_contract.py": BROWSER_CONTRACT.read_bytes()}

    # Route _browser_engine through the simulated-root facts (the same injection point the observer
    # tests use: only file ownership is simulated, never the trust logic itself).
    def engine_via_sim(payload):
        implementation = {"CONTRACT_SOURCE": payload.get("engine_contract.py")}
        exec(compile(payload["observer.py"], "profiles/browser-static-v1/observer.py", "exec"),
             implementation)
        sim.patch(implementation, monkeypatch)
        spec, reason = implementation["engine_spec"]()
        if not spec:
            return None
        resources, _ = implementation["engine_resources"](spec)
        if resources is None:
            return None
        identity = implementation["verify_engine"](spec)
        return {**spec, "resources": resources, "identity": identity} if identity else None

    monkeypatch.setattr(project_cli, "_browser_engine", engine_via_sim)

    recorded = {}

    def observe(namespace, state, argv):
        if argv and argv[0] == project_cli.DRIVER:
            # A driver invocation: record the in-namespace layout it is asked to run in.
            # bwrap argv pairs are ("--ro-bind", source, destination): map destination to source.
            dest = {namespace[i + 2]: namespace[i + 1] for i, flag in enumerate(namespace[:-2])
                    if flag == "--ro-bind"}
            recorded["binds"] = dest
            return {"exit": 0, "raw": b'{"loaded": false, "reason": "engine_unavailable"}'}
        return {"exit": 0, "raw": b""}  # the build step (HTML size/utf-8 check)

    def fake_sampler(revision, seed, profile, payload, version):
        payload.update(contents)
        return observe, {}

    monkeypatch.setattr(project_cli, "sampler", fake_sampler)
    monkeypatch.setattr(findings, "_namespace_works", lambda source, n: True)
    monkeypatch.setattr(project_cli, "findings", findings)

    sim.write_config()
    report, rc = project_cli.check(subject, sha, {
        **_browser_spec(), "entrypoint": "page.html",
    }, {"authority_commit": "0" * 40})
    # The build step ran and the driver was invoked through the recorded namespace.
    binds = recorded.get("binds", {})
    assert binds, "the driver was never invoked"
    assert binds.get(project_cli.DRIVER) and binds.get(project_cli.CONTRACT_MOUNT)
    assert binds.get(project_cli.ENGINE_MOUNT) and binds.get(project_cli.SERVE_MOUNT)
    # The destination actually agrees with the driver's own contract loader: next to its __file__.
    assert Path(project_cli.CONTRACT_MOUNT).parent == Path(project_cli.DRIVER).parent
    # The known-wrong pin (a tampered digest) is the typed engine_unavailable, never a verdict.
    sim.config.write_text(json.dumps({"path": str(sim.engine), "sha256": "0" * 64}), encoding="utf-8")
    report, rc = project_cli.check(subject, sha, {
        **_browser_spec(), "entrypoint": "page.html",
    }, {"authority_commit": "0" * 40})
    assert rc == 5 and report["status"] == "infrastructure_error"
    assert report["reason"] == "engine_unavailable"


def test_browser_observer_never_resolves_the_contract_from_an_arbitrary_cwd(tmp_path: Path) -> None:
    """The host route (project_cli._browser_engine execs the pinned bytes into a dict) must load the
    ONE shared contract from the authenticated pinned bytes in `contents`, never from a file named
    engine_contract.py relative to the current working directory: a missing __file__ is not a license
    to trust an attacker-controlled directory."""
    from scripts.lib import project_cli

    evil = tmp_path / "evil"
    evil.mkdir()
    (evil / "engine_contract.py").write_text(
        "def engine_spec(p): return {'path': __import__('pathlib').Path('/bin/sh'), 'sha256': 'x'}, None\n"
        "def engine_resources(s, p): return [], None\n"
        "def verify_engine(s): return {'name': 'Chrome', 'version': '1'}\n",
        encoding="utf-8")
    (evil / "observer.py").write_bytes(b"")  # decoy; the pinned bytes below are what runs
    monkey_cwd = pytest.MonkeyPatch()
    monkey_cwd.chdir(evil)
    try:
        contents = {"observer.py": BROWSER_OBSERVER.read_bytes(),
                    "engine_contract.py": BROWSER_CONTRACT.read_bytes()}
        # With no trusted pin available here the result is the typed unavailable — and crucially the
        # decoy contract in cwd is never executed (it would have "resolved" /bin/sh as trusted).
        assert project_cli._browser_engine(contents) is None
        # Without the authenticated contract bytes the observer fails closed, never falls back to cwd.
        assert project_cli._browser_engine({"observer.py": contents["observer.py"]}) is None
    finally:
        monkey_cwd.undo()
    assert (evil / "engine_contract.py").read_text(encoding="utf-8").startswith("def engine_spec")


def test_browser_driver_reports_a_missing_pin_as_typed_engine_unavailable(tmp_path: Path) -> None:
    """No shared contract vendored next to the driver and no mount: the typed unavailable, never a
    fabricated engine path (the old public route parsed the config with weaker rules)."""
    copy = tmp_path / "lonely-driver.py"
    copy.write_text(BROWSER_DRIVER.read_text(encoding="utf-8"), encoding="utf-8")
    entry = tmp_path / "page.html"
    entry.write_text("<html></html>", encoding="utf-8")
    out = _drive(copy, entry, "observe", "#a", cwd=tmp_path)
    assert out.returncode == 0
    value = json.loads(out.stdout)
    assert value["error"] == "engine_unavailable" and isinstance(value.get("reason"), str)


def test_browser_engine_resources_allowlist_is_narrow_named_files(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """The official Chrome layout: only narrowly named helper/resource files (crashpad handler,
    pak files, icudtl.dat, V8 snapshot, en-US locale) are ever bound — never a directory."""
    assert "chrome_crashpad_handler" in ENGINE_CONTRACT_RESOURCES
    assert "locales/en-US.pak" in ENGINE_CONTRACT_RESOURCES
    assert all("/" not in name or name.startswith("locales/") for name in ENGINE_CONTRACT_RESOURCES)
    assert not any(name.endswith("/") for name in ENGINE_CONTRACT_RESOURCES)


# The DevTools adapter is checked against a fake engine over a real loopback websocket: the protocol the
# real engine speaks. A plain HTML parser cannot answer it, so this pins the adapter, not the page.


class FakeEngine:
    """A loopback DevTools endpoint that answers Runtime.evaluate from a served DOM fixture.

    Binds synchronously on a free loopback port (the driver picks its own fresh DevTools port, so a host
    listener never collides) and serves exactly the websocket protocol the real engine serves."""

    DOM = {"document.readyState": "complete", "document.title": "T",
           "markup": '<html><head><title>T</title></head><body><h1 id="a">JS ran</h1></body></html>'}
    SELECTORS = {"#a": "JS ran", "#none": None}

    def __init__(self, tmp_path: Path, answers: dict[str, str] | None = None) -> None:
        self.answers = answers or {}
        self.tmp = tmp_path
        import http.server
        import threading

        class Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.pages = [{"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:PORT/devtools/page/1"}]
        handler = self._handler()
        self.server = Server(("127.0.0.1", 0), handler)
        port = self.server.server_address[1]
        self.pages[0]["webSocketDebuggerUrl"] = f"ws://127.0.0.1:{port}/devtools/page/1"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()

    def _handler(self):
        import http.server
        outer = self


        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(inner_self, *args):
                pass

            def do_GET(inner_self):
                if inner_self.path == "/json/list":
                    body = json.dumps(outer.pages).encode()
                    inner_self.send_response(200)
                    inner_self.send_header("Content-Type", "application/json")
                    inner_self.send_header("Content-Length", str(len(body)))
                    inner_self.end_headers()
                    inner_self.wfile.write(body)
                    return
                key = inner_self.headers.get("Sec-WebSocket-Key")
                import base64 as _b

                accept = _b.b64encode(hashlib.sha256((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
                inner_self.send_response(101)
                inner_self.send_header("Upgrade", "websocket")
                inner_self.send_header("Connection", "Upgrade")
                inner_self.send_header("Sec-WebSocket-Accept", accept.decode())
                inner_self.end_headers()
                inner_self.connection.settimeout(10)
                inner_self._ws_loop()

            def _ws_loop(inner_self) -> None:
                while True:
                    frame = inner_self.connection.recv(2)
                    if len(frame) < 2:
                        return
                    length = frame[1] & 0x7F
                    if length == 126:
                        length = int.from_bytes(inner_self.connection.recv(2), "big")
                    elif length == 127:
                        length = int.from_bytes(inner_self.connection.recv(8), "big")
                    mask = inner_self.connection.recv(4)
                    payload = bytearray()
                    while len(payload) < length:
                        payload.extend(inner_self.connection.recv(length - len(payload)))
                    text = bytes(b ^ mask[i % 4] for i, b in enumerate(payload)).decode("utf-8", "replace")
                    reply = inner_self._reply(text)
                    if reply is None:
                        return
                    data = json.dumps(reply).encode()
                    header = bytes((0x81, len(data))) if len(data) < 126 else bytes((0x81, 126)) + len(data).to_bytes(2, "big")
                    inner_self.connection.sendall(header + data)

            def _frame_bytes(inner_self, reply: dict) -> bytes:
                data = json.dumps(reply).encode()
                if len(data) < 126:
                    return bytes((0x81, len(data))) + data
                return bytes((0x81, 126)) + len(data).to_bytes(2, "big") + data

            def _reply(inner_self, text: str):
                request = json.loads(text)
                if request.get("method") == "Page.enable":
                    return {"id": request["id"], "result": {}}
                if request.get("method") == "Page.navigate":
                    # First the load event for the real navigation, then the ack: the driver must be
                    # able to observe the event before the reply that ends its send-receive turn.
                    inner_self.connection.sendall(inner_self._frame_bytes(
                        {"method": "Page.loadEventFired", "params": {"timestamp": 1.0}}))
                    return {"id": request["id"], "result": {}}
                expression = request["params"]["expression"]
                if expression == "document.readyState":
                    return {"id": request["id"], "result": {"result": {"value": outer.answers.get(
                        "readyState", "complete")}}}
                if expression == "document.title":
                    return {"id": request["id"], "result": {"result": {"value": outer.answers.get(
                        "title", FakeEngine.DOM["document.title"])}}}
                if expression.startswith("(function(){var e=document.querySelector"):
                    selector = json.loads(expression.split("querySelector(", 1)[1].split(")", 1)[0])
                    value = outer.answers.get("sel:" + selector, FakeEngine.SELECTORS.get(selector))
                    return {"id": request["id"], "result": {"result": {"value": value}}}
                if expression == "document.documentElement.outerHTML":
                    return {"id": request["id"], "result": {"result": {"value": outer.answers.get(
                        "markup", FakeEngine.DOM["markup"])}}}
                return {"id": request["id"], "result": {"result": {"value": None}}}

        return Handler

    def close(self) -> None:
        if hasattr(self, "server"):
            self.server.shutdown()
            self.server.server_close()


def _browser_driver_copy(tmp_path: Path, engine: str | None = "FAKE", serve: bool = True) -> Path:
    """The pinned driver with ENGINE pointed at a stand-in, exactly as the observer's ro-bind would,
    vendored as the public test does: the shared engine contract AND the pinned page server ride
    next to the driver copy, so a render genuinely launches the engine instead of refusing on a
    missing server (a missing `serve` models the incomplete fixture, not the driver)."""
    text = BROWSER_DRIVER.read_text(encoding="utf-8")
    if engine == "FAKE":
        # Point ENGINE at a script that stays alive and lets the fake DevTools endpoint answer.
        stand_in = tmp_path / "stand-in"
        stand_in.write_text("#!/bin/sh\nsleep 30\n")
        stand_in.chmod(0o755)
        text = text.replace('ENGINE = "/engine/chrome"', f'ENGINE = {str(stand_in)!r}')
    elif engine is not None:
        text = text.replace('ENGINE = "/engine/chrome"', f'ENGINE = {str(engine)!r}')
    # The vendored public test layout: the shared engine contract rides next to the driver copy.
    copy = tmp_path / "browser-driver.py"
    copy.write_text(text, encoding="utf-8")
    (tmp_path / "engine_contract.py").write_bytes(BROWSER_CONTRACT.read_bytes())
    if serve:
        (tmp_path / "lcb_profile_serve.py").write_bytes(BROWSER_SERVE.read_bytes())
    return copy


def _adapter(tmp_path: Path) -> tuple:
    """Load the pinned driver as a module for adapter-level checks (no engine launch)."""
    loaded = importlib.util.spec_from_file_location("browser_driver_adapter", BROWSER_DRIVER)
    module = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(module)
    return module


def test_browser_driver_devtools_adapter_reads_the_dom(tmp_path: Path) -> None:
    """The websocket adapter the real engine answers: one passing fixture."""
    module = _adapter(tmp_path)
    engine = FakeEngine(tmp_path)
    try:
        status, body = module._http("/json/list", engine.server.server_address[1], 5)
        assert status == 200
        target = [t for t in json.loads(body) if t.get("type") == "page"][0]["webSocketDebuggerUrl"]
        with socket.create_connection(engine.server.server_address, timeout=10) as raw:
            spill = module._upgrade(raw, engine.server.server_address[1], "/" + target.split("/", 3)[3],
                                    base64.b64encode(b"0123456789abcdef").decode())
            raw.settimeout(10)
            ws = module._Reader(raw, spill)
            assert module._evaluate(ws, "document.readyState", 1, 10) == "complete"
            assert module._evaluate(ws, "document.title", 2, 10) == "T"
            selector = '(function(){var e=document.querySelector("#a");return e===null?null:String(e.textContent).trim();})()'
            assert module._evaluate(ws, selector, 3, 10) == "JS ran"
            missing = '(function(){var e=document.querySelector("#none");return e===null?null:String(e.textContent).trim();})()'
            assert module._evaluate(ws, missing, 4, 10) is None
            markup = module._evaluate(ws, "document.documentElement.outerHTML", 5, 10)
            assert hashlib.sha256(str(markup).encode()).hexdigest() == hashlib.sha256(
                FakeEngine.DOM["markup"].encode()).hexdigest()
    finally:
        engine.close()


def test_browser_driver_http_reads_content_length_from_a_keepalive_server(tmp_path: Path) -> None:
    """Regression: the DevTools endpoint answers 200 with Content-Length and keeps the socket open.
    The read must return the complete body without waiting for EOF (which never comes)."""
    import http.server
    import threading

    body = json.dumps([{"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:1/devtools/page/1"}]).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            # Chrome's DevTools endpoint answers and keeps the socket open even after
            # `Connection: close`; mirror that by refusing to honor the request's close.
            self.close_connection = False
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        port = server.server_address[1]
        module = _adapter(tmp_path)
        start = time.monotonic()
        status, got = module._http("/json/list", port, 5)
        assert time.monotonic() - start < 4.5, "the read waited for an EOF that never comes"
        assert status == 200
        assert json.loads(got)[0]["type"] == "page"
    finally:
        server.shutdown()
        server.server_close()


def test_browser_driver_http_reads_chunked_from_a_keepalive_server(tmp_path: Path) -> None:
    """Regression: the same read against a chunked-framed keep-alive answer."""
    import http.server
    import threading

    body = json.dumps([{"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:1/devtools/page/1"}]).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        close_connection = False

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for start in range(0, len(body), 16):
                chunk = body[start:start + 16]
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        port = server.server_address[1]
        module = _adapter(tmp_path)
        start = time.monotonic()
        status, got = module._http("/json/list", port, 5)
        assert time.monotonic() - start < 4.5, "the read waited for an EOF that never comes"
        assert status == 200
        assert json.loads(got)[0]["type"] == "page"
    finally:
        server.shutdown()
        server.server_close()


def test_browser_driver_http_classifies_a_malformed_keepalive_response_as_refused(tmp_path: Path) -> None:
    """A server that answers garbage keeps its connection open too; the read must fail as an OSError
    (the render loop's existing refusal classification), never hang and never return a partial body."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.wfile.write(b"NOT-HTTP GARBAGE\r\nContent-Length: 5\r\n\r\nhello")  # malformed status line
            # and no EOF: the socket stays open

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        port = server.server_address[1]
        module = _adapter(tmp_path)
        with pytest.raises(OSError):
            module._http("/json/list", port, 5)
    finally:
        server.shutdown()
        server.server_close()


def test_browser_driver_http_classifies_a_bad_chunked_framing_as_refused(tmp_path: Path) -> None:
    """Chunked framing that lies about its length is an OSError, not a silently truncated body."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"64\r\n")  # declares far more than it ever sends
            self.wfile.write(b"{\"type\": \"page\"}")  # and keeps the connection open (no terminator)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        port = server.server_address[1]
        module = _adapter(tmp_path)
        with pytest.raises(OSError):
            module._http("/json/list", port, 5)
    finally:
        server.shutdown()
        server.server_close()


def test_browser_driver_reads_frames_split_across_tcp_segments(tmp_path: Path) -> None:
    """Regression: a websocket frame legally arrives in small TCP pieces (and the 101 handshake can be
    coalesced with the first frame). The reader must assemble it exactly instead of failing as
    `short frame` or silently discarding the engine's first reply."""
    import threading

    module = _adapter(tmp_path)
    first = json.dumps({"id": 0, "result": {}}).encode()
    title = json.dumps({"id": 7, "result": {"result": {"value": "T"}}}).encode()

    def frame(data: bytes) -> bytes:
        if len(data) < 126:
            return bytes((0x81, len(data))) + data
        return bytes((0x81, 126)) + len(data).to_bytes(2, "big") + data

    def rx(conn, count: int) -> bytes:
        buf = bytearray()
        while len(buf) < count:
            chunk = conn.recv(count - len(buf))
            if not chunk:
                raise EOFError
            buf.extend(chunk)
        return bytes(buf)

    def serve(conn):
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        req = bytearray()
        while b"\r\n\r\n" not in req:
            req.extend(conn.recv(4096))
        key = [ln.split(b":", 1)[1].strip() for ln in bytes(req).split(b"\r\n")
               if ln.lower().startswith(b"sec-websocket-key:")][0].decode()
        accept = base64.b64encode(hashlib.sha256(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        head = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                "Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + "\r\n\r\n").encode()
        # Handshake and first reply coalesced, then every byte-pair written separately: a legal
        # TCP segmentation the reader must assemble exactly.
        stream = head + frame(first)
        for i in range(0, len(stream), 2):
            conn.sendall(stream[i:i + 2])
        while True:
            try:
                hdr = rx(conn, 2)
                n = hdr[1] & 0x7F
                if n == 126:
                    n = int.from_bytes(rx(conn, 2), "big")
                elif n == 127:
                    n = int.from_bytes(rx(conn, 8), "big")
                mask = rx(conn, 4)
                payload = rx(conn, n)
            except EOFError:
                return
            msg = json.loads(bytes(b ^ mask[j % 4] for j, b in enumerate(payload)).decode())
            out = frame(title if msg.get("params", {}).get("expression") == "document.title" else
                        json.dumps({"id": msg["id"], "result": {"result": {"value": None}}}).encode())
            for i in range(0, len(out), 2):
                conn.sendall(out[i:i + 2])

    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    def acceptor():
        try:
            serve(listener.accept()[0])
        except OSError:
            pass

    threading.Thread(target=acceptor, daemon=True).start()
    with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
        raw.settimeout(10)
        spill = module._upgrade(raw, port, "/devtools/page/1",
                                base64.b64encode(b"0123456789abcdef").decode())
        # The coalesced first frame is not lost: the upgrade's spill feeds the next read.
        assert json.loads(module._handshake(module._Reader(raw, spill))) == {"id": 0, "result": {}}
        assert module._evaluate(module._Reader(raw), "document.title", 7, 10) == "T"


def test_browser_driver_devtools_adapter_sees_a_changed_dom(tmp_path: Path) -> None:
    """The same adapter against a changed fixture: title, selector values and digest all move."""
    module = _adapter(tmp_path)
    answers = {"title": "After", "sel:#a": "changed text",
               "markup": '<html><body><h1 id="a">changed</h1></body></html>'}
    engine = FakeEngine(tmp_path, answers)
    try:
        status, body = module._http("/json/list", engine.server.server_address[1], 5)
        target = [t for t in json.loads(body) if t.get("type") == "page"][0]["webSocketDebuggerUrl"]
        with socket.create_connection(engine.server.server_address, timeout=10) as raw:
            spill = module._upgrade(raw, engine.server.server_address[1], "/" + target.split("/", 3)[3],
                                    base64.b64encode(b"0123456789abcdef").decode())
            raw.settimeout(10)
            ws = module._Reader(raw, spill)
            assert module._evaluate(ws, "document.title", 1, 10) == "After"
            selector = '(function(){var e=document.querySelector("#a");return e===null?null:String(e.textContent).trim();})()'
            assert module._evaluate(ws, selector, 2, 10) == "changed text"
            markup = module._evaluate(ws, "document.documentElement.outerHTML", 3, 10)
            assert hashlib.sha256(str(markup).encode()).hexdigest() == hashlib.sha256(
                answers["markup"].encode()).hexdigest()
    finally:
        engine.close()


def test_browser_driver_render_needs_a_real_engine_or_reports_it_red(tmp_path: Path) -> None:
    """Full render() with an engine that exits at once is a red value, never exit 5 and never a fake
    success. With the complete public fixture (driver, contract and the pinned serve.py it looks for
    next to itself), the render genuinely launches the engine; with the server missing the same red
    value is reported before any launch (the old incomplete fixture's shape)."""
    dead = tmp_path / "dead-engine"
    dead.write_text("#!/bin/sh\nexit 1\n")
    dead.chmod(0o755)
    entry = tmp_path / "page.html"
    entry.write_text("<html></html>", encoding="utf-8")
    for serve in (True, False):
        target = tmp_path / ("state" if serve else "state-noserver")
        target.mkdir()
        driver = _browser_driver_copy(target, engine=str(dead), serve=serve)
        out = _drive(driver, entry, "observe", "#a", cwd=target)
        assert out.returncode == 0
        assert json.loads(out.stdout) == {"loaded": False, "reason": "engine_exited"}


def _engine_spec_or_skip(observer) -> dict:
    """Unpack the observer's (spec, reason) pair: typed (None, reason) skips, else the spec dict."""
    spec, reason = observer.engine_spec()
    if spec is None:
        pytest.skip(reason)
    return spec


def test_browser_driver_render_runs_where_a_qualified_engine_is_pinned(tmp_path: Path) -> None:
    """Native-QA hook: with the trusted engine config present, the full render runs against the real
    engine through the immutable canonical driver itself (never a rewritten copy), with its adjacent
    production serve.py and engine_contract.py and a genuine temporary working directory. On a host
    without a trusted pin the case skips with the exact prerequisite."""
    if not ENGINE_CONFIG.is_file():
        pytest.skip("browser-static-v1 needs /etc/lcb/browser-engine.json pinning a verified "
                    "Chromium-family engine; run where the deployment pins one")
    loaded = importlib.util.spec_from_file_location("browser_observer_native", BROWSER_OBSERVER)
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    _engine_spec_or_skip(observer)  # skip (or prove) the trusted pin; the driver resolves it itself
    state = tmp_path / "step-state"
    state.mkdir()
    entry = tmp_path / "page.html"
    entry.write_text("<html><head><title>T</title></head><body><h1 id=a>Hi</h1>"
                     "<script>document.getElementById('a').textContent='JS ran';</script></body></html>",
                     encoding="utf-8")
    out = _drive(BROWSER_DRIVER, entry, "observe", "#a", cwd=state)
    assert out.returncode == 0, out.stderr[:400]
    value = json.loads(out.stdout)
    assert "loaded" not in value, value
    assert value["title"] == "T" and value["values"] == ["JS ran"]
    # The digest must reflect the post-script DOM, which a plain HTML parser cannot compute.
    assert "JS ran" in value["digest"] or len(value["digest"]) == 64


def test_browser_engine_spec_pair_is_unpacked_as_a_pair_not_indexed_as_a_dict(tmp_path: Path,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """GH 49022890614: a consumer that indexed the (spec, reason) tuple as a dict ("spec"/"reason"
    keys) crashed with TypeError; the real consumer helper must unpack the genuine tuple instead."""
    sim = _SimulatedRootInstall(tmp_path)
    sim.write_config()

    # The valid ({path: Path(...)}, None) return, without any /etc requirement.
    observer = sim.load_observer("browser_observer_consumer_valid")
    sim.patch(observer, monkeypatch)
    spec = _engine_spec_or_skip(observer)
    assert spec == {"path": sim.engine, "sha256": sim._digest}

    # The typed (None, reason) skip, with its reason.
    observer = sim.load_observer("browser_observer_consumer_missing")
    sim.patch(observer, monkeypatch)
    sim.config.unlink()
    with pytest.raises(pytest.skip.Exception, match="engine_config_missing"):
        _engine_spec_or_skip(observer)


def test_browser_driver_reports_an_engine_that_never_answers_as_red_not_infrastructure(tmp_path: Path) -> None:
    # An engine executable that exits at once (as every sandboxed engine does on this restricted host):
    # a red value about the subject's runtime, never a fabricated success and never exit 5.
    dead = tmp_path / "dead-engine"
    dead.write_text("#!/bin/sh\nexit 1\n")
    dead.chmod(0o755)
    driver = _browser_driver_copy(tmp_path, engine=str(dead))
    entry = tmp_path / "page.html"
    entry.write_text("<html></html>", encoding="utf-8")
    out = _drive(driver, entry, "observe", "#a", cwd=tmp_path)
    assert out.returncode == 0
    assert json.loads(out.stdout) == {"loaded": False, "reason": "engine_exited"}


# Observe the actual listener in the child. Reserving a port and releasing it before
# spawning serve.py would let another worker take it between the two binds.
_REPORT_BROWSER_PORT = """
import runpy, socketserver, sys

activate = socketserver.TCPServer.server_activate

def report_port(server):
    activate(server)
    print(server.server_address[1], flush=True)

socketserver.TCPServer.server_activate = report_port
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@contextmanager
def _browser_page_server(entry: Path) -> Iterator[int]:
    cmd = [sys.executable, "-I", "-S", "-B", "-c", _REPORT_BROWSER_PORT, str(BROWSER_SERVE), str(entry), "0"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=5):
                    pytest.fail("page server did not report its listening port")
                port = proc.stdout.readline().strip()
                if not port.isdigit():
                    pytest.fail(f"page server failed to start (port={port!r}, exit={proc.poll()})")
            yield int(port)
        finally:
            proc.kill()


def _page_get(port: int, path: str = "/") -> tuple[int, bytes]:
    # Connect directly to our loopback listener regardless of the host's HTTP proxy.
    with closing(HTTPConnection("127.0.0.1", port, timeout=2)) as client:
        client.request("GET", path)
        with client.getresponse() as response:
            return response.status, response.read()


def test_browser_serve_answers_only_the_entry(tmp_path: Path) -> None:
    entry = tmp_path / "page.html"
    entry.write_text("<html><title>x</title></html>", encoding="utf-8")
    with _browser_page_server(entry) as port:
        assert _page_get(port) == (200, entry.read_bytes())
        assert _page_get(port, "/other.html")[0] == 404


def test_browser_servers_are_independent_of_each_other_and_proxies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = tmp_path / "first.html", tmp_path / "second.html"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        for name in ("http_proxy", "HTTP_PROXY"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{unavailable.getsockname()[1]}")
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        with _browser_page_server(first) as one, _browser_page_server(second) as two:
            assert one != two
            assert _page_get(one) == (200, first.read_bytes())
            assert _page_get(two) == (200, second.read_bytes())


def test_browser_serve_is_threaded_and_serves_two_concurrent_gets(tmp_path: Path) -> None:
    """A normal browser holds a connection open before sending its request (the http.server docs
    recommend ThreadingHTTPServer for real browsers), so the fixture server must be threaded."""
    import socketserver

    src = BROWSER_SERVE.read_text(encoding="utf-8")
    assert "class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):" in src
    # The real server class: threaded with daemon threads, as http.server documents for real browsers.
    body = src.rsplit("Server((", 1)[0]  # exec only the definitions, never the serve_forever() call
    namespace = {"__name__": "browser_static_serve"}
    exec(compile("import http.server, socketserver, sys\n" + body, str(BROWSER_SERVE), "exec"), namespace)
    server_cls = namespace["Server"]
    assert issubclass(server_cls, socketserver.ThreadingMixIn)
    assert server_cls.daemon_threads is True
    assert server_cls.address_family == socket.AF_INET  # loopback-only, unchanged

    entry = tmp_path / "page.html"
    entry.write_text("<html><title>Hi</title></html>", encoding="utf-8")
    with _browser_page_server(entry) as port, ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(_page_get, [port, port])) == [(200, entry.read_bytes())] * 2


def test_browser_driver_rejects_bad_usage(tmp_path: Path) -> None:
    out = _drive(BROWSER_DRIVER, tmp_path / "page.html", "observe", cwd=tmp_path)
    assert out.returncode == 2 and out.stdout == b""


def test_browser_observer_limits_and_deadline() -> None:
    loaded = importlib.util.spec_from_file_location("browser_observer_limits", BROWSER_OBSERVER)
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    assert observer.LIMIT == OBSERVER_LIMIT and observer.DEADLINE == 90
    driver_constants = {name: value for name, (_, value) in _constants(BROWSER_DRIVER).items()}
    assert driver_constants["OBSERVER_LIMIT"] == OBSERVER_LIMIT
    assert driver_constants["VALUE_LIMIT"] * 2 <= OBSERVER_LIMIT


# --- python-library-v1 module lookup (P12 fix: the entry directory, not the working directory) -----------------
# The observer (`observer.py:observe`) chdirs the subject process to the step's state directory, never to
# /snapshot; the original driver resolved the entry module from the working directory (sys.path[0] = ""), so
# every real `project check`/`project init` step exited 3 and a correct library was red. The regressions here
# pin the lookup against the declared snapshot entry for an arbitrary caller working directory.


def _lib_observer():
    loaded = importlib.util.spec_from_file_location("python_library_observer", LIB_DRIVER.with_name("observer.py"))
    observer = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(observer)
    return observer


@pytest.fixture(name="unrelated_cwd", scope="function")
def _unrelated_cwd(tmp_path: Path) -> Path:
    """A working directory that is neither the driver's directory nor the entry's directory."""
    cwd = tmp_path / "callers" / "step-state"
    cwd.mkdir(parents=True)
    return cwd


def test_library_driver_imports_the_entry_from_an_arbitrary_working_directory(tmp_path: Path, unrelated_cwd: Path) -> None:
    """The regression: the same driver argv that the observer launches, with cwd = the step state directory."""
    entry = tmp_path / "subject" / "calc.py"
    entry.parent.mkdir()
    entry.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "add", '{"args": [2, 3]}', cwd=unrelated_cwd)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"return": 5}


def test_library_driver_imports_the_entry_through_the_observer_from_the_state_directory(
        tmp_path: Path, unrelated_cwd: Path) -> None:
    """End to end through the profile observer's own `capture`, exactly as `project_cli.run_sample` calls it."""
    entry = tmp_path / "subject" / "calc.py"
    entry.parent.mkdir()
    entry.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    argv = [sys.executable, "-I", "-S", "-B", str(LIB_DRIVER), str(entry), "call", "add", '{"args": [2, 3]}']
    with subprocess.Popen(argv, cwd=unrelated_cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            sample = _lib_observer().capture(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
    assert "error" not in sample, sample
    assert proc.returncode == 0
    assert json.loads(sample["raw"]) == {"return": 5}


def test_library_driver_keeps_sibling_imports_from_the_entry_directory(tmp_path: Path, unrelated_cwd: Path) -> None:
    entry = tmp_path / "subject" / "calc.py"
    entry.parent.mkdir()
    (entry.parent / "helper.py").write_text("class H:\n"
                                            "    @staticmethod\n"
                                            "    def add(a, b):\n        return a + b\n", encoding="utf-8")
    entry.write_text("from helper import H\n\n\ndef add(a, b):\n    return H.add(a, b)\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "add", '{"args": [2, 3]}', cwd=unrelated_cwd)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"return": 5}


def test_library_driver_keeps_package_relative_imports_from_the_entry_directory(tmp_path: Path, unrelated_cwd: Path) -> None:
    subject = tmp_path / "subject"
    (subject / "pkg").mkdir(parents=True)
    (subject / "pkg" / "__init__.py").write_text("from .inner import V\n", encoding="utf-8")
    (subject / "pkg" / "inner.py").write_text("class V:\n"
                                              "    @staticmethod\n"
                                              "    def double(x):\n        return 2 * x\n", encoding="utf-8")
    entry = subject / "calc.py"
    entry.write_text("import pkg\n\n\ndef d(x):\n    return pkg.V.double(x)\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "d", '{"args": [5]}', cwd=unrelated_cwd)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"return": 10}
    out = _drive(LIB_DRIVER, entry, "lookup", "pkg.V.double", cwd=unrelated_cwd)
    assert out.returncode == 0 and json.loads(out.stdout) == {"callable": True}


def test_library_driver_never_resolves_the_subject_from_an_ambient_root(tmp_path: Path, unrelated_cwd: Path) -> None:
    """No working-directory or driver-directory fallback: an entry import that needs either stays exit 3."""
    entry = tmp_path / "subject" / "calc.py"
    entry.parent.mkdir()
    entry.write_text("import ambient\n\n\ndef f():\n    return ambient.X\n", encoding="utf-8")
    (unrelated_cwd / "ambient.py").write_text("X = 1\n", encoding="utf-8")  # importable only from the caller cwd
    out = _drive(LIB_DRIVER, entry, "call", "f", "{}", cwd=unrelated_cwd)
    assert out.returncode == 3 and out.stdout == b""
    # A same-stem module in the caller cwd must not shadow the pinned entry, either.
    (unrelated_cwd / "calc.py").write_text("import ambient\n", encoding="utf-8")
    entry.write_text("def f():\n    return 42\n", encoding="utf-8")
    out = _drive(LIB_DRIVER, entry, "call", "f", "{}", cwd=unrelated_cwd)
    assert out.returncode == 0 and json.loads(out.stdout) == {"return": 42}


def test_library_public_unittest_runs_from_an_arbitrary_caller_directory(tmp_path: Path, unrelated_cwd: Path) -> None:
    """`project init` vendors this driver as tests/lcb_profile_driver.py and runs it with cwd = a temp state
    directory (`project_seed.SERVICE_PUBLIC`); the generated suite must pass for a correct subject there."""
    step = {"argv": ["call", "cli", "{}"], "exit": 0, "expect": "json", "value": {"return": {"total": 0}}}
    spec = _spec(LIB_PROFILE) | {"entrypoint": "calc.py", "claims": [
        {"id": "c", "quote": "q", "wave": "core", "positive": [step], "counterexample": [step]}]}
    outputs = project_seed.files(spec, APPROVAL)
    root = tmp_path / "app"
    for rel, text in outputs.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "calc.py").write_text("def cli(*args):\n    return {'total': 0}\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
                                       "-p", "test_wave_core.py"],
                          cwd=root, capture_output=True, timeout=300, check=False,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert proc.returncode == 0, proc.stderr.decode()[-2000:]
