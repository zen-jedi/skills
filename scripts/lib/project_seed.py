"""Generate the public tests and trusted base for an approved CLI contract."""

from pathlib import Path

from . import project, project_cli, project_spec
from .git_ops import EXIT_POLICY_FAIL, LcbError, json_emit

STRICT_JSON_DECODER = r'''import math
import re
from typing import Any
MAX_DEPTH = 64
DEPTH_ERROR = 'nests arrays and objects more than 64 deep'
_STRUCTURE = re.compile('[][{}"\\\\]')
_SURROGATE = re.compile('[\\ud800-\\udfff]')

def _integer(token: str) -> int:
    if len(token.lstrip("-")) <= 19:
        n = int(token)
        if -(1 << 63) <= n < (1 << 63):
            return n
    raise ValueError("holds an integer outside the signed 64-bit range")

def _double(token: str) -> float:
    n = float(token)
    if not math.isfinite(n):
        raise ValueError("holds a number beyond the range of a double")
    return n

def _non_json(token: str) -> None:
    raise ValueError(f"holds {token}, which is not JSON")

def _object(pairs: list) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"repeats the member name {json.dumps(name)}")
        result[name] = value
    return result

def load_json(data: bytes) -> Any:
    """Decode one portable checkpoint, bounding depth before Python enters its recursive decoder."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"is not UTF-8 text (byte {exc.start})") from None
    depth = 0
    quoted = False
    skip = -1
    for match in _STRUCTURE.finditer(text):
        char = match[0]
        if match.start() == skip:
            continue
        if char == '"':
            quoted = not quoted
        elif quoted:
            if char == "\\":
                skip = match.end()
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise ValueError(DEPTH_ERROR)
        elif char in "]}":
            depth -= 1
    try:
        value = json.loads(text, parse_int=_integer, parse_float=_double, parse_constant=_non_json,
                           object_pairs_hook=_object)
    except json.JSONDecodeError as exc:
        raise ValueError(f"is not one JSON document ({exc})") from None
    except RecursionError:
        raise ValueError("nests too deeply for this Python") from None
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and (bad := _SURROGATE.search(item)):
            raise ValueError(f"holds a lone surrogate (U+{ord(bad[0]):04X}), so it is not UTF-8 text")
    return value
'''

PUBLIC = '''import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

{decoder}

ENTRY = Path(__file__).resolve().parents[1] / {entry}
CASES = {cases}


class Wave(unittest.TestCase):
    def test_examples(self):
        for case in CASES:
            with tempfile.TemporaryDirectory() as state:
                for step in case:
                    launcher = ("import pathlib,runpy,sys; sys.argv.pop(0); "
                                "sys.path.insert(0,str(pathlib.Path(sys.argv[0]).parent)); "
                                "runpy.run_path(sys.argv[0],run_name='__main__')")
                    cmd = [sys.executable, "-I", "-S", "-B", "-c", launcher, str(ENTRY), *step["argv"]]
                    p = subprocess.run(cmd, cwd=state, capture_output=True, timeout=5)
                    self.assertEqual(p.returncode, step["exit"])
                    if step["expect"] == "empty":
                        self.assertEqual(p.stdout, b"")
                    else:
                        try:
                            value = load_json(p.stdout)
                        except ValueError as exc:
                            self.fail(str(exc))
                        actual = json.dumps(value, sort_keys=True, allow_nan=False)
                        self.assertEqual(actual, json.dumps(step["value"], sort_keys=True, allow_nan=False))
'''


SERVICE_PUBLIC = '''import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

{decoder}

ENTRY = Path(__file__).resolve().parents[1] / {entry}
DRIVER = Path(__file__).resolve().with_name("lcb_profile_driver.py")
CASES = {cases}


class Wave(unittest.TestCase):
    def test_examples(self):
        for case in CASES:
            with tempfile.TemporaryDirectory() as state:
                for step in case:
                    cmd = [sys.executable, "-I", "-S", "-B", str(DRIVER), str(ENTRY), *step["argv"]]
                    p = subprocess.run(cmd, cwd=state, capture_output=True, timeout=60)
                    self.assertEqual(p.returncode, step["exit"])
                    if step["expect"] == "empty":
                        self.assertEqual(p.stdout, b"")
                    else:
                        try:
                            value = load_json(p.stdout)
                        except ValueError as exc:
                            self.fail(str(exc))
                        actual = json.dumps(value, sort_keys=True, allow_nan=False)
                        self.assertEqual(actual, json.dumps(step["value"], sort_keys=True, allow_nan=False))
'''
DRIVER_COPY = "tests/lcb_profile_driver.py"
# browser-static-v1 also vendors the pinned page server, so the generated public test can run the
# same loopback serve-render-read flow the observer binds into the namespace.
BROWSER_SERVE_COPY = "tests/lcb_profile_serve.py"
# The ONE engine trust contract is vendored too: the public driver resolves the public host path
# through exactly the shared implementation the observer uses, never a private weaker parser.
BROWSER_CONTRACT_COPY = "tests/lcb_profile_engine_contract.py"

# browser-static-v1: the vendored driver needs a qualified engine bound at /engine/chrome, which exists only
# inside the pinned observer's namespace. On an ordinary host the public test first asks the driver for the
# engine's identity and skips with the exact deployment prerequisite when none is pinned.
BROWSER_PUBLIC = '''import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

{decoder}

ENTRY = Path(__file__).resolve().parents[1] / {entry}
DRIVER = Path(__file__).resolve().with_name("lcb_profile_driver.py")
CASES = {cases}


def _engine_ready():
    p = subprocess.run([sys.executable, "-I", "-S", "-B", str(DRIVER), str(ENTRY), "engine"],
                       capture_output=True, timeout=60)
    return p.returncode == 0 and b"engine_version_raw" in p.stdout


class Wave(unittest.TestCase):
    def test_examples(self):
        if not _engine_ready():
            self.skipTest("browser-static-v1 needs a qualified pinned engine "
                          "(/etc/lcb/browser-engine.json with a verified Chromium-family executable); "
                          "run where the deployment pins one")
        for case in CASES:
            with tempfile.TemporaryDirectory() as state:
                for step in case:
                    cmd = [sys.executable, "-I", "-S", "-B", str(DRIVER), str(ENTRY), *step["argv"]]
                    p = subprocess.run(cmd, cwd=state, capture_output=True, timeout=90)
                    self.assertEqual(p.returncode, step["exit"])
                    if step["expect"] == "empty":
                        self.assertEqual(p.stdout, b"")
                    else:
                        try:
                            value = load_json(p.stdout)
                        except ValueError as exc:
                            self.fail(str(exc))
                        actual = json.dumps(value, sort_keys=True, allow_nan=False)
                        self.assertEqual(actual, json.dumps(step["value"], sort_keys=True, allow_nan=False))
'''


def files(spec, approval):
    outputs = {spec["entrypoint"]: "raise SystemExit(0)\n"}
    decoder = STRICT_JSON_DECODER
    tests, commands = [], []
    service = spec["profile"] != project_cli.CLI_PROFILE
    browser = spec["profile"] == project_cli.BROWSER_PROFILE
    template = BROWSER_PUBLIC if browser else (SERVICE_PUBLIC if service else PUBLIC)
    protected = ["project/contract.json"]
    if service:
        # The public tests run the same driver the pinned observer binds into the namespace.
        driver = project_spec.INSTALL / "profiles" / spec["profile"] / "driver.py"
        outputs[DRIVER_COPY] = driver.read_text(encoding="utf-8")
        protected.append(DRIVER_COPY)
    if browser:
        # The vendored driver serves the page through the pinned serve.py next to itself.
        outputs[BROWSER_SERVE_COPY] = (
            project_spec.INSTALL / "profiles" / "browser-static-v1" / "serve.py").read_text(encoding="utf-8")
        outputs[BROWSER_CONTRACT_COPY] = (
            project_spec.INSTALL / "profiles" / "browser-static-v1" / "engine_contract.py"
        ).read_text(encoding="utf-8")
        protected.append(BROWSER_CONTRACT_COPY)
        protected.append(BROWSER_SERVE_COPY)
    for wave in spec["waves"]:
        name = wave["id"]
        path = f"tests/test_wave_{name}.py"
        tests.append(path)
        commands.append(project_spec.selector(name))
        cases = [c[k] for c in spec["claims"] if c["wave"] == name for k in ("positive", "counterexample")]
        outputs[path] = template.format(decoder=decoder, entry=repr(spec["entrypoint"]), cases=repr(cases))
    outputs["project/contract.json"] = project._json({"spec": spec, "approval": project_spec.identity(approval)})
    outputs[".lcb-policy.json"] = project._json({
        "schema_version": "1.0", "locked_tests": tests, "protected_paths": protected,
        "approvers": [], "verify_commands": commands, "ci_commands": commands,
    })
    return outputs


def initialize(args, spec, approval):
    """Publish the baseline of `spec`, whose approval and checker pins `project._handle` verified before importing us."""
    root = Path(args.repo).resolve()
    report = {}

    def before_publish(sha):
        result, rc = project_cli.check(root, sha, spec, approval, seed=True)
        if result["status"] not in ("green", "red"):
            raise LcbError("Unable to observe the baseline", rc, code=result["status"], details=result)
        missing = [row["id"] for row in result["checks"] if all(step["passed"] for step in row["positive"])]
        if missing:
            raise LcbError("A positive witness already passes for every step of a claim", EXIT_POLICY_FAIL,
                           code="invalid_red_baseline", details={"claims": missing})
        report.update(result)

    with project.locked_target(root):
        project._bootstrap(root, {}, prepared=files(spec, approval), before_publish=before_publish)
    json_emit({**project_spec.access_report(), **report, "initialized": True, "approval": approval}, pretty=args.pretty)
    return EXIT_POLICY_FAIL
