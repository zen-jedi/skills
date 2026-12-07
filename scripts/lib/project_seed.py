"""Generate the public tests and trusted base for an approved CLI contract."""

import inspect
from pathlib import Path

from . import project, project_cli, project_spec, schema_check
from .git_ops import EXIT_POLICY_FAIL, LcbError, json_emit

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


def files(spec, approval):
    outputs = {spec["entrypoint"]: "raise SystemExit(0)\n"}
    decoder = ("import math\nimport re\nfrom typing import Any\n"
               f"MAX_DEPTH = {schema_check.MAX_DEPTH}\nDEPTH_ERROR = {schema_check.DEPTH_ERROR!r}\n"
               f"_STRUCTURE = re.compile({schema_check._STRUCTURE.pattern!r})\n"
               f"_SURROGATE = re.compile({schema_check._SURROGATE.pattern!r})\n")
    for function in (schema_check._integer, schema_check._double, schema_check._non_json,
                     schema_check._object, schema_check.load_json):
        decoder += "\n" + inspect.getsource(function)
    tests, commands = [], []
    for wave in spec["waves"]:
        name = wave["id"]
        path = f"tests/test_wave_{name}.py"
        tests.append(path)
        commands.append(project_spec.selector(name))
        cases = [c[k] for c in spec["claims"] if c["wave"] == name for k in ("positive", "counterexample")]
        outputs[path] = PUBLIC.format(decoder=decoder, entry=repr(spec["entrypoint"]), cases=repr(cases))
    outputs["project/contract.json"] = project._json({"spec": spec, "approval": project_spec.identity(approval)})
    outputs[".lcb-policy.json"] = project._json({
        "schema_version": "1.0", "locked_tests": tests, "protected_paths": ["project/contract.json"],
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
