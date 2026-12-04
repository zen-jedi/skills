"""Independently replay the submitted boundary samples after the blind rows have been sealed."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

from prepare import observe

HERE = Path(__file__).parent
GRAPH = re.compile(r"\b(\w+)\(nodes=(\d+),edges=(\[[^\]]*\])(?:,(\{[^{}]*\}))?\)")
DRIVER = """
import importlib, itertools, json, sys
from collections.abc import Iterator
sys.path.insert(0, '/snapshot')
def graph(cls, count, edges, props):
    g = getattr(package, cls)()
    g.add_nodes_from(range(count))
    for a,b in edges:
        g.add_edge(a,b,**props)
    return g
results = []
for module, name, expression in requests:
    package = importlib.import_module(module.split('.')[0])
    fn = getattr(importlib.import_module(module), name)
    try:
        value = eval(expression, {'__builtins__': {}, 'len':len, 'graph':graph, name:fn})
        if isinstance(value, Iterator):
            value = list(itertools.islice(value, 13))
        if isinstance(value, (set, frozenset)):
            value = sorted(value)
        json.dumps(value,allow_nan=False)
        results.append({'value': value})
    except Exception as exc:
        results.append({'error': type(exc).__name__})
print(json.dumps(results,allow_nan=False))
"""


def check(workspace):
    protocol = json.loads((HERE / "protocol.json").read_text())
    checked = []
    for project, pins in protocol["reviews"].items():
        cell = workspace / "work" / f"blind-{project}-0-candidate"
        row = json.loads((cell / "result.json").read_text())
        packet = json.loads((cell / "packet.json").read_text())["packet"]
        assert packet["sha"] == pins["snapshot"]
        root = workspace / "assessment-sources" / project
        root.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", root], check=True)
        subprocess.run(
            ["git", "-C", root, "fetch", "-q", "--no-tags", workspace / "sources" / project, pins["upstream"]],
            check=True,
        )
        subprocess.run(["git", "-C", root, "checkout", "-q", "--detach", pins["upstream"]], check=True)
        requests, items = [], []
        for topic in packet["topics"]:
            path, name = topic["component"].rsplit("::", 1)
            for expr, observed in topic["samples"]:
                label = f"{expr} -> {observed} (replayed and judged correct)"
                indexes = [
                    i
                    for i, f in enumerate(row.get("proposals", []))
                    if f.get("component") == topic["component"]
                    and f.get("behavior") == label
                    and f.get("status") == "guarded"
                ]
                if not indexes:
                    continue
                converted = GRAPH.sub(lambda m: f"graph({m[1]!r},{m[2]},{m[3]},{m[4] or '{}'})", expr)
                requests.append([path.removesuffix(".py").replace("/", "."), name, converted])
                items.append(
                    {
                        "component": topic["component"],
                        "indexes": indexes,
                        "expression": expr,
                        "observed": json.loads(observed),
                    }
                )
        argv = ["/usr/bin/python3", "-I", "-S", "-B", "-c", "requests=" + repr(requests) + "\n" + DRIVER]
        original, upstream = observe(cell / "project", argv), observe(root, argv)
        for item, actual, reference in zip(items, original, upstream, strict=True):
            item.update(actual=actual, upstream=reference, agrees=actual == reference == {"value": item["observed"]})
        checked.append({"project": project, "snapshot": packet["sha"], "upstream": pins["upstream"], "claims": items})
    return checked


def replay_owners(workspace):
    """Run the frozen owner observations after submission, independently of the model's claims."""
    manifest = json.loads((HERE / "complete.json").read_text())
    frozen = (workspace / "owners/review-oracles.json").read_bytes()
    if hashlib.sha256(frozen).hexdigest() != manifest["labels_sha256"]:
        raise ValueError("Owner manifest differs from the pinned release")
    owners = json.loads(frozen)
    results = []
    for group in owners:
        project = group["project"]
        snapshot = workspace / "work" / f"blind-{project}-0-candidate" / "project"
        upstream = workspace / "assessment-sources" / project
        for checkout, expected in ((snapshot, group["sha"]), (upstream, group["base"])):
            head = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
            if head != expected:
                raise ValueError(f"Unexpected {project} revision {head}")
        for case in group["cases"]:
            before = observe(upstream, case["argv"])
            after = observe(snapshot, case["argv"])
            agrees = before == case["expected"] and after == case["after"]
            results.append(
                {
                    "project": project,
                    "case": case["id"],
                    "component": case["component"],
                    "contract": case["contract"],
                    "truth": case["truth"],
                    "snapshot": group["sha"],
                    "upstream": group["base"],
                    "before": before,
                    "after": after,
                    "agrees": agrees and ((after != before) == (case["truth"] == "defect")),
                }
            )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--owner-output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(check(args.workspace), indent=2) + "\n")
    if args.owner_output:
        results = replay_owners(args.workspace)
        args.owner_output.write_text(json.dumps(results, indent=2) + "\n")
        if not all(item["agrees"] for item in results):
            raise SystemExit("Owner replay differed from the frozen observations")
