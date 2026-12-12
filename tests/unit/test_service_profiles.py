"""Unit tests for the P11.U7 service profiles: per-profile pin sets, generated files and the two drivers.

The drivers run on the host here (no Bubblewrap), so their protocol is checked without a namespace; the
acceptance file covers the pinned, namespaced path end to end.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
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
    """Version 2.1 keeps the three original profiles and adds `python-library-v1`; 2.0 stays byte-frozen."""
    v21 = json.loads((ROOT / "schemas/project_spec-v2.1.schema.json").read_text(encoding="utf-8"))
    assert v21["properties"]["version"] == {"const": "2.1"}
    assert v21["properties"]["profile"]["enum"] == [
        "cli-json-v1", "http-sqlite-v1", "queue-worker-v1", LIB_PROFILE]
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
