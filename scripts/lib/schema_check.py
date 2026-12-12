"""Validate run journals using the supported subset of JSON Schema 2020-12."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

DIALECT = "https://json-schema.org/draft/2020-12/schema"
ANNOTATIONS = frozenset({"$schema", "$id", "$defs", "$comment", "title", "description"})
KEYWORDS = frozenset({
    "$ref", "type", "const", "enum", "pattern", "minLength", "maxLength", "minimum", "maximum",
    "minItems", "uniqueItems", "required", "properties", "additionalProperties", "propertyNames",
    "items", "prefixItems", "allOf", "anyOf", "not", "if", "then", "else",
})
MAX_DEPTH = 64
# Containers the run journal wraps around an OpenCode reply's data at its deepest published position: the
# reply's fields sit in the attempt itself, the fifth container of the completed record (root, `completed`,
# the task, `attempts`, the attempt); the active claim is one shallower.
JOURNAL_WRAP_DEPTH = 4
DEPTH_ERROR = f"nests arrays and objects more than {MAX_DEPTH} deep"
_TYPES = {"object", "array", "string", "null", "boolean", "number", "integer"}
_REF = re.compile(r"#/\$defs/([^/~]+)")
_STRUCTURE = re.compile(r'[][{}"\\]')
_SURROGATE = re.compile(r"[\ud800-\udfff]")
Failure = tuple[str, str, str]


class SchemaError(ValueError):
    def __init__(self, location: str, problem: str):
        self.location = location
        super().__init__(f"{location} {problem}")


def _child(pointer: str, key: str | int) -> str:
    return pointer + "/" + str(key).replace("~", "~0").replace("/", "~1")


def _is_type(value: Any, name: str) -> bool:
    if name == "number":
        return type(value) in (float, int)
    if name == "integer":
        return type(value) is int or (isinstance(value, float) and value.is_integer())
    return type(value) is {"object": dict, "array": list, "string": str, "null": type(None), "boolean": bool}[name]


def _equal(left: Any, right: Any) -> bool:
    """JSON equality compares numbers by value and distinguishes booleans, including inside containers."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_equal(v, right[k]) for k, v in left.items())
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right, strict=True))
    return left == right and isinstance(left, bool) == isinstance(right, bool)


def check_schema(schema: Any) -> None:
    """Check keyword shapes everywhere; reject reference cycles that do not descend in the instance."""
    if not isinstance(schema, dict) or schema.get("$schema") != DIALECT:
        raise SchemaError("#", f"must declare the {DIALECT} dialect")
    definitions = schema.get("$defs", {})
    if not isinstance(definitions, dict):
        raise SchemaError("#/$defs", "must be an object of schemas")

    def visit(node: Any, pointer: str, refs: list[str]) -> None:
        if isinstance(node, bool):
            return
        if not isinstance(node, dict):
            raise SchemaError(pointer, "must be a schema")
        for key, arg in node.items():
            loc = _child(pointer, key)
            if key not in KEYWORDS and key not in ANNOTATIONS:
                raise SchemaError(loc, f"is the keyword {key!r}, which lcb's validator does not implement")
            valid = True
            if key == "$ref":
                match = _REF.fullmatch(arg) if isinstance(arg, str) else None
                if match and match[1] in definitions:
                    refs.append(match[1])
                else:
                    valid = False
            elif key in ("properties", "$defs"):
                if not isinstance(arg, dict):
                    raise SchemaError(loc, "must be an object of schemas")
                for name, sub in arg.items():
                    # Each definition starts its own graph. Properties consume a member.
                    dest = edges[name] if pointer == "#" and key == "$defs" else []
                    visit(sub, _child(loc, name), dest)
            elif key in ("allOf", "anyOf", "prefixItems"):
                if not isinstance(arg, list) or not arg:
                    raise SchemaError(loc, "must be a nonempty array of schemas")
                for i, sub in enumerate(arg):
                    visit(sub, _child(loc, i), [] if key == "prefixItems" else refs)
            elif key in ("if", "then", "else", "not"):
                visit(arg, loc, refs)
            elif key in ("items", "additionalProperties", "propertyNames"):
                visit(arg, loc, [])
            elif key == "type":
                names = arg if isinstance(arg, list) else [arg]
                valid = bool(names) and all(isinstance(n, str) and n in _TYPES for n in names)
                valid = valid and len(set(names)) == len(names)
            elif key == "pattern":
                try:
                    valid = isinstance(arg, str) and re.compile(arg) is not None
                except (re.error, OverflowError):
                    valid = False
            elif key in ("minItems", "minLength", "maxLength"):
                valid = _is_type(arg, "integer") and arg >= 0
            elif key in ("minimum", "maximum"):
                valid = _is_type(arg, "number")
            elif key == "required":
                valid = isinstance(arg, list) and all(isinstance(n, str) for n in arg) and len(set(arg)) == len(arg)
            elif key == "uniqueItems":
                valid = isinstance(arg, bool)
            elif key == "enum":
                valid = isinstance(arg, list) and bool(arg)
            elif key == "$schema":
                valid = arg == DIALECT
            elif key in ANNOTATIONS:
                valid = isinstance(arg, str)
            if not valid:
                raise SchemaError(loc, "has a value lcb's validator does not implement")

    edges: dict[str, list[str]] = {name: [] for name in definitions}
    visit(schema, "#", [])
    # Report the first definition in document order that participates in a cycle.
    for name, targets in edges.items():
        pending = targets.copy()
        seen = set()
        while pending:
            target = pending.pop()
            if target == name:
                raise SchemaError(_child("#/$defs", name), "has a recursive reference on the same instance")
            if target not in seen:
                seen.add(target)
                pending.extend(edges[target])


def read_schema(path: Path) -> dict:
    """Load the schema shipped with lcb, reporting file and syntax errors at the root."""
    try:
        if not path.is_file():
            raise SchemaError("#", "expected a regular schema file")
        schema = json.loads(path.read_text(encoding="utf-8"), parse_constant=_non_json)
        check_schema(schema)
    except SchemaError:
        raise
    except (OSError, ValueError, RecursionError) as exc:
        raise SchemaError("#", str(exc)) from exc
    return schema


def first_failure(instance: Any, schema: dict) -> Failure | None:
    """First failure in schema and instance order, including a JSON Pointer to its value."""
    check_schema(schema)
    return _first(instance, schema, schema.get("$defs", {}), "")


def _first(value: Any, node: dict | bool, defs: dict, ptr: str) -> Failure | None:
    if isinstance(node, bool):
        return None if node else (ptr, "false", "is not allowed")
    for key, arg in node.items():
        message = None
        failure = None
        if key == "$ref":
            failure = _first(value, defs[arg.removeprefix("#/$defs/")], defs, ptr)
        elif key == "type":
            names = arg if isinstance(arg, list) else [arg]
            if not any(_is_type(value, n) for n in names):
                message = "is not of type " + " or ".join(names)
        elif key == "const" and not _equal(value, arg):
            message = f"is not {json.dumps(arg)}"
        elif key == "enum" and not any(_equal(value, member) for member in arg):
            message = f"is not one of {json.dumps(arg)}"
        elif key == "pattern" and isinstance(value, str) and not re.search(arg, value):
            message = f"does not match {arg}"
        elif key == "minLength" and isinstance(value, str) and len(value) < arg:
            message = f"is shorter than the minimum length {arg}"
        elif key == "maxLength" and isinstance(value, str) and len(value) > arg:
            message = f"is longer than the maximum length {arg}"
        elif key == "minimum" and _is_type(value, "number") and value < arg:
            message = f"is less than the minimum {arg}"
        elif key == "maximum" and _is_type(value, "number") and value > arg:
            message = f"is greater than the maximum {arg}"
        elif key == "minItems" and isinstance(value, list) and len(value) < arg:
            message = f"has fewer items than the minimum {arg}"
        elif key == "uniqueItems" and arg and isinstance(value, list):
            if any(_equal(value[i], value[j]) for i in range(len(value)) for j in range(i)):
                message = "has duplicate items"
        elif key == "required" and isinstance(value, dict):
            for name in arg:
                if name not in value:
                    message = f"lacks the required member {json.dumps(name)}"
                    break
        elif key == "properties" and isinstance(value, dict):
            for name, sub in arg.items():
                if name in value and (failure := _first(value[name], sub, defs, _child(ptr, name))):
                    break
        elif key == "additionalProperties" and isinstance(value, dict):
            for name in value:
                if name in node.get("properties", {}):
                    continue
                if arg is False:
                    message = f"has the unexpected member {json.dumps(name)}"
                    break
                if failure := _first(value[name], arg, defs, _child(ptr, name)):
                    break
        elif key == "propertyNames" and isinstance(value, dict):
            for name in value:
                problem = _first(name, arg, defs, ptr)
                if problem:
                    return ptr, problem[1], f"has the member name {json.dumps(name)}, which {problem[2]}"
        elif key in ("items", "prefixItems") and isinstance(value, list):
            prefix = node.get("prefixItems", [])
            indexes = range(min(len(prefix), len(value))) if key == "prefixItems" else range(len(prefix), len(value))
            for i in indexes:
                if failure := _first(value[i], prefix[i] if key == "prefixItems" else arg, defs, _child(ptr, i)):
                    break
        elif key == "allOf":
            for sub in arg:
                if failure := _first(value, sub, defs, ptr):
                    break
        elif key == "anyOf":
            candidates = []
            for sub in arg:
                error = _first(value, sub, defs, ptr)
                if error is None:
                    break
                if error[:2] != (ptr, "type"):
                    candidates.append(error)
            else:
                if len(candidates) == 1:
                    return candidates[0]
                message = "matches none of the forms anyOf allows"
        elif key == "not" and _first(value, arg, defs, ptr) is None:
            message = "matches the form not forbids"
        elif key == "if":
            branch = "then" if _first(value, arg, defs, ptr) is None else "else"
            if branch in node:
                failure = _first(value, node[branch], defs, ptr)
        if failure:
            return failure
        if message:
            return ptr, key, message
    return None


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


def load_json(data: bytes, *, initial_depth: int = 0) -> Any:
    """Decode one portable checkpoint, bounding depth before Python enters its recursive decoder.
    `initial_depth` is the number of containers the caller will wrap this document in (the journal's positions
    around an OpenCode reply's data), so a document nested too deeply for that position is refused the same way."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"is not UTF-8 text (byte {exc.start})") from None
    depth = initial_depth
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
