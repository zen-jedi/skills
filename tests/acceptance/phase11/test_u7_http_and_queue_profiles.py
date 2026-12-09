"""P11.U7: clean-room `http-sqlite-v1` and `queue-worker-v1` profiles for `project init/check/accept --spec`.

Closes the "three topologies" requirement of `docs/specs/phase-9.md:214` (one `cli-json-v1` topology so far).

Pin contract (with P11.U0 applied): `cli-json-v1` keeps `observer-pins.json` and its closed 15-key set exactly
as the frozen `Owner.pin` helpers write it; each service profile is pinned in its own authority file
`observer-pins.<profile>.json` whose closed key set is `checker_paths(seed=True, profile=<profile>)` (the same
lib files and schemas plus that profile's `observer.py` and `driver.py`).

Planted controls: an HTTP service that drops its table on start or never commits loses data across the restart
between steps (`persist` red); a worker that applies a redelivered message twice is red on `dedupe`; a worker that
acks before it persists loses the message at `crash-on-ack` (`crash` red); stray, missing, cli-shaped and
tampered pins give exit 5 `observer_pin_mismatch` / `missing_checker:driver.py`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from p11_helpers import LCB, PY, ROOT, clean_env, collected, commit, git, lcb, new_repo, write

SERVICE_PROFILES = ("http-sqlite-v1", "queue-worker-v1")
LIB_NAMES = ("release", "project", "project_cli", "project_spec", "schema_check", "findings", "git_ops",
             "approval", "policy", "sandbox", "alignment")
CLI_SEED_KEYS = {n + ".py" for n in (*LIB_NAMES, "project_seed")} | {
    "observer.py", "project_spec.schema.json", "alignment_review.schema.json"}


def _bwrap_works() -> bool:
    if shutil.which("bwrap") is None:
        return False
    probe = ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "/bin/true"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="needs `bwrap` that can create a user namespace")


def _service_keys(seed: bool = True) -> set[str]:
    names = {n + ".py" for n in LIB_NAMES} | ({"project_seed.py"} if seed else set())
    return names | {"observer.py", "driver.py", "project_spec.schema.json", "alignment_review.schema.json"}


# --- fixtures: a packed installation, an owner authority with per-profile pins -------------------------------


@pytest.fixture(name="u7_packed", scope="session")
def _packed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("u7_bundle") / "lcb"
    home = tmp_path_factory.mktemp("u7_home")
    lcb(ROOT, "pack", "--target", "bare", "--format", "dir", "--output", dest, rc=0, home=home, cwd=ROOT)
    return dest


class Owner:
    def __init__(self, where: Path, bundle: Path) -> None:
        self.home = where / "home"
        self.env = clean_env(self.home)
        self.env.pop("SSH_AUTH_SOCK", None)
        self.install = where / "lcb"
        shutil.copytree(bundle, self.install)
        self.bin = self.install / "scripts/lcb.py"
        self.authority = new_repo(self.install / "project-approvals")
        self.key = where / "owner-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       env=self.env, check=True)
        policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [], "locked_tests": [],
                  "protected_paths": [], "approvers": ["owner " + self.key.with_suffix(".pub").read_text().strip()]}
        write(self.authority, ".lcb-policy.json", json.dumps(policy))
        self.pin()
        commit(self.authority, "Owner provisioning")
        self.path = where / "spec.json"

    def _digests(self, files: list[Path]) -> dict[str, str]:
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}

    def pin(self) -> None:
        lib = [self.install / "scripts/lib" / (n + ".py") for n in (*LIB_NAMES, "project_seed")]
        schemas = [self.install / "schemas/project_spec.schema.json",
                   self.install / "schemas/alignment_review.schema.json"]
        cli = self._digests([*lib, self.install / "profiles/cli-json-v1/observer.py", *schemas])
        write(self.authority, "observer-pins.json", json.dumps(cli))
        for profile in SERVICE_PROFILES:
            base = self.install / "profiles" / profile
            pins = self._digests([*lib, base / "observer.py", base / "driver.py", *schemas])
            write(self.authority, f"observer-pins.{profile}.json", json.dumps(pins))

    def sign(self, spec: dict) -> str:
        self.path.write_bytes((json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode())
        digest = hashlib.sha256(b"lcb-project-spec-v2\0" + self.path.read_bytes()).hexdigest()
        git(self.authority, "-c", "gpg.format=ssh", "-c", f"user.signingkey={self.key}", "tag", "-s", "-f",
            "-m", f"lcb-approve {digest}", spec["approval_tag"], env=self.env)
        return digest

    def cli(self, repo: Path, operation: str, *args: object, rc: int | None = None) -> tuple[int, dict]:
        return lcb(repo, "project", operation, "--spec", self.path, *args, rc=rc, lcb_path=self.bin,
                   env=self.env, cwd=repo.parent)


@pytest.fixture(name="owner")
def _owner(tmp_path: Path, u7_packed: Path) -> Owner:
    return Owner(tmp_path, u7_packed)


def _step(argv: list[str], value: object = None, exit: int = 0) -> dict:
    return {"argv": argv, "exit": exit, "expect": "empty" if value is None else "json", "value": value}


def _spec(profile: str, entry: str, claims: list[tuple[str, str, list, list]]) -> dict:
    return {
        "version": "2.0", "profile": profile, "entrypoint": entry, "approval_tag": f"owner/{profile}",
        "source": " ".join(c[1] for c in claims), "decisions": [{"question": "Runtime?", "answer": "Python"}],
        "assumptions": [], "waves": [{"id": "core", "paths": [entry], "depends_on": []}],
        "claims": [{"id": c[0], "quote": c[1], "wave": "core", "positive": c[2], "counterexample": c[3]}
                   for c in claims],
    }


# --- http-sqlite-v1 subjects -----------------------------------------------------------------------------------

ITEM = {"id": "a", "v": 1}


def _http_spec() -> dict:
    req = ["request"]
    return _spec("http-sqlite-v1", "service.py", [
        ("health", "Answer readiness on the health route.",
         [_step([*req, "GET", "/health"], {"status": 200, "body": {"ok": True}})],
         [_step([*req, "GET", "/nowhere"], {"status": 404, "body": None})]),
        ("persist", "Keep stored items across restarts.",
         [_step([*req, "PUT", "/items/a", '{"v": 1}'], {"status": 201, "body": ITEM}),
          _step([*req, "GET", "/items/a"], {"status": 200, "body": ITEM})],
         [_step([*req, "GET", "/items/a"], {"status": 404, "body": None})]),
        ("migrate", "Migrate the schema once to version one.",
         [_step([*req, "GET", "/health"], {"status": 200, "body": {"ok": True}}),
          _step(["schema"], {"user_version": 1, "tables": ["items"]})],
         [_step(["schema"], {"database": "missing"})]),
    ])


HTTP_SERVICE = '''import json
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


def connect():
    conn = sqlite3.connect("app.sqlite3")
    if conn.execute("PRAGMA user_version").fetchone()[0] < 1:
        conn.execute("CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    return conn  # MIGRATE_HOOK


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, value=None):
        data = b"" if value is None else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ok": True})
        if self.path.startswith("/items/"):
            key = self.path[len("/items/"):]
            row = CONN.execute("SELECT body FROM items WHERE id = ?", (key,)).fetchone()
            return self.reply(200, {"id": key, **json.loads(row[0])}) if row else self.reply(404)
        return self.reply(404)

    def do_PUT(self):
        if not self.path.startswith("/items/"):
            return self.reply(404)
        key = self.path[len("/items/"):]
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        CONN.execute("INSERT OR REPLACE INTO items VALUES (?, ?)", (key, body.decode()))
        CONN.commit()  # COMMIT_HOOK
        return self.reply(201, {"id": key, **json.loads(body)})


if sys.argv[1:2] == ["serve"]:
    CONN = connect()
    HTTPServer(("127.0.0.1", int(sys.argv[2])), Handler).serve_forever()
else:
    sys.exit(2)
'''

HTTP_MUTANTS = {
    # Re-migrates destructively on every start: the migration is not durable, so data is gone after a restart.
    "drop_on_start": ("    return conn  # MIGRATE_HOOK",
                      '    conn.execute("DELETE FROM items")\n    conn.commit()\n    return conn'),
    # Never commits the write: the hard kill between steps discards it.
    "no_commit": ("        CONN.commit()  # COMMIT_HOOK", "        pass"),
}


# --- queue-worker-v1 subjects ----------------------------------------------------------------------------------


def _queue_spec() -> dict:
    def deliver(msg_id: str, n: int, kind: str = "deliver", value: object = None) -> dict:
        return _step([kind, msg_id, json.dumps({"n": n})], value or {"acked": True, "exit": 0})

    def total(n: int) -> dict:
        return _step(["cli", "query"], {"total": n})

    return _spec("queue-worker-v1", "worker.py", [
        ("ack", "Acknowledge each message after storing it.",
         [deliver("m1", 2), total(2)], [total(0)]),
        ("dedupe", "Apply a redelivered message once.",
         [deliver("m1", 2), deliver("m1", 2), total(2)], [deliver("m1", 2), deliver("m2", 3), total(5)]),
        ("crash", "Keep every acknowledged message through a crash.",
         [deliver("m1", 4, "crash-on-ack", {"acked": True, "crashed": True}), total(4)],
         [deliver("m1", 4, "crash-on-ack", {"acked": True, "crashed": True}), deliver("m1", 4), total(4)]),
    ])


WORKER = '''import json
import sqlite3
import sys

conn = sqlite3.connect("worker.sqlite3")
conn.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, n INTEGER NOT NULL)")  # TABLE_HOOK
conn.commit()
if sys.argv[1:] == ["work"]:
    for line in sys.stdin:
        msg = json.loads(line)
        if "confirmed" in msg:
            break
        conn.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (msg["id"], msg["payload"]["n"]))  # APPLY_HOOK
        conn.commit()  # PERSIST_HOOK
        print(json.dumps({"ack": msg["id"]}), flush=True)  # ACK_HOOK
elif sys.argv[1:] == ["query"]:
    print(json.dumps({"total": conn.execute("SELECT COALESCE(SUM(n), 0) FROM seen").fetchone()[0]}))
else:
    sys.exit(2)
'''

QUEUE_MUTANTS = {
    # No idempotency key: every delivery of the same message is applied again.
    "double_apply": (
        [('CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, n INTEGER NOT NULL)',
          'CREATE TABLE IF NOT EXISTS seen (id TEXT, n INTEGER NOT NULL)'),
         ("INSERT OR IGNORE INTO seen", "INSERT INTO seen")],
        ["crash", "dedupe"],
    ),
    # Acks first and persists only after the confirmation: a crash at the ack loses the message.
    "ack_first": (
        [('        conn.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (msg["id"], msg["payload"]["n"]))'
          '  # APPLY_HOOK\n        conn.commit()  # PERSIST_HOOK\n'
          '        print(json.dumps({"ack": msg["id"]}), flush=True)  # ACK_HOOK',
          '        print(json.dumps({"ack": msg["id"]}), flush=True)\n'
          '        sys.stdin.readline()\n'
          '        conn.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (msg["id"], msg["payload"]["n"]))\n'
          '        conn.commit()\n'
          '        break')],
        ["crash"],
    ),
}


def _subject(repo: Path, entry: str, source: str) -> str:
    write(repo, entry, source)
    return commit(repo, "Implement subject")


def _failing(report: dict) -> list[str]:
    return sorted(row["id"] for row in report["checks"] if not row["passed"])


def _executed_steps(report: dict) -> int:
    return sum(len(row[kind]) for row in report["checks"] for kind in ("positive", "counterexample"))


def _spec_steps(spec: dict) -> int:
    return sum(len(c[kind]) for c in spec["claims"] for kind in ("positive", "counterexample"))


# --- contract shape (no bwrap needed) --------------------------------------------------------------------------


def test_project_spec_schema_admits_exactly_the_three_profiles() -> None:
    schema = json.loads((ROOT / "schemas/project_spec.schema.json").read_text(encoding="utf-8"))
    assert schema["properties"]["profile"] == {"enum": ["cli-json-v1", "http-sqlite-v1", "queue-worker-v1"]}
    for profile in SERVICE_PROFILES:
        for name in ("observer.py", "driver.py"):
            assert (ROOT / "profiles" / profile / name).is_file(), (profile, name)


def test_unknown_profile_is_refused_as_invalid_spec(tmp_path: Path) -> None:
    """Regression control (passes before U7 too): a profile outside the enum is an invalid spec, exit 2."""
    spec = _http_spec()
    spec["profile"] = "grpc-v1"
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    repo = new_repo(tmp_path / "repo")
    _, out = lcb(repo, "project", "spec-check", "--spec", path, rc=2)
    assert out["code"] == "invalid_project_spec", out


def test_cli_json_v1_pin_set_is_unchanged() -> None:
    """Regression control (passes before U7 with P11.U0): cli-json-v1 keeps exactly the frozen 15/14-key sets."""
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); from lib import project_cli as c; "
        "print(json.dumps([sorted(p.name for p in c.checker_paths(seed=True)), "
        "sorted(p.name for p in c.checker_paths(seed=False))]))"
    )
    proc = subprocess.run([PY, "-c", code, str(ROOT / "scripts")], capture_output=True, text=True, check=True,
                          env=clean_env(ROOT.parent / ".p11-u7-home"))
    seed_true, seed_false = json.loads(proc.stdout)
    assert set(seed_true) == CLI_SEED_KEYS and len(seed_true) == 15
    assert set(seed_false) == CLI_SEED_KEYS - {"project_seed.py"} and len(seed_false) == 14


def test_service_profiles_have_their_own_closed_pin_sets() -> None:
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); from lib import project_cli as c\n"
        "out = {}\n"
        "for prof in sys.argv[2:]:\n"
        "    out[prof] = [c.pins_file(prof), sorted(p.name for p in c.checker_paths(True, prof)),\n"
        "                 sorted(p.name for p in c.checker_paths(False, prof)),\n"
        "                 sorted(str(p.relative_to(c.project_spec.INSTALL)) for p in c.checker_paths(True, prof)\n"
        "                        if p.parent.name == prof)]\n"
        "out['cli'] = c.pins_file('cli-json-v1')\n"
        "try:\n"
        "    c.checker_paths(True, 'grpc-v1')\n"
        "except ValueError as exc:\n"
        "    out['unknown'] = str(exc)\n"
        "print(json.dumps(out))\n"
    )
    proc = subprocess.run([PY, "-c", code, str(ROOT / "scripts"), *SERVICE_PROFILES], capture_output=True,
                          text=True, check=False, env=clean_env(ROOT.parent / ".p11-u7-home"))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["cli"] == "observer-pins.json"
    assert out.get("unknown") == "unknown_profile", out
    for profile in SERVICE_PROFILES:
        name, seed_true, seed_false, own = out[profile]
        assert name == f"observer-pins.{profile}.json"
        assert set(seed_true) == _service_keys(True) and len(seed_true) == 16
        assert set(seed_false) == _service_keys(False) and len(seed_false) == 15
        assert own == [f"profiles/{profile}/driver.py", f"profiles/{profile}/observer.py"]


# --- http-sqlite-v1 end to end ---------------------------------------------------------------------------------


@needs_bwrap
def test_http_reference_service_is_green(owner: Owner, tmp_path: Path) -> None:
    spec = _http_spec()
    owner.sign(spec)
    repo = new_repo(tmp_path / "repo")
    sha = _subject(repo, "service.py", HTTP_SERVICE)
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status"), out["commit"]) == (0, "green", sha), out
    assert [row["id"] for row in out["checks"]] == ["health", "persist", "migrate"]
    assert _executed_steps(out) == _spec_steps(spec) == 8
    persist = next(row for row in out["checks"] if row["id"] == "persist")
    assert [r["observed"] for r in persist["positive"]] == [
        {"exit": 0, "expect": "json", "value": {"status": 201, "body": ITEM}},
        {"exit": 0, "expect": "json", "value": {"status": 200, "body": ITEM}},
    ]


@needs_bwrap
@pytest.mark.parametrize("mutant", sorted(HTTP_MUTANTS))
def test_http_service_that_loses_data_across_restart_is_red(owner: Owner, tmp_path: Path, mutant: str) -> None:
    old, new = HTTP_MUTANTS[mutant]
    assert HTTP_SERVICE.count(old) == 1
    owner.sign(_http_spec())
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "service.py", HTTP_SERVICE.replace(old, new))
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status")) == (3, "red"), out
    assert _failing(out) == ["persist"], out
    persist = next(row for row in out["checks"] if row["id"] == "persist")
    assert [r["passed"] for r in persist["positive"]] == [True, False]
    assert persist["positive"][1]["observed"]["value"] == {"status": 404, "body": None}


@needs_bwrap
def test_http_service_that_never_becomes_ready_is_red_not_infrastructure(owner: Owner, tmp_path: Path) -> None:
    owner.sign(_http_spec())
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "service.py", "raise SystemExit(0)\n")
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status")) == (3, "red"), out
    health = out["checks"][0]
    assert health["positive"][0]["observed"]["value"] == {"ready": False, "reason": "exited"}


# --- queue-worker-v1 end to end --------------------------------------------------------------------------------


@needs_bwrap
def test_queue_reference_worker_is_green(owner: Owner, tmp_path: Path) -> None:
    spec = _queue_spec()
    owner.sign(spec)
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "worker.py", WORKER)
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status")) == (0, "green"), out
    assert _executed_steps(out) == _spec_steps(spec) == 14
    crash = next(row for row in out["checks"] if row["id"] == "crash")
    assert crash["positive"][0]["observed"]["value"] == {"acked": True, "crashed": True}


@needs_bwrap
@pytest.mark.parametrize("mutant", sorted(QUEUE_MUTANTS))
def test_queue_worker_mutants_are_red(owner: Owner, tmp_path: Path, mutant: str) -> None:
    edits, failing = QUEUE_MUTANTS[mutant]
    source = WORKER
    for old, new in edits:
        assert source.count(old) == 1, old
        source = source.replace(old, new)
    owner.sign(_queue_spec())
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "worker.py", source)
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status")) == (3, "red"), out
    assert _failing(out) == failing, out


# --- pins: per-profile closed sets, cli-json-v1 untouched ------------------------------------------------------


@needs_bwrap
@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("no_profile_pin_file", "observer_pin_mismatch"),
        ("stray_key", "observer_pin_mismatch"),
        ("cli_key_set", "observer_pin_mismatch"),
        ("tampered_driver", "observer_pin_mismatch"),
        ("missing_driver", "missing_checker:driver.py"),
    ],
)
def test_service_pins_fail_closed(owner: Owner, tmp_path: Path, case: str, reason: str) -> None:
    owner.sign(_http_spec())
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "service.py", HTTP_SERVICE)
    assert owner.cli(repo, "check")[1].get("status") == "green"
    pinfile = owner.authority / "observer-pins.http-sqlite-v1.json"
    driver = owner.install / "profiles/http-sqlite-v1/driver.py"
    if case == "no_profile_pin_file":
        pinfile.unlink()
    elif case == "stray_key":
        pinfile.write_text(json.dumps({**json.loads(pinfile.read_text()), "records.py": "0" * 64}))
    elif case == "cli_key_set":
        pinfile.write_text((owner.authority / "observer-pins.json").read_text())
    elif case == "tampered_driver":
        driver.write_text(driver.read_text() + "\n# Unreviewed edit.\n")
    else:
        driver.unlink()
    commit(owner.authority, f"Pin case {case}")
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status"), out.get("reason"), out.get("checks")) == (5, "infrastructure_error", reason, []), out


@needs_bwrap
def test_cli_spec_never_reads_service_pin_files(tmp_path: Path, u7_packed: Path) -> None:
    """Regression control (passes before U7 with P11.U0): service pin files do not affect a cli-json-v1 spec,
    and `observer-pins.json` stays the only pin file a cli-json-v1 spec reads."""
    owner = Owner(tmp_path, u7_packed)
    spec = _spec("cli-json-v1", "app.py", [
        ("sum", "Add signed integers.", [_step(["sum", "-3", "4"], 1)], [_step(["sum", "0", "0"], 0)]),
    ])
    owner.sign(spec)
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "app.py", "import sys\nprint(int(sys.argv[2]) + int(sys.argv[3]))\n")
    assert owner.cli(repo, "check")[0] == 0
    for profile in SERVICE_PROFILES:
        (owner.authority / f"observer-pins.{profile}.json").write_text("{broken")
    commit(owner.authority, "Break service pins only")
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("status")) == (0, "green"), out
    (owner.authority / "observer-pins.json").unlink()
    commit(owner.authority, "Drop cli pins")
    rc, out = owner.cli(repo, "check")
    assert (rc, out.get("reason")) == (5, "observer_pin_mismatch"), out


# --- init and accept ------------------------------------------------------------------------------------------


@needs_bwrap
def test_init_and_accept_http_profile(owner: Owner, tmp_path: Path) -> None:
    spec = _http_spec()
    owner.sign(spec)
    repo = tmp_path / "app"
    rc, out = owner.cli(repo, "init", rc=3)
    assert out.get("initialized") is True and out.get("status") == "red", out
    driver_copy = repo / "tests/lcb_profile_driver.py"
    assert driver_copy.read_bytes() == (owner.install / "profiles/http-sqlite-v1/driver.py").read_bytes()
    policy = json.loads((repo / ".lcb-policy.json").read_text())
    assert "tests/lcb_profile_driver.py" in policy["protected_paths"]
    assert policy["locked_tests"] == ["tests/test_wave_core.py"]

    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    _subject(repo, "service.py", HTTP_SERVICE)
    public = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_wave_core.py"],
                            cwd=repo, capture_output=True, text=True, timeout=300, env=clean_env(tmp_path / "ph"))
    assert public.returncode == 0 and "Ran 1 test" in public.stderr, public.stderr

    rc, receipt = owner.cli(repo, "accept")
    assert (rc, receipt.get("status")) == (0, "accepted"), receipt
    assert receipt["inputs"]["profile"] == "http-sqlite-v1"
    assert set(receipt["checker_files"]) == _service_keys(True)


@needs_bwrap
def test_init_public_tests_fail_on_a_lossy_service(owner: Owner, tmp_path: Path) -> None:
    owner.sign(_http_spec())
    repo = tmp_path / "app"
    owner.cli(repo, "init", rc=3)
    old, new = HTTP_MUTANTS["no_commit"]
    write(repo, "service.py", HTTP_SERVICE.replace(old, new))
    public = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_wave_core.py"],
                            cwd=repo, capture_output=True, text=True, timeout=300, env=clean_env(tmp_path / "ph"))
    assert public.returncode == 1 and "Ran 1 test" in public.stderr and "FAILED" in public.stderr, public.stderr


@needs_bwrap
def test_init_and_accept_verify_the_service_pins_first(owner: Owner, tmp_path: Path) -> None:
    """Planted control: a tampered pinned driver stops `init` before the target exists and `accept` before the
    generated files are compared, with the service profile's own pin failure (not a cli-json-v1 pass)."""
    spec = _http_spec()
    owner.sign(spec)
    repo = tmp_path / "app"
    owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    _subject(repo, "service.py", HTTP_SERVICE)
    driver = owner.install / "profiles/http-sqlite-v1/driver.py"
    driver.write_text(driver.read_text() + "\n# Unreviewed edit.\n")

    rc, receipt = owner.cli(repo, "accept")
    assert (rc, receipt.get("status")) == (5, "partial"), receipt
    assert sorted(receipt["problems"]) == ["incomplete_oracle", "observer_pin_mismatch"], receipt
    assert receipt["observation"] == {"status": "infrastructure_error", "reason": "observer_pin_mismatch",
                                      "checks": []}

    fresh = tmp_path / "fresh"
    rc, out = owner.cli(fresh, "init")
    assert (rc, out.get("code")) == (5, "infrastructure_error"), out
    assert out["details"]["reason"] == "observer_pin_mismatch", out
    assert not fresh.exists()


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert LCB.is_file()
    assert collected(Path(__file__), tmp_path / "home") == 21
