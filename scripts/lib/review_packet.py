"""Bind short review replies to public evidence at the reviewed commit."""

import ast
import doctest
import hashlib
import json
import os
import re
import tempfile
import textwrap
from collections import namedtuple
from pathlib import Path, PurePosixPath

from . import discovery
from .findings import decode_review_json
from .git_ops import EXIT_CLI_ERROR, LcbError, json_emit, repo_root, run_git
from .review_map import MAX_SOURCE_BYTES, _snapshot, spacing_comparison

# Every ballot version the expand path can still read. Versions 0..4 are
# read/expand compatibility only: they are legacy packets from earlier
# releases and are never a valid choice for new generation.
BALLOT_VERSIONS = (0, 1, 2, 3, 4, 5, 6)
# The ballot generations that may be generated today: the released default 5
# and the explicitly opted-in extended 6 (verified concrete call witnesses,
# defect-input breadth and spare-control fill) without changing the schema or
# any existing v5 seal. Validation of the generator and the CLI uses this
# generation-specific set so no legacy version can label a new packet.
Generation = namedtuple("Generation", ("default", "extended"))
GENERATION_VERSIONS = Generation(5, 6)
DEFAULT_BALLOT_VERSION = GENERATION_VERSIONS.default


def source_nodes(root, sha, path):
    source = run_git(root, ["cat-file", "blob", f"{sha}:{path}"], check=True).stdout
    return source.splitlines(), [
        n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def compact_body(node, lines):
    body = node.body[1:] if ast.get_docstring(node) is not None else node.body
    if not body:
        return ""
    start = body[0].lineno
    source = textwrap.dedent("\n".join(lines[start - 1 : node.end_lineno]))
    return "\n".join(f"{i}: {line}" for i, line in enumerate(source.splitlines(), start) if line.strip())


def named(root, ref, cases):
    sha, entries, _ = _snapshot(root, ref)
    rows, bodies = [], {}
    ids = set()
    for case in cases:
        key, component, contract = (case[k] for k in ("id", "component", "contract"))
        path, name = component.split("::")
        if not isinstance(key, str) or key in ids or not isinstance(contract, str) or path not in entries:
            raise ValueError("Invalid or duplicate public case")
        ids.add(key)
        if component not in bodies:
            mode, _, size = entries[path]
            if mode not in ("100644", "100755") or size > MAX_SOURCE_BYTES:
                raise ValueError("Expected a regular source blob")
            lines, nodes = source_nodes(root, sha, path)
            node = next((n for n in nodes if n.name == name), None)
            if not node:
                raise ValueError(f"Unknown function: {component}")
            bodies[component] = {"first": node.lineno, "last": node.end_lineno, "code": compact_body(node, lines)}
        rows.append([key, component, contract])
    return {"mode": "named", "sha": sha, "cases": rows, "bodies": bodies}


def _clues(root, report):
    clues = []
    implicated = {r["path"] for r in report["findings"] if r["status"] == "defect"}
    paths = [p for p in report["selected"] if p in implicated] or report["selected"]
    for path in paths:
        lines, nodes = source_nodes(root, report["sha"], path)
        for n in nodes:
            doc = ast.get_docstring(n) or ""
            if not doc or n.name.startswith("_"):
                continue
            body = compact_body(n, lines)
            if len(body) > 1200:
                continue
            # Flag asymmetry across documented alternatives or numeric boundary checks.
            # These are inspection leads. Confirmation requires a concrete behavioral claim.
            text = doc.lower()
            words = set(re.findall(r"[a-z]+", body.lower()))
            pairs = re.findall(r"(\w+) as well as (\w+)|both (\w+) and (\w+)", text)
            asymmetric = any(len({a for a in pair if a} & words) == 1 for pair in pairs)
            checks = {
                (ast.dump(c.comparators[0]), type(c.ops[0]))
                for c in ast.walk(n)
                if isinstance(c, ast.Compare) and len(c.ops) == 1 and isinstance(c.comparators[0], ast.Constant)
            }
            boundary = any(
                (v, opposite) in checks
                for v, op in checks
                for strict, opposite in ((ast.Lt, ast.LtE), (ast.Gt, ast.GtE))
                if op is strict
            )
            params = {a.arg for a in (*n.args.args, *n.args.kwonlyargs) if a.arg not in ("self", "cls")}
            ignored = {k for k in params - {x.id for x in ast.walk(n) if isinstance(x, ast.Name)} if k in doc}
            inverse = re.fullmatch(r"(\w+?)(2|_to_)(\w+)", n.name)
            pair = inverse and inverse[3] + inverse[2] + inverse[1]
            paired = pair and any(other.name == pair for other in nodes)
            if asymmetric or boundary or ignored or paired:
                clues.append({"component": path + "::" + n.name, "line": n.lineno, "contract": doc[:480], "code": body})
    for lead in report["review_input"]["static_leads_to_verify"]:
        if lead["path"] not in paths:
            continue
        component = lead["path"] + "::" + lead["name"]
        if not any(c["component"] == component for c in clues):
            clues.append(
                {"component": component, "line": lead["line"], "contract": lead["contract"], "code": lead["source"]}
            )
    return clues[:20]


def _same_literal(expected, observed):
    if expected.startswith("Traceback (most recent call last):") and observed.startswith(
        "Traceback (most recent call last):"
    ):
        want, got = expected.splitlines()[-1], observed.splitlines()[-1]
        return doctest.OutputChecker().check_output(want, got, doctest.ELLIPSIS)
    try:
        trees = [ast.parse(value, mode="eval") for value in (expected, observed)]
        for tree in trees:
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and node.kind == "u":
                    node.kind = None
        return ast.dump(trees[0]) == ast.dump(trees[1])
    except (ValueError, SyntaxError, TypeError, RecursionError):
        return False


def projected_controls(row, component):
    # A documented expected collection also specifies its subcollections.
    try:
        expected, actual = (ast.literal_eval(row[k]) for k in ("expected", "observed"))
    except (ValueError, SyntaxError, TypeError, RecursionError):
        return []
    if (
        not isinstance(expected, list)
        or not isinstance(actual, list)
        or not all(isinstance(v, (list, tuple)) for v in expected + actual)
    ):
        return []
    out = []
    for size in sorted({len(v) for v in expected}):
        subset = [v for v in expected if len(v) == size]
        if subset and subset == [v for v in actual if len(v) == size]:
            out.append(
                {
                    "component": component,
                    "line": row["line"],
                    "status": "guarded",
                    "behavior": f"{row['expression']} restricted to entries of length {size}: expected and observed {subset!r}",
                }
            )
    return out


def representative_cases(samples, code):
    cases = []
    seen = set()
    for expression, value in samples.items():
        if expression.startswith("[v for v in"):
            continue  # Subcollection oracles come from the documented expectation.
        shape = expression
        if "nodes=" in expression:
            if "is_directed" not in code:
                shape = shape.replace("DiGraph(", "Graph(")
            shape = re.sub(r"(: )-?\d+(?=})", r"\1number", shape)
        key = shape, value
        if key not in seen:
            seen.add(key)
            cases.append((expression, value))
    return cases[:8]


def _grouped_components(rows):
    """Group confirmed rows by component, preserving first-seen order."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row["component"], []).append(row)
    return list(grouped.values())


def _defect_selection(defects, cap=16):
    """One defect per distinct component in current order, then fair spare capacity
    for additional confirmed distinct failing inputs, bounded by the existing cap.

    The first failing input of every distinct component is selected before any
    component contributes a second input, so a packet that previously carried one
    defect per component keeps its rows and their order unchanged; genuinely
    independently replayed distinct inputs then fill unused defect capacity.
    """
    grouped = _grouped_components(defects)
    chosen = [items.pop(0) for items in grouped]
    queue = [items for items in grouped if items]
    while len(chosen) < cap and queue:
        items = queue.pop(0)
        chosen.append(items.pop(0))
        if items:
            queue.append(items)
    return chosen[:cap]


def _packet_leads(root, report, defects):
    """Static inspection leads outside the selected defect components."""
    affected = {o["component"] for o in defects}
    return [c for c in _clues(root, report) if c["component"] not in affected]


def _control_selection(options, replays, defects, leads, extended):
    """Choose guarded controls for the ballot.

    The classic v5 policy is the released one: controls are limited to related
    components, reserved three per component round-robin and capped at 28, with
    the historical two-row fallback. The extended v6 policy keeps that core and
    additionally fills unused capacity with confirmed guarded replays from
    other components, one per distinct component before any repeats.
    """
    affected = {o["component"] for o in defects}
    related = affected | {c["component"] for c in leads[:4]}
    related_controls = [o for o in options if o["status"] == "guarded" and (not related or o["component"] in related)]
    if not related_controls:
        related_controls = [o for o in options if o["status"] == "guarded"][:2]
    # Reserve space for controls on every affected API before adding more examples.
    grouped = {o["component"]: [] for o in related_controls}
    # Literal public examples give an actual expected value; e.g. a comparison
    # between two permutations can pass even if both calls return a wrong value.
    controls = sorted(related_controls, key=lambda o: (not o.get("contract_probe", False), "test" in o))
    for o in controls:
        grouped[o["component"]].append(o)
    controls = [items[i] for i in range(3) for items in grouped.values() if len(items) > i][:28]
    if not extended:
        return controls
    # Unused control capacity is filled with confirmed guarded replays from other
    # components, one per distinct component before repeating any, so a reviewer
    # still sees genuine checks for healthy APIs instead of an underfull ballot.
    chosen = {(o["component"], o["line"], o["behavior"]) for o in controls}
    represented = {o["component"] for o in controls}
    grouped = _grouped_components([o for o in replays if (o["component"], o["line"], o["behavior"]) not in chosen])
    # Genuinely unrepresented components are covered before any component repeats.
    for items in grouped:
        if len(controls) >= 28:
            break
        if items[0]["component"] not in represented:
            represented.add(items[0]["component"])
            controls.append(items.pop(0))
    grouped = [items for items in grouped if items]
    while len(controls) < 28 and grouped:
        items = grouped.pop(0)
        controls.append(items.pop(0))
        if items:
            grouped.append(items)
    return controls


def _peer_evidence(row, findings):
    """Supplement a doc contradiction only with a unique, independently replayed sibling."""
    contract = row.get("declaration")
    if not contract or row["status"] != "defect":
        return ""
    path = PurePosixPath(row["path"])
    peers = [
        p for p in findings
        if p.get("declaration") == contract and p["path"] != row["path"]
        and PurePosixPath(p["path"]).parent == path.parent
        and p["expression"] == row["expression"] and p["expected"] == row["expected"]
    ]
    if len(peers) != 1 or peers[0]["status"] != "sample" or peers[0]["observed"] != row["expected"]:
        return ""
    peer = peers[0]
    return (f" Same snapshot, identical signature and docstring at {peer['path']}:{peer['line']}. "
            f"That definition returned {peer['observed']} twice for the same input.")


def _caller_bound(root, report, row):
    """Cite a selected sibling's bound or whitespace comparison. No extra execution."""
    if row.get("measurement") not in ("limit", "spacing"):
        return ""
    target, name = PurePosixPath(row["path"]), row["name"]
    for path in report["selected"]:
        sibling = PurePosixPath(path)
        if sibling.parent != target.parent or sibling == target or sibling.suffix != ".py":
            continue
        raw = run_git(root, ["cat-file", "blob", f"{report['sha']}:{path}"], check=True).stdout
        if len(raw) > MAX_SOURCE_BYTES:
            continue
        try:
            tree = ast.parse(raw)
        except (SyntaxError, ValueError, RecursionError):
            continue
        if row["measurement"] == "spacing":
            caller = spacing_comparison(tree)
            if caller and caller[0] == target.stem and name == "remove_whitespace":
                return (f" | static caller {path}:{caller[1]} under if ignore_whitespace: {caller[2][:200]}. "
                        "A Python form feed is whitespace. Both import sequences parse identically.")
            continue
        if not any(isinstance(i, ast.ImportFrom) and i.level == 1 and i.module == target.stem
                   and any(a.name == name and not a.asname for a in i.names) for i in tree.body):
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            doc = " ".join((ast.get_docstring(fn) or "").split())
            if not doc or any(
                isinstance(v, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and v is not fn
                or isinstance(v, ast.arg) and v.arg == name
                or isinstance(v, ast.Name) and isinstance(v.ctx, ast.Store) and v.id == name
                for v in ast.walk(fn)
            ):
                continue
            for stmt in ast.walk(fn):
                if not isinstance(stmt, ast.Return):
                    continue
                call = stmt.value.body if isinstance(stmt.value, ast.IfExp) else stmt.value
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == name
                        and len(call.args) == 2 and isinstance(call.args[1], ast.Name) and not call.keywords):
                    continue
                param = call.args[1].id
                if param not in {a.arg for a in fn.args.args + fn.args.kwonlyargs}:
                    continue
                if any(isinstance(v, ast.Name) and isinstance(v.ctx, ast.Store) and v.id == param for v in ast.walk(fn)):
                    continue
                match = re.search(
                    rf"\b{re.escape(param)}\s*:\s*int\b.{{0,100}}?\bwidth\b.{{0,120}}?"
                    r"\bwithin (?:this|the) (?:bound|limit)\b", doc, re.I,
                )
                if match:
                    return (f" | static caller {path}:{stmt.lineno} {fn.name} returns {ast.unparse(call)[:140]}. "
                            f"Caller docstring: {match[0]!r}")
    return ""


def _string_comparison(row):
    """Display a verified value mismatch without nesting or truncating its quotes."""
    try:
        expected, actual = (ast.literal_eval(row[k]) for k in ("expected", "observed"))
    except (ValueError, SyntaxError, TypeError, RecursionError):
        return
    if type(expected) is not str or type(actual) is not str or expected == actual:
        return
    offset = next((i for i, pair in enumerate(zip(expected, actual, strict=False)) if pair[0] != pair[1]),
                  min(len(expected), len(actual)))

    def character(text):
        if offset == len(text):
            return "end of string"
        char = text[offset]
        return repr(char) if char.isascii() else f"{char!r} (U+{ord(char):04X})"

    return (f"Executable doctest {row['expression']} failed twice. "
            f"Expected {expected!r}, returned {actual!r}. First difference at index {offset}: "
            f"expected {character(expected)}, returned {character(actual)}.")


def blind(root, report, version=DEFAULT_BALLOT_VERSION):
    if version not in GENERATION_VERSIONS:
        raise ValueError(f"Unsupported ballot generation: {version}")
    # The extended policy is the ordinary-pytest refinement of generation 6; the
    # default (5) keeps the released classic selection byte-for-byte.
    extended = version == GENERATION_VERSIONS.extended
    options, replays, seen = [], [], set()
    observations = {id(row): i for i, row in enumerate(report["findings"])} if extended else {}
    ballot_sources = {}
    rows = sorted(
        (r for r in report["findings"] if r["status"] in ("defect", "guarded")),
        key=lambda r: (r["status"] != "defect", r.get("source") != "test"),
    )
    # A fallback pytest item must not reorder a full ballot, even by changing
    # which components are considered implicated or related to a defect.
    predicates = []
    parameters = []
    strings = []
    booleans = []
    switches = []
    generators = []
    implicated = {(r["path"], r["name"].split(".")[-1]) for r in rows
                  if r["status"] == "defect" and not (extended and any(r.get(k) for k in (
                      "predicate_check", "parameter_check", "rstrip_check", "boolean_check", "switch_check", "generator_check")))}
    rows.sort(key=lambda r: (
        extended and bool(r.get("generator_check")),
        extended and bool(r.get("switch_check")),
        extended and bool(r.get("boolean_check")),
        extended and bool(r.get("rstrip_check")),
        extended and bool(r.get("parameter_check")),
        extended and bool(r.get("predicate_check")),
        r["status"] != "defect",
        (r["path"], r["name"].split(".")[-1]) not in implicated,
    ))
    for r in rows:
        path, name = r["path"], r["name"]
        module = ".".join(PurePosixPath(path).with_suffix("").parts)
        qualname = name.removeprefix(module + ".")
        component = path + "::" + qualname
        # A defect component can have several genuinely independently replayed distinct
        # failing inputs. Guarded rows stay deduplicated by their expected literal; defect
        # rows are keyed by the concrete failing input, so an identical replay of the
        # same input is still a duplicate but a distinct input is real evidence.
        key = component, r["status"], (
            r["expected"]
            if r["status"] == "guarded" and not (extended and r.get("witness"))
            else (r["expression"], r["expected"], r["observed"], r.get("witness") if extended else None)
        )
        # A module doctest also reports the bare module name. Only the v6
        # pytest and preservation workers can bind it to a direct call.
        if name == module and not (
            extended and (
                r.get("preservation_sha")
                or (r.get("source") == "test" and r.get("test")
                    and (r.get("witness") or r.get("callable_export") is True or r.get("rstrip_check") is True
                         or r.get("boolean_check") is True or r.get("switch_check") is True
                         or r.get("generator_check") is True))
            )
        ):
            continue
        if key in seen or not qualname:
            continue
        if r["status"] == "defect" and _same_literal(r["expected"], r["observed"]):
            continue
        if len(r["expression"]) > 650 or max(len(r["expected"]), len(r["observed"])) > 650:
            continue
        seen.add(key)
        if r["status"] == "defect" and not (extended and (r.get("switch_check") or r.get("generator_check"))):
            options.extend(projected_controls(r, component))
        # Replays are the confirmed guarded rows themselves; projected controls on
        # defect components are inference artifacts and never fill spare capacity.
        behavior = f"{r['expression']} | expected {r['expected']!r} | observed {r['observed']!r}"
        if extended and isinstance(r.get("witness"), str) and r["witness"]:
            # A verified concrete call witness leads with the parseable
            # function(literals) form of the single traced invocation; the
            # original assertion and its replay provenance follow unchanged.
            behavior = f"{r['witness']} | {behavior}"
        option = {
            "component": component,
            "line": r["line"],
            "status": r["status"],
            "behavior": behavior,
            **({"contract_probe": True} if r.get("contract_probe") else {}),
            **({"test": r["test"], "test_line": r["test_line"]} if "test" in r else {}),
        }
        if extended and r["status"] == "defect" and r.get("singleton_comparison"):
            option.update(singleton_example=True, comparison=r["singleton_comparison"])
        if extended and r["status"] == "defect" and r.get("identity_check"):
            option["comparison"] = (
                f"Executable doctest {r['expression']} requires the identity comparison to be {r['expected']}. "
                f"Both runs evaluated it to {r['observed']}. {r['identity_check']}"
            )
        if extended and r["status"] == "defect" and r.get("yielded_value"):
            option["comparison"] = (
                f"pytest {r['test'][:180]} line {r['test_line']} failed twice. {r['expression']}. "
                f"The same generator yielded {r['observed']} at the failing comparison, expected {r['expected']}."
            )
        if extended and r["status"] == "defect" and r.get("result_field"):
            option["comparison"] = (
                f"Test {r['test'][:160]} line {r['test_line']} failed twice. {r['expression']}. "
                f"The same object's field {r['result_field']} was {r['observed']} on return and at the assertion."
            )
        if extended and r.get("factory_example") and r["status"] == "defect":
            option["comparison"] = f"Doctest {r['expression']} failed twice. {r['factory_example']}"
            option["factory_example"] = True
        if extended and r.get("string_example") is True and r["status"] == "defect":
            comparison = _string_comparison(r)
            if comparison:
                option.update(string_example=True, comparison=comparison)
        if extended and r.get("witness") and r.get("expected_literal") and r.get("return_literal"):
            option["comparison"] = f"{r['witness']} -> {r['return_literal']} (expected {r['expected_literal']})"
        if (extended and r.get("unittest_failure") is True and r["status"] == "defect"
                and r.get("test") and r["expected"].startswith("self.assertEqual(")
                and all(isinstance(r.get(k), str) and 0 < len(r[k]) <= 128
                        for k in ("expected_literal", "return_literal"))):
            option["comparison"] = (
                f"unittest {r['test'][:180]} line {r['test_line']} failed twice. "
                f"Executable assertion {r['expected']}. "
                f"Required {r['expected_literal']}, returned {r['return_literal']}"
            )
            option["unittest_failure"] = True
        if extended and r["status"] == "defect" and r.get("membership"):
            option["comparison"] = f"Assertion {r['expected']} failed twice. {r['membership']}"
        if extended and (r.get("calendar_replay") or r.get("assertion_replay")):
            option["comparison"] = (
                f"Suite collection failed. Replayed the isolated assertion twice. "
                f"{r['expression']} returned {r['observed']} (expected {r['expected']})"
            )
        if extended and r.get("script_replay"):
            option["comparison"] = (
                f"Replayed the literal example twice in isolation. The script itself was not run. "
                f"{r['expression']} returned {r['observed']} (expected {r['expected']})"
            )
        if extended and r.get("table_replay"):
            option["table_replay"] = True
        if extended and r.get("contract_probe") and (r.get("table_replay") or r.get("relation_kind") == "contract"):
            option["comparison"] = f"{r['expression']} -> {r['observed']} (expected {r['expected']})"
            option["comparison"] += _peer_evidence(r, report["findings"])
        if extended and r.get("preservation_sha"):
            option["comparison"] = f"{r['expression']} -> {r['observed']} (expected {r['expected']})"
            option["behavior"] += " | preservation reference " + r["preservation_sha"]
        if extended:
            ballot_sources[id(option)] = observations[id(r)]
            if r.get("generator_check"):
                option["generator_check"] = True
                if option.get("unittest_failure"):
                    option["comparison"] = (
                        f"unittest {r['test'][:180]} line {r['test_line']} failed twice. "
                        f"{r['expected']} required [], collected {r['return_literal']} after exhaustion. Cause unresolved."
                    )
                generators.append(option)
                continue
            if r.get("switch_check"):
                option["switch_check"] = True
                switches.append(option)
                continue
            if r.get("boolean_check"):
                option["comparison"] = f"{r['expression']} twice. Observed {r['observed']}. Cause unresolved."
                option["boolean_check"] = True
                booleans.append(option)
                continue
            if r.get("rstrip_check"):
                option["comparison"] = f"{r['expression']} twice. Test requires {r['expected']}. Observed {r['observed']}."
                option["rstrip_check"] = True
                strings.append(option)
                continue
            if r.get("parameter_check"):
                parameters.append(option)
                continue
            if r.get("predicate_check"):
                predicates.append(option)
                continue
        options.append(option)
        if r["status"] == "guarded":
            replays.append(option)
    defects = (
        _defect_selection([o for o in options if o["status"] == "defect"])
        if extended
        else [o for o in options if o["status"] == "defect"]
    )
    leads = _packet_leads(root, report, defects)
    controls = _control_selection(options, replays, defects, leads, extended)
    for deferred in (predicates, parameters):
        if not deferred:
            continue
        options.extend(deferred)
        extra = _defect_selection([o for o in deferred if o["status"] == "defect"], 16 - len(defects))
        defects.extend(extra)
        covered = {o["component"] for o in extra}
        leads = [lead for lead in leads if lead["component"] not in covered]
        passing = [o for o in deferred if o["status"] == "guarded"]
        controls.extend(_control_selection(passing, passing, [], [], True)[:28 - len(controls)])
    selected = defects[:16] + controls
    # Append each spare family after all prior P IDs. A replayed discrepancy
    # alone cannot establish whether the code or the test expectation changed.
    defect_slots = 16 - len(defects)
    control_slots = 28 - len(controls)
    for extra in (strings, booleans, switches, generators):
        if not extra:
            continue
        options.extend(extra)
        failures = _defect_selection([o for o in extra if o["status"] == "defect"], defect_slots)
        passing = [o for o in extra if o["status"] == "guarded"]
        guarded = _control_selection(passing, passing, [], [], True)[:control_slots]
        selected.extend(failures)
        selected.extend(guarded)
        defect_slots -= len(failures)
        control_slots -= len(guarded)

    missing_callers = 0

    def relation_rows():
        nonlocal missing_callers
        for r in report["findings"]:
            if r["status"] != "relation":
                continue
            citation = _caller_bound(root, report, r) if extended else ""
            if extended and r.get("measurement") == "spacing" and not citation:
                missing_callers += 1
                continue
            yield r, citation

    relations = [
        {
            "component": r["path"] + "::" + r["name"],
            "line": r["line"],
            "status": "defect",
            "behavior": r["expression"]
            + (
                " | caller expectation: "
                if r.get("relation_kind") == "caller"
                else " | inferred contract: " if extended and r.get("relation_kind") == "contract"
                else " | reversible conversion constraint: "
            )
            + r["expected"]
            + " | observed: "
            + r["observed"]
            + citation,
        }
        for r, citation in relation_rows()
    ]
    coverage = dict(report["review_input"]["gap_counts"])
    if missing_callers:
        coverage["unconfirmed_caller"] = missing_callers
    if len(options) > len(selected):
        coverage["observations_outside_packet"] = len(options) - len(selected)
    if len(leads) > 4:
        coverage["static_leads_outside_packet"] = len(leads) - 4
    topics = []
    sources = {}
    affected = {o["component"] for o in defects}
    affected_names = {c.rsplit("::", 1)[-1] for c in affected}
    targets = [o["component"] for o in defects + relations] + [c["component"] for c in leads[:4]]
    for component in dict.fromkeys(targets):
        path, name = component.split("::", 1)
        if path not in sources:
            sources[path] = source_nodes(root, report["sha"], path)
        lines, nodes = sources[path]
        node = next((n for n in nodes if n.name == name), None)
        if node is None:
            continue
        calls = {v.id for v in ast.walk(node) if isinstance(v, ast.Name)}
        if calls & (affected_names - {name}) and component in affected:
            continue
        samples = {}
        for r in report["findings"]:
            if r["path"] == path and r["status"] == "sample" and r["name"] == name:
                samples[r["expression"]] = r["observed"]
        # One sample per input shape from each independent replay is enough. The
        # full observed value stays separate from its eventual semantic judgment.
        cases = [(e, v) for e, v in representative_cases(samples, compact_body(node, lines)) if sample_priority(e)]
        # Prefer independent positive controls over soliciting a second opinion on
        # every sampled input. Explore functions that still lack a concrete control.
        if any(o["component"] == component for o in selected if o["status"] == "guarded"
               and not o.get("switch_check") and not o.get("generator_check")):
            cases = []
        else:
            cases = boundary_witnesses(cases)
        if len(samples) > len(cases):
            coverage["boundary_samples_outside_packet"] = (
                coverage.get("boundary_samples_outside_packet", 0) + len(samples) - len(cases)
            )
        topics.append(
            {
                "component": component,
                "line": node.lineno,
                "contract": (ast.get_docstring(node) or "")[:450],
                "code": compact_body(node, lines)[:800],
                "samples": cases[:16],
            }
        )
    policy = {}
    if extended:
        # Bind the instructions and both ends of every intervention to the
        # selected ballot. Dropped evidence cannot suppress a finding.
        shown = {
            ballot_sources[id(option)]: f"P{i}"
            for i, option in enumerate(selected, 1) if id(option) in ballot_sources
        }
        links = [
            dict(proof, symptom=shown[child], cause=shown[parent])
            for child, parent, proof in report.get("interventions", ())
            if child in shown and parent in shown
        ]
        policy = {"vote_format": "independent-v1", "interventions": sorted(links, key=lambda link: link["symptom"])}
        if any(r.get("contract_probe") and r["status"] == "relation" for r in report["findings"]):
            policy["inferred_contracts"] = True
    return {
        **policy,
        "mode": "blind",
        "ballot_version": version,
        "sha": report["sha"],
        "options": selected,
        "topics": topics,
        "relations": relations,
        "clues": leads[:4],
        "coverage": coverage,
        "selected": report["selected"],
    }


def packet_id(packet):
    return hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def sample_priority(expression):
    """Keep small, interpretable calls instead of many numeric perturbations of the same example."""
    if "(nodes=" in expression:
        return True
    try:
        call = ast.parse(expression, mode="eval").body
        if not isinstance(call, ast.Call):
            return False
        args = [ast.literal_eval(a) for a in call.args]
    except (ValueError, SyntaxError):
        return False
    # Use positive-domain integer probes and compact containers. A negative sentinel
    # or an empty identifier often has no documented contract.
    return all(not (isinstance(a, (int, float)) and a < 0) and not (isinstance(a, str) and not a) for a in args)


def boundary_witnesses(cases):
    """Prefer one small input per perturbed argument and neutral boundary."""
    if not cases:
        return []
    try:
        parsed = [ast.parse(expr, mode="eval").body for expr, _ in cases]
        args = [list(map(ast.literal_eval, call.args)) for call in parsed]
    except (AttributeError, SyntaxError, ValueError, TypeError):
        return cases[:8]
    seed = args[0]
    selected = {}
    for pair, arguments in zip(cases[1:], args[1:], strict=True):
        changed = [(i, x) for i, x in enumerate(arguments) if i < len(seed) and x != seed[i]]
        if len(changed) != 1 or len(arguments) != len(seed):
            continue
        i, value = changed[0]
        if isinstance(value, (list, tuple)) and len(value) <= 1:
            category = ("length", len(value))
        elif type(value) in (int, float) and value in (0, 1):
            category = ("scalar", value)
        elif type(value) is str and value and value == value.lower():
            category = ("lowercase",)
        else:
            continue
        selected.setdefault((i, category), pair)
    return list(selected.values())[:6] or cases[:2]


def ballots(packet):
    rows = {}
    for i, entry in enumerate(packet["options"]):
        rows[f"P{i + 1}"] = {k: entry[k] for k in ("component", "line", "behavior", "status")}
    for i, entry in enumerate(packet["relations"]):
        rows[f"R{i + 1}"] = entry
    # Last-resort P rows do not renumber independent W votes.
    deferred = sum(any(o.get(k) is True for k in ("rstrip_check", "boolean_check", "switch_check", "generator_check"))
                   for o in packet["options"])
    for t in packet["topics"]:
        for expression, observed in t["samples"]:
            key = f"W{len(rows) + 1 - deferred}"
            rows[key] = {
                "component": t["component"],
                "line": t["line"],
                "status": "guarded",
                "behavior": f"{expression} -> {observed} (replayed and judged correct)",
            }
    return rows


def contract_prompt(packet):
    v5 = packet.get("ballot_version") in (5, 6)
    rows = ballots(packet)
    comparisons = {
        f"P{i}": option["comparison"]
        for i, option in enumerate(packet["options"], 1)
        if packet.get("ballot_version") == 6 and option.get("comparison")
    }
    if v5:
        # One self-contained, neutral decision contract: a schema-valid empty
        # sample answer, guidance only for the row types actually present, and
        # equal endorsement and dispute/abstain paths. No planted votes.
        lines = [
            "Review the independent repeated checks below. Return one JSON object, no tools or prose.",
            'Shape: {"packet":"' + packet_id(packet) + '","accept":[],"omit":[],"gaps":[]}.',
        ]
        guides = {
            "P": "P rows are public assertions or documented contracts replayed twice at the cited source "
            "location. Compare the printed expected and observed values. Endorse every supported P row "
            'with accept:["PUBLIC"], or with individual literal P IDs. If you cannot support a P row, '
            "leave it out of accept, name its ID in omit and state the reason in gaps.",
            "R": "R rows are paired-API relations. Decide whether the demonstrated loss of a representable "
            "value, in the documented use of the API, is a defect. Endorse an R by adding its ID to "
            "accept; dispute or abstain by leaving it out and stating the reason in gaps.",
            "W": "W rows are executed expressions with their observed output. Add a W ID to accept when the "
            "reported output is correct under the printed contract; otherwise leave it out and state the "
            "reason in gaps.",
        }
        if packet.get("vote_format") == "independent-v1":
            lines[0] = "Judge each repeated observation separately. Return one JSON object, no tools or prose."
            if packet.get("inferred_contracts"):
                guides["R"] = (
                    "R rows are separately inferred contracts. Judge each ID against its signature, documentation "
                    "or demonstrated caller requirement. Accept only supported violations by explicit R ID. "
                    "PUBLIC never includes R. Explain ambiguity in gaps."
                )
            if any(o.get("table_replay") for o in packet["options"]):
                lines.append("Literal table rows replay the direct equality from test data. Pytest collection failed.")
            if packet.get("preserve_behavior_from"):
                lines.append(
                    "Under the requested preservation contract, reference calls must keep their result. "
                    "A normal return changing to an exception also violates this contract. "
                    "This checks compatibility only, not intent or root cause."
                )
            pytest_help = (
                "For pytest, compare exact returned and expected literals when shown. "
                "For assertion transcripts, 'assertion passed' means the expected assertion held. "
                if comparisons else "For pytest, expected is the assertion itself. 'assertion passed' means it held. "
            )
            if any(o.get("singleton_example") for o in packet["options"]):
                pytest_help += (
                    "For a one-element sequence, use the exact input and return type in the executable "
                    "example. An element and a container holding it are different results. "
                    "Do not infer exceptions for a different container type. "
                )
            if any(o.get("factory_example") for o in packet["options"]):
                pytest_help += (
                    "For a factory doctest, the expression is an equality required to be True. "
                    "Compare the actual strings and judge the effect of changing one returned field. "
                )
            if any(o.get("string_example") for o in packet["options"]):
                pytest_help += (
                    "For an exact string doctest, judge whether the displayed return matches the required "
                    "literal for that call, including punctuation and whitespace. The implementation alone "
                    "cannot establish that the documented expectation is wrong. "
                )
            if any(o.get("unittest_failure") for o in packet["options"]):
                pytest_help += (
                    "The cited unittest assertion is the executable contract for that input. "
                    "Judge agreement or mismatch against its required value. The implementation "
                    "explains the return and cannot override the assertion. "
                )
            guides["P"] = (
                "P rows are twice-replayed checks. A vote endorses the row's CLASSIFICATION. "
                "For defect, accept if the evidence demonstrates a contract violation, including a wrong output. "
                "For guarded, accept if the evidence demonstrates agreement. When evidence contradicts the label "
                "or is inconclusive, abstain and explain the ID in gaps. Judge each row independently of its cause. "
                f"{pytest_help}"
                "For documented examples, compare expected and observed values. "
                "Use literal P IDs in accept, or PUBLIC for all P rows except those in omit."
            )
            lines.append(
                "accept and omit are lists of exact printed IDs. Leave uncertain IDs out of accept. "
                "Use omit only for P exceptions to PUBLIC. Never put PUBLIC in omit. "
                "Explain disputed or uncertain rows in gaps. Do not infer extra findings."
            )
        for kind, present in (
            ("P", any(k.startswith("P") for k in rows)),
            ("R", bool(packet["relations"])),
            ("W", any(k.startswith("W") for k in rows)),
        ):
            if present:
                lines.append(guides[kind])
        if packet.get("vote_format") != "independent-v1":
            lines.append(
                "Use IDs exactly as printed. Put residual uncertainty in gaps as short strings. "
                "Additional findings, if any, go in extra with component, line, status and behavior."
            )
    else:
        # Supply the observed mismatch as well as its triggering expression.
        lines = [
            "Review the independent repeated checks. Return one JSON object, no tools or prose.",
            'Shape: {"packet":"' + packet_id(packet) + '","accept":["PUBLIC"],"gaps":[]}.',
            "PUBLIC endorses all P checks. Exclude any unsupported P via omit. "
            "Also add each R or W ID you endorse to accept. W means the reported output is correct. "
            "R means the demonstrated loss of a representable value is a defect. "
            "For an unendorsed R state its reason in gaps. Use IDs exactly as printed. "
            "Additional findings, if any, go in extra with component, line, status and behavior.",
        ]
        if all(k.startswith("P") for k in rows):
            lines[-1] = (
                "Each P is a public assertion or documented contract replayed twice. The expected and observed "
                "results determine its status. Endorse the transcript with PUBLIC, omitting any unsupported P IDs in omit. "
                "There are no additional boundary decisions. Answer directly."
            )
    transcript = packet.get("ballot_version") in (3, 4, 6)
    if not v5 and transcript and packet["relations"]:
        lines.append(
            "For each paired API, consider the practical effect on its documented use. "
            "Distinguish an observed collision, an inferred requirement and an explicit guarantee in your judgment."
        )
    for k, r in rows.items():
        evidence = " ".join(r["behavior"].split())
        if k in comparisons:
            # The direct call and both literals are independently bounded. Do
            # not collapse whitespace or abbreviate them a second time.
            evidence = f"{r['status']} {comparisons[k]}"
        elif k.startswith("P"):
            case, _, observation = evidence.partition(" | observed ")
            case, _, expected = case.partition(" | expected ")
            # Keep comparisons compact, without dumping assertion-debug traces.
            observed = observation.split("\n")[0][:84]
            evidence = f"{r['status']} {case[:135]} -> {observed}"
            if (v5 or transcript) and expected:
                evidence += " (expected " + expected.split("\n")[0][:84] + ")"
        elif k.startswith("W"):
            evidence = evidence.removesuffix(" (replayed and judged correct)")
        if v5:
            lines.append(f"{k} {r['component']} line {r['line']}: {evidence}")
        else:
            lines.append(f"{k} {r['component'].split('::')[-1]}: {evidence}")
    related = {r["component"] for r in packet["relations"]} if (transcript or v5) else set()
    for t in packet["topics"]:
        if t["samples"] or t["component"] in related:
            doc = t["contract"]
            if transcript or v5:
                # Include example setup and formulas that define argument conventions.
                doc = " ".join(doc.split())[:380]
            else:
                doc = doc.split("\n\n")[0][:185]
            if v5:
                lines.append(t["component"] + " line " + str(t["line"]) + " contract: " + doc)
            else:
                lines.append(t["component"].split("::")[-1] + " contract: " + doc)
    if packet.get("ballot_version") in (4, 5, 6):
        # The plan agent has no filesystem tools on this route. Supply the cited
        # implementation alongside the executed relation and boundary evidence.
        for t in packet["topics"]:
            if t["samples"] or t["component"] in related:
                lines.append(t["component"] + " implementation at this commit:\n" + t["code"])
        lines.append(
            "All permitted measurements are above. Submit the completed verdict now. "
            "Accept only supported literal IDs; put residual uncertainty in gaps. "
            + (
                "Independent filesystem access is unavailable in this review."
                if v5
                else "Evaluate a demonstrated functional loss in the stated use of each API, including name conversion. "
                "Independent filesystem access is unavailable in this review."
            )
        )
    return "\n".join(lines)


def ballot_prompt(packet):
    if packet.get("ballot_version") in (2, 3, 4, 5, 6):
        return contract_prompt(packet)
    rows = ballots(packet)
    lines = [
        "One functional review. A single namespace binds each ID to its printed claim. No tools.",
        'Return JSON only: {"packet":"' + packet_id(packet) + '","accept":["PUBLIC","R1","W..."],"gaps":[]}.',
        "PUBLIC endorses the twice-replayed test and doc assertions below; optionally omit individual P IDs in omit. "
        "For R, accept a real counterexample. For W, select every displayed correct result from the API contract; "
        "skip incorrect or uncertain results. A function can both pass and fail on different inputs. "
        "Copy literal IDs. Do not generate indexes or explanations. Gaps are strings.",
        "Public assertions (D=mismatch, G=passed):",
    ]
    for k, r in rows.items():
        if not k.startswith("P"):
            continue
        name = r["component"].split("::")[-1]
        short = " ".join(r["behavior"].split()).split(" | ")[0][:110]
        lines.append(f"{k} {r['status'][0].upper()} {name}: {short}")
    for k, r in rows.items():
        if k.startswith("R"):
            lines.append(f"{k} {r['behavior']}")
    # The full packet retains full source and observed values for replay. Present
    # only the semantic decision the reviewer needs to make on each sample.
    graphs = {}

    def graph_alias(match):
        return graphs.setdefault(match[0], "g" + str(len(graphs) + 1))

    for t in packet["topics"]:
        witnesses = [(k, r) for k, r in rows.items() if k.startswith("W") and r["component"] == t["component"]]
        if not witnesses:
            continue
        name = t["component"].split("::")[-1]
        lines.append(name + ": " + " ".join(t["contract"].split("\n\n")[0].split())[:160])
        for k, r in witnesses:
            claim = r["behavior"].removesuffix(" (replayed and judged correct)").removeprefix(name)
            claim = re.sub(r"\b\w+\(nodes=\d+,edges=\[[^\]]*\](?:,\{[^}]*\})?\)", graph_alias, claim)
            lines.append(f"{k} {claim}")
    if graphs:
        lines.extend(f"{v}={k}" for k, v in graphs.items())
    return "\n".join(lines)


PROVENANCE_REPLAYED = "replayed"
PROVENANCE_SOURCE_ONLY = "source_inspected_only"


def _with_provenance(item, provenance):
    return {**item, "provenance": provenance}


def extra_findings(packet, extra, by_name):
    if not isinstance(extra, list):
        raise ValueError("Invalid extra findings")
    findings = []
    for item in extra:
        if isinstance(item, list):
            i, kind, behavior = item
            if isinstance(i, str) and by_name.get(i):
                topic = by_name[i]
                if kind not in ("D", "G") or not isinstance(behavior, str) or not behavior.strip():
                    raise ValueError("Invalid topic verdict")
                findings.append(
                    {
                        "component": topic["component"],
                        "line": topic["line"],
                        "status": "defect" if kind == "D" else "guarded",
                        "behavior": behavior,
                        "provenance": PROVENANCE_SOURCE_ONLY,
                    }
                )
                continue
            if isinstance(i, str):
                i = next((idx for idx, clue in enumerate(packet["clues"]) if clue["component"] == i), -1)
            if type(i) is not int or not 0 <= i < len(packet["clues"]) or kind not in ("D", "G"):
                raise ValueError("Unknown source clue")
            clue = packet["clues"][i]
            item = {
                "component": clue["component"],
                "line": clue["line"],
                "status": "defect" if kind == "D" else "guarded",
                "behavior": behavior,
            }
        if (
            not isinstance(item, dict)
            or item.get("status") not in ("defect", "guarded")
            or type(item.get("line")) is not int
            or item["line"] < 1
            or not isinstance(item.get("component"), str)
            or "::" not in item["component"]
            or not isinstance(item.get("behavior"), str)
            or not item["behavior"].strip()
        ):
            raise ValueError("Invalid new finding")
        findings.append(
            {
                "component": item["component"],
                "line": item["line"],
                "status": item["status"],
                "behavior": item["behavior"],
                "provenance": PROVENANCE_SOURCE_ONLY,
            }
        )
    return findings


def _votes(packet, rows, data):
    """A bad exception can invalidate group consent, never an unrelated explicit vote."""
    accepts, omitted, gaps = data.get("accept"), data.get("omit", []), data.get("gaps", [])
    if not isinstance(accepts, list):
        raise ValueError("Expected an array of accepted IDs")
    public = [k for k in rows if k.startswith("P")]
    if packet.get("ballot_version") != 6:
        if not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in (accepts, omitted, gaps)):
            raise ValueError("Expected literal ballot IDs and string gaps")
        if any(k not in public for k in omitted):
            raise ValueError("Unknown public omission")
    if not isinstance(omitted, list):
        raise ValueError("Expected an array of omitted IDs")
    if not isinstance(gaps, list):
        gaps = ["Invalid gaps array"]
    unresolved = [g if isinstance(g, str) else "Invalid gap" for g in gaps]
    exclude = set()
    bulk = "PUBLIC" in accepts
    for key in omitted:
        if not isinstance(key, str) or key not in rows:
            unresolved.append(f"Unknown omission: {key!r}")
            if bulk:
                unresolved.append("PUBLIC withheld: ambiguous omission")
                bulk = False
        else:
            exclude.add(key)
            if key not in public:
                unresolved.append(f"Non-public omission: {key}")
    selected = dict.fromkeys(k for k in public if bulk and k not in exclude)
    for key in accepts:
        if key == "PUBLIC":
            continue
        if not isinstance(key, str) or key not in rows:
            unresolved.append(f"Unknown ballot ID: {key}")
        elif key in exclude:
            if packet.get("ballot_version") == 6:
                unresolved.append(f"Conflicting vote: {key}")
        else:
            selected[key] = None
    return selected, unresolved


def _separate_symptoms(packet, accepted, gaps):
    """Move an observation only if its independently supported cause was also accepted."""
    links = {}
    for link in packet.get("interventions", ()):
        links.setdefault(link["symptom"], []).append(link)
    secondary = []
    for key, candidates in links.items():
        if key not in accepted:
            continue
        if len(candidates) != 1:
            gaps.append(f"{key}: ambiguous intervention")
            continue
        link, = candidates
        cause = link["cause"]
        if (
            cause not in accepted or cause in links or link.get("replays") != 2
            or accepted[key]["status"] != "defect" or accepted[cause]["status"] != "defect"
            or accepted[key]["component"] == accepted[cause]["component"]
        ):
            gaps.append(f"{key}: unresolved cause {cause}")
            continue
        accepted[cause]["causal_role"] = "root_candidate"
        secondary.append({**accepted.pop(key), "evidence": link, "cause_component": accepted[cause]["component"]})
    return secondary


def expand_ballot(packet, data):
    rows = ballots(packet)
    keys, unresolved = _votes(packet, rows, data)
    accepted = {k: _with_provenance(rows[k], PROVENANCE_REPLAYED) for k in keys}
    secondary = []
    if packet.get("vote_format") == "independent-v1":
        for entry in accepted.values():
            if entry["status"] == "defect":
                entry["causal_role"] = "unresolved"
        secondary = _separate_symptoms(packet, accepted, unresolved)
    findings, unverified_extra = [], []
    for entry in accepted.values():
        if entry not in findings:
            findings.append(entry)
    if data.get("extra"):
        by_name = {t["component"]: t for t in packet.get("topics", [])}
        for t in packet.get("topics", []):
            name = t["component"].split("::", 1)[1]
            by_name[name] = t if name not in by_name else None
        extra = data["extra"]
        if packet.get("ballot_version") not in (3, 4, 5, 6):
            unverified_extra.extend(extra_findings(packet, extra, by_name))
        elif not isinstance(extra, list):
            unresolved.append("Invalid extra findings array")
        else:
            for index, item in enumerate(extra):
                # A unique packet topic already binds a function to its source line.
                if isinstance(item, dict) and isinstance(item.get("component"), str):
                    topic = by_name.get(item["component"])
                    if topic:
                        item = {"line": topic["line"], **item, "component": topic["component"]}
                try:
                    unverified_extra.extend(extra_findings(packet, [item], by_name))
                except (ValueError, TypeError):
                    unresolved.append(f"Unbound extra finding {index + 1}: " + json.dumps(item, ensure_ascii=False))
    result = {"findings": findings, "unverified_extra": unverified_extra, "gaps": unresolved}
    if secondary:
        result["secondary_symptoms"] = secondary
    return result


def prompt(packet):
    if packet.get("ballot_version") in (1, 2, 3, 4, 5, 6):
        return ballot_prompt(packet)
    if packet["mode"] == "named":
        instruction = (
            "Evaluate each public case using the supplied numbered implementations. "
            'Return just JSON {"votes":[["D",line],["G",line],...]} in case order. '
            "D=expected behavior fails, G=holds, ?=unknown. Cite a line in that function. "
            "Evaluate each expression briefly and emit the votes."
        )
    elif "relations" in packet:
        instruction = (
            'Reply JSON {"keep":"all","relations":[],"working":{"symbol":[indexes]},"extra":[],"gaps":[]}. '
            "Keep the verified public assertions; omit any unsupported index. Relations are twice-replayed paired-API counterexamples: "
            "select indices that demonstrate a real loss of distinct representable inputs. "
            "For working select the sample indices whose observed result is correct, including trivial boundary cases. "
            'Only for remaining source clues add ["symbol","D","input, expected vs actual"] when the contract fails. '
            "You can add a concrete G if a working branch is missing from the samples. "
            "No reasoning text or redundant diagnoses. Answer directly."
        )
    elif "topics" in packet:
        instruction = (
            'Return JSON {"keep":"all","working":{"symbol":[sample indexes]},"extra":[["symbol","D or G","concrete input, expected and actual"]],"gaps":[]}. '
            'Use keep="all" to endorse the twice-replayed public assertions (omit individual indexes if needed). '
            "For EVERY affected function independently determine all working boundary behaviors from the contract and code. "
            "Topic samples show real inputs and observed outputs, without an oracle. Select every distinct correct class in working, "
            "using its exact symbol and zero-based sample indexes. A defect on one input never invalidates a different working input. "
            "For any working class absent from samples, add a G with a concrete example. Include correct sub-results or projections "
            "when only part of a collection is broken. Check branches, empty and singleton inputs, fixed points, optional arguments "
            "and inverse transformations. In paired converters test whether distinct identifiers collide when delimiters repeat. "
            "For static defects use D and distinguish expected vs actual. Leave unsupported claims as gaps. "
            "Use exact symbols. Keep the answer compact."
        )
    else:
        instruction = (
            "The options have already been executed twice. Accept the reproduced observations with "
            'keep="all", optionally excluding individual indexes in omit. A list of kept indexes is also valid. '
            "For additional defects cite a clue by its exact component string. Skip ambiguous clues. "
            "Respond concisely. No explanation is needed for observations you keep. "
            'Reply JSON: {"keep":"all","omit":[],"extra":[["path.py::function","D","input: expected vs actual"]],'
            '"gaps":["unverified area"]}. A full finding object in extra may identify another location.'
        )
    evidence = packet
    if packet["mode"] == "blind":
        evidence = {**packet, "options": [{"index": i, **item} for i, item in enumerate(packet["options"])]}
    if "topics" in packet:
        evidence = {k: v for k, v in evidence.items() if k not in ("selected", "clues", "topics")}
        symbols = [t["component"].split("::", 1)[1] for t in packet["topics"]]
        evidence["topics"] = [
            {
                "symbol": t["component"]
                if symbols.count(t["component"].split("::", 1)[1]) > 1
                else t["component"].split("::", 1)[1],
                "contract": t["contract"],
                "code": t["code"],
                "samples": {str(i): expr + " -> " + value for i, (expr, value) in enumerate(t["samples"])},
            }
            for t in packet["topics"]
        ]
    if "relations" in packet:
        graphs = {}

        def compact(match):
            graph = match[0]
            if graph not in graphs:
                graphs[graph] = f"g{len(graphs)}"
            return graphs[graph]

        evidence["options"] = [
            [i, o["component"].rsplit("::", 1)[1], o["status"], o["behavior"].split("\\n +")[0][:240]]
            for i, o in enumerate(packet["options"])
        ]
        evidence["relations"] = [
            [i, r["component"].rsplit("::", 1)[1], r["behavior"]] for i, r in enumerate(packet["relations"])
        ]
        for t in evidence["topics"]:
            t["contract"] = t["contract"].split("\n\n")[0][:180]
            verified_symbols = {
                o["component"].rsplit("::", 1)[-1] for o in packet["options"] if o["status"] == "defect"
            }
            t["source_clue"] = t["symbol"] not in verified_symbols
            for idx, observation in t["samples"].items():
                observation = observation.removeprefix(t["symbol"])
                t["samples"][idx] = re.sub(r"\b\w+\(nodes=\d+,edges=\[[^\]]*\](?:,\{[^}]*\})?\)", compact, observation)
        if graphs:
            evidence["graphs"] = {v: k for k, v in graphs.items()}
    return (
        "Single-turn code review. All evidence is supplied below. Answer directly from the packet without tool calls. "
        + f'Include "packet":"{packet_id(packet)}" in the response object. '
        + instruction
        + "\n"
        + json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
    )


def journal_reply(packet, workflow, task_id):
    run = workflow["run"]
    if run["base_sha"] != packet["sha"] or run["plan"]["mode"] != "review":
        raise ValueError("Run does not review this commit")
    tasks = [t for t in run["plan"]["tasks"] if t["id"] == task_id]
    expected = prompt(packet)
    if len(tasks) != 1 or tasks[0]["prompt"] != expected:
        raise ValueError("Run does not contain this review packet")
    attempt = run["completed"][task_id]["attempts"][-1]
    if attempt["status"] != "answered" or not attempt.get("reply_id") or not attempt["prompt"].endswith(expected):
        raise ValueError("No completed answer for this packet")
    return attempt["text"]


def expand(packet, reply, *, from_journal=False):
    data = decode_review_json(reply)
    if ("packet" in data or not from_journal) and data.get("packet") != packet_id(packet):
        raise ValueError("Reply belongs to a different review packet")
    if packet.get("ballot_version") in (1, 2, 3, 4, 5, 6):
        return expand_ballot(packet, data)
    if packet["mode"] == "named":
        votes = data["votes"]
        if not isinstance(votes, list) or len(votes) != len(packet["cases"]):
            raise ValueError("Expected one vote per case")
        result = {}
        for (key, component, _), (kind, line) in zip(packet["cases"], votes, strict=True):
            if kind == "?":
                continue
            body = packet["bodies"][component]
            if kind not in ("D", "G") or type(line) is not int or not body["first"] <= line <= body["last"]:
                raise ValueError("Invalid named vote")
            result[key] = {"status": "defect" if kind == "D" else "guarded", "line": line}
        return result
    kept, extra, gaps = (data[k] for k in ("keep", "extra", "gaps"))
    if kept == "all":
        omitted = data.get("omit", [])
        if not isinstance(omitted, list) or any(
            type(i) is not int or not 0 <= i < len(packet["options"]) for i in omitted
        ):
            raise ValueError("Invalid evidence omission")
        kept = [i for i in range(len(packet["options"])) if i not in omitted]
    elif data.get("omit"):
        raise ValueError("Use either a keep list or all with omissions")
    if not all(isinstance(v, list) for v in (kept, extra, gaps)):
        raise ValueError("Invalid blind review arrays")
    # Some hosts encode a gap as a proposed vote. Preserve it as unresolved text.
    gaps = [
        "Unresolved: " + json.dumps(g, ensure_ascii=False)
        if isinstance(g, list) and len(g) == 3 and all(isinstance(part, str) for part in g)
        else g
        for g in gaps
    ]
    if not all(isinstance(g, str) for g in gaps):
        raise ValueError("Invalid blind review arrays")
    findings = []
    for i in kept:
        if type(i) is not int or not 0 <= i < len(packet["options"]):
            raise ValueError("Unknown evidence index")
        item = {k: packet["options"][i][k] for k in ("component", "line", "status", "behavior")}
        item["provenance"] = PROVENANCE_REPLAYED
        if item not in findings:
            findings.append(item)
    relations = data.get("relations", [])
    if not isinstance(relations, list) or any(
        type(i) is not int or not 0 <= i < len(packet.get("relations", [])) for i in relations
    ):
        raise ValueError("Unknown conversion relation")
    findings.extend(_with_provenance(packet["relations"][i], PROVENANCE_REPLAYED) for i in dict.fromkeys(relations))
    topics = packet.get("topics", [])
    by_name = {}
    for topic in topics:
        by_name[topic["component"]] = topic
        symbol = topic["component"].split("::", 1)[1]
        by_name[symbol] = topic if symbol not in by_name else None
    working = data.get("working", {})
    if not isinstance(working, dict):
        raise ValueError("Invalid boundary review")
    for symbol, indexes in working.items():
        topic = by_name.get(symbol)
        if topic and indexes == "all":
            indexes = list(range(len(topic["samples"])))
        if not topic or not isinstance(indexes, list):
            raise ValueError("Invalid boundary review")
        for i in dict.fromkeys(indexes):
            if type(i) is not int or not 0 <= i < len(topic["samples"]):
                raise ValueError("Unknown boundary sample")
            expression, observed = topic["samples"][i]
            findings.append(
                {
                    "component": topic["component"],
                    "line": topic["line"],
                    "status": "guarded",
                    "behavior": f"{expression} -> {observed} (replayed and judged correct)",
                    "provenance": PROVENANCE_REPLAYED,
                }
            )
    unverified_extra = extra_findings(packet, extra, by_name)
    return {"findings": findings, "unverified_extra": unverified_extra, "gaps": gaps}


def ballot_version(args):
    version = getattr(args, "ballot_version", None)
    if version is None:
        return DEFAULT_BALLOT_VERSION
    if version not in GENERATION_VERSIONS:
        raise ValueError(f"Unsupported ballot generation: {version}")
    return version


def blind_envelope(root, args):
    report = discovery.discover(args)
    packet = blind(root, report, ballot_version(args))
    if getattr(args, "preserve_behavior_from", None):
        packet["preserve_behavior_from"] = args.preserve_behavior_from
    # Replay timings and rejected observations are execution diagnostics. Bind
    # the ballot to included claims and the explicitly uncovered source scope.
    diagnostics = packet["coverage"]
    if packet["options"]:
        represented = {o["component"].split("::")[0] for o in packet["options"] + packet["relations"]}
        packet["coverage"] = {
            "modules_without_public_claims": sorted(set(packet["selected"]) - represented),
            "budget_exhausted": diagnostics.get("budget_exhausted", 0),
        }
    return {"packet": packet, "prompt": prompt(packet), "probe_diagnostics": diagnostics}


def sealed_envelope(root, args):
    sha, _, _ = _snapshot(root, args.ref)
    spec = {"sha": sha, "budget": args.budget, "timeout": args.timeout, "ballot_version": ballot_version(args)}
    if getattr(args, "preserve_behavior_from", None):
        spec["preserve_behavior_from"] = args.preserve_behavior_from
    path = args.seal
    if not path.exists():
        args.ref = sha
        envelope = blind_envelope(root, args)
        data = {"spec": spec, "envelope": envelope, "sha256": discovery._hash([spec, envelope])}
        if args.expect_id and args.expect_id != packet_id(envelope["packet"]):
            raise ValueError("Cold review packet does not match the expected ID")
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as temp:
            try:
                json.dump(data, temp, allow_nan=False)
                temp.flush()
                os.fsync(temp.fileno())
                try:
                    os.link(temp.name, path)
                except FileExistsError:
                    pass  # Another caller published a complete seal first.
            finally:
                Path(temp.name).unlink(missing_ok=True)
    saved = json.loads(path.read_bytes())
    envelope = saved["envelope"]
    if (
        saved["spec"] != spec
        or saved["sha256"] != discovery._hash([spec, envelope])
        or envelope["packet"]["sha"] != sha
        or envelope["prompt"] != prompt(envelope["packet"])
    ):
        raise ValueError("Review seal does not match the commit, settings or stored payload")
    return envelope


def packet_command(args):
    root = repo_root(args.repo)
    try:
        if getattr(args, "preserve_behavior_from", None) is not None:
            if args.cases or ballot_version(args) != 6:
                raise ValueError("Behavior preservation requires blind ballot version 6")
            args.preserve_behavior_from, args.reference_entries, _ = _snapshot(
                root, args.preserve_behavior_from, sizes=False
            )
        if args.cases:
            if args.seal:
                raise ValueError("Sealing is supported only for blind packets")
            packet = named(root, args.ref, json.loads(args.cases.read_text()))
            envelope = {"packet": packet, "prompt": prompt(packet)}
        elif args.seal:
            envelope = sealed_envelope(root, args)
        else:
            envelope = blind_envelope(root, args)
        if args.expect_id and packet_id(envelope["packet"]) != args.expect_id:
            raise ValueError("Review packet does not match the expected ID")
        json_emit(envelope, pretty=args.pretty)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise LcbError(str(exc), EXIT_CLI_ERROR, code="invalid_review_packet") from exc
    return 0


def expand_command(args):
    try:
        envelope = json.loads(args.packet.read_text())
        packet = envelope["packet"]
        if args.run_result:
            reply = journal_reply(packet, json.loads(args.run_result.read_text()), args.task)
        else:
            reply = args.reply.read_text()
        result = expand(packet, reply, from_journal=bool(args.run_result))
        # Recorded mechanical limits travel next to the ballot verdict so an empty
        # gaps list cannot be read as complete inspection. They are copied, never
        # invented: legacy and named inputs without these fields keep the original
        # {sha, text} shape, and a grounded defect still needs the owner contract.
        emitted = {"sha": packet["sha"], "text": json.dumps(result, ensure_ascii=False)}
        if "coverage" in packet:
            emitted["coverage"] = packet["coverage"]
        if "probe_diagnostics" in envelope:
            emitted["probe_diagnostics"] = envelope["probe_diagnostics"]
        json_emit(emitted, pretty=args.pretty)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise LcbError(str(exc), EXIT_CLI_ERROR, code="invalid_packet_reply") from exc
    return 0


def register(actions):
    cmd = actions.add_parser("packet", help="Prepare a single-turn functional review at a commit")
    cmd.add_argument("--ref", required=True)
    cmd.add_argument("--seal", type=Path, help="Publish or reuse an immutable blind packet for this SHA and budget")
    cmd.add_argument("--preserve-behavior-from", metavar="REF",
                     help="v6 only: require selected changed functions to preserve results at a trusted Git revision")
    cmd.add_argument("--expect-id", help="Fail if the generated or sealed packet differs from this packet ID")
    cmd.add_argument("--cases", type=Path, help="Public named case briefs; omit for blind discovery")
    cmd.add_argument("--budget", type=int, default=16)
    cmd.add_argument("--timeout", type=float, default=15)
    cmd.add_argument(
        "--ballot-version",
        type=int,
        default=DEFAULT_BALLOT_VERSION,
        choices=GENERATION_VERSIONS,
        help="Ballot generation of the public review packet (default: 5, the released selection)",
    )
    cmd.set_defaults(func=packet_command, scope="public-api", cache_dir=None, paired_tests=True)
    cmd = actions.add_parser("expand", help="Resolve review votes against the packet used for the model turn")
    cmd.add_argument("--packet", type=Path, required=True)
    replies = cmd.add_mutually_exclusive_group(required=True)
    replies.add_argument("--reply", type=Path)
    replies.add_argument(
        "--run-result", type=Path, help="Trusted coordinator result with the submitted prompt and reply"
    )
    cmd.add_argument("--task", default="audit", help="Completed review task in the coordinator result")
    cmd.set_defaults(func=expand_command)
