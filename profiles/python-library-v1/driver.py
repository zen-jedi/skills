"""python-library-v1 driver: one observed JSON call to a named public callable of the project's entrypoint module.

Usage (cwd is the step's state directory):
  driver.py ENTRY CALL DOTTED_PATH ARGS_JSON          import the module, call the callable with positional and
                                                     keyword JSON arguments, print {"return": JSON} or
                                                     {"exception": "TypeName"}
  driver.py ENTRY LOOKUP DOTTED_PATH                  print {"callable": true|false} for whether the module
                                                     exports a callable attribute of that name

The subject module is imported only here, in the isolated subject subprocess (`python3 -I -S -B`), never in the
control interpreter. `ENTRY` is a flat module under `/snapshot`; the driver imports it by stem with the entry's
own directory (the declared snapshot root) at the head of `sys.path`, so the lookup is independent of the
process working directory (the observer chdirs to the step state directory). `DOTTED_PATH` names the callable as `module.attr.subattr` (module part = ENTRY stem)
or `attr.subattr`. `ARGS_JSON` is one strict JSON document `{"args": [...], "kwargs": {...}}` — either member may
be omitted — of plain JSON values (str/int/float/bool/null/list/dict).

Observation contract: a normal return whose serialized form fits within VALUE_LIMIT bytes prints
`{"return": value}` (deterministic compact JSON, sort_keys, no NaN); a larger one prints the SHA-256 of its
compact JSON form as `{"oversized_sha256": "..."}`. A `ValueError`, `TypeError` or `KeyError` raised by the call
prints `{"exception": "<type name>"}`; any other exception prints `{"error": "internal_exception"}` (a red
value, never a crash of the outer observer). The call itself is bounded by CALL_SECONDS wall-clock; a call past
it prints `{"error": "timeout"}`. Output over OBSERVER_LIMIT bytes never happens: the digest form bounds the
line. The driver itself stays stdlib-only and reads nothing but its arguments, the entrypoint module and
`sys.stdlib` module imports.
"""
import hashlib
import importlib
import json
import os
import signal
import sys
import time

CALL_SECONDS = 20
VALUE_LIMIT = 32768  # bytes of the return value's compact JSON form; one byte more prints the digest
OBSERVER_LIMIT = 65536  # stdout bytes the observer accepts; a digest line always stays far below
MODULES = "strict"

_REJECT = ("__import__", "builtins", "eval", "exec", "compile")


class Deadline(Exception):
    """The call ran past its wall-clock bound."""


def _expire(signum, frame):
    raise Deadline()


def line(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def emit(value):
    sys.stdout.write(line(value))
    sys.stdout.flush()
    return 0


def load_request(raw):
    def reject(token):
        raise ValueError(token)

    request = json.loads(raw, parse_constant=reject)
    if not isinstance(request, dict) or not set(request) <= {"args", "kwargs"}:
        raise ValueError("args")
    args = request.get("args", [])
    kwargs = request.get("kwargs", {})
    if not isinstance(args, list) or not isinstance(kwargs, dict) or not all(isinstance(k, str) for k in kwargs):
        raise ValueError("args")
    return args, kwargs


def serialize(value):
    """The value's compact JSON form, or the digest record when it exceeds VALUE_LIMIT or holds no JSON form."""
    try:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return {"non_json_sha256": hashlib.sha256(repr(value).encode("utf-8", "backslashreplace")).hexdigest()}
    if len(text.encode("utf-8")) > VALUE_LIMIT:
        return {"oversized_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    return value


def _subject_root(entry):
    """The directory holding the pinned snapshot entrypoint, exactly as the namespace binds it.

    The path comes from the trusted observer (never the subject): `/snapshot/<flat name>`, an absolute path
    inside the namespace. The observer chdirs the process to the step's state directory, so the entry's own
    directory — and only it — must be put on `sys.path` for the import to succeed; resolving the module from
    the interpreter's working directory (the original bug) or from any ambient root must stay impossible.
    """
    return os.path.dirname(os.path.abspath(entry))


def _import(entry, path):
    root = _subject_root(entry)
    entry = os.path.basename(entry)  # the observer binds ENTRY under /snapshot; keep its flat name
    if not entry.endswith(".py") or entry == ".py":
        sys.stderr.write("entrypoint must be a flat .py file\n")
        return None, 2
    stem = entry[:-3]
    # Nothing ambient resolves the subject: drop the working directory (""), the -I script directory (the
    # driver's own, when the driver itself is a path argument) and any duplicate of the entry directory.
    script_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    sys.path[:] = [item for item in sys.path
                   if item not in ("", root) and os.path.abspath(item or ".") not in ("", root, script_dir)]
    sys.path.insert(0, root)
    try:
        module = importlib.import_module(stem)
    except BaseException:  # A broken subject module is a red value, never a driver crash.
        return None, 3
    parts = path.split(".")
    # `mod.fn` and `fn` both name the attribute; a lone part equal to the stem is the attribute itself.
    if len(parts) > 1 and parts[0] == stem:
        parts = parts[1:]
    node = module
    for part in parts:
        try:
            node = getattr(node, part)
        except AttributeError:
            return None, 4
    return node, 0


def call(entry, path, raw):
    try:
        args, kwargs = load_request(raw)
    except (ValueError, RecursionError):
        sys.stderr.write("ARGS_JSON must be {\"args\": [...], \"kwargs\": {...}} of plain JSON values\n")
        return 2
    target, code = _import(entry, path)
    if code:
        return code
    if not callable(target):
        return emit({"callable": False})
    signal.signal(signal.SIGALRM, _expire)
    signal.setitimer(signal.ITIMER_REAL, CALL_SECONDS)
    try:
        value = target(*args, **kwargs)
        return emit({"return": serialize(value)})
    except Deadline:
        return emit({"error": "timeout"})
    except (Exception,) as exc:  # noqa: B014 - the exact allowed set, no subclasses filtered out
        if type(exc).__name__ in ("ValueError", "TypeError", "KeyError"):
            return emit({"exception": type(exc).__name__})
        return emit({"error": "internal_exception"})
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def lookup(entry, path):
    target, code = _import(entry, path)
    if code:
        return code
    return emit({"callable": callable(target)})


def main(argv):
    if len(argv) >= 3 and argv[1] == "call" and len(argv) == 4:
        return call(argv[0], argv[2], argv[3])
    if len(argv) == 3 and argv[1] == "lookup":
        return lookup(argv[0], argv[2])
    sys.stderr.write("usage: driver.py ENTRY call DOTTED_PATH ARGS_JSON | ENTRY lookup DOTTED_PATH\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
