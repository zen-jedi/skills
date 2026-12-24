"""Static import hints for Python tests. Never import a fixture or run a generated script."""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath


def _path(expr, bindings):
    """Resolve a small set of literal Path expressions within a Git tree."""
    match expr:
        case ast.Name(id=name):
            return bindings.get(name)
        case ast.Call(func=ast.Name(id="Path"), args=[ast.Name(id="__file__")], keywords=[]):
            return bindings.get("__file__")
        case ast.Call(func=ast.Attribute(value=base, attr="resolve"), args=[], keywords=[]):
            return _path(base, bindings)
        case ast.Call(func=ast.Name(id="str"), args=[base], keywords=[]):
            return _path(base, bindings)
        case ast.Attribute(value=base, attr="parent"):
            parent = _path(base, bindings)
            if parent and parent.parts:
                return parent.parent
        case ast.Subscript(value=ast.Attribute(value=base, attr="parents"), slice=ast.Constant(value=int(n))):
            parent = _path(base, bindings)
            if parent and 0 <= n < len(parent.parts):
                return parent.parents[n]
        case ast.BinOp(left=base, op=ast.Div(), right=ast.Constant(value=str(part))):
            parent = _path(base, bindings)
            if parent and part and not part.startswith("/") and ".." not in part.split("/"):
                return parent / part
    return None


def _inserted_root(stmt, bindings):
    """Recognize insert(0, path) with an optional duplicate check, not arbitrary control flow."""
    guard = None
    if isinstance(stmt, ast.If) and not stmt.orelse and len(stmt.body) == 1:
        test = stmt.test
        if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.NotIn)
                and ast.unparse(test.comparators[0]) == "sys.path"):
            guard = _path(test.left, bindings)
            if guard is not None:
                stmt = stmt.body[0]
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
        call = stmt.value
        if (ast.unparse(call.func) == "sys.path.insert" and not call.keywords and len(call.args) == 2
                and isinstance(call.args[0], ast.Constant) and call.args[0].value == 0):
            root = _path(call.args[1], bindings)
            if root and root.parts and (guard is None or guard == root):
                return str(root)
    return None


def test_setup(path, module, fixtures):
    """Return JSON-safe facts. Only explicitly imported bindings cross the conftest boundary."""
    bindings = {"__file__": PurePosixPath(path)}
    roots = []
    for stmt in module.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            bindings[stmt.targets[0].id] = _path(stmt.value, bindings)
        elif fixtures and isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module == "conftest":
            for alias in stmt.names:
                value = fixtures[0]["paths"].get(alias.name)
                if value is not None:
                    bindings[alias.asname or alias.name] = PurePosixPath(value)
        elif root := _inserted_root(stmt, bindings):
            roots.insert(0, root)
    return {"file": path, "roots": roots, "paths": {k: str(v) for k, v in bindings.items() if v is not None}}


_JS_IMPORT = re.compile(r"\s*(?:(?:const|let|var)\s+[\w$]+\s*=\s*)?await\s+import\(\s*")


def generated_js_imports(function, paths, files):
    """Only literal file URIs in import statements written to a JS fixture count."""
    bindings = {k: PurePosixPath(v) for k, v in paths.items()}
    outputs = set()
    for stmt in function.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            name = stmt.targets[0].id
            outputs.discard(name)
            bindings[name] = _path(stmt.value, bindings)
            match stmt.value:
                case ast.BinOp(op=ast.Div(), right=ast.Constant(value=str(value))) if value.endswith((".mjs", ".js")):
                    outputs.add(name)
        if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
            continue
        call = stmt.value
        if not (isinstance(call.func, ast.Attribute) and call.func.attr == "write_text"
                and isinstance(call.func.value, ast.Name) and call.func.value.id in outputs
                and call.args and isinstance(call.args[0], ast.JoinedStr)):
            continue
        for expr in _import_uris(call.args[0].values):
            target = _path(expr, bindings)
            if target is not None and target.suffix in {".js", ".mjs"} and str(target) in files:
                yield expr, str(target)


def _import_uris(parts):
    """Match an interpolated JSON file URI at a standalone await import(...) site."""
    for before, part, after in zip(parts, parts[1:], parts[2:], strict=False):
        if not (isinstance(before, ast.Constant) and isinstance(after, ast.Constant)
                and _JS_IMPORT.fullmatch(before.value.rsplit("\n", 1)[-1]) and after.value.lstrip().startswith(")")):
            continue
        if not isinstance(part, ast.FormattedValue) or part.conversion != -1 or part.format_spec is not None:
            continue
        call = part.value
        if (isinstance(call, ast.Call) and ast.unparse(call.func) == "json.dumps"
                and len(call.args) == 1 and not call.keywords):
            match call.args[0]:
                case ast.Call(func=ast.Attribute(value=expr, attr="as_uri"), args=[], keywords=[]):
                    yield expr
