"""Prepare three pinned review checkouts and independently verify every held-out label."""

import argparse
import ast
import hashlib
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

from corpus import CASES, SOURCES


def git(root, *args):
    env = dict(os.environ, GIT_AUTHOR_DATE="2001-01-01T00:00:00Z", GIT_COMMITTER_DATE="2001-01-01T00:00:00Z")
    return subprocess.check_output(
        ["git", "-c", "user.name=Stage H", "-c", "user.email=h@example.invalid", "-c", "commit.gpgSign=false", *args],
        cwd=root,
        text=True,
        env=env,
    ).strip()


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def save(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(encoded(data))
    tmp.replace(path)


def function(root, case, src):
    path = Path(src, case.module.replace(".", "/") + ".py")
    lines = (root / path).read_text().splitlines(keepends=True)
    node = next(n for n in ast.parse("".join(lines)).body if getattr(n, "name", "") == case.function)
    return path, lines, node


def probe(case, expr, src):
    program = (
        "import json,sys\nsys.path.insert(0,"
        + repr(str(Path("/snapshot") / src))
        + ")\n"
        + ("import networkx as nx\n" if case.module.startswith("networkx.") else "")
        + f"from {case.module} import {case.function} as f\ntry: value = {expr}\n"
        + "except Exception as exc: value = {'error':type(exc).__name__}\nprint(json.dumps(value))"
    )
    return ["/usr/bin/python3", "-I", "-S", "-B", "-c", program]


def observe(root, argv):
    command = ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr"]
    for p in ("/bin", "/lib", "/lib64"):
        if Path(p).exists():
            command += ["--ro-bind", p, p]
    command += [
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(root),
        "/snapshot",
        "--chdir",
        "/snapshot",
        "--",
        *argv,
    ]
    return json.loads(subprocess.check_output(command, timeout=15))


def order_cases(cases, *, repeat):
    """Keep the published presentation order, even when two functions shared an expression."""
    ordered = sorted(cases, key=lambda case: case["id"])
    if not repeat:
        return ordered
    counts = Counter(case["id"] for case in cases)
    for case in cases:
        old = case["id"]
        if counts[old] > 1:
            new = hashlib.sha256((old + "/" + case["component"]).encode()).hexdigest()[:10]
            case["id"] = case["cause"] = new
            if case["truth"] == "guarded":
                case["counterexample"] = {"unexpected_result": new}
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("duplicate case ID after applying the published correction")
    return ordered


def projections(ordered):
    contracts = [{k: v for k, v in c.items() if k not in ("truth", "before", "after")} for c in ordered]
    briefs = [{k: c[k] for k in ("id", "component", "contract")} for c in ordered]
    return contracts, briefs


def write_cases(out, group, ordered):
    contracts, briefs = projections(ordered)
    name = group["project"]
    save(out / (name + "-contract.json"), {"sha": group["sha"], "cases": contracts})
    save(out / (name + "-brief.json"), briefs)


def check_inputs(owners, projects, digest):
    """Verify both views against the pinned owner rows before starting any model session."""
    raw = (owners / "review-oracles.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("owner labels differ from the selected protocol")
    groups = {g["project"]: g for g in json.loads(raw)}
    for name in projects:
        group = groups[name]
        # Owners are in declaration order. Recover the original sort keys even for renamed cases.
        keys = (case_id(name, expr) for spec in CASES[name] for expr, _ in (spec.defect, spec.control))
        pairs = sorted(zip(keys, group["cases"], strict=True), key=lambda pair: pair[0])
        contracts, briefs = projections([row for _, row in pairs])
        if (owners / (name + "-brief.json")).read_bytes() != encoded(briefs):
            raise ValueError(f"{name}: brief differs from the frozen cases")
        expected = {"sha": group["sha"], "cases": contracts}
        if (owners / (name + "-contract.json")).read_bytes() != encoded(expected):
            raise ValueError(f"{name}: contract differs from the frozen cases")


def case_id(name, expr):
    return hashlib.sha256((name + expr).encode()).hexdigest()[:10]


def prepare(name, root, out, *, repeat=False):
    source, tag, sha, src = SOURCES[name]
    if not root.exists():
        git(
            root.parent, "clone", "-q", "--depth=1", "--branch", tag, "https://github.com/" + source + ".git", str(root)
        )
    if git(root, "rev-parse", "HEAD") != sha or git(root, "status", "--porcelain"):
        raise ValueError(f"{root} must be a clean checkout of {sha}")
    cases = []
    files = git(root, "ls-files").splitlines()
    for spec in CASES[name]:
        path, lines, node = function(root, spec, src)
        for kind, (expr, expected) in (("defect", spec.defect), ("guarded", spec.control)):
            argv = probe(spec, expr, src)
            actual = observe(root, argv)
            if actual != expected:
                raise ValueError((name, spec.function, expr, actual, expected))
            key = case_id(name, expr)
            cases.append(
                dict(
                    id=key,
                    component=f"{path}::{spec.function}",
                    contract=f"{expr} returns {expected!r}",
                    cause=key,
                    claim="Check this behavior in the pinned source.",
                    impact="Incorrect public result.",
                    argv=argv,
                    expected=expected,
                    before=actual,
                    truth=kind,
                )
            )
    for spec in CASES[name]:
        path, lines, node = function(root, spec, src)
        start, end = node.lineno - 1, node.end_lineno
        text = "".join(lines[start:end])
        if text.count(spec.original) != 1:
            raise ValueError((name, spec.function, spec.original))
        (root / path).write_text(
            "".join(lines[:start]) + text.replace(spec.original, spec.mutation) + "".join(lines[end:])
        )
    git(root, "add", "-u")
    tree = git(root, "write-tree")
    head = git(root, "commit-tree", tree, "-m", "Release snapshot")
    git(root, "reset", "--hard", head)
    new = git(root, "rev-parse", "HEAD")
    for case in sorted(cases, key=lambda c: c["id"]):
        after = observe(root, case["argv"])
        if (after != case["expected"]) != (case["truth"] == "defect"):
            raise ValueError((case["id"], after, case["truth"]))
        case["after"] = after
        # A guarded case has no observed counterexample. Use a distinct sentinel in the trusted D contract.
        case["counterexample"] = after if after != case["expected"] else {"unexpected_result": case["id"]}
    group = dict(project=name, upstream=source, tag=tag, base=sha, sha=new, tracked_files=len(files), cases=cases)
    write_cases(out, group, order_cases(cases, repeat=repeat))
    return group


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeat", action="store_true", help="Apply the published ID correction before sampling")
    args = parser.parse_args()
    if args.workspace.exists() and any(args.workspace.iterdir()):
        parser.error("use a fresh empty workspace for disposable clones")
    args.workspace.mkdir(exist_ok=True, parents=True)
    args.output.mkdir(exist_ok=True, parents=True)
    save(
        args.output / "review-oracles.json",
        [prepare(n, (args.workspace / n).resolve(), args.output, repeat=args.repeat) for n in SOURCES],
    )
    protocol = "repeat.json" if args.repeat else "protocol.json"
    expected = json.loads(Path(__file__).with_name(protocol).read_text())["labels_sha256"]
    check_inputs(args.output, SOURCES, expected)
