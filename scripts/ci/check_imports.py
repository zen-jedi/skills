"""Check cycles and direct import boundaries inside the flat scripts/lib package."""

from __future__ import annotations

import argparse
import ast
import graphlib
import json
from pathlib import Path

# Restrict foundational components, not every coordinator. A new edge merits review.
ALLOWED = {
    **dict.fromkeys(("errors", "ts_lexer", "host_hooks", "pack_validate", "c_source",
                     "schema_check", "shell_tokens"), frozenset()),
    "ground_links": {"ts_lexer"},
    "polyglot_graph": {"c_source"},
    "assumptions": {"git_ops"},
    "conformance": {"git_ops", "schema_check"},
    "find_args": {"shell_tokens"},
    "interpreter_check": {"git_ops"},
    "junit": {"git_ops", "shell_commands"},
    "weakened_tests": {"git_ops"},
    "project_spec": {"approval", "git_ops", "policy", "sandbox", "schema_check"},
    "alignment": {"git_ops", "project_spec", "schema_check"},
    "process_group": {"git_ops"},
    "verify_budget": {"process_group"},
    "driver_adapters": {"git_ops", "process_group", "scope_paths"},
    "git_ops": {"errors", "policy_document"},
    "policy_document": {"errors", "scope_paths"},
    "scope_paths": frozenset(),
    "scope_record": {"approval", "git_ops", "scope_paths"},
    "test_inventory": {"junit"},
    "shell_commands": {"find_args", "shell_tokens", "shell_work"},
    "shell_work": {"git_ops", "policy", "policy_dirs", "scope_paths", "shell_tokens"},
    "positional_params": {"policy", "shell_commands", "shell_tokens", "shell_work"},
    "wrapper_writes": {"policy", "shell_commands", "shell_tokens", "shell_work"},
}
# Only inside function bodies. Hoisting one of these changes the import-time graph.
DEFERRED = {
    "driver_adapters": {"opencode"},  # worker
}


def imports(tree):
    """Class bodies and conditionals still run in their surrounding scope."""
    guards = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "typing" and not stmt.level:
            guards.update(a.asname or a.name for a in stmt.names if a.name == "TYPE_CHECKING")
        if isinstance(stmt, ast.Import):
            guards.update(f"{a.asname or a.name}.TYPE_CHECKING" for a in stmt.names if a.name == "typing")
    todo = [(tree, False)]
    while todo:
        node, local = todo.pop()
        if (guards and isinstance(node, ast.If) and isinstance(node.test, (ast.Name, ast.Attribute))
                and ast.unparse(node.test) in guards):
            # Type-only imports cannot cause runtime cycles. The else branch can.
            todo.extend((child, local) for child in node.orelse)
            continue
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            prefix = "lib" if node.level == 1 else ""
            if node.module:
                prefix = f"{prefix}.{node.module}" if prefix else node.module
            names = [f"{prefix}.{alias.name}" for alias in node.names]
        else:
            deferred = local or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            todo.extend((child, deferred) for child in ast.iter_child_nodes(node))
            continue
        for name in names:
            parts = name.removeprefix("scripts.").split(".")
            if len(parts) > 1 and parts[0] == "lib":
                yield parts[1], local


def inspect_package(folder: Path) -> dict:
    files = sorted(folder.glob("*.py"))
    if not files:
        raise ValueError("no library modules")
    graph = {path.stem: set() for path in files}
    edges = set()
    for path in files:
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for target, local in imports(tree):
            edges.add((path.stem, target, local))
            graph[path.stem].add(target)
    violations = []
    for source, target, local in sorted(edges):
        if source not in ALLOWED or target in ALLOWED[source]:
            continue
        if local and target in DEFERRED.get(source, ()):
            continue
        violations.append({"module": source, "dependency": target, "scope": "local" if local else "eager"})
    cycle = []
    try:
        graphlib.TopologicalSorter({k: sorted(v) for k, v in graph.items()}).prepare()
    except graphlib.CycleError as exc:
        cycle = exc.args[1]
    return {"modules": len(files), "eager_edges": sum(not local for _, _, local in edges),
            "all_edges": sum(map(len, graph.values())), "cycle": cycle, "violations": violations}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path(__file__).resolve().parents[1] / "lib")
    try:
        result = inspect_package(parser.parse_args().folder)
    except (OSError, SyntaxError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(bool(result["cycle"] or result["violations"]))


if __name__ == "__main__":
    raise SystemExit(main())
