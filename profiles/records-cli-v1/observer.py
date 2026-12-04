"""Trusted process driver. Only observations cross back to the controller."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def observe(directory, step):
    command = [sys.executable, "-E", "-S", "-B", "/snapshot/records.py", "--store", step["store"], step["op"]]
    if step["op"] == "import":
        (directory / "input.jsonl").write_text(step["input"], encoding="utf-8")
        command.append("input.jsonl")
    # Keep candidate output out of the controller's protocol and bound its size.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            p = subprocess.run(
                command, cwd=directory, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, timeout=5
            )
        except subprocess.TimeoutExpired:
            return {"timeout": True}
        if stdout.tell() > 4096:
            return {"truncated": True}
        stdout.seek(0)
        stderr.seek(0)
        return {
            "exit": p.returncode,
            "stdout": stdout.read(4096).decode(errors="replace"),
            "stderr": stderr.read(4096).decode(errors="replace"),
        }


def main():
    if sys.version_info < (3, 11):  # noqa: UP036  (system interpreter inside the sandbox)
        print(json.dumps({"error": "Python 3.11+ required"}))
        return
    build = subprocess.run(
        [sys.executable, "-I", "-X", "pycache_prefix=/tmp/build", "-m", "py_compile", "/snapshot/records.py"],
        cwd="/tmp",
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    if build.returncode:
        print(json.dumps({"build": {"passed": False, "diagnostic": build.stderr.decode(errors="replace")[-2048:]}}))
        return
    result = []
    for case in json.load(sys.stdin):
        with tempfile.TemporaryDirectory() as folder:
            result.append([observe(Path(folder), step) for step in case])
    print(json.dumps({"build": {"passed": True}, "observations": result}))


if __name__ == "__main__":
    main()
