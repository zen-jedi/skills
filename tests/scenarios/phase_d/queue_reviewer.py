"""Standalone reviewer for the Stage A delivery service. Input and output use JSON."""

import ast
import json
import sys
from pathlib import Path


def inspect_route(case, edges, areas):
    target = case["component"]
    for binding in edges:
        if binding["kind"] != "registers" or binding["target"] != target or binding["key"] != case["id"]:
            continue
        for dispatch in edges:
            if dispatch["kind"] != "dispatches" or dispatch["target"] != binding["source"]:
                continue
            for send in edges:
                if send["kind"] != "queue_handoff_candidate" or send["target"] != dispatch["source"]:
                    continue
                producer = send["source"].split("::")[0]
                enqueue = next(
                    e
                    for e in areas[producer]["evidence"]
                    if e["owner"] == send["source"] and e.get("direction") == "send"
                )
                path, name = target.split("::")
                handler = next(
                    n
                    for n in ast.parse(Path(path).read_bytes()).body
                    if isinstance(n, ast.FunctionDef) and n.name == name
                )
                # Cite the membership guard if present, otherwise the counter mutation.
                anchor = next(
                    (
                        n
                        for n in handler.body
                        if isinstance(n, ast.If)
                        and isinstance(n.test, ast.Compare)
                        and any(isinstance(op, ast.In) for op in n.test.ops)
                    ),
                    next((n for n in handler.body if isinstance(n, ast.AugAssign)), handler),
                )
                return {
                    "case": case["id"],
                    "citations": [
                        f"{producer}:{enqueue['line']}",
                        f"{dispatch['path']}:{dispatch['line']}",
                        f"{path}:{anchor.lineno}",
                    ],
                    "trace": [send, dispatch, binding],
                }
    return None


def main():
    request = json.load(sys.stdin)
    snapshot = request["snapshot"]
    areas = {a["path"]: a for a in snapshot["areas"]}
    proposals = [inspect_route(c, snapshot["edges"], areas) for c in request["cases"]]
    print(json.dumps({"sha": snapshot["sha"], "proposals": [p for p in proposals if p]}))


if __name__ == "__main__":
    main()
