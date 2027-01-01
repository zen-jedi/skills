"""Small, single-snapshot checks for the isolated v6 observer. No imports of test modules."""

import ast
import contextlib
import datetime
import inspect
import io
import itertools
import math
import re
import sys
import tempfile
import tokenize
from collections import Counter
from pathlib import Path
from types import FunctionType, GeneratorType, ModuleType
from typing import NamedTuple


def callable_export(tree, stem):
    """Recognize a single public function replacing its own module at import."""
    if stem.startswith("_") or stem == "sys":
        return
    body = tree.body[1:] if ast.get_docstring(tree, clean=False) is not None else tree.body
    # No rebinding, competing writes, conditional exports or decorated factories.
    match body:
        case [
            ast.Import(names=[ast.alias(name="sys", asname=None)]),
            ast.FunctionDef(name=name, decorator_list=[]),
            ast.Assign(targets=[ast.Subscript(
                value=ast.Attribute(value=ast.Name(id="sys"), attr="modules"), slice=ast.Name(id="__name__"),
            )], value=ast.Name(id=value)),
        ] if name == value == stem:
            return name


def _parameters(node):
    args = node.args
    if args.vararg or args.kwarg or args.kwonlyargs or args.posonlyargs:
        return ()
    return tuple(a.arg for a in args.args)


def _bound(module, node, path):
    fn = vars(module).get(node.name)
    return (
        type(fn) is FunctionType
        and fn.__code__.co_filename == str(path)
        and fn.__code__.co_firstlineno == node.lineno
        and not node.decorator_list
        and not node.name.startswith("_")
    )


def _inline_examples(doc):
    """Read a complete table of scalar reST pairs without evaluating expressions."""
    if len(doc) > 512 or "=>" not in doc:
        return ()
    doc = re.sub(r"^(?:utility function|examples?|mapping):\s*", "", doc, flags=re.I)
    parts = re.split(r"(?<=``),\s*(?=``)", doc)
    if not 2 <= len(parts) <= 8:
        return ()
    token = r"""``(-?[0-9]{1,12}|'[^'`\\\n]{0,48}'|"[^"`\\\n]{0,48}")``"""
    examples = {}
    for part in parts:
        match = re.fullmatch(token + r"\s*=>\s*" + token, part)
        if not match:
            return ()
        try:
            argument, answer = map(ast.literal_eval, match.groups())
        except (SyntaxError, ValueError):
            return ()
        if argument in examples:
            return ()
        examples[argument] = answer
    return tuple(examples.items())


def _check_examples(fn, examples):
    """Require both agreement and disagreement within the same documented table."""
    matched, failed = [], []
    for arg, expected in examples:
        actual = fn(arg)
        if (type(actual) is not type(expected) or (type(actual) is str and len(actual) > 100)
                or (type(actual) is int and actual.bit_length() > 128)):
            raise TypeError
        (matched if actual == expected else failed).append((arg, expected, actual))
    if failed and not matched:
        raise _FieldDisagreement
    if failed:
        arg, expected, actual = failed[0]
        control, value, _ = matched[0]
        return (f"{fn.__name__}({arg!r}) [docstring {arg!r} => {expected!r}, "
                f"control {control!r} => {value!r} passed]", repr(expected), repr(actual))


def _a1_order(read, suffix=""):
    """Establish the rollover, then require two consistent transpositions."""
    controls = [read(i) for i in (0, 1, 2, 25, 26)]
    if controls != [label + suffix for label in ("A", "B", "C", "Z", "AA")]:
        raise _FieldDisagreement
    expected = [controls[0][0] + ref for ref in controls[1:3]]
    actual = [read(i) for i in (27, 28)]
    if actual == expected:
        return
    if actual != [ref[0] + controls[0] for ref in controls[1:3]]:
        raise _FieldDisagreement
    return expected, actual


def _a1_letters(fn):
    """Only the documented standard alphabet is a valid probe input."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

    def read(offset):
        value = fn(offset + 1, alphabet)
        if type(value) is not str or not re.fullmatch(r"[A-Z]{1,3}", value):
            raise TypeError
        return value

    result = _a1_order(read)
    if result:
        expected, actual = result
        return (f"{fn.__name__}(28, A-Z), {fn.__name__}(29, A-Z) [documented one-based A1 column letters, "
                "ASCII uppercase alphabet. A, B, C and Z to AA controls passed. The next two columns keep "
                "the A prefix]", repr(expected), repr(actual))


def _column_return(fn, args, col, label, functions):
    """Observe one direct, locally defined column producer on this actual call."""
    if sys.getprofile() is not None:
        raise _FieldDisagreement
    pending = set()
    matches = []

    def trace(frame, event, value):
        caller = frame.f_back
        if caller is None or caller.f_code is not fn.__code__:
            return
        code = frame.f_code
        definition = functions.get(code.co_qualname)
        if (definition is None or code.co_filename != fn.__code__.co_filename
                or code.co_firstlineno != definition.lineno or not code.co_argcount):
            return
        if event == "call":
            arg = frame.f_locals.get(code.co_varnames[0])
            if type(arg) is int and arg == col:
                pending.add(id(frame))
        elif event == "return" and id(frame) in pending:
            pending.remove(id(frame))
            if type(value) is str and len(matches) < 2:
                matches.append((code.co_name, value == label))

    try:
        sys.setprofile(trace)
        output = fn(*args)
    finally:
        sys.setprofile(None)
    if len(matches) != 1 or not matches[0][1]:
        raise _FieldDisagreement
    return output, matches[0][0]


def _a1_columns(fn, node, boundary, functions):
    """Check A1 column order across the first rollover without a reference implementation."""
    row_first = node.args.args[0].arg == "row"

    def coordinates(row, col):
        return (row, col) if row_first else (col, row)

    def cell(row, col):
        value = fn(*coordinates(row, col))
        if type(value) is not str or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", value):
            raise TypeError
        return value

    # (1, 1) is valid with either indexing convention. Never try a negative index.
    base = {"A1": 1, "B2": 0}.get(cell(1, 1))
    if base is None or (boundary == "excel_address" and base != 1):
        raise _FieldDisagreement
    result = _a1_order(lambda offset: cell(base, base + offset), "1")
    if not result:
        return
    expected, actual = result
    columns = (base + 27, base + 28)
    evidence = "documented A1 notation"
    if boundary != "a1_columns":
        # A broken helper can make a correct wrapper fail every address check.
        # Require the correct letters to reach the wrapper before attributing it.
        helpers = set()
        for col, want, got in zip(columns, expected, actual, strict=True):
            output, helper = _column_return(fn, coordinates(base, col), col, want[:-1], functions)
            if type(output) is not str or output != got:
                raise _FieldDisagreement
            helpers.add(helper)
        if len(helpers) != 1:
            raise _FieldDisagreement
        evidence = "documented Excel address"
        if boundary == "a1_pair":
            inverse = "a1_to_" + node.name.removesuffix("_to_a1")
            if inverse not in functions or len(_parameters(functions[inverse])) != 1:
                raise _FieldDisagreement
            for col, label in zip((base, base + 26, *columns), ("A1", "AA1", *expected), strict=True):
                decoded = fn.__globals__[inverse](label)
                if (type(decoded) is not dict or len(decoded) != 2
                        or any(type(k) is not str or type(v) is not int for k, v in decoded.items())
                        or decoded != dict(zip(_parameters(node), coordinates(base, col), strict=True))):
                    raise _FieldDisagreement
            evidence = f"A1 conversion. {inverse} decoded AB1 and AC1 to the input coordinates"
        evidence += f". Direct helper {helpers.pop()} returned AB and AC before assembly"
    calls = ", ".join(f"{fn.__name__}{coordinates(base, col)}" for col in columns)
    return (f"{calls} [{evidence}, base {base}. A1, B1, C1 and Z1 to AA1 controls passed. "
            "The next two columns must keep the A prefix]", repr(expected), repr(actual))


def _absolute_path(fn):
    """Test injectivity on existing directories and require a matching shallow control."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        names = ("leaf", "left/leaf", "right/leaf")
        for name in names:
            (root / name).mkdir(parents=True)
        outputs = [fn(str(root), name) for name in names]
        if any(type(v) is not str or len(v) > 4096 or not Path(v).is_absolute() for v in outputs):
            raise TypeError
        paths = tuple(Path(v).resolve(strict=True) for v in outputs)
        if paths == tuple(root / name for name in names):
            return
        if paths != (root / names[0],) * 3:
            raise _FieldDisagreement
        return (f"{fn.__name__}(root, 'left/leaf') [docstring requires an absolute version of the requested "
                "relative path under the source tree. Existing leaf control passed. Both left/leaf and "
                "right/leaf resolved to the same leaf under root]", "root/left/leaf", "root/leaf")


def _path_identity(fn):
    """Exercise real non-directory inputs with equal basenames, in an isolated cwd."""
    with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
        Path("nested").mkdir()
        for name in ("unit.py", "nested/unit.py"):
            Path(name).touch()
            values = list(itertools.islice(fn([name]), 2))
            if len(values) != 1 or type(values[0]) is not str:
                raise TypeError
            if values[0] != name:
                if name == "unit.py":
                    raise _FieldDisagreement
                if values[0] == "unit.py":
                    return (f"{fn.__name__}([{name!r}]) [docstring requires non-directories yielded as-is. "
                            "Existing files, bare filename control passed]", repr([name]), repr(values))


def _escape_mode(fn, node, root):
    """Match an ESC table row by its action and parameter, independently of the return code."""
    commands = set()
    for file in ("README.rst", "README.md"):
        path = root / file
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128_000:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if len(line) > 240:
                continue
            match = re.fullmatch(r"\s*ESC\s+\[\s+mode\s+([A-Za-z])\s+#\s*([a-z ]+)\s*", line)
            if match and "_".join(w for w in match[2].split() if w != "the") == node.name:
                commands.add(match[1])
    if len(commands) != 1:
        return
    code, = commands
    default = node.args.defaults[0].value
    outputs = [fn(i) for i in (0, 1, 2)]
    if any(type(s) is not str or not re.fullmatch(r"\x1b\[[012]" + code, s) for s in outputs):
        raise TypeError
    if len(set(outputs)) != 1:
        return
    implicit = fn()
    if type(implicit) is not str or implicit != outputs[default]:
        raise _FieldDisagreement
    # One explicit mode agrees. The other two are independently contradicted.
    mode = next(i for i in (default, 0, 1) if outputs[i] != f"\x1b[{i}{code}")
    return (f"{node.name}(mode={mode}) [README: ESC [ mode {code} for {node.name.replace('_', ' ')}. "
            "Explicit modes 0, 1, 2 and the default all produced the same sequence]",
            repr(f"\x1b[{mode}{code}"), repr(outputs[mode]))


def surface(node, source):
    """Recognize executable boundaries, independently of the observed answer."""
    if node.decorator_list or node.name.startswith("_") or not node.args.args:
        return
    params = _parameters(node)
    original = ast.get_docstring(node) or ""
    doc = " ".join(original.lower().split())
    if len(params) == 1 and _inline_examples(original):
        return "inline_examples"
    if (len(params) in (2, 4) and len(node.args.defaults) == len(params) - 2
            and set(params[:2]) in ({"row", "col"}, {"row", "column"})
            and all(isinstance(v, ast.Constant) and v.value is False for v in node.args.defaults)
            and (len(params) == 2 or set(params[2:]) in ({"row_abs", "col_abs"}, {"abs_row", "abs_col"}))
            and len(doc) <= 600 and re.fullmatch(
                r"(?:converts? [^.]+? (?:to|into)|returns?) (?:an? )?(?:excel )?"
                r"(?:(?:cell (?:address|reference)(?: string)? in )?a1 notation|a1 (?:cell )?(?:reference|address))\.?",
                doc.split(". ", 1)[0])
            and not re.search(r"\b(?:not|never|except|unless|if|when|only|without|sometimes|may|range|reversed?|custom)\b", doc)):
        return "a1_columns"
    if (len(params) == 2 and not node.args.defaults and len(doc) <= 600
            and not re.search(r"\b(?:not|never|only|except|unless|if|when|may|custom|reversed?|range|zero)\b", doc)):
        if (params[1] == "alphabet" and re.search(r"\bcolumn (?:position|number|index)\b.*\bto\b.*\ba1 notation\b", doc)
                and re.search(r"\b(?:1|one)[ -](?:indexed|based)\b", doc)
                and re.search(r"\b(?:ascii (?:26 )?(?:lowercase or )?uppercase|uppercase ascii) letters\b", doc)):
            return "a1_letters"
        if set(params) in ({"row", "col"}, {"row", "column"}):
            column = "col" if "col" in params else "column"
            if not doc and node.name == "_".join(params) + "_to_a1":
                return "a1_pair"
            if (re.match(r"converts? (?:index )?row/col(?:umn)? to (?:an )?excel (?:cell )?address\b", doc)
                    and re.search(r":param row: [^:]*\bstart(?:ing)? at 1\b", doc)
                    and re.search(rf""":param {column}: [^:]*\bstart(?:ing)? at 1\b[^:]*column ["']a["']""", doc)):
                return "excel_address"
    if (len(params) == 1 and not node.args.defaults and len(doc) <= 600
            and re.search(r"(?:^|\. )(?:any|all) non-directories (?:will be|are) yielded as-is\.$", doc)
            and not re.search(r"\b(?:unless|only|except|excluding|sometimes)\b", doc)
            and any(isinstance(v, ast.Yield) for v in ast.walk(node))):
        return "path_identity"
    if (len(params) == 2 and not node.args.defaults and len(doc) <= 600
            and re.fullmatch(r"(?:source|base|root)(?:_tree|_dir|_root)?", params[0])
            and re.fullmatch(r"(?:requested|relative|rel)(?:_path)?|path", params[1])
            and re.search(r"\brelative path\b.*\bunder (?:the )?(?:given )?(?:source tree|root|base directory)\.", doc)
            and re.search(r"(?:^|\. )returns? an absolute version of the requested path\.$", doc)
            and not re.search(r"\b(?:not|never|except|unless|if|when|only|without|sometimes|may|basename|flatten)\b", doc)):
        return "absolute_path"
    if (params == ("mode",) and len(node.args.defaults) == 1 and not doc
            and isinstance(node.args.defaults[0], ast.Constant) and type(node.args.defaults[0].value) is int
            and node.args.defaults[0].value in (0, 1, 2)
            and any(isinstance(v, ast.Name) and v.id == "CSI" for v in ast.walk(node))):
        return "escape_mode"
    if (len(params) >= 2 and params[1] == "alphabet" and len(params) - len(node.args.defaults) == 2
            and len(doc) <= 600 and "alphabet" in doc
            and re.search(r"\b(?:output|result) (?:has |is )?(?:the )?most significant digit first\b", doc)
            and not re.search(r"\b(?:not|never|except|unless|least|reversed|if|when|little|lsb|only|without|sometimes|might|may)\b", doc)):
        return "digit_order"
    if params[1:] == ("encoding", "errors") and any(
        kind in {"encode", "decode"} for _, _, _, kind, _ in _contracts(node)
    ):
        return "codec"
    summary = doc.split(". ", 1)[0]
    if re.search(r"\b(?:not|never|only|without|except|unless|unsupported|literal|lexicographic)\b", summary):
        return
    if (len(params) == 1 and re.search(
            r"\b(?:replace|collapse|reduce|compress|squeeze)s? (?:runs of |consecutive |repeated |repeating |multiple )"
            r"(?:empty|blank) lines (?:with|to|into) (?:a single|one) (?:empty|blank) line\b", summary)
            and not re.search(r"\b(?:except|unless|outside|limit|leading|trailing|preserve|keep|only|inside|within|when|if)\b", doc)):
        return "blank_lines"
    if len(params) == 1 and "import statement" in doc and "comment" in summary and "import" in summary:
        if any(isinstance(v, ast.Constant) and v.value == "#" for v in ast.walk(node)):
            return "comment"
    if (len(params) >= 1 and len(params) - len(node.args.defaults) == 1
            and re.search(r"\bnaturally sorted (?:list|sequence)|\bsorts? (?:an? )?(?:iterable|sequence|list) naturally\b", summary)):
        return "natural"
    if ("start" in [a.arg for a in node.args.args[1:]] and "equivalent" in summary
            and re.search(r"\bbuilt-?in\s+[^a-z]*enumerate\b", summary)
            and not node.args.posonlyargs and not node.args.vararg and not node.args.kwonlyargs
            and len(node.args.args) - len(node.args.defaults) <= 1):
        return "enumerate"
    if (len(params) == 1 and "version" in params[0] and "version" in node.name
            and re.search(r"encoded in nibbles\s+xxxx\.yy\.zz\b", source, re.I)
            and {0xFFFF0000, 0xFF00, 0xFF} <= {v.value for v in ast.walk(node) if isinstance(v, ast.Constant)}):
        return "packed"
    if (node.name == "remove_whitespace" and len(params) == 2 and params[1] == "line_separator"
            and len(node.args.defaults) == 1 and not doc
            and any(isinstance(v, ast.Attribute) and v.attr == "replace" for v in ast.walk(node))):
        return "spacing"
    if (len(params) == 2 and not node.args.defaults and not doc
            and {"True", "False", "bool"} <= {v.value for v in ast.walk(node) if isinstance(v, ast.Constant)}
            and re.search(r"\bargv\b", source) and "bool, optional" in source):
        return "switch"
    # Existing assertions decide whether an escape operation mishandles a suffix.
    if "escape" in summary and "markup" in summary and any(
        isinstance(n, ast.Attribute) and n.attr == "endswith" for n in ast.walk(node)
    ):
        return "suffix"


def _boundaries(kind):
    if kind == "comment":
        yield "Python import statement and comment (tokenize.COMMENT)", ("import os # ok",), ("import os # x # y",)
    elif kind == "natural":
        yield "natural order compares digit runs numerically", (["v2", "v1"],), (["v12", "v3"],)
    elif kind == "enumerate":
        yield "built-in enumerate with explicit start", (["x"], 0), (["x"], 7)
    elif kind == "blank_lines":
        yield "two interior empty lines collapse to one", ("top\n\nbottom",), ("top\n\n\nbottom",)
    elif kind == "spacing":
        yield "equivalent Python imports with a whitespace-only line", ("import a\n \nimport b",), ("import a\n\f\nimport b",)


def _observed(fn, args, kind):
    """Compare only the relevant property. Unsupported result shapes produce a gap."""
    x = args[0]
    if kind == "comment":
        tokens = tokenize.generate_tokens(io.StringIO(x).readline)
        comment, = [t for t in tokens if t.type == tokenize.COMMENT]
        expected = x[:comment.start[1]].strip(), comment.string[1:].strip()
        result = fn(x)
        if type(result) is not tuple or len(result) != 2 or not all(type(s) is str for s in result):
            raise TypeError
        actual = tuple(s.strip() for s in result)
    elif kind == "natural":
        expected = sorted(x, key=lambda s: int(s[1:]))
        actual = fn(list(x))
        if type(actual) is not list or not all(type(s) is str for s in actual) or sorted(actual) != sorted(x):
            raise TypeError
    elif kind == "blank_lines":
        expected = "top\n\nbottom"
        actual = fn(x)
        if type(actual) is not str or len(actual) > 128 or not re.fullmatch(r"top\n+bottom", actual):
            raise TypeError
    elif kind == "spacing":
        expected = fn("import a\n\nimport b")
        actual = fn(x)
        if type(expected) is not str or type(actual) is not str or expected != "importaimportb":
            raise TypeError
    else:
        expected = list(enumerate(x, start=args[1]))
        actual = list(itertools.islice(fn(list(x), start=args[1]), len(x) + 1))
        if (len(actual) != len(x) or type(actual[0]) is not tuple or len(actual[0]) != 2
                or type(actual[0][0]) is not int or type(actual[0][1]) is not str or actual[0][1] != x[0]):
            raise TypeError
    if max(len(repr(expected)), len(repr(actual))) > 128:
        raise ValueError
    return actual == expected, repr(expected), repr(actual)


class _FieldDisagreement(Exception):
    """An isolated field does not corroborate the mixed measurement."""


def _packed_fields(fn):
    """Require the same single-field mismatch in isolation and in a mixed word."""
    parts = (0x00010000, 0x00000200, 0x00000003)
    mixed = sum(parts)

    def decode(word):
        data = word.to_bytes(4, "big")
        expected = (int.from_bytes(data[:2], "big"), data[2], data[3])
        value = fn(word)
        if (type(value) is not tuple or len(value) != 3
                or not all(type(v) is int and 0 <= v <= 0xffff for v in value)):
            raise TypeError
        return expected, value

    expected, actual = decode(mixed)
    if actual == expected:
        return None
    changed = [i for i in range(3) if expected[i] != actual[i]]
    if len(changed) != 1:
        raise _FieldDisagreement
    field, = changed
    controls = []
    for i, word in enumerate(parts):
        required, observed = decode(word)
        if i != field:
            if required != observed:
                raise _FieldDisagreement
            controls.append(f"{word:#010x}")
        else:
            if observed != tuple(actual[j] if j == field else v for j, v in enumerate(required)):
                raise _FieldDisagreement
            isolated = f"{word:#010x} returned {observed}, expected {required}"
    detail = (f"module layout 'encoded in nibbles xxxx.yy.zz', masks 0xffff0000/0xff00/0xff. "
              f"Isolated {isolated}. Controls {', '.join(controls)} passed")
    return mixed, expected, actual, detail


def _bare_flag(module, tree, path, fn, node):
    """A failed direct call on an advertised flag, with an explicit-value control."""
    entry = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"), None)
    if not entry or not _bound(module, entry, path) or "argv" not in _parameters(entry):
        return
    flags = [
        "--" + flag.replace("_", "-") for v in tree.body
        if isinstance(v, ast.Assign) and isinstance(v.value, ast.Constant) and type(v.value.value) is str
        for flag in re.findall(r"(?m)^\s*([a-z_]+)\s*:\s*bool, optional\s*$", v.value.value)
    ]
    if not flags or fn("True", "bool") is not True or fn("False", "bool") is not False:
        return
    main = vars(module)["main"]
    old = sys.stdin
    try:
        sys.stdin = io.TextIOWrapper(io.BytesIO())
        with contextlib.redirect_stdout(io.StringIO()) as help_text, contextlib.redirect_stderr(io.StringIO()):
            try:
                main(argv=["--help"])
            except SystemExit as stop:
                if stop.code not in (None, 0):
                    return
            displayed = set(re.findall(r"(?m)^\s*(--[a-z-]+)\s+:\s*bool\b", help_text.getvalue()))
            flag = next((f for f in flags if f in displayed), None)
            if not flag:
                return
            main(argv=[flag + "=True"])
            try:
                main(argv=[flag])
            except Exception as exc:
                frame = exc.__traceback__.tb_next
                if not frame or frame.tb_frame.f_code is not main.__code__:
                    return
                origin = frame.tb_next
                if not origin or origin.tb_next or origin.tb_frame.f_code is not fn.__code__:
                    return
                args = [origin.tb_frame.f_locals.get(k) for k in _parameters(node)]
                if all(type(v) is str for v in args) and args == ["", "bool"]:
                    return (f"main(argv=[{flag!r}]) per --help '{flag} : bool' calls {node.name}('', 'bool') "
                            f"at line {frame.tb_lineno}. {flag}=True succeeded", type(exc).__name__)
    finally:
        sys.stdin = old


def _contracts(node):
    """Yield (basis, passing control, challenge, measurement, inferred)."""
    doc = " ".join((ast.get_docstring(node) or "").lower().split())
    params = _parameters(node)
    if re.search(r"\b(?:unless|except|does not|do not|never|without|formerly)\b", doc):
        return
    if len(params) == 1 and "string" in doc:
        if re.search(r"\b(?:result|output) is always (?:lowercased|lowercase)\b", doc):
            yield "documented always lowercased result", ("abc",), ("MiXeD",), "lower", False
        if "non-alphanumeric/." in doc and "replaced" in doc:
            yield "documented replacement excludes dots", ("ab",), ("a.b",), "dot", False
        if "ansi" in doc and re.search(r"\b(?:display|on-screen|visible) (?:length|width)\b", doc):
            yield "ANSI SGR has zero display width", ("abc",), ("\x1b[31mabc\x1b[0m",), "width", False
    if (
        len(params) == 2
        and params[1] in {"width", "length", "limit", "max_length"}
        and re.search(r"\b(?:trim|truncate) a string\b", doc)
        and "ansi" in doc
    ):
        yield "ASCII trim length bound", ("abc", 3), ("abcd", 2), "limit", True
    if (
        len(params) == 3
        and "iso week date" in doc
        and "53 weeks" in doc
        and all(p.endswith(s) for p, s in zip(params, ("year", "week", "day"), strict=True))
    ):
        end = datetime.date(2015, 12, 31)
        yield "documented ISO 53-week year (date.isocalendar)", (2015, 1, 1), tuple(end.isocalendar()), "iso", False
    if (
        len(params) != 3
        or params[1:] != ("encoding", "errors")
        or re.search(r"\b(?:only|fixed|ignore[ds]?|unsupported|always|except)\b", doc)
    ):
        return
    # Require a declared direction and direct returns of a codec method on this input.
    for method, output, sample in (("encode", "bytes", "é"), ("decode", "str", b"\xe9")):
        annotated = isinstance(node.returns, ast.Name) and node.returns.id == output
        if not annotated and not (node.returns is None and method + "d" in doc):
            continue
        calls = [r.value for r in ast.walk(node) if isinstance(r, ast.Return) and isinstance(r.value, ast.Call)]
        if calls and all(
            isinstance(c.func, ast.Attribute)
            and isinstance(c.func.value, ast.Name)
            and c.func.value.id == params[0]
            and c.func.attr == method
            for c in calls
        ):
            plain = "a" if method == "encode" else b"a"
            yield f"explicit encoding argument vs {method} codec", (plain, "ascii"), (sample, "latin-1"), method, True


def _codec_contrast(fn, name, kind):
    """Vary only the named codec on an input representable in both directions."""
    value = "é" if kind == "encode" else b"\xc3\xa9"
    convert = getattr(value, kind)
    utf8, latin = convert("utf-8"), convert("latin-1")
    try:
        first = fn(value, encoding="utf-8")
        second = fn(value, encoding="latin-1")
    except (Exception, SystemExit):
        # The original, separately measured mismatch remains an inference.
        return ""
    if type(first) is not type(utf8) or type(second) is not type(latin):
        return ""
    if first != utf8 or second != first or utf8 == latin:
        return ""
    return (
        f"Only encoding changed: {name}({value!a}, encoding='utf-8') and "
        f"{name}({value!a}, encoding='latin-1') both returned {first!a}. "
        f"Python {kind} on the same input yields {utf8!a} and {latin!a} respectively. "
        "The explicit encoding parameter had no effect on this input. Separate check: "
    )


def _measure(fn, args, kind):
    if kind in {"natural", "blank_lines", "spacing", "comment", "enumerate"}:
        return _observed(fn, args, kind)
    if kind == "iso":
        expected = datetime.date.fromisocalendar(*args).isoformat()
    elif kind in {"encode", "decode"}:
        expected = repr(getattr(args[0], kind)(args[1]))
    elif kind == "limit":
        expected = f"length <= {args[1]}"
    elif kind == "width":
        expected = "3"
    elif kind == "dot":
        expected = repr(args[0])
    else:
        expected = "no uppercase letters"
    try:
        value = fn(*args)
    except ValueError as exc:
        if kind not in {"encode", "decode", "iso"}:
            raise
        return False, expected, "raises " + type(exc).__name__
    if kind == "iso" and type(value) in (datetime.date, datetime.datetime):
        actual = value.isoformat()[:10]
    elif kind == "width" and type(value) is int:
        actual = str(value)
    elif kind in {"dot", "encode", "decode", "limit", "lower"} and type(value) in (str, bytes) and len(value) <= 80:
        actual = repr(value)
        if kind == "limit" and type(value) is str:
            return len(value) <= args[1], expected, f"{actual} (length {len(value)})"
        if kind == "lower" and type(value) is str:
            return value.lower() == value, expected, actual
        if kind in {"lower", "limit"}:
            raise TypeError
    else:
        raise TypeError
    return actual == expected, expected, actual


def _numeric_literal(node):
    """Return a bounded builtin number, excluding booleans and computed cells."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        atom = node.operand
    else:
        atom = node
    if not isinstance(atom, ast.Constant):
        return None
    value = atom.value
    if type(value) is int and value.bit_length() <= 400 or type(value) is float and math.isfinite(value):
        return ast.literal_eval(node)
    return None


def _table(test, bindings, *, numerical=False):
    """Recognize a literal two-column table and an exact, side-effect-free assertion body."""
    params = _parameters(test)
    if len(params) != 2 or test.args.defaults or len(test.decorator_list) != 1 or not test.name.startswith("test_"):
        return
    mark = test.decorator_list[0]
    if not (
        isinstance(mark, ast.Call)
        and ast.unparse(mark.func) == "pytest.mark.parametrize"
        and len(mark.args) == 2
        and not mark.keywords
    ):
        return
    fields, rows = mark.args
    if isinstance(fields, ast.Constant) and type(fields.value) is str:
        names = tuple(x.strip() for x in fields.value.split(","))
    elif isinstance(fields, (ast.Tuple, ast.List)) and all(
        isinstance(e, ast.Constant) and type(e.value) is str for e in fields.elts
    ):
        names = tuple(e.value for e in fields.elts)
    else:
        return
    if not (
        names == params
        and isinstance(rows, (ast.Tuple, ast.List))
        and 1 <= len(rows.elts) <= 32
    ):
        return
    x, y = params
    first = test.body[0]
    if isinstance(first, ast.Assert) and len(test.body) == 1 and isinstance(first.test, ast.Compare):
        call = first.test.left
        if ast.unparse(first) != f"assert {ast.unparse(call)} == {y}":
            return
        unpack = False
    elif (
        isinstance(first, ast.Assign)
        and len(first.targets) == 1
        and isinstance(first.targets[0], ast.Tuple)
        and len(first.targets[0].elts) == 2
        and all(isinstance(e, ast.Name) for e in first.targets[0].elts)
    ):
        a, b = (e.id for e in first.targets[0].elts)
        checks = [ast.unparse(t) for t in test.body[1:]]
        if len({a, b, x, y}) < 4 or checks not in (
            [f"assert {a} == {y}"],
            [f"assert {a} == {y}", f"assert {b} == {x}"],
        ):
            return
        call, unpack = first.value, True
    else:
        return
    if not isinstance(call, ast.Call) or ast.unparse(call) != f"{ast.unparse(call.func)}({x})":
        return
    name = bindings.get(ast.unparse(call.func))
    if not name or (numerical and unpack):
        return
    cases = []
    for row in rows.elts:
        if not isinstance(row, (ast.List, ast.Tuple)) or len(row.elts) != 2:
            return
        raw, expected = row.elts
        if not isinstance(raw, ast.Constant) or type(raw.value) is not str or len(raw.value) > 100:
            return
        if numerical:
            value = _numeric_literal(expected)
            if value is None:
                return
        elif isinstance(expected, ast.Constant) and type(expected.value) is str and len(expected.value) <= 100:
            value = expected.value
        else:
            return
        cases.append((name, unpack, row.lineno, raw.value, value))
    yield from cases


def direct_tables(tree, *, with_rows=False):
    """Locate exact single-call assertions backed by bounded literal pytest rows."""
    for test in tree.body:
        if not isinstance(test, ast.FunctionDef) or not test.decorator_list or len(test.body) != 1:
            continue
        check = test.body[0]
        if not isinstance(check, ast.Assert) or not isinstance(check.test, ast.Compare):
            continue
        call = check.test.left
        if not isinstance(call, ast.Call) or check.lineno != check.end_lineno:
            continue
        if not (isinstance(call.func, ast.Name) or
                isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)):
            continue
        symbol = ast.unparse(call.func)
        bindings = {symbol: symbol}
        numeric = None
        if not next(_table(test, bindings), None):
            # Numeric expectations require real pytest execution. The offline
            # string-table fallback never infers a finding from these rows.
            numeric = frozenset((x, repr(y)) for *_, x, y in _table(test, bindings, numerical=True))
            if not numeric or len({raw for raw, _ in numeric}) != len(numeric):
                continue
        params = _parameters(test)
        yield (call, params, numeric) if with_rows else (call, params)


def _calendar_argument(node, constructors, values):
    """Interpret a bounded stdlib calendar constructor without executing test code."""
    if isinstance(node, ast.Name) and node.id in values:
        return values[node.id]
    if (not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name)
            or node.func.id not in constructors or len(node.args) + len(node.keywords) > 8):
        raise ValueError
    args = [ast.literal_eval(a) for a in node.args]
    kwargs = {k.arg: ast.literal_eval(k.value) for k in node.keywords}
    if (None in kwargs or len(kwargs) != len(node.keywords)
            or not all(type(v) is int and v.bit_length() <= 32 for v in (*args, *kwargs.values()))):
        raise ValueError
    return constructors[node.func.id](*args, **kwargs)


def _calendar_checks(path, module, functions):
    """Recover standalone boolean assertions after suite collection failed."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256_000:
        return
    tree = ast.parse(path.read_bytes())
    constructors, names, imports = {}, set(), set()
    for stmt in tree.body:
        if isinstance(stmt, (ast.ImportFrom, ast.Import)):
            for item in stmt.names:
                key = item.asname or item.name.split(".")[0]
                if item.name == "*" or key in imports or getattr(stmt, "level", 0):
                    return
                imports.add(key)
                if not isinstance(stmt, ast.ImportFrom) or item.asname:
                    continue
                if stmt.module == "datetime" and key in ("date", "datetime", "timedelta"):
                    constructors[key] = getattr(datetime, key)
                elif stmt.module == module and key in functions:
                    names.add(key)
        elif isinstance(stmt, ast.FunctionDef):
            if stmt.name.startswith(("setup_", "teardown_", "pytest_")):
                return
        elif not (isinstance(stmt, ast.Assign) or isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
            return
    if not constructors or not names:
        return
    protected = imports | {"pytestmark"}
    if any((isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in protected)
           or (isinstance(n, ast.FunctionDef) and n.name in protected) for n in ast.walk(tree)):
        return
    for test in tree.body:
        if (not isinstance(test, ast.FunctionDef) or not test.name.startswith("test_")
                or test.decorator_list or test.args.args or test.args.posonlyargs or test.args.kwonlyargs
                or test.args.vararg or test.args.kwarg or len(test.body) > 9):
            continue
        check = test.body[-1]
        if not isinstance(check, ast.Assert) or check.msg:
            continue
        expr = check.test
        positive = not (isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not))
        call = expr if positive else expr.operand
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                or call.func.id not in names or call.keywords or not 1 <= len(call.args) <= 6):
            continue
        values = {}
        try:
            for binding in test.body[:-1]:
                if (not isinstance(binding, ast.Assign) or len(binding.targets) != 1
                        or not isinstance(binding.targets[0], ast.Name) or binding.targets[0].id in values):
                    raise ValueError
                values[binding.targets[0].id] = _calendar_argument(binding.value, constructors, values)
            args = [_calendar_argument(a, constructors, values) for a in call.args]
        except (TypeError, ValueError, OverflowError, RecursionError):
            continue
        yield call.func.id, check.lineno, args, positive


def _literal_bindings(tree, module, functions, *, sibling=False):
    """Resolve explicit imports to the exact loaded API, including package exports."""
    names = {"pytestmark", "__test__"}
    bindings = {}
    owners = {module.__name__, module.__name__.partition(".")[0]}
    imported = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            if (stmt.name in names or stmt.name.startswith(("setup", "teardown", "pytest_"))
                    or any("fixture" in ast.unparse(dec) for dec in stmt.decorator_list)):
                return {}
            names.add(stmt.name)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for item in stmt.names:
                key = item.asname or item.name.split(".")[0]
                if isinstance(stmt, ast.Import) and not item.asname:
                    if key in imported and "." in item.name:
                        continue  # import pkg.child leaves the existing pkg binding intact
                    imported.add(key)
                if key in names or item.name == "*":
                    return {}
                names.add(key)
                direct = isinstance(stmt, ast.ImportFrom)
                if direct and stmt.level:
                    parent, _, leaf = module.__name__.rpartition(".")
                    package = sys.modules.get(parent)
                    if (not sibling or stmt.level != 1 or stmt.module or item.name != leaf
                            or type(package) is not type(sys) or vars(package).get(leaf) is not module):
                        return {}
                    direct = False
                    source = module.__name__
                else:
                    source = stmt.module if direct else item.name if item.asname else key
                owner = module if source == module.__name__ else sys.modules.get(source)
                if (source not in owners or type(owner) is not type(sys)
                        or not direct and source != module.__name__ and item.name not in sys.modules):
                    continue
                for name in functions:
                    if direct and item.name != name:
                        continue
                    if vars(owner).get(name) is vars(module)[name]:
                        bindings[key if direct else f"{key}.{name}"] = (owner, name, vars(module)[name])
        elif isinstance(stmt, ast.Assign) and all(isinstance(t, ast.Name) for t in stmt.targets):
            if any(t.id in names for t in stmt.targets):
                return {}
            try:
                ast.literal_eval(stmt.value)
            except (ValueError, TypeError, RecursionError):
                return {}
            names.update(t.id for t in stmt.targets)
        elif isinstance(stmt, (ast.If, ast.Try)):
            # Allow version and optional-import blocks only if they cannot
            # skip the module, change a binding or run setup code.
            conditional = set()
            for node in ast.walk(stmt):
                if isinstance(node, ast.alias):
                    conditional.add(node.asname or node.name.split(".")[0])
                elif isinstance(node, ast.Call) or isinstance(node, ast.ExceptHandler) and node.name:
                    return {}
                elif isinstance(node, ast.stmt) and not isinstance(node, (ast.If, ast.Try, ast.Import, ast.ImportFrom)):
                    return {}
            if "*" in conditional or names & conditional:
                return {}
            names.update(conditional)
        elif not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
            return {}
    return bindings


def _parameter_assertions(test):
    """Only the first unconditional predicate, projected onto its literal input column."""
    if len(test.decorator_list) != 1 or not _parameters(test) or test.args.defaults:
        return
    mark, first = test.decorator_list[0], test.body[0]
    if (not isinstance(mark, ast.Call) or ast.unparse(mark.func) != "pytest.mark.parametrize"
            or len(mark.args) != 2 or mark.keywords or not isinstance(mark.args[0], ast.Constant)
            or type(mark.args[0].value) is not str or not isinstance(mark.args[1], (ast.List, ast.Tuple))
            or not isinstance(first, ast.Assert) or first.msg):
        return
    columns = tuple(s.strip() for s in mark.args[0].value.split(","))
    if columns != _parameters(test) or len(set(columns)) != len(columns):
        return
    expr = first.test
    if (not isinstance(expr, ast.Compare) or len(expr.ops) != 1 or not isinstance(expr.ops[0], ast.Is)
            or not isinstance(expr.comparators[0], ast.Constant) or type(expr.comparators[0].value) is not bool
            or not isinstance(expr.left, ast.Call) or expr.left.keywords or len(expr.left.args) != 1
            or not isinstance(expr.left.args[0], ast.Name) or expr.left.args[0].id not in columns):
        return
    column = columns.index(expr.left.args[0].id)
    func = ast.unparse(expr.left.func)
    root = func.split(".")[0]
    if root in columns or any(
        (isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)) and n.id == root)
        or isinstance(n, (ast.Import, ast.ImportFrom, ast.Yield, ast.YieldFrom))
        for n in ast.walk(test)
    ):
        return
    for row in mark.args[1].elts:
        if len(columns) == 1:
            arg = row
        elif isinstance(row, (ast.Tuple, ast.List)) and len(row.elts) == len(columns) and not any(
            isinstance(item, ast.Starred) for item in row.elts
        ):
            arg = row.elts[column]
        else:
            continue
        if isinstance(arg, ast.Constant) and type(arg.value) is str and len(repr(arg.value)) <= 100:
            yield first.lineno, func, arg, expr.comparators[0].value


def _assertion_inputs(test, pytest_import):
    if test.decorator_list:
        if pytest_import:
            yield from _parameter_assertions(test)
        return
    if (test.args.args or test.args.posonlyargs or test.args.kwonlyargs
            or test.args.vararg or test.args.kwarg or len(test.body) > 8
            or not all(isinstance(s, ast.Assert) and not s.msg for s in test.body)):
        return
    for check in test.body:
        expr = check.test
        if (not isinstance(expr, ast.Compare) or len(expr.ops) != 1 or not isinstance(expr.ops[0], ast.Eq)
                or not isinstance(expr.left, ast.Call) or not isinstance(expr.comparators[0], ast.Constant)):
            break
        call, want = expr.left, expr.comparators[0].value
        if (type(want) not in (str, bool, int) or len(repr(want)) > 128
                or len(call.args) != 1 or call.keywords or len(ast.unparse(call)) > 160):
            break
        arg = call.args[0]
        if not (isinstance(arg, ast.Constant) or isinstance(arg, ast.Dict) and not arg.keys
                or isinstance(arg, (ast.List, ast.Tuple)) and not arg.elts):
            break
        yield check.lineno, ast.unparse(call.func), arg, want


def script_checks(tree, path):
    """Extract independent literal inputs from a straight-line test entry point.

    The guard is an intent signal only. Never evaluate the header or run the
    entry point. Reject the entire script on control flow or dynamic setup.
    """
    if len(tree.body) < 3:
        return
    *header, entry, guard = tree.body
    if (not isinstance(entry, ast.FunctionDef) or entry.name.startswith(("test", "__"))
            or entry.decorator_list or entry.returns or ast.unparse(entry.args)
            or getattr(entry, "type_params", None)
            or not isinstance(guard, ast.If) or guard.orelse or len(guard.body) != 1
            or ast.unparse(guard.test) != "__name__ == '__main__'"
            or ast.unparse(guard.body[0]) != f"{entry.name}()"):
        return
    imports = []
    bound = {entry.name, "__name__", "__file__", "__test__", "pytestmark", "str", "print"}
    plain = set()
    # Only a literal project-root bootstrap can be ignored. Imports are
    # independently resolved against the exact module already in the sandbox.
    parents = ".parent" * len(Path(path).parts)
    bootstrap = f"sys.path.insert(0, str(pathlib.Path(__file__){parents}.resolve()))"
    for i, node in enumerate(header):
        if i == 0 and ast.get_docstring(tree, clean=False) is not None:
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)) and not getattr(node, "level", 0):
            for alias in node.names:
                key = alias.asname or alias.name.partition(".")[0]
                if key in bound or key == "*" or key.startswith("test") and isinstance(node, ast.ImportFrom):
                    return
                bound.add(key)
                if isinstance(node, ast.Import) and not alias.asname:
                    plain.add(alias.name)
            imports.append(node)
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "__version__"
              and isinstance(node.value, ast.Constant) and "__version__" not in bound):
            bound.add("__version__")
        elif bootstrap and {"sys", "pathlib"} <= plain and ast.unparse(node) == bootstrap:
            bootstrap = None
        else:
            return

    checks = []
    for i, stmt in enumerate(entry.body):
        if i == 0 and ast.get_docstring(entry, clean=False) is not None:
            continue
        if isinstance(stmt, ast.Expr) and stmt is entry.body[-1]:
            call = stmt.value
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "print"
                    and not call.keywords and all(isinstance(a, ast.Constant) for a in call.args)):
                continue
        if (not isinstance(stmt, ast.Assert) or stmt.msg or not isinstance(stmt.test, ast.Compare)
                or len(stmt.test.ops) != 1 or not isinstance(stmt.test.ops[0], ast.Eq)):
            return
        call, expected = stmt.test.left, stmt.test.comparators[0]
        if isinstance(call, ast.Constant):
            call, expected = expected, call
        if (not isinstance(expected, ast.Constant) or not isinstance(call, ast.Call)
                or not isinstance(call.func, (ast.Name, ast.Attribute))
                or isinstance(call.func, ast.Attribute) and not isinstance(call.func.value, ast.Name)
                or len(call.args) != 1 or not isinstance(call.args[0], ast.Constant)
                or any(not kw.arg or not isinstance(kw.value, (ast.Constant, ast.List))
                       or isinstance(kw.value, ast.List) and not all(isinstance(v, ast.Constant) for v in kw.value.elts)
                       for kw in call.keywords)):
            return
        if (not call.keywords and type(expected.value) in (str, bool, int)
                and len(repr(expected.value)) <= 128 and len(ast.unparse(call)) <= 160):
            checks.append((stmt.lineno, call, expected.value))
    if checks:
        return ast.Module(body=imports, type_ignores=[]), checks


def _script_example(path, test, module, functions, name):
    """Replay at most the first literal example of one exact exported owner."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256_000:
        return
    parsed = script_checks(ast.parse(path.read_bytes()), test)
    if not parsed:
        return
    header, checks = parsed
    bindings = _literal_bindings(header, module, functions)
    for line, call, expected in checks:
        binding = bindings.get(ast.unparse(call.func))
        if not binding or binding[1] != name:
            continue
        owner, _, fn = binding
        if vars(owner).get(name) is not fn or vars(module).get(name) is not fn:
            return
        value = fn(call.args[0].value)
        if type(value) is type(expected) and len(repr(value)) <= 128:
            return line, ast.unparse(call), expected, value
        return


def _literal_assertions(path, module, functions, gaps):
    """Recover small independent equality tests without executing the uncollected file."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256_000:
        return
    tree = ast.parse(path.read_bytes())
    sibling = getattr(module, "__file__", None) and path.parent == Path(module.__file__).parent
    bindings = _literal_bindings(tree, module, functions, sibling=sibling)
    if not bindings:
        return
    remaining = 32
    pytest_import = any(isinstance(s, ast.Import) and any(a.name == "pytest" and not a.asname for a in s.names)
                        for s in tree.body)
    for test in tree.body:
        if not isinstance(test, ast.FunctionDef) or not test.name.startswith("test_"):
            continue
        for line, func, arg, want in _assertion_inputs(test, pytest_import):
            binding = bindings.get(func)
            if not binding:
                break
            owner, name, fn = binding
            if vars(owner).get(name) is not fn or vars(module).get(name) is not fn:
                break
            if not remaining:
                gaps.append({"reason": "literal_assertion_budget"})
                return
            remaining -= 1
            try:
                value = fn(ast.literal_eval(arg))
            except (Exception, SystemExit):
                gaps.append({"reason": "literal_assertion_unavailable"})
                break
            if type(value) is not type(want) or len(repr(value)) > 128:
                break
            if value != want:
                yield name, line, f"{func}({ast.unparse(arg)})", want, value
                break


def _tables(path, module, functions):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 256_000:
        return
    tree = ast.parse(path.read_bytes())
    bindings = {}
    imports = set()
    for stmt in tree.body:
        if isinstance(stmt, (ast.ImportFrom, ast.Import)):
            for item in stmt.names:
                if item.name == "*" or getattr(stmt, "level", 0):
                    return
                key = item.asname or item.name
                if key in imports:
                    return
                imports.add(key)
                if item.asname:
                    continue
                if isinstance(stmt, ast.ImportFrom):
                    if stmt.module == module and item.name in functions:
                        bindings[item.name] = item.name
                    if f"{stmt.module}.{item.name}" == module:
                        bindings.update({f"{item.name}.{fn}": fn for fn in functions})
        elif isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
            if stmt.name in imports or stmt.name.startswith(("setup_", "teardown_", "pytest_")):
                return
        elif isinstance(stmt, ast.Expr) and not isinstance(stmt.value, ast.Constant):
            return
        elif not isinstance(stmt, (ast.Assign, ast.Expr)):
            return
    if not any(
        isinstance(s, ast.Import) and any(a.name == "pytest" and not a.asname for a in s.names) for s in tree.body
    ) or any(
        isinstance(v, ast.Name) and isinstance(v.ctx, ast.Store) and v.id in imports | {"pytestmark"}
        for v in ast.walk(tree)
    ):
        return
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            yield from _table(stmt, bindings)


def unittest_tables(tree):
    """Link a direct TestCase call to a bounded literal table. Only a failed trace can confirm it."""
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for method in cls.body:
            if (not isinstance(method, ast.FunctionDef) or not method.name.startswith("test_")
                    or method.decorator_list or _parameters(method) != ("self",)):
                continue
            for table, loop in itertools.pairwise(method.body):
                if (not isinstance(table, ast.Assign) or len(table.targets) != 1
                        or not isinstance(table.targets[0], ast.Name)
                        or not isinstance(table.value, (ast.List, ast.Tuple)) or not 2 <= len(table.value.elts) <= 32
                        or not isinstance(loop, ast.For) or not isinstance(loop.iter, ast.Name)
                        or loop.iter.id != table.targets[0].id or not isinstance(loop.target, ast.Tuple)
                        or len(loop.target.elts) != 2 or not all(isinstance(v, ast.Name) for v in loop.target.elts)):
                    continue
                values = {}
                for pair in table.value.elts:
                    if not isinstance(pair, (ast.List, ast.Tuple)) or len(pair.elts) != 2:
                        break
                    key, value = pair.elts
                    if (not isinstance(value, ast.Constant) or type(value.value) is not str or len(repr(value.value)) > 128
                            or not isinstance(key, (ast.Constant, ast.UnaryOp))):
                        break
                    try:
                        index = ast.literal_eval(key)
                    except (ValueError, TypeError):
                        break
                    if type(index) is not int or index.bit_length() > 64 or index in values:
                        break
                    values[index] = value.value
                else:
                    yield from _table_loop(loop, values)


def _table_loop(loop, values):
    argument, expected = (v.id for v in loop.target.elts)
    body = loop.body
    if len(body) >= 3 and isinstance(body[0], ast.Assign) and isinstance(body[0].value, ast.Name):
        alias = body[0]
        if len(alias.targets) != 1 or not isinstance(alias.targets[0], ast.Name) or alias.value.id != expected:
            return
        expected, body = alias.targets[0].id, body[1:]
    if len(body) not in (2, 3):
        return
    if len(body) == 3 and not (isinstance(body[1], ast.Expr) and isinstance(body[1].value, ast.Call)):
        return
    assign, assertion = body[0], body[-1]
    if (not isinstance(assign, ast.Assign) or len(assign.targets) != 1 or not isinstance(assign.targets[0], ast.Name)
            or not isinstance(assign.value, ast.Call) or not isinstance(assertion, ast.Expr)
            or not isinstance(assertion.value, ast.Call) or assign.lineno != assign.end_lineno
            or assertion.lineno <= assign.end_lineno or assertion.lineno != assertion.end_lineno):
        return
    call, result, check = assign.value, assign.targets[0].id, assertion.value
    if (not isinstance(call.func, ast.Name) or len(call.args) != 1 or call.keywords
            or not isinstance(call.args[0], ast.Name) or call.args[0].id != argument
            or len({argument, expected, result, "self", call.func.id}) != 5
            or not isinstance(check.func, ast.Attribute) or check.func.attr != "assertEqual"
            or not isinstance(check.func.value, ast.Name) or check.func.value.id != "self"
            or len(check.args) != 2 or check.keywords or not all(isinstance(a, ast.Name) for a in check.args)
            or {a.id for a in check.args} != {expected, result}):
        return
    yield call, result, assertion.lineno, check.args[0].id == expected, values


def testcase_methods(module):
    """Undecorated test methods with an explicitly imported unittest base."""
    bases = set()
    for stmt in module.body:
        if isinstance(stmt, ast.Import):
            bases.update(f"{n.asname or n.name}.TestCase" for n in stmt.names if n.name == "unittest")
        elif isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module == "unittest":
            bases.update(n.asname or n.name for n in stmt.names if n.name == "TestCase")
    if not bases:
        return
    for cls in module.body:
        if not isinstance(cls, ast.ClassDef) or cls.decorator_list:
            continue
        if not any(ast.unparse(base) in bases for base in cls.bases):
            continue
        for method in cls.body:
            if isinstance(method, ast.FunctionDef) and method.name.startswith("test") and not method.decorator_list:
                yield method


class GeneratorCheck(NamedTuple):
    method: int
    line: int
    name: str
    argument: int | str


def empty_generator_checks(module, lines):
    """A list comparison is a lead only. Never consume an iterator here."""
    for method in testcase_methods(module):
        body = method.body[1:] if ast.get_docstring(method) is not None else method.body
        if len(body) != 1:
            continue
        stmt = body[0]
        if stmt.lineno != stmt.end_lineno or len(lines[stmt.lineno - 1]) > 200:
            continue
        match stmt:
            case ast.Expr(value=ast.Call(
                func=ast.Attribute(value=ast.Name(id="self"), attr="assertEqual"), keywords=[],
                args=[ast.List(elts=[]), ast.Call(func=ast.Name(id="list"), keywords=[], args=[
                    ast.Call(func=ast.Name(id=name), args=[ast.Constant(value=arg)], keywords=[])
                ])],
            )) if not name.startswith("_") and type(arg) in (str, int):
                yield GeneratorCheck(method.lineno, stmt.lineno, name, arg)


class RaisedCheck(NamedTuple):
    method: int
    name: str
    module: str | None
    arguments: tuple
    value: object
    raise_line: int


def _branch_literal(value):
    return _saved_scalar(value) or type(value) is float and math.isfinite(value)


def _raised_checks(module, lines):
    """A lone comparison may lead to a paired replay. Never infer a failure here."""
    for test in module.body:
        if (not isinstance(test, ast.FunctionDef) or not test.name.startswith("test_") or test.decorator_list
                or test.args.args or test.args.posonlyargs or test.args.kwonlyargs
                or test.args.vararg or test.args.kwarg):
            continue
        body = test.body[1:] if ast.get_docstring(test, clean=False) is not None else test.body
        match body:
            case [ast.If(
                test=ast.Compare(left=ast.Call(args=args, keywords=[]) as call, ops=[ast.NotEq()],
                                 comparators=[ast.Constant(value=value)]),
                body=[ast.Raise(exc=ast.Call(func=ast.Name(id="AssertionError"), args=[], keywords=[]),
                                cause=None) as failure], orelse=[],
            ) as branch]:
                pass
            case _:
                continue
        if (branch.lineno != call.lineno or branch.test.end_lineno != branch.lineno
                or failure.lineno <= branch.lineno or failure.lineno != failure.end_lineno
                or len(lines[branch.lineno - 1]) >= 200 or not _branch_literal(value)
                or not 1 <= len(args) <= 4
                or not all(isinstance(a, ast.Constant) and _branch_literal(a.value) for a in args)):
            continue
        match call.func:
            case ast.Name(id=name):
                alias = None
            case ast.Attribute(value=ast.Name(id=alias), attr=name):
                pass
            case _:
                continue
        yield branch.lineno, RaisedCheck(test.lineno, name, alias, tuple(a.value for a in args), value, failure.lineno)


def _bound_function(scope, name, frame):
    binding = scope.get(name)
    return (type(binding) is FunctionType and binding.__code__ is frame.f_code
            and binding.__globals__ is frame.f_globals and frame.f_globals.get(name) is binding)


class TextCheck(NamedTuple):
    method: int
    call: int
    expected_call: int
    assertion: int
    package: str
    name: str
    helper: str
    helper_line: int
    path: str
    keywords: str
    stream: str
    actual: str
    expected: str


def _rstrip_operand(expr):
    match expr:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="rstrip"), args=[], keywords=[]):
            return name
    return None


def _read_call(stmt):
    match stmt:
        case ast.With(
            items=[ast.withitem(
                context_expr=ast.Call(func=ast.Name(id="open"), args=[ast.Name(id=path)], keywords=[]),
                optional_vars=ast.Name(id=stream),
            )],
            body=[ast.Assign(targets=[ast.Name(id=actual)], value=ast.Call(
                func=ast.Attribute(value=ast.Name(id=package), attr=name),
                args=[ast.Call(func=ast.Attribute(value=ast.Name(id=fd), attr="read"), args=[], keywords=[])],
                keywords=[ast.keyword(arg=None, value=ast.Name(id=keywords))],
            )) as assignment],
        ) if stream == fd and assignment.lineno == assignment.end_lineno:
            return assignment.lineno, path, stream, actual, package, name, keywords
    return None


def text_checks(module, lines):
    """A read, a saved API return and a separate helper result. Only replay can bind them."""
    helpers = {f.name: f.lineno for f in module.body
               if isinstance(f, ast.FunctionDef) and not f.decorator_list and len(f.args.args) == 1}
    for fn in module.body:
        if not (isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")
                and len(fn.decorator_list) == 1 and len(fn.body) == 3):
            continue
        opened, saved, check = fn.body
        read = _read_call(opened)
        if not read:
            continue
        call, path, stream, actual, package, name, keywords = read
        if [arg.arg for arg in fn.args.args] != [path, keywords]:
            continue
        match saved:
            case ast.Assign(targets=[ast.Name(id=expected)], value=ast.Call(
                func=ast.Name(id=helper), args=[ast.Name(id=source)], keywords=[],
            )) if source == path and helper in helpers:
                pass
            case _:
                continue
        if len({actual, expected, path, keywords, stream, package, helper, "open"}) != 8:
            continue
        if not (opened.lineno < call < saved.lineno == saved.end_lineno < check.lineno == check.end_lineno):
            continue
        if any(len(lines[n - 1]) > 200 or ";" in lines[n - 1] for n in (call, saved.lineno, check.lineno)):
            continue
        match check:
            case ast.Assert(test=ast.Compare(left=a, ops=[ast.Eq()], comparators=[b]), msg=None):
                if (_rstrip_operand(a), _rstrip_operand(b)) == (actual, expected):
                    yield TextCheck(fn.decorator_list[0].lineno, call, saved.lineno, check.lineno,
                                    package, name, helper, helpers[helper], path, keywords, stream, actual, expected)


class ItemCheck(NamedTuple):
    method: int
    name: str
    args: tuple[str, ...]
    keywords: tuple[tuple[str, str], ...]
    local: str | None
    value: object
    predicate: bool = False
    parameter: str | None = None
    identity: bool = False


def _guarded_assertion(stmt, params):
    """Identify the value branch of a table with a separate None sentinel."""
    match stmt:
        case ast.If(
            test=ast.Compare(left=ast.Name(id=name), ops=[ast.Is()], comparators=[ast.Constant(value=None)]),
            orelse=[ast.Assert(test=ast.Compare(ops=[ast.Eq()], comparators=[ast.Name(id=expected)])) as check],
        ) if name == expected and name in params:
            return check, name
    return stmt, None


def _item_bodies(module):
    for fn in module.body:
        if not isinstance(fn, ast.FunctionDef):
            continue
        body = fn.body
        if (len(body) == 2 and ast.get_docstring(fn) is not None
                and (isinstance(body[1], ast.If)
                     or isinstance(body[1], ast.Assert) and isinstance(body[1].test, ast.Call))):
            body = body[1:]
        if fn.name.startswith("test_") and len(fn.decorator_list) == len(body) == 1:
            mark = fn.decorator_list[0]
            if (isinstance(mark, ast.Call) and isinstance(mark.func, ast.Attribute)
                    and mark.func.attr == "parametrize" and isinstance(mark.func.value, ast.Attribute)
                    and mark.func.value.attr == "mark" and isinstance(mark.func.value.value, ast.Name)
                    and mark.func.value.value.id == "pytest" and _parameters(fn) and not fn.args.defaults):
                yield mark.lineno, body[0], _parameters(fn), None
        elif not fn.decorator_list and len(fn.body) == 2:
            inner, end = fn.body
            if (not isinstance(inner, ast.FunctionDef) or inner.decorator_list or inner.args.args
                    or inner.args.posonlyargs or inner.args.kwonlyargs or inner.args.vararg or inner.args.kwarg
                    or not isinstance(end, ast.Return) or not isinstance(end.value, ast.Name)
                    or end.value.id != inner.name or len(inner.body) < 2):
                continue
            init = inner.body[0]
            if (isinstance(init, ast.Assign) and len(init.targets) == 1 and isinstance(init.targets[0], ast.Name)
                    and isinstance(init.value, ast.Subscript) and isinstance(init.value.value, ast.Name)
                    and isinstance(init.value.slice, ast.Name) and init.value.slice.id in _parameters(fn)):
                yield inner.lineno, inner.body[1], (), init.targets[0].id


def item_checks(module, lines):
    """Static leads only. The isolated pytest item must still prove ownership."""
    for first, stmt, params, local in _item_bodies(module):
        stmt, parameter = _guarded_assertion(stmt, params)
        if (not isinstance(stmt, ast.Assert) or stmt.msg or stmt.lineno != stmt.end_lineno
                or len(lines[stmt.lineno - 1]) > 200 or ";" in lines[stmt.lineno - 1]):
            continue
        expr = stmt.test
        predicate = not local and isinstance(expr, ast.Call)
        identity = (not local and isinstance(expr, ast.Compare) and len(expr.ops) == 1
                    and isinstance(expr.ops[0], ast.Is) and isinstance(expr.comparators[0], ast.Constant)
                    and type(expr.comparators[0].value) is bool)
        if predicate:
            call, other = expr, None
        elif identity:
            call, other = expr.left, expr.comparators[0]
        elif isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.Eq):
            call, other = expr.left, expr.comparators[0]
        else:
            continue
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            continue
        operands = [*call.args, *(kw.value for kw in call.keywords)]
        if (call.func.id.startswith("_") or not 1 <= len(operands) <= 6 or any(not kw.arg for kw in call.keywords)
                or not all(isinstance(v, ast.Name) and v.id != local for v in operands)):
            continue
        value = None
        if identity:
            if {v.id for v in operands} != set(params):
                continue
            value = other.value
        elif parameter:
            if any(v.id == parameter or v.id not in params for v in operands):
                continue
        elif local:
            if not isinstance(other, ast.Name) or other.id != local:
                continue
        else:
            value = True if predicate else _numeric_literal(other)
            if not _branch_literal(value) or {v.id for v in operands} != set(params):
                continue
        yield stmt.lineno, ItemCheck(first, call.func.id, tuple(v.id for v in call.args),
                                     tuple((k.arg, k.value.id) for k in call.keywords), local, value, predicate, parameter, identity)


class ItemComparison:
    """Follow one direct API call, allowing one transparent same-module decorator."""

    def __init__(self, check, line, item, path, definition):
        self.check, self.line = check, line
        self.code, self.scope = item.obj.__code__, item.obj.__globals__
        self.caller = self.wrapper = self.frame = self.result = self.value = None
        self.path, self.definition = str(path), definition
        self.returned = False
        self.params = getattr(getattr(item, "callspec", None), "params", {})
        self.valid = (self.scope.get(getattr(item, "originalname", None) or item.name) is item.obj
                      and bool(self.params) == (check.local is None)
                      and item.get_closest_marker("xfail") is None)

    def _enter(self, caller, frame):
        spec, node = self.check, self.definition
        binding = self.scope.get(spec.name)
        if (self.caller is not None or caller.f_globals is not self.scope or caller.f_lineno != self.line
                or not _bound_function(self.scope, spec.name, frame) or frame.f_code.co_filename != self.path):
            return False
        self.caller = caller
        local = caller.f_locals
        if spec.parameter:
            inputs = {*spec.args, *(v for _, v in spec.keywords)}
            if node.decorator_list or not (inputs | {spec.parameter}) <= self.params.keys():
                return False
            self.value = self.params[spec.parameter]
        else:
            self.value = local.get(spec.local) if spec.local else spec.value
        if (spec.name in local or not self._supported(self.value)
                or any(local.get(k) is not v for k, v in self.params.items())):
            return False
        self.args = [local.get(k, self.scope.get(k)) for k in spec.args]
        self.kwargs = {k: local.get(v, self.scope.get(v)) for k, v in spec.keywords}
        if node.decorator_list:
            self.original = vars(binding).get("__wrapped__")
            self.wrapper = frame
            return (len(node.decorator_list) == 1 and type(self.original) is FunctionType
                    and self.original.__globals__ is frame.f_globals)
        self.original = binding
        return self._bind(frame)

    def _supported(self, value):
        return _branch_literal(value) or (self.check.parameter is not None and type(value) is datetime.datetime)

    def _bind(self, frame):
        node, code = self.definition, frame.f_code
        first = node.decorator_list[0].lineno if node.decorator_list else node.lineno
        names = _parameters(node)
        if self.check.predicate:
            args = node.args
            if args.vararg or args.kwarg or not len(args.posonlyargs) <= len(self.args) <= code.co_argcount:
                return False
            names = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
        if (self.frame is not None or code is not self.original.__code__ or code.co_filename != self.path
                or frame.f_globals is not self.original.__globals__ or code.co_firstlineno != first
                or code.co_qualname != node.name or len(names) != len(self.args) + len(self.kwargs)
                or set(names[len(self.args):]) != self.kwargs.keys()):
            return False
        self.frame = frame
        local = frame.f_locals
        return (all(local[k] is v for k, v in zip(names, self.args, strict=False))
                and all(local[k] is v for k, v in self.kwargs.items()))

    def capture(self, frame, event, arg):
        if not self.valid:
            return
        if event == "call":
            caller = frame.f_back
            if (caller and caller.f_code is self.code and caller.f_lineno == self.line
                    and frame.f_code.co_filename == self.path):
                self.valid = self._enter(caller, frame)
            elif self.wrapper and caller is self.wrapper and frame.f_code is self.original.__code__:
                self.valid = self._bind(frame)
        elif event == "return":
            if frame is self.frame:
                self.result = arg if self._supported(arg) else None
                self.returned = self.wrapper is None
            elif frame is self.wrapper:
                self.returned = self.result is not None and arg is self.result

    def confirmed(self, report, error, line):
        if not self.valid or not self.returned or self.result is None or hasattr(report, "wasxfail"):
            return False
        if self.check.parameter and type(self.result) is not type(self.value):
            return False
        if type(self.result) is datetime.datetime:
            # Do not re-enter a project's tzinfo methods for equality or repr.
            # Only describe a wall-time difference corroborated by the actual assert.
            self.result = "wall time " + self.result.replace(tzinfo=None).isoformat()
            self.value = "wall time " + self.value.replace(tzinfo=None).isoformat()
        # Identity must distinguish the boolean singletons from 0 and 1.
        matches = self.result is self.value if self.check.identity else self.result == self.value
        if report.passed:
            return matches
        if report.failed and not matches and error and error.type is AssertionError and error.traceback:
            last = error.traceback[-1]
            return last.frame.raw is self.caller and last.lineno + 1 == line
        return False


def _predicate_return(wrapper, original):
    """Require the actual forwarded call to determine the returned truth value."""
    path = Path(wrapper.f_code.co_filename)
    try:
        if (not path.resolve().is_relative_to("/snapshot") or not path.is_file()
                or path.stat().st_size > 256_000):
            return
        tree = ast.parse(path.read_bytes())
    except (OSError, SyntaxError, ValueError, RecursionError):
        return
    for node in ast.walk(tree):
        if not isinstance(node, ast.Return):
            continue
        value = node.value
        conditional = isinstance(value, ast.IfExp)
        if conditional:
            if not isinstance(value.body, ast.Constant) or value.body.value is not True:
                continue
            value = value.test
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.lineno == wrapper.f_lineno == value.end_lineno
                and wrapper.f_locals.get(value.func.id) is original):
            return "conditional" if conditional else "direct"


class PredicateComparison(ItemComparison):
    """Observe the test's own truth check. Never call bool or repr on a returned object."""

    truth_frame = proxy = forwarding = None

    def _enter(self, caller, frame):
        spec = self.check
        binding = self.scope.get(spec.name)
        if (self.caller is not None or caller.f_globals is not self.scope
                or type(binding) is not FunctionType or binding.__code__ is not frame.f_code
                or binding.__globals__ is not frame.f_globals or spec.name in caller.f_locals
                or self.params.keys() != (set(spec.args) | {v for _, v in spec.keywords})
                or any(caller.f_locals.get(k) is not v for k, v in self.params.items())):
            return False
        self.caller, self.value = caller, True
        self.args = [self.params[k] for k in spec.args]
        self.kwargs = {k: self.params[v] for k, v in spec.keywords}
        if self.definition.decorator_list:
            if len(self.definition.decorator_list) != 1:
                return False
            self.wrapper = frame
            self.original = vars(binding).get("__wrapped__")
        else:
            self.original = binding
        if type(self.original) is not FunctionType or self.original.__globals__.get(spec.name) is not binding:
            return False
        return self.wrapper is not None or self._bind(frame)

    def capture(self, frame, event, arg):
        if not self.valid:
            return
        if event == "call":
            caller = frame.f_back
            if caller and caller.f_code is self.code and caller.f_lineno == self.line:
                if self.proxy is not None:
                    self.valid = self._truth_call(caller, frame)
                elif self.caller is None:
                    self.valid = self._enter(caller, frame)
            elif self.caller is not None and frame.f_code is self.original.__code__:
                self.valid = self.wrapper is caller and self._bind(frame)
                if self.valid:
                    self.forwarding = _predicate_return(caller, self.original)
                    self.valid = self.forwarding is not None
        elif event == "return":
            if frame is self.frame:
                self.valid = type(arg) is bool
                self.result = arg if self.valid else None
                self.returned = self.wrapper is None
            elif frame is self.wrapper:
                self.returned = self.result is not None and arg is self.result
                if not self.returned and self.forwarding == "conditional" and self.result is False:
                    self.proxy = arg
            elif frame is self.truth_frame:
                self.returned = arg is False
                self.proxy = None

    def _truth_call(self, caller, frame):
        cls = type(self.proxy)
        method = vars(cls).get("__bool__") if type(cls) is type else None
        if (caller is not self.caller or type(method) is not FunctionType or method.__code__ is not frame.f_code
                or frame.f_code.co_argcount != 1 or frame.f_locals.get(frame.f_code.co_varnames[0]) is not self.proxy):
            return False
        self.truth_frame = frame
        return True


class RaisedComparison:
    """Bind a single return to the branch and the actual pytest outcome in that frame."""

    error = AssertionError  # Save the built-in before importing the test module.

    def __init__(self, check, code):
        self.check = check
        self.code = code
        self.value = check.value
        self.frame = self.caller = self.result = None
        self.valid = True

    def _binding(self, caller, frame):
        scope = caller.f_globals
        if not _bound_function(scope, self.code.co_name, caller):
            return False
        if self.check.module:
            module = scope.get(self.check.module)
            if type(module) is not ModuleType:
                return False
            scope = vars(module)
        code = frame.f_code
        args = self.check.arguments
        if (not _bound_function(scope, self.check.name, frame)
                or code.co_argcount != len(args) or code.co_kwonlyargcount or code.co_flags & 0x0C):
            return False
        local = frame.f_locals
        return all(type(local.get(k)) is type(v) and local[k] == v
                   for k, v in zip(code.co_varnames[:len(args)], args, strict=True))

    def capture(self, frame, event, arg):
        if not self.valid:
            return
        if frame is self.frame and event == "return":
            self.result = arg if _branch_literal(arg) else None
        if event == "call" and frame.f_back and frame.f_back.f_code is self.code:
            if self.frame is not None or not self._binding(frame.f_back, frame):
                self.valid = False
                return
            self.caller, self.frame = frame.f_back, frame

    def confirmed(self, report, error, line):
        if (not self.valid or self.result is None or hasattr(report, "wasxfail")
                or self.caller.f_globals.get("AssertionError", self.caller.f_builtins.get("AssertionError")) is not self.error):
            return False
        if report.passed:
            return self.result == self.value
        if (report.failed and self.result != self.value and error and error.type is self.error and error.traceback):
            last = error.traceback[-1]
            return last.frame.raw is self.caller and last.lineno + 1 == self.check.raise_line
        return False


class DictionaryLoop(NamedTuple):
    key: str
    module: str | None
    rows: tuple[tuple[str, str], ...]


def _dictionary_loop(prefix, loop):
    """Only a fresh literal and a direct iteration, without other executable statements."""
    if (len(prefix) != 1 or not isinstance(prefix[0], ast.Assign) or len(prefix[0].targets) != 1
            or not isinstance(prefix[0].targets[0], ast.Name) or not isinstance(prefix[0].value, ast.Dict)
            or not isinstance(loop.target, ast.Name) or not isinstance(loop.iter, ast.Name)
            or loop.iter.id != prefix[0].targets[0].id or loop.orelse or len(loop.body) != 1):
        return
    data = prefix[0].value
    if not 1 <= len(data.keys) <= 32:
        return
    rows = {}
    for k, v in zip(data.keys, data.values, strict=True):
        if (not all(isinstance(item, ast.Constant) and type(item.value) is str and _saved_scalar(item.value)
                    for item in (k, v)) or k.value in rows):
            return
        rows[k.value] = v.value
    return tuple(rows.items())


def _dictionary_check(method, loop, rows, call, local, reverse):
    table, key = loop.iter.id, loop.target.id
    if (not isinstance(local, ast.Subscript) or not isinstance(local.value, ast.Name) or local.value.id != table
            or not isinstance(local.slice, ast.Name) or local.slice.id != key
            or not isinstance(call, ast.Call) or call.keywords or len(call.args) != 1
            or not isinstance(call.args[0], ast.Name) or call.args[0].id != key):
        return
    if isinstance(call.func, ast.Name):
        module, name = None, call.func.id
    elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
        module, name = call.func.value.id, call.func.attr
    else:
        return
    if name.startswith("_") or len({table, key, "self", module or name}) != 4:
        return
    return SavedExpected(method.lineno, name, table, None, reverse, DictionaryLoop(key, module, rows))



class SavedExpected(NamedTuple):
    method: int
    name: str
    local: str
    value: object
    reverse: bool
    loop: DictionaryLoop | None = None


def saved_expected_checks(module, lines):
    """Fallback comparisons for an isolated replay, including explicit assertion raises."""
    yield from _raised_checks(module, lines)
    for method in testcase_methods(module):
        args = method.args
        if (not 2 <= len(method.body) <= 9 or args.posonlyargs or args.kwonlyargs or args.defaults
                or args.vararg or args.kwarg or len(args.args) != 1 or args.args[0].arg != "self"):
            continue
        *prefix, end = method.body
        loop = end if isinstance(end, ast.For) else None
        if loop:
            rows = _dictionary_loop(prefix, loop)
            if not rows:
                continue
            end = loop.body[0]
        if (not isinstance(end, ast.Expr) or not isinstance(end.value, ast.Call)
                or end.lineno != end.end_lineno or end.value.keywords or len(end.value.args) != 2):
            continue
        text = lines[end.lineno - 1].strip()
        if (len(text) >= 200 or not text.startswith("self.assertEqual(")
                or ast.unparse(end.value.func) != "self.assertEqual"):
            continue
        first, second = end.value.args
        reverse = isinstance(second, ast.Call)
        call, local = (second, first) if reverse else (first, second)
        if loop:
            check = _dictionary_check(method, loop, rows, call, local, reverse)
            if check:
                yield end.lineno, check
            continue
        values = {}
        for stmt in prefix:
            if (not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1
                    or not isinstance(stmt.targets[0], ast.Name) or stmt.lineno != stmt.end_lineno
                    or stmt.targets[0].id in values or stmt.targets[0].id == "self"
                    or not isinstance(stmt.value, ast.Constant)
                    or not _saved_scalar(stmt.value.value)):
                break
            values[stmt.targets[0].id] = stmt.value.value
        else:
            if (not isinstance(local, ast.Name) or local.id not in values
                    or not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                    or call.func.id in values or call.func.id.startswith("_") or call.keywords
                    or not all(isinstance(a, ast.Name) and a.id in values and a.id != local.id
                               or isinstance(a, ast.Constant) and _saved_scalar(a.value) for a in call.args)):
                continue
            yield end.lineno, SavedExpected(method.lineno, call.func.id, local.id, values[local.id], reverse)


def _saved_scalar(value):
    return (type(value) is str and len(value) <= 96 and len(repr(value)) <= 128
            or type(value) is int and value.bit_length() <= 64 or type(value) is bool)


class SavedComparison:
    """Bind the returned object to the real TestCase call in the same test frame."""

    def __init__(self, check, code, base, equal):
        self.check = check
        self.code = code
        self.base = base
        self.equal = equal
        self.caller = self.frame = self.comparison = None
        self.result = None
        self.valid = True
        self.value = check.value
        self.table = self.argument = None
        self.position = 0

    def _iteration(self, caller):
        """Advance only after an observed match. Verify the live table on both calls."""
        spec = self.check.loop
        local = caller.f_locals
        data = local.get(self.check.local)
        key = local.get(spec.key)
        if (type(data) is not dict or len(data) != len(spec.rows) or type(key) is not str
                or not all(type(k) is str and type(v) is str for k, v in data.items())
                or tuple(data.items()) != spec.rows):
            return False
        if self.table is None:
            self.table = data
        if data is not self.table or (self.caller is not None and self.caller is not caller):
            return False
        if self.comparison is not None:
            if self.result != self.value:
                return False
            self.position += 1
            self.comparison = self.result = self.frame = None
        if self.position >= len(spec.rows) or key != spec.rows[self.position][0]:
            return False
        self.argument = key
        self.value = data[key]
        return True

    def _binding(self, caller, frame):
        check, code = self.check, frame.f_code
        scope = caller.f_globals
        if check.loop:
            if (code.co_argcount != 1 or code.co_kwonlyargcount or code.co_flags & 0x0C
                    or frame.f_locals.get(code.co_varnames[0]) is not self.argument):
                return False
            if check.loop.module:
                module = scope.get(check.loop.module)
                if type(module) is not ModuleType:
                    return False
                scope = vars(module)
        return _bound_function(scope, check.name, frame)


    def capture(self, frame, event, arg):
        if not self.valid:
            return
        if frame is self.frame and event == "return":
            self.result = arg if _saved_scalar(arg) else None
        if event != "call" or not frame.f_back or frame.f_back.f_code is not self.code:
            return
        caller = frame.f_back
        check = self.check
        if check.loop and not self._iteration(caller):
            self.valid = False
            return
        local = self.value if check.loop else caller.f_locals.get(check.local)
        obj = caller.f_locals.get("self")
        if (type(local) is not type(self.value) or local != self.value
                or type(type(obj)) is not type or not any(b is self.base for b in type(obj).__bases__)):
            self.valid = False
        elif self.frame is None:
            if not self._binding(caller, frame):
                self.valid = False
            self.caller, self.frame = caller, frame
        elif frame.f_code is self.equal and caller is self.caller and self.comparison is None:
            left, right = ("second", "first") if check.reverse else ("first", "second")
            if (frame.f_locals.get("self") is obj and frame.f_locals.get(right) is local
                    and self.result is not None and frame.f_locals.get(left) is self.result):
                self.comparison = frame
        else:
            self.valid = False

    def confirmed(self, report, error, line):
        if not self.valid or self.comparison is None or hasattr(report, "wasxfail"):
            return False
        if report.passed:
            return self.result == self.value and (not self.check.loop or self.position + 1 == len(self.check.loop.rows))
        if (report.failed and error and error.type is AssertionError and self.result != self.value):
            frames = error.traceback
            return any(a.frame.raw is self.caller and a.lineno + 1 == line and b.frame.raw is self.comparison
                       for a, b in zip(frames, frames[1:], strict=False))
        return False


class DurationCheck(NamedTuple):
    """One direct duration projection in the positive arm of a table test."""

    name: str
    table: str
    argument: str
    flag: str
    expected: str
    result: str
    scale: int
    assertion: int
    reverse: bool

    def row(self, caller):
        local = caller.f_locals
        key, expected = local.get(self.argument), local.get(self.expected)
        table = caller.f_globals.get(self.table)
        if (local.get(self.flag) is not True or type(key) is not str or len(key) > 128 or len(repr(key)) > 128
                or not (type(expected) is int and expected.bit_length() <= 64
                        or type(expected) is float and math.isfinite(expected))
                or (type(table) is not list and type(table) is not tuple) or not 1 <= len(table) <= 128):
            return
        # Only one row can own this input. Never run a user-defined comparison.
        match = None
        for row in table:
            if (type(row) is not list and type(row) is not tuple) or len(row) != 3 or type(row[0]) is not str:
                return
            if row[0] == key:
                if match or row[0] is not key or row[1] is not True or row[2] is not expected:
                    return
                match = key, expected
        return match


def duration_checks(module):
    """Use the test's numeric operand, never evaluate its table expressions."""
    tables = {s.targets[0].id for s in module.body
              if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)
              and isinstance(s.value, (ast.List, ast.Tuple)) and 1 <= len(s.value.elts) <= 128}
    for method in testcase_methods(module):
        if _parameters(method) != ("self",) or len(method.body) != 1:
            continue
        loop = method.body[0]
        if (not isinstance(loop, ast.For) or loop.orelse or len(loop.body) != 1
                or not isinstance(loop.iter, ast.Name) or loop.iter.id not in tables
                or not isinstance(loop.target, (ast.List, ast.Tuple)) or len(loop.target.elts) != 3
                or not all(isinstance(v, ast.Name) for v in loop.target.elts)):
            continue
        argument, flag, expected = (v.id for v in loop.target.elts)
        branch = loop.body[0]
        if (not isinstance(branch, ast.If) or not isinstance(branch.test, ast.Name)
                or branch.test.id != flag or len(branch.body) != 2):
            continue
        assign, assertion = branch.body
        if (not isinstance(assign, ast.Assign) or len(assign.targets) != 1
                or not isinstance(assign.targets[0], ast.Name) or assign.lineno != assign.end_lineno
                or not isinstance(assertion, ast.Expr) or assertion.lineno <= assign.lineno
                or not isinstance(assertion.value, ast.Call)):
            continue
        result, check = assign.targets[0].id, assertion.value
        if (len({argument, flag, expected, result, loop.iter.id, "self"}) != 6
                or ast.unparse(check.func) != "self.assertEqual" or check.keywords or len(check.args) not in (2, 3)
                or not all(isinstance(a, ast.Name) for a in check.args[:2])
                or {a.id for a in check.args[:2]} != {expected, result}):
            continue
        if len(check.args) == 3:
            msg = check.args[2]
            if (not isinstance(msg, ast.Call) or not isinstance(msg.func, ast.Attribute) or msg.func.attr != "format"
                    or not isinstance(msg.func.value, ast.Constant) or type(msg.func.value.value) is not str
                    or msg.keywords or not all(isinstance(a, ast.Name) and a.id in (argument, expected, result)
                                               for a in msg.args)):
                continue
        projection, scale = assign.value, 1
        if isinstance(projection, ast.BinOp) and isinstance(projection.op, ast.Mult):
            if (not isinstance(projection.right, ast.Constant) or type(projection.right.value) is not int
                    or not 1 <= projection.right.value <= 10**9):
                continue
            projection, scale = projection.left, projection.right.value
        if (not isinstance(projection, ast.Call) or projection.args or projection.keywords
                or not isinstance(projection.func, ast.Attribute) or projection.func.attr != "total_seconds"):
            continue
        call = projection.func.value
        if (not isinstance(call, ast.Call) or len(call.args) != 1 or call.keywords
                or not isinstance(call.args[0], ast.Name) or call.args[0].id != argument):
            continue
        if isinstance(call.func, ast.Name):
            name = call.func.id
        elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
            name = call.func.attr
        else:
            continue
        if not name.startswith("_"):
            yield call.lineno, DurationCheck(name, loop.iter.id, argument, flag, expected, result, scale,
                                             assertion.lineno, check.args[0].id == expected)


def _integer_list(value):
    """Freeze a short, flat list without calling any user-defined hooks."""
    if type(value) is not list or len(value) > 32:
        return
    frozen = tuple(value)
    if all(type(i) is int and i.bit_length() <= 63 for i in frozen) and len(repr(frozen)) <= 128:
        return frozen


def saved_list_checks(module):
    """Bind a literal list check to one preceding assignment, without following branches."""
    for method in testcase_methods(module):
        if len(method.body) != 2:
            continue
        assign, stmt = method.body
        if (not isinstance(assign, ast.Assign) or len(assign.targets) != 1
                or not isinstance(assign.targets[0], ast.Name) or not isinstance(assign.value, ast.Call)
                or not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call)
                or assign.lineno != assign.end_lineno or stmt.lineno != stmt.end_lineno
                or assign.lineno >= stmt.lineno):
            continue
        call, check, var = assign.value, stmt.value, assign.targets[0].id
        if isinstance(call.func, ast.Name):
            name = call.func.id
        elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
            name = call.func.attr
        else:
            continue
        if (name.startswith("_") or len(call.args) != 1 or call.keywords
                or not isinstance(call.args[0], ast.Constant) or type(call.args[0].value) is not int
                or call.args[0].value.bit_length() > 63 or len(ast.unparse(call)) > 160
                or ast.unparse(check.func) != "self.assertEqual" or len(check.args) != 2 or check.keywords
                or not isinstance(check.args[0], ast.Name) or check.args[0].id != var
                or not isinstance(check.args[1], ast.List) or len(check.args[1].elts) > 32
                or not all(isinstance(e, ast.Constant) for e in check.args[1].elts)):
            continue
        expected = _integer_list([e.value for e in check.args[1].elts])
        if expected is not None:
            yield call.lineno, name, var, call.args[0].value, stmt.lineno, expected


def _unittest_assignments(test, definitions):
    """A single text call followed by a literal TestCase assertion on its result."""
    for cls in test.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef) or not method.name.startswith("test_"):
                continue
            for i, assign in enumerate(method.body[:-1]):
                stmt = method.body[i + 1]
                if (not isinstance(assign, ast.Assign) or len(assign.targets) != 1
                        or not isinstance(assign.targets[0], ast.Name) or not isinstance(assign.value, ast.Call)
                        or not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call)
                        or assign.lineno != assign.end_lineno or stmt.lineno != stmt.end_lineno
                        or stmt.lineno <= assign.lineno):
                    continue
                call, check, var = assign.value, stmt.value, assign.targets[0].id
                if (not isinstance(call.func, ast.Name) or call.func.id not in definitions
                        or call.func.id.startswith("_") or definitions[call.func.id].decorator_list
                        or len(call.args) != 1 or len(call.keywords) > 3 or len(ast.unparse(call)) > 160
                        or any(not k.arg or not isinstance(k.value, ast.Constant) for k in call.keywords)
                        or ast.unparse(check.func) != "self.assertEqual" or len(check.args) != 2 or check.keywords
                        or not isinstance(check.args[0], ast.Name) or check.args[0].id != var
                        or not isinstance(check.args[1], ast.Constant) or type(check.args[1].value) is not str
                        or len(repr(check.args[1].value)) > 128):
                    continue
                arg = call.args[0]
                if isinstance(arg, ast.Name) and i:
                    prev = method.body[i - 1]
                    if (not isinstance(prev, ast.Assign) or len(prev.targets) != 1
                            or not isinstance(prev.targets[0], ast.Name) or prev.targets[0].id != arg.id):
                        continue
                    arg = prev.value
                if isinstance(arg, ast.Constant) and type(arg.value) is str and len(repr(arg.value)) <= 120:
                    yield call.lineno, call.func.id, var, arg.value, stmt.lineno, None, check.args[1].value


def _result_checks(test, definitions):
    """Find a direct assignment followed by unmodified, literal field checks."""
    yield from _unittest_assignments(test, definitions)
    for function in test.body:
        if not isinstance(function, ast.FunctionDef) or not function.name.startswith("test_"):
            continue
        for index, stmt in enumerate(function.body):
            if (not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name)
                    or not isinstance(stmt.value, ast.Call) or not isinstance(stmt.value.func, ast.Name)):
                continue
            call = stmt.value
            name, variable = call.func.id, stmt.targets[0].id
            if (name not in definitions or name.startswith("_") or definitions[name].decorator_list
                    or len(call.args) != 1 or call.keywords or not isinstance(call.args[0], ast.Constant)
                    or type(call.args[0].value) is not str or len(call.args[0].value) > 1024):
                continue
            for check in function.body[index + 1:index + 9]:
                if (not isinstance(check, ast.Assert) or check.msg or not isinstance(check.test, ast.Compare)
                        or len(check.test.ops) != 1 or not isinstance(check.test.ops[0], ast.Eq)):
                    break
                attr, expected = check.test.left, check.test.comparators[0]
                if (not isinstance(attr, ast.Attribute) or not isinstance(attr.value, ast.Name)
                        or attr.value.id != variable or attr.attr.startswith("_")):
                    break
                if isinstance(expected, ast.Constant) and type(expected.value) is str and len(expected.value) <= 120:
                    yield call.lineno, name, variable, call.args[0].value, check.lineno, attr.attr, expected.value
                elif not (isinstance(expected, ast.Attribute) and isinstance(expected.value, ast.Name)):
                    break


def generator_checks(tree):
    """Link a generator factory to a later equality. Never evaluate the test here."""
    for test in tree.body:
        if not isinstance(test, ast.FunctionDef) or not test.name.startswith("test"):
            continue
        assignments = {}
        for stmt in test.body:
            if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                    and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, (ast.Name, ast.Attribute))):
                assignments[stmt.targets[0].id] = stmt.value
        if not assignments:
            continue
        writes = Counter(node.id for node in ast.walk(test)
                         if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)))
        lines = Counter(node.lineno for node in ast.walk(test) if isinstance(node, ast.stmt))
        loops = (stmt.body for stmt in test.body if isinstance(stmt, ast.For))
        for check in itertools.chain(test.body, *loops):
            if (not isinstance(check, ast.Assert) or check.msg or check.lineno != check.end_lineno
                    or lines[check.lineno] != 1
                    or not isinstance(check.test, ast.Compare) or len(check.test.ops) != 1
                    or not isinstance(check.test.ops[0], ast.Eq)):
                continue
            left, right = check.test.left, check.test.comparators[0]
            call, expected = (left, right) if isinstance(left, ast.Call) else (right, left)
            if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != "next"
                    or len(call.args) != 1 or call.keywords or not isinstance(call.args[0], ast.Name)
                    or not isinstance(expected, (ast.Name, ast.Constant))):
                continue
            variable = call.args[0].id
            factory = assignments.get(variable)
            if (factory and writes[variable] == lines[factory.lineno] == 1 and factory.end_lineno < check.lineno
                    and len(ast.unparse(factory)) <= 160):
                yield factory, variable, check.lineno, expected


class ResultTrace:
    """Tie an assertion to an unchanged return value or a field on the same object."""

    def __init__(self, path, target, definitions, test):
        self.path, self.target = str(path), str(target)
        self.definitions = definitions
        self.checks = {}
        self.iterations = {}
        self.tables = {}
        for call, result, check, reverse, values in unittest_tables(test):
            name = call.func.id
            if name in definitions and not definitions[name].decorator_list and not name.startswith("_"):
                self.tables[call.lineno] = name, result, check, reverse, values
        for factory, variable, line, expected in generator_checks(test):
            name = factory.func.id if isinstance(factory.func, ast.Name) else factory.func.attr
            if name in definitions and not definitions[name].decorator_list and not name.startswith("_"):
                self.iterations[line] = name, variable, expected, ast.unparse(factory)
        for line, *check in _result_checks(test, definitions):
            self.checks.setdefault(line, []).append(check)
        self.durations = {line: spec for line, spec in duration_checks(test)
                          if spec.name in definitions and not definitions[spec.name].decorator_list}
        self.equal_code = None
        has_lists = False
        for line, name, var, arg, check, expected in saved_list_checks(test):
            if name in definitions and not definitions[name].decorator_list:
                has_lists = True
                self.checks[line] = [(name, var, arg, check, None, expected)]
        if has_lists or self.durations:
            import unittest

            self.equal_code = unittest.TestCase.assertEqual.__code__
        self.reset()

    def reset(self):
        self.seen = set()
        self.pending = {}
        self.observed = {}
        self.yielded = {}
        self.comparisons = {}
        self.duration_pending = self.duration_return = self.duration_comparison = None

    @staticmethod
    def text(obj, key):
        if key is None:
            return obj if type(obj) is str and len(obj) <= 120 and len(repr(obj)) <= 128 else None
        # Do not invoke dynamic getters on an untrusted test result.
        if type(type(obj)) is not type or type(obj).__getattribute__ is not object.__getattribute__:
            return
        value = inspect.getattr_static(obj, key, None)
        if type(value) is str and len(value) <= 120:
            return value

    def _yield(self, frame, value):
        caller = frame.f_back
        if not caller or caller.f_code.co_filename != self.target or caller.f_lineno not in self.iterations:
            return
        line = caller.f_lineno
        self.yielded.pop(line, None)
        name, variable, expected, factory = self.iterations[line]
        iterator = caller.f_locals.get(variable)
        if (type(iterator) is not GeneratorType or iterator.gi_frame is not frame
                or frame.f_code.co_qualname != name or frame.f_code.co_firstlineno != self.definitions[name].lineno
                or frame.f_code.co_filename != self.path or "next" in caller.f_locals or "next" in caller.f_globals
                or caller.f_builtins.get("next") is not next):
            return
        want = caller.f_locals.get(expected.id) if isinstance(expected, ast.Name) else expected.value
        if (type(want) not in (int, str, bool) or type(value) is not type(want) or value == want
                or (type(want) is int and max(want.bit_length(), value.bit_length()) > 128)
                or (type(want) is str and max(len(want), len(value)) > 100)):
            return
        self.yielded[line] = caller, iterator, frame, want, value

    def capture(self, frame, event, result):
        if event == "return":
            if self.duration_pending and self.duration_pending[0] is frame:
                _, caller, check, row = self.duration_pending
                self.duration_pending = None
                if type(result) is datetime.timedelta:
                    self.duration_return = caller, check, row, result.total_seconds() * check.scale
                return
            if self.iterations:
                self._yield(frame, result)
            pending = self.pending.pop(id(frame), None)
            if pending:
                line, caller, index = pending
                if index is not None:
                    name, variable, check, _, values = self.tables[line]
                    checks = [(name, variable, index, check, None, values[index])]
                else:
                    checks = self.checks[line]
                for name, variable, _, check, key, expected in checks:
                    saved = type(expected) is tuple
                    actual = _integer_list(result) if saved else self.text(result, key)
                    if actual is not None and (saved or actual != expected):
                        self.observed[check] = line, caller, name, variable, result, key, expected, actual, index
            return
        caller, code = frame.f_back, frame.f_code
        if event != "call" or caller is None or caller.f_code.co_filename != self.target:
            return
        line = caller.f_lineno
        if line in self.durations:
            self.duration_call(frame, caller, self.durations[line])
            return
        if line in self.tables:
            name, _, check, _, values = self.tables[line]
            # A failed iteration must never borrow a previous row's result.
            self.observed.pop(check, None)
        elif line in self.checks:
            name, _, literal, *_ = self.checks[line][0]
        else:
            return
        if (code.co_qualname != name or code.co_firstlineno != self.definitions[name].lineno
                or code.co_filename != self.path or not code.co_argcount):
            return
        value = frame.f_locals.get(code.co_varnames[0])
        if line in self.tables:
            if type(value) is int and value in values:
                self.pending[id(frame)] = line, caller, value
            return
        if line in self.seen:
            for _, _, _, check, _, _ in self.checks[line]:
                self.observed.pop(check, None)
            return
        self.seen.add(line)
        if type(value) is type(literal) and value == literal:
            self.pending[id(frame)] = line, caller, None

    def duration_call(self, frame, caller, check):
        # A later iteration may skip the call or return an unrelated type.
        self.duration_pending = self.duration_return = self.duration_comparison = None
        row = check.row(caller)
        code = frame.f_code
        if (row and code.co_filename == self.path and code.co_qualname == check.name and code.co_argcount
                and code.co_firstlineno == self.definitions[check.name].lineno
                and frame.f_locals.get(code.co_varnames[0]) is row[0]):
            self.duration_pending = frame, caller, check, row

    def duration_evidence(self, test, *, failure=None):
        if not self.duration_comparison:
            return
        frame, caller, check, row, observed = self.duration_comparison
        key, expected = row
        if check.row(caller) != row:
            return
        if failure is None:
            if expected != observed:
                return
        elif (expected == observed or failure[0].frame.raw is not caller
              or failure[0].lineno + 1 != check.assertion or failure[1] is not frame):
            return
        projection = f"{check.name}({key!r}).total_seconds() * {check.scale}"
        operands = f"{check.expected}, {check.result}" if check.reverse else f"{check.result}, {check.expected}"
        return dict(name=check.name, line=self.definitions[check.name].lineno, test=test, test_line=check.assertion,
                    expression=f"{check.result} = {projection}, self.assertEqual({operands})",
                    expected=f"{check.expected} = {expected!r}", observed=f"{check.result} = {observed!r}",
                    source="test", edges=[], status="defect" if failure is not None else "guarded")

    def compare(self, frame):
        """Remember a direct stdlib comparison only with the traced operands."""
        caller = frame.f_back
        if not caller or caller.f_code.co_filename != self.target:
            return
        check = caller.f_lineno
        if self.duration_return:
            owner, spec, row, observed = self.duration_return
            if owner is caller and spec.assertion == check:
                self.duration_return = None
                value = caller.f_locals.get(spec.result)
                left, right = (row[1], value) if spec.reverse else (value, row[1])
                if (type(value) is float and observed == value and spec.row(caller) == row
                        and frame.f_locals.get("first") is left and frame.f_locals.get("second") is right):
                    self.duration_comparison = frame, caller, spec, row, observed
        if check not in self.observed:
            return
        _, owner, _, var, obj, _, expected, actual, _ = self.observed[check]
        if (type(expected) is tuple and owner is caller and caller.f_locals.get(var) is obj
                and frame.f_locals.get("first") is obj and _integer_list(obj) == actual
                and _integer_list(frame.f_locals.get("second")) == expected):
            self.comparisons[check] = frame

    def list_evidence(self, test, *, failure=None):
        for check, frame in self.comparisons.items():
            if check not in self.observed:
                continue
            line, caller, name, var, obj, _, expected, actual, _ = self.observed[check]
            if failure is not None:
                if (actual == expected or failure[0].frame.raw is not caller
                        or failure[0].lineno + 1 != check or failure[1] is not frame):
                    continue
            elif actual != expected:
                continue
            if (caller.f_locals.get(var) is not obj or _integer_list(obj) != actual
                    or _integer_list(frame.f_locals.get("second")) != expected):
                continue
            arg = self.checks[line][0][2]
            assertion = f"self.assertEqual({var}, {list(expected)!r})"
            row = dict(name=name, line=self.definitions[name].lineno, test=test, test_line=check,
                       expression=f"{var} = {name}({arg}) at line {line}, {assertion}",
                       expected=assertion, observed="returned " + repr(list(actual)), source="test", edges=[],
                       status="defect" if failure is not None else "guarded")
            if failure is not None:
                row.update(unittest_failure=True, expected_literal=repr(list(expected)), return_literal=repr(list(actual)))
            return row

    def failure(self, entry, test, *, equal_frame=None):
        check = entry.lineno + 1
        if equal_frame is None and check in self.yielded and str(entry.path) == self.target:
            name, variable, expected, factory = self.iterations[check]
            caller, iterator, frame, want, value = self.yielded[check]
            if (caller is not entry.frame.raw or caller.f_locals.get(variable) is not iterator
                    or iterator.gi_frame is not frame or not iterator.gi_suspended
                    or isinstance(expected, ast.Name) and caller.f_locals.get(expected.id) is not want):
                return
            return dict(name=name, line=self.definitions[name].lineno, test=test, test_line=check,
                        expression=f"{variable} = {factory}, assertion on next({variable})",
                        expected=repr(want), observed=repr(value), source="test", edges=[],
                        status="defect", yielded_value=True)
        if self.duration_comparison:
            return self.duration_evidence(test, failure=(entry, equal_frame))
        if str(entry.path) != self.target or check not in self.observed:
            return
        line, caller, name, var, obj, key, expected, actual, index = self.observed[check]
        if type(expected) is tuple:
            return self.list_evidence(test, failure=(entry, equal_frame))
        if (entry.frame.raw is not caller or caller.f_locals.get(var) is not obj
                or self.text(obj, key) != actual):
            return
        if key is None:
            import unittest

            if equal_frame is None or equal_frame.f_code is not unittest.TestCase.assertEqual.__code__:
                return
            operands = equal_frame.f_locals
            reverse = index is not None and self.tables[line][3]
            observed, required = ("second", "first") if reverse else ("first", "second")
            if (operands.get(observed) is not obj or type(operands.get(required)) is not str
                    or operands[required] != expected):
                return
            args = f"{expected!r}, {var}" if reverse else f"{var}, {expected!r}"
            assertion = f"self.assertEqual({args})"
            argument = "..." if index is None else str(index)
            return dict(name=name, line=self.definitions[name].lineno, test=test, test_line=check,
                        expression=f"{var} = {name}({argument}) at line {line}, {assertion}",
                        expected=assertion, observed="returned " + repr(actual), source="test", edges=[],
                        status="defect", unittest_failure=True, expected_literal=repr(expected),
                        return_literal=repr(actual))
        if equal_frame is not None:
            return
        literal = repr(self.checks[line][0][2])
        argument = literal if len(literal) <= 380 else "..."
        return dict(name=name, line=self.definitions[name].lineno, test=test, test_line=check,
                    expression=f"{var} = {name}({argument}) at line {line}; assert {var}.{key} == {expected!r}",
                    expected=repr(expected), observed=repr(actual), source="test", edges=[],
                    status="defect", result_field=key)


class FieldTrace:
    """Join a one-string field transformation to a failing unpack in the same test."""

    def __init__(self, path, tree):
        self.path = str(path)
        self.destinations = {}
        self.calls = {}
        self.reset()
        functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and not n.decorator_list}
        for stmt in ast.walk(tree):
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.Call):
                target, call = stmt.targets[0], stmt.value
                fn = functions.get(getattr(call.func, "id", None))
                if (
                    fn
                    and len(_parameters(fn)) == 1
                    and isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and not fn.name.startswith("_")
                ):
                    self.destinations[stmt.lineno, fn.name, fn.lineno] = target.value.id, target.attr
            if (
                isinstance(stmt, ast.Call)
                and isinstance(stmt.func, ast.Name)
                and len(stmt.args) == 1
                and isinstance(stmt.args[0], ast.JoinedStr)
                and not stmt.keywords
            ):
                self.calls.setdefault(stmt.lineno, []).append(stmt)

    def reset(self):
        self.outputs = []
        self.entered = {}

    def capture(self, frame, event, result):
        # Read the argument at entry, before the callee can rebind it.
        if event == "return":
            call = self.entered.pop(id(frame), None)
            if call and type(result) is str and len(result) <= 80:
                self.outputs.append((*call, result))
            return
        if event != "call" or len(self.outputs) + len(self.entered) >= 32:
            return
        caller, code = frame.f_back, frame.f_code
        if not caller or caller.f_code.co_filename != self.path or code.co_filename != self.path:
            return
        binding = self.destinations.get((caller.f_lineno, code.co_name, code.co_firstlineno))
        if not binding or code.co_qualname != code.co_name:
            return
        value = frame.f_locals.get(code.co_varnames[0])
        obj = caller.f_locals.get(binding[0])
        if obj is not None and type(value) is str and len(value) <= 80:
            self.entered[id(frame)] = obj, binding[1], value, code.co_name, code.co_firstlineno, caller.f_lineno

    def failure(self, frames, test, root):
        if len(self.outputs) >= 32 or len(frames) < 2 or str(frames[-2].path) != self.path:
            return
        parent, failure = frames[-2:]
        line = parent.lineno + 1
        calls = self.calls.get(line, ())
        source = root / str(failure.path)
        if len(calls) != 1 or not source.resolve().is_relative_to(root) or source.stat().st_size > 512_000:
            return
        call = calls[0]
        if call.func.id != failure.name:
            return
        parts = call.args[0].values
        if not (3 <= len(parts) <= 11 and len(parts) % 2 and isinstance(parts[1], ast.Constant)):
            return
        delim = parts[1].value
        if (
            type(delim) is not str
            or len(delim) != 1
            or not all(isinstance(p, ast.Constant) and p.value == delim for p in parts[1::2])
        ):
            return
        # Only a direct, exact field list with a matching fixed-width split contract.
        unpack = [
            n
            for n in ast.walk(ast.parse(source.read_bytes()))
            if isinstance(n, ast.Assign)
            and n.lineno == failure.lineno + 1
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Tuple)
        ]
        fields = parts[::2]
        if len(unpack) != 1 or len(unpack[0].targets[0].elts) != len(fields):
            return
        split = unpack[0].value
        if not (
            isinstance(split, ast.Call)
            and isinstance(split.func, ast.Attribute)
            and isinstance(split.func.value, ast.Name)
            and split.func.attr == "split"
            and len(split.args) == 1
            and isinstance(split.args[0], ast.Constant)
            and split.args[0].value == delim
            and not split.keywords
        ):
            return
        text = failure.frame.f_locals.get(split.func.value.id)
        if type(text) is not str or len(text) > 256 or len(text.split(delim)) <= len(fields):
            return
        values = []
        matches = []
        for part in fields:
            attr = getattr(part, "value", None)
            if not (
                isinstance(part, ast.FormattedValue)
                and part.conversion == -1
                and not part.format_spec
                and isinstance(attr, ast.Attribute)
                and isinstance(attr.value, ast.Name)
            ):
                return
            obj = parent.frame.f_locals.get(attr.value.id)
            state = object.__getattribute__(obj, "__dict__") if obj is not None else None
            if type(state) is not dict or type(state.get(attr.attr)) is not str:
                return
            value = state[attr.attr]
            if len(value) > 80:
                return
            values.append(value)
            owners = [entry for entry in self.outputs if entry[0] is obj and entry[1] == attr.attr]
            if len(owners) > 1:
                return
            for _, key, arg, name, start, origin, result in owners:
                if result is value and delim in result and delim not in arg:
                    matches.append((len(values) - 1, name, start, origin, arg, result, key))
        if len(matches) != 1 or delim.join(values) != text:
            return
        index, name, start, origin, arg, result, key = matches[0]
        values[index] = arg
        control = delim.join(values)
        if len(control.split(delim)) != len(fields):
            return
        return dict(
            name=name,
            line=start,
            status="relation",
            contract_probe=True,
            relation_kind="caller",
            edges=[],
            expression=f"pytest {test[:160]} failed. At line {origin}, {name}({arg!r}) -> {result!r} introduced "
            f"the separator {delim!r} into field {key}. At line {line}, {ast.unparse(call)[:180]}",
            expected=f"{source.name}:{failure.lineno + 1} unpacks split({delim!r}) into {len(fields)} fields",
            observed=f"{failure.name}({text!r}) raised ValueError with {len(text.split(delim))} fields. "
            f"Changing only {key} back to the input gives {control!r}, {len(fields)} fields. "
            "This control checks only the split, not the rest of the test.",
        )


def _digit_order(fn):
    """Isolate order from digit mapping with two bases and both permutations."""
    examples = []
    for alphabet in ("abc", "WXYZ"):
        base = len(alphabet)
        for digit in (1, 2):
            value = fn(digit, list(alphabet))
            if type(value) is not str or value != alphabet[digit]:
                return
        for high, low in ((1, 2), (2, 1)):
            number = high * base + low
            want = alphabet[high] + alphabet[low]
            got = fn(number, list(alphabet))
            if type(got) is not str or got != want[::-1]:
                return
            examples.append(f"{number} in base {base} with alphabet {alphabet!r}: expected {want!r}, got {got!r}")
    return ". ".join(examples)


def _range_contract(functions):
    """Recognize one documented half-open interval layout, including its bit width."""
    layouts = []
    for name, node in functions.items():
        doc = " ".join((ast.get_docstring(node) or "").lower().split())
        if len(_parameters(node)) != 1 or "range" not in doc or len(doc) > 800:
            continue
        bounds = re.findall(r"\b([a-z]+)(?:_i)?\s*<=\s*\w+\s*<\s*([a-z]+)(?:_i)?\b", doc)
        packing = re.findall(r"\b([a-z]+)\s*<<\s*(\d{1,2})\s*\)?\s*\|\s*([a-z]+)\b", doc)
        if len(bounds) != 1 or len(packing) != 1:
            continue
        # Qualifiers following the formula may describe a different representation.
        if re.search(r"\b(?:not|never|inclusive)\b", doc.partition("|")[0]):
            continue
        start, bits, end = packing[0]
        if bounds[0] == (start, end) and start != end and 4 <= int(bits) <= 64:
            layouts.append((name, int(bits)))
    if len(layouts) == 1:
        return layouts[0]


def _range_checks(module, functions, gaps):
    """Probe producer and consumer separately. Never feed one suspect result to the other."""
    layout = _range_contract(functions)
    if not layout:
        return
    producer, bits = layout
    contract = f"{producer} documents start <= x < end, packed as (start << {bits}) | end"
    intervals = [(2, 5), (7, 11)]
    try:
        encode = vars(module)[producer]
        empty = encode([])
        if type(empty) is tuple and not empty:
            examples = []
            for lo, hi in intervals:
                values = list(range(lo, hi))
                got = encode(values.copy())
                if type(got) is not tuple or len(got) != 1 or type(got[0]) is not int:
                    break
                if not 0 <= got[0] < 1 << (2 * bits):
                    break
                start, end = divmod(got[0], 1 << bits)
                if (start, end) == (lo, hi):
                    break
                examples.append(f"{values} returned {got!r}, i.e. [{start}, {end}) instead of [{lo}, {hi})")
            if len(examples) == len(intervals):
                yield producer, contract, "represent exactly the input integers", "; ".join(examples)
    except Exception:
        gaps.append({"reason": "contract_measurement_unavailable", "name": producer})

    consumers = []
    for name, node in functions.items():
        doc = " ".join((ast.get_docstring(node) or "").lower().split())
        if (len(_parameters(node)) == 2 and isinstance(node.returns, ast.Name) and node.returns.id == "bool"
                and re.search(r"\b(?:falls? (?:in|into)|belongs? to|is in)\b.{0,50}\branges?\b", doc)
                and not re.search(r"\b(?:not|never|inclusive)\b", doc)):
            consumers.append(name)
    if len(consumers) != 1:
        return
    name = consumers[0]
    contains = vars(module)[name]
    examples = []
    for lo, hi in intervals:
        packed = ((lo << bits) | hi,)
        try:
            results = [contains(point, packed) for point in (lo - 1, lo, hi - 1, hi, hi + 1)]
        except Exception:
            gaps.append({"reason": "contract_measurement_unavailable", "name": name})
            return
        if not all(type(v) is bool for v in results) or results != [False, True, True, True, False]:
            return
        examples.append(f"{name}({hi}, {packed}) returned True for [{lo}, {hi})")
    yield name, contract + ". Membership on independently packed ranges", (
        "the right endpoint is excluded, so each call must return False"
    ), "; ".join(examples) + ". The first and last included points passed. Both exterior neighbors were rejected"


def probe(module, path, root, test, gaps, *, script_owner=None):
    """Replay challenges and retain matching literals only as peer corroboration."""
    if path.stat().st_size > 512_000:
        gaps.append({"reason": "contract_source_too_large"})
        return
    source = path.read_bytes()
    tree = ast.parse(source)
    text = source.decode("utf-8", errors="replace")
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and _bound(module, n, path)}
    prefix = ".".join(path.relative_to(root).with_suffix("").parts)

    def row(name, expr, expected, observed, inferred=False, **extra):
        return dict(
            name=name if inferred else prefix + "." + name,
            line=functions[name].lineno,
            expression=expr,
            expected=expected,
            observed=observed,
            edges=[],
            contract_probe=True,
            status="relation" if inferred else "defect",
            **extra,
        )

    if script_owner is not None:
        try:
            example = _script_example(root / test, test, module, functions, script_owner)
        except (Exception, SystemExit):
            example = None
        if example is None:
            gaps.append({"reason": "script_example_unavailable", "name": script_owner})
            return
        line, expr, want, actual = example
        result = row(script_owner, expr, repr(want), repr(actual), test=test, test_line=line, script_replay=True)
        result["status"] = "guarded" if actual == want else "defect"
        yield result
        return
    if test:
        try:
            for index, (name, unpack, line, arg, expected) in enumerate(
                _tables(root / test, module.__name__, functions)
            ):
                if index >= 64:
                    gaps.append({"reason": "contract_table_budget"})
                    break
                value = vars(module)[name](arg)
                if unpack:
                    if type(value) is not tuple or len(value) != 2:
                        continue
                    value = value[0]
                if type(value) is str and len(value) <= 100 and value != expected:
                    expr = f"{name}({arg!r})" + ("[0]" if unpack else "")
                    yield row(
                        name,
                        f"{expr} [literal table {test}:{line}]",
                        repr(expected),
                        repr(value),
                        test=test,
                        test_line=line,
                        table_replay=True,
                    )
            for index, (name, line, args, expected) in enumerate(
                _calendar_checks(root / test, module.__name__, functions)
            ):
                if index >= 16:
                    gaps.append({"reason": "calendar_check_budget"})
                    break
                value = vars(module)[name](*args)
                if type(value) is bool and value != expected:
                    expr = f"{name}({', '.join(map(repr, args))})"
                    yield row(name, expr, repr(expected), repr(value), test=test, test_line=line, calendar_replay=True)
            for name, line, expr, expected, value in _literal_assertions(root / test, module, functions, gaps):
                yield row(name, expr, repr(expected), repr(value), test=test, test_line=line, assertion_replay=True)
        except Exception:
            gaps.append({"reason": "contract_table_unavailable"})
        return
    for name, expression, expected, actual in _range_checks(module, functions, gaps):
        yield row(name, expression, expected, actual, True, relation_kind="contract", measurement="packed_range")
    remaining = 32
    for name, node in functions.items():
        fn = vars(module)[name]
        boundary = surface(node, text)
        if boundary in {"inline_examples", "path_identity", "absolute_path", "escape_mode", "a1_columns",
                        "a1_pair", "excel_address", "a1_letters"}:
            if not remaining:
                gaps.append({"reason": "contract_measurement_budget"})
                return
            remaining -= 1
            try:
                if boundary == "inline_examples":
                    check = _check_examples(fn, _inline_examples(ast.get_docstring(node)))
                elif boundary == "path_identity":
                    check = _path_identity(fn)
                elif boundary == "a1_letters":
                    check = _a1_letters(fn)
                elif boundary in {"a1_columns", "excel_address", "a1_pair"}:
                    check = _a1_columns(fn, node, boundary, functions)
                elif boundary == "absolute_path":
                    check = _absolute_path(fn)
                else:
                    check = _escape_mode(fn, node, root)
                if check:
                    yield row(name, *check, inferred=boundary == "a1_pair", relation_kind="contract", measurement=boundary)
            except _FieldDisagreement:
                gaps.append({"reason": "contract_control_failed", "name": name})
            except (Exception, SystemExit):
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
        if boundary == "packed":
            if not remaining:
                gaps.append({"reason": "contract_measurement_budget"})
                return
            remaining -= 1
            try:
                mismatch = _packed_fields(fn)
                if mismatch:
                    word, expected, actual, detail = mismatch
                    yield row(name, f"{name}({word:#010x}) [{detail}]", repr(expected), repr(actual), True,
                              relation_kind="contract", measurement=boundary)
            except _FieldDisagreement:
                gaps.append({"reason": "contract_control_failed", "name": name})
            except (Exception, SystemExit):
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
        if boundary == "digit_order" and remaining:
            remaining -= 1
            try:
                failures = _digit_order(fn)
                if failures:
                    yield row(name, f"{name}(number, alphabet) documents most significant digit first",
                              "high digit followed by low digit", failures + ". Single digit controls passed.",
                              relation_kind="contract", measurement=boundary)
            except (Exception, SystemExit):
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
        if boundary == "switch" and remaining:
            remaining -= 1
            try:
                failure = _bare_flag(module, tree, path, fn, node)
                if failure:
                    expression, error = failure
                    yield row(name, expression, "accept advertised boolean flag", f"raises {error}", True,
                              relation_kind="contract", measurement=boundary)
            except (Exception, SystemExit):
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
        checks = ((basis, control, challenge, boundary, boundary in {"spacing", "comment"})
                  for basis, control, challenge in _boundaries(boundary))
        for basis, control, challenge, kind, inferred in itertools.chain(_contracts(node), checks):
            if not remaining:
                gaps.append({"reason": "contract_measurement_budget"})
                return
            remaining -= 1
            try:
                if not _measure(fn, control, kind)[0]:
                    gaps.append({"reason": "contract_control_failed", "name": name})
                    continue
                ok, expected, actual = _measure(fn, challenge, kind)
                if not ok or (not inferred and actual == expected):
                    args = ", ".join(map(repr, challenge))
                    if kind == "enumerate":
                        args = f"{challenge[0]!r}, start={challenge[1]!r}"
                    doc = " ".join((ast.get_docstring(node) or "").split())
                    if boundary and len(doc) > 300:
                        doc = doc.split(". ", 1)[0][:250]
                    quote = f" Docstring: {doc!r}" if doc and len(doc) <= 300 else ""
                    evidence = row(
                        name, f"{name}({args}) [{basis}]{quote}", expected, actual, inferred,
                        relation_kind="contract", measurement=kind,
                    )
                    if not ok and kind in {"encode", "decode"}:
                        evidence["expression"] = _codec_contrast(fn, name, kind) + evidence["expression"]
                    if not ok and kind == "blank_lines":
                        # _observed accepts only the two fixed anchors separated by newlines.
                        count = ast.literal_eval(actual).count("\n") - 1
                        evidence["expression"] += (
                            f" Interior empty lines between top and bottom: input 2, required 1, returned {count}. "
                            f"Mismatch: {count} != 1 ({abs(count - 1)} {'extra' if count > 1 else 'missing'}). "
                            "Separate control: 1 in, 1 out."
                        )
                    if quote and not inferred:
                        signature = ast.unparse(node.args), ast.unparse(node.returns) if node.returns else ""
                        original = ast.get_docstring(node, clean=False)
                        if len(original) <= 480 and sum(map(len, signature)) <= 256:
                            evidence["declaration"] = [name, *signature, original]
                    if ok:
                        if "declaration" not in evidence:
                            continue
                        # Internal corroboration only. A passing implementation
                        # is never itself a defect or automatically voted control.
                        evidence["status"] = "sample"
                    yield evidence
            except (Exception, SystemExit):
                gaps.append({"reason": "contract_measurement_unavailable", "name": name})
