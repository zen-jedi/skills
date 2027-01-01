"""Find and replay executable Python documentation that exercises more than one package."""

import ast
import hashlib
import json
import math
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import review_preservation
from .findings import _copy_snapshot, _isolated, _namespace_works
from .git_ops import EXIT_CLI_ERROR, LcbError, is_test_path, json_emit, repo_root
from .review_map import _analyse, snapshot_map

LIB = Path(__file__).parent
PROBE = LIB / "example_probe.py"
FIELDS = (
    "status", "reason", "evidence", "documented_examples", "example_leads", "_pytest_setup",
    "public_functions", "example_owners", "assertion_lines", "direct_assertions", "runner_assertions",
    "contract_hints", "package_exports", "callable_export", "script_lines", "saved_assertions", "item_assertions",
    "parameter_assertions", "text_calls", "boolean_assertions", "boolean_defaults", "switch_inputs",
    "generator_assertions",
)

# Cache schema of the static inventory. Generation 2 adds the review ballot
# generation to the cache identity so an extended (v6) run never reuses or
# mutates entries written by the released v5 default, and vice versa.
CACHE_SCHEMA_VERSION = 2


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class Inventory:
    """Cache only static facts. Name resolution depends on the complete tracked path layout."""

    def __init__(self, directory, schema=CACHE_SCHEMA_VERSION, *, contracts=False):
        self.contracts = contracts
        self.directory = directory
        self.layout = None
        self.hits = []
        self.parsed = []
        # The caller-supplied schema separates cache generations: the released
        # v5 review default and the extended v6 review profile never share or
        # rewrite each other's entries, even for an identical repo SHA.
        self.version = _hash(
            [
                CACHE_SCHEMA_VERSION,
                schema,
                self.contracts,
                sys.version,
                *(
                    hashlib.sha256((LIB / name).read_bytes()).hexdigest()
                    for name in ("discovery.py", "review.py", "review_map.py", "review_imports.py", "triage.py", "boundary_probe.py", "contract_probe.py")
                ),
            ]
        )

    def analyse(self, root, path, oid, files, packages, area, *, fixtures=()):
        if self.layout is None:
            self.layout = _hash(sorted(packages.items()))
        if self.directory:
            key = _hash([self.version, self.layout, path, oid, fixtures])
            target = self.directory / (key + ".json")
            try:
                digest, facts, edges = json.loads(target.read_bytes())
                if digest == _hash([key, facts, edges]):
                    area.update(facts)
                    self.hits.append(path)
                    return edges
            except (FileNotFoundError, ValueError, TypeError):
                pass
        self.parsed.append(path)
        edges = _analyse(
            root, path, oid, files, packages, area, discovery=True, fixtures=fixtures, contracts=self.contracts
        )
        if self.directory:
            facts = {k: area[k] for k in FIELDS if k in area}
            data = [_hash([key, facts, edges]), facts, edges]
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False, mode="w") as out:
                try:
                    json.dump(data, out)
                    out.flush()
                    os.replace(out.name, target)
                finally:
                    Path(out.name).unlink(missing_ok=True)
        return edges


def _probe(source, path, timeout, local, test=None, boundary=False, witness=False, *, script_names=(), saved_lines=()):
    result = _isolated(
        source,
        ["/usr/bin/python3", "-s", "-P", "-B", "/reviewer.py"],
        timeout,
        reviewer=PROBE,
        sampler=LIB / "boundary_probe.py" if boundary else None,
        **({"contracts": LIB / "contract_probe.py"} if witness else {}),
        helper=LIB.parents[1] / "profiles/python-public-api/pytest_probe.py" if test else None,
        request={
            "path": path,
            "local": local,
            "boundary": boundary,
            "test": test,
            # The extended (v6) review profile asks the paired-test observer for
            # verified concrete call witnesses; the released v5 default never does.
            "witness": witness,
            "script_names": script_names,
            "saved_lines": saved_lines,
            "timeout": timeout,
            "deadline": time.monotonic() + timeout,
        },
        stream_events=True,
    )
    if "error" in result:
        return {"error": result["error"]}
    output = result["output"]
    if result.get("timed_out"):
        # Every record flushed before the deadline is a finished observation; the
        # interruption itself stays visible as a gap, never as a silent partial result.
        output = dict(output, gaps=[*output["gaps"], {"reason": "timeout"}])
    if not isinstance(output, dict):
        return {"error": "invalid_probe_output"}
    if isinstance(output.get("error"), str):
        return {"error": output["error"], "detail": output.get("detail")}
    rows, gaps = output.get("examples"), output.get("gaps")
    if not isinstance(rows, list) or not isinstance(gaps, list):
        return {"error": "invalid_probe_output"}
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) for k in ("status", "name", "expression", "expected", "observed")
        ):
            return {"error": "invalid_probe_output"}
        if "preservation_sha" in row or ("witness" in row and not isinstance(row["witness"], str)):
            return {"error": "invalid_probe_output"}
        edges = row.get("edges")
        if (
            type(row.get("line")) is not int
            or not isinstance(edges, list)
            or not all(
                isinstance(e, list)
                and len(e) == 4
                and isinstance(e[0], str)
                and isinstance(e[2], str)
                and type(e[1]) is int
                and type(e[3]) is int
                for e in edges
            )
        ):
            return {"error": "invalid_probe_output"}
    if not all(isinstance(g, dict) and isinstance(g.get("reason"), str) for g in gaps):
        return {"error": "invalid_probe_output"}
    return output


def _observe(source, path, timeout, findings, gaps, local, test=None, boundary=False, witness=False, *, script_names=(), saved_lines=()):
    extra = {"script_names": script_names} if script_names else {}
    if saved_lines:
        extra["saved_lines"] = saved_lines
    first = _probe(source, path, timeout, local, test, boundary, witness, **extra)
    if "error" in first:
        gaps.append({"path": path, "reason": first["error"], "detail": first.get("detail")})
        return
    gaps.extend({"path": path, **gap} for gap in first["gaps"])
    if not first["examples"]:
        gaps.append(
            {"path": path, "reason": "no_observed_public_oracle" if local else "no_observed_cross_package_oracle"}
        )
        return
    second = _probe(source, path, timeout, local, test, boundary, witness, **extra)
    if "error" in second:
        gaps.append({"path": path, "reason": "replay_failed", "detail": second["error"]})
        return

    def key(row):
        return (
            row["name"],
            row["line"],
            row.get("test"),
            row["expression"]
            if row["status"] in ("sample", "relation") or row.get("test") or row.get("contract_probe")
            else None,
        )

    repeated = {key(row): row for row in second["examples"]}
    for identity, row in {key(row): row for row in first["examples"]}.items():
        other = repeated.pop(identity, None)
        if (local or row["edges"]) and row["status"] in ("defect", "guarded", "sample", "relation") and other == row:
            findings.append({"path": path, **row})
        else:
            reason = "unstable_observation" if other != row else row["status"]
            gaps.append(
                {"path": path, "line": row["line"], "name": row["name"], "reason": reason, "observed": row["observed"]}
            )
    for name, line, _, _ in repeated:
        gaps.append({"path": path, "line": line, "name": name, "reason": "unstable_observation"})


def _review_input(rows, gaps, leads):
    """Deliver whole replay observations, reserving space for controls on implicated APIs."""
    failed = {(r["path"], r["name"]) for r in rows if r["status"] == "defect" and not r.get("switch_check") and not r.get("generator_check")}
    seen = set()
    selected = []
    for r in sorted(rows, key=lambda r: (
        bool(r.get("generator_check")), bool(r.get("switch_check")), bool(r.get("boolean_check")), bool(r.get("rstrip_check")),
        r["status"] != "defect", (r["path"], r["name"]) not in failed,
    )):
        key = (r["path"], r["name"], r["status"])
        if key in seen:
            continue
        item = {k: r[k] for k in ("path", "name", "line", "status", "expression", "expected", "observed")}
        if any(len(str(value)) > 500 for value in item.values()):
            continue
        seen.add(key)
        selected.append(item)
        if len(selected) == 40:
            break
    return {
        "examples": selected,
        "static_leads_to_verify": leads,
        "omitted_examples": len(rows) - len(selected),
        "gap_counts": dict(Counter(g["reason"] for g in gaps)),
    }


def _unittest_shadowed(areas):
    return any(("/" + a["path"]).endswith(("/unittest.py", "/unittest/__init__.py")) for a in areas)


def _saved_lines(areas):
    fields = ("saved_assertions", "item_assertions", "parameter_assertions", "generator_assertions")
    return {a["path"]: [line for key in fields for line in a.get(key, ())]
            for a in areas if any(a.get(key) for key in fields)}


def _linked_tests(areas, edges, *, with_owners=False, standalone=False,
                  parameter_pairs=None, text_pairs=None, boolean_pairs=None):
    """Index prospective pytest owners once. Only replay can confirm an assertion."""
    assertions = {a["path"]: set(a["assertion_lines"]) for a in areas if a.get("assertion_lines")}
    direct = {a["path"]: set(a["direct_assertions"]) for a in areas if a.get("direct_assertions")}
    scripts = {a["path"]: set(a["script_lines"]) for a in areas if standalone and a.get("script_lines")}
    direct.update(scripts)
    runners = {}
    saved = {}
    parameters = {}
    text = {}
    booleans = {}
    if standalone and not _unittest_shadowed(areas):
        if boolean_pairs is not None:
            booleans = {a["path"]: set(a["boolean_assertions"]) for a in areas if a.get("boolean_assertions")}
        if text_pairs is not None:
            text = {a["path"]: set(a["text_calls"]) for a in areas if a.get("text_calls")}
        if parameter_pairs is not None:
            parameters = {a["path"]: set(a["parameter_assertions"]) for a in areas if a.get("parameter_assertions")}
        saved = {a["path"]: set(a["saved_assertions"]) for a in areas if a.get("saved_assertions")}
        runners = {a["path"]: set(a["runner_assertions"]) for a in areas if a.get("runner_assertions")}
        direct.update(runners)
    public = {
        a["path"]: set(a["public_functions"])
        for a in areas if a.get("public_functions") and "test" not in a["roles"]
    }
    exports = {a["path"]: a["package_exports"] for a in areas if a.get("package_exports")}
    callables = {a["path"]: a["callable_export"] for a in areas if a.get("callable_export")}
    linked = {}
    additional = {}
    for edge in edges:
        test = edge["path"]
        if edge["kind"] != "calls":
            continue
        local = edge["line"] in saved.get(test, ())
        literal = local or edge["line"] in direct.get(test, ())
        saved_return = edge["line"] in text.get(test, ())
        identity = edge["line"] in booleans.get(test, ())
        regular = literal or edge["line"] in assertions.get(test, ())
        if not (identity or saved_return or regular):
            continue
        path, separator, api = edge["target"].partition("::")
        if not separator and literal:
            api = callables.get(path, "")
        # Keep the static graph intact. Follow only the package's explicit
        # imports for pairing. The isolated trace must still reach the owner.
        for _ in range(8):
            target = exports.get(path, {}).get(api)
            if not target:
                break
            path = target
        if api not in public.get(path, ()):
            continue
        if identity:
            boolean_pairs.setdefault(path, {}).setdefault(test, set()).add(api)
            if not regular:
                continue
        if saved_return:
            # A call on a separate line must never buy a primary pair.
            text_pairs.setdefault(path, {}).setdefault(test, set()).add(api)
            continue
        owner = edge["source"].rsplit("::", 1)[-1]
        named = owner == f"test_{api}" or owner.startswith(f"test_{api}_")
        if edge["line"] in parameters.get(test, ()) and not named and not literal:
            # These owners are considered only after all existing pairs have been scheduled.
            parameter_pairs.setdefault(path, {}).setdefault(test, set()).add(api)
        if named or (literal and (owner.startswith("test") or test in scripts)):
            pairs = additional if local else linked
            pairs.setdefault(path, {}).setdefault(test, set()).add(api)
    # Prefer additional owners beyond those already exercised in documentation.
    scores, fallback = {}, {}
    for area in areas:
        path = area["path"]
        if path in linked:
            docs = set(area.get("example_owners", ()))
            for test, names in linked[path].items():
                target = fallback if test in runners or test in scripts else scores
                target.setdefault(path, {})[test] = (len(names - docs), len(names))
        # New leads cannot buy a higher primary rank or a larger observation budget.
        for test, names in additional.get(path, {}).items():
            linked.setdefault(path, {}).setdefault(test, set()).update(names)
            if test not in scores.get(path, {}):
                fallback.setdefault(path, {}).setdefault(test, (0, 0))
    return (scores, linked, fallback) if with_owners else scores



def _extra_pairs(primary, owners, remaining, gaps, scripts=()):
    """Spend spare slots on distinct public functions after every first choice."""
    covered = {p: set(owners.get(p, {}).get(test, ())) for p, test in primary.items()}
    choices = [(p, t, names) for p in primary for t, names in sorted(owners.get(p, {}).items())]
    while choices:
        offers = [(p, t, names - covered[p]) for p, t, names in choices if not names <= covered[p]]
        if not offers:
            return
        if remaining <= 0:
            for path, name in sorted({(p, n) for p, _, names in offers for n in names}):
                gaps.append({"path": path, "name": name, "reason": "paired_test_budget_exhausted"})
            return
        # Equal gains retain the primary module order, then lexical test path.
        path, test, fresh = max(offers, key=lambda offer: (offer[1] not in scripts, len(offer[2])))
        remaining -= 1
        covered[path].update(fresh)
        yield path, test, fresh


def _switch_pair(primary, owners, areas, used, scripts):
    """Offer one unused suite for a different mode of an already paired API."""
    offers = []
    for path, first in primary.items():
        defaults = areas[path].get("boolean_defaults", {})
        if not defaults or first not in areas or first in scripts:
            continue
        exercised = {(name, key, value) for name, key, value, *_ in areas[first].get("switch_inputs", ())}
        linked = owners.get(path, {})
        for test, names in linked.items():
            if (path, test) in used or test in scripts:
                continue
            common = names.intersection(linked.get(first, ()))
            inputs = {}
            for name, key, value, signature, line, entry in areas[test].get("switch_inputs", ()):
                default = defaults.get(name, {}).get(key)
                if (name not in common or default is None or value is default
                        or (name, key, value) in exercised):
                    continue
                distinct, entries = inputs.setdefault((name, key), (set(), {}))
                distinct.add(signature)
                if entry:
                    entries.setdefault(signature, line)
            for (name, key), (distinct, entries) in inputs.items():
                if len(entries) >= 2:
                    offers.append((-len(distinct), -len(entries), path, test, name, key, set(entries.values())))
    if offers:
        _, _, path, test, name, _, lines = min(offers)
        return path, test, name, lines


def _observe_switch(source, pair, timeout, findings, gaps, saved):
    path, test, name, lines = pair
    rows = []
    extra = {"saved_lines": saved[test]} if test in saved else {}
    _observe(source, path, timeout, rows, gaps, True, test, boundary=True, witness=True, **extra)
    confirmed = False
    for row in rows:
        if (row.get("source") != "test" or row["name"] != name or row.get("test_line") not in lines
                or (row.get("test") or "").partition("::")[0] != test):
            continue
        if row["status"] == "guarded" or (
            row["status"] == "defect" and row.get("unittest_failure") is True
            and row.get("expected_literal") and row.get("return_literal")
        ):
            findings.append(dict(row, switch_check=True))
            confirmed = True
    if not confirmed:
        gaps.append({"path": path, "name": name, "reason": "paired_owner_unverified"})


def _script_args(path, test, scripts, names, gaps):
    if test not in scripts or not names:
        return {}
    omitted = scripts[test] - len(names)
    if omitted > 0:
        gaps.append({"path": path, "test": test, "reason": "script_examples_omitted", "count": omitted})
    return {"script_names": sorted(names)}


def _observe_extra(source, path, test, names, timeout, findings, gaps, *, scripts=(), saved_lines=(), require=None):
    """Only new owners witnessed by this test can extend the primary evidence."""
    rows = []
    extra = _script_args(path, test, scripts, names, gaps)
    if saved_lines:
        extra["saved_lines"] = saved_lines
    _observe(source, path, timeout, rows, gaps, True, test, boundary=True, witness=True, **extra)
    confirmed = set()
    for row in rows:
        if require and not row.get(require):
            continue
        name = row["name"].rsplit(".", 1)[-1] if row.get("script_replay") else row["name"]
        if ((row.get("source") == "test" or row.get("script_replay")) and name in names
                and (row.get("test") or "").partition("::")[0] == test):
            findings.append(row)
            confirmed.add(name)
    for name in sorted(names - confirmed):
        gaps.append({"path": path, "name": name, "reason": "paired_owner_unverified"})


def _paired_test(path, paths, linked=None):
    module = Path(path)
    names = {f"test_{module.stem}.py", f"{module.stem}_test.py"}
    matches = [p for p in paths if Path(p).name in names]
    if linked:
        # Equal API breadth favours a conventional name, then proximity and path.
        breadth = max(linked.values())
        best = [p for p, score in linked.items() if score == breadth]
        matches = [p for p in best if Path(p).name in names] or best

    def distance(p):
        parts = Path(p).parent.parts
        common = len(os.path.commonpath([path, p]).split("/")) if module.parts[0] == Path(p).parts[0] else 0
        return len(parts) + len(module.parent.parts) - 2 * common

    return min(matches, key=lambda p: (distance(p), p), default=None)


def _literal_doc_mismatch(row):
    """Partial snapshots support direct, comparable literal examples only."""
    if (row["status"] != "defect" or row.get("test") or row.get("contract_probe")
            or max(len(row[k]) for k in ("expression", "expected", "observed")) > 320):
        return False
    try:
        call = ast.parse(row["expression"].strip(), mode="eval").body
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                or call.func.id != row["name"].rsplit(".", 1)[-1] or call.keywords):
            return False
        for arg in call.args:
            ast.literal_eval(arg)
        want, got = (ast.literal_eval(row[key]) for key in ("expected", "observed"))
        return type(want) is type(got) and want != got
    except (ValueError, TypeError, SyntaxError, RecursionError):
        return False


def _case_gaps(source, findings, timeout, gaps):
    """Require independent, repeatable failures before withholding a composite mismatch."""
    indices = [i for i, row in enumerate(findings) if row.get("case_transfer") and row["status"] == "defect"]
    if not 2 <= len(indices) <= 9:
        return
    rows = [findings[i] for i in indices]
    results = []
    for _ in range(2):
        result = _isolated(
            source, ["/usr/bin/python3", "-s", "-P", "-B", "/reviewer.py"], min(2.0, timeout / 2),
            reviewer=LIB / "review_intervention.py", request={"case_trials": rows},
        ).get("output")
        if not isinstance(result, list) or len(result) > len(rows):
            gaps.append({"reason": "case_trial_unavailable"})
            return
        results.append(result)
    if results[0] != results[1]:
        gaps.append({"reason": "unstable_case_trial"})
        return
    withheld = {}
    for item in results[0]:
        if not isinstance(item, list) or len(item) != 3:
            continue
        i, peers, parts = item
        if (not isinstance(peers, list) or not isinstance(parts, list) or len(peers) != len(parts)
                or not all(type(k) is int and 0 <= k < len(rows) for k in [i, *peers])
                or len({i, *peers}) != 1 + len(peers) or not peers
                or not all(type(p) is str and 0 < len(p) <= 128 and p != p.lower() for p in parts)):
            continue
        transfer = rows[i]["case_transfer"]
        if (not isinstance(transfer, list) or len(transfer) not in (2, 4)
                or not all(type(v) is str for v in transfer)
                or (len(transfer) == 2 and len(peers) < 2 and "case_actual" not in rows[i])):
            continue
        actual = rows[i].get("case_actual", transfer[0])
        expected = transfer[1]
        if (type(actual) is not str or not actual.isascii() or len(actual) > 128
                or actual.lower() != expected or transfer[0].lower() != expected or actual == expected):
            continue
        for part in parts:
            if actual.count(part) != 1:
                break
            actual = actual.replace(part, part.lower())
        else:
            if actual == expected:
                withheld[i] = peers, parts
    for i in sorted(withheld, reverse=True):
        peers, parts = withheld[i]
        if set(peers).intersection(withheld):
            continue
        row = rows[i]
        gaps.append({"path": row["path"], "name": row["name"], "line": row["line"],
                     "reason": "ambiguous_delegation", "observed": row["observed"], "replays": 2,
                     "parts": parts, "dependencies": [rows[k]["name"] for k in peers]})
        del findings[indices[i]]


def _order_matches(child, parent, proof):
    """Bind both the independent example and the corrected caller to replayed rows."""
    if (type(proof["guard_input"]) is not int or proof["guard_input"].bit_length() > 64
            or any(type(v) is not str or len(v) > 128 for k, v in proof.items() if k != "guard_input")
            or not proof["inverse"].isidentifier() or parent.get("test") or not child.get("test")
            or proof["control_call"] != parent.get("expression")
            or repr(proof["control_before"]) != parent.get("observed")
            or repr(proof["control_after"]) != parent.get("expected")):
        return False
    if "return_literal" in child or "witness" in child:
        if (not child.get("witness") or child.get("return_literal") != repr(proof["caller_before"])
                or child.get("expected_literal") != repr(proof["caller_after"])):
            return False
    elif child.get("observed") != f"returned {proof['caller_before']!r}":
        return False
    try:
        statement, = ast.parse(child["expected"]).body
        if not isinstance(statement, ast.Assert) or not isinstance(statement.test, ast.Compare):
            return False
        compare = statement.test
        expected, = compare.comparators
    except (ValueError, SyntaxError, KeyError, TypeError, RecursionError):
        return False
    actual, wanted = proof["observed"], proof["substitute"]
    return (isinstance(compare.ops[0], ast.Eq) and isinstance(expected, ast.Constant)
            and isinstance(compare.left, ast.Call) and isinstance(compare.left.func, ast.Name)
            and compare.left.func.id == child["name"] and expected.value == proof["caller_after"]
            and 2 <= len(actual) <= 4 and sorted(actual) == sorted(wanted)
            and proof["caller_before"].count(actual) == 1
            and proof["caller_before"].replace(actual, wanted) == proof["caller_after"])


def _sequence_matches(child, parent, proof):
    """Require the exact nested call and a permutation of distinct observed items."""
    if (child.get("test") or parent.get("test")
            or any(type(v) is not str or len(v) > 320 for v in proof.values())
            or proof["observed"] != parent.get("observed") or proof["substitute"] != parent.get("expected")
            or proof["caller_before"] != child.get("observed") or proof["caller_after"] != child.get("expected")):
        return False
    call = proof["call"]
    name = child["name"].rsplit(".", 1)[-1]
    if parent.get("expression") != f"list({call})" or child.get("expression") != f"{name}({call})":
        return False

    def parts(text):
        values = ast.parse(text, mode="eval").body
        if not isinstance(values, ast.List) or not 2 <= len(values.elts) <= 8:
            raise ValueError
        return [ast.get_source_segment(text, v) for v in values.elts]

    try:
        inner = ast.parse(call, mode="eval").body
        if (not isinstance(inner, ast.Call) or not isinstance(inner.func, ast.Name) or inner.keywords
                or len(inner.args) != 1 or inner.func.id != parent["name"].rsplit(".", 1)[-1]
                or type(ast.literal_eval(inner.args[0])) not in (bool, int, str, float, type(None))):
            return False
        actual, wanted = parts(proof["observed"]), parts(proof["substitute"])
        return len(set(actual)) == len(actual) and actual != wanted and sorted(actual) == sorted(wanted)
    except (ValueError, SyntaxError, RecursionError, TypeError):
        return False


def _interventions(source, findings, timeout, gaps):
    """Check a bounded batch twice, sharing a single additional time allowance."""
    cases = [
        i for i, row in enumerate(findings)
        # Spare comparisons establish only a disagreement.
        # Keep them outside the bounded batch so earlier evidence cannot be displaced.
        if (row["status"] in ("defect", "guarded") and not row.get("contract_probe")
            and not row.get("rstrip_check") and not row.get("boolean_check") and not row.get("switch_check")
            and not row.get("generator_check"))
    ]
    # Do not drop a conflicting oracle just to fit the batch.
    if len(cases) > 64:
        gaps.append({"reason": "intervention_budget_exhausted"})
        return []
    rows = [findings[i] for i in cases]
    if len({(r["path"], r["name"]) for r in rows if r["status"] == "defect"}) < 2:
        return []
    results = []
    for _ in range(2):
        result = _isolated(
            source, ["/usr/bin/python3", "-s", "-P", "-B", "/reviewer.py"], min(2.0, timeout / 2),
            reviewer=LIB / "review_intervention.py", request=rows,
        )
        output = result.get("output")
        if not isinstance(output, list) or len(output) > len(rows):
            gaps.append({"reason": "intervention_unavailable"})
            return []
        results.append(output)
    if results[0] != results[1]:
        gaps.append({"reason": "unstable_intervention"})
        return []
    links = []
    for link in results[0]:
        if not isinstance(link, list) or len(link) != 3:
            continue
        child, parent, proof = link
        if not all(type(i) is int and 0 <= i < len(rows) and rows[i]["status"] == "defect" for i in (child, parent)):
            continue
        if not isinstance(proof, dict):
            continue
        fields = {"call", "observed", "substitute", "caller_before", "caller_after"}
        if proof.get("method") == "sequence-order":
            fields.add("method")
            if set(proof) != fields or not _sequence_matches(rows[child], rows[parent], proof):
                continue
        if proof.get("method") == "inverse-order":
            fields.update(("method", "inverse", "guard_input", "guard_output", "control_call",
                           "control_before", "control_after"))
            if set(proof) != fields or not _order_matches(rows[child], rows[parent], proof):
                continue
        if proof.get("method") == "text-subclass":
            fields.update(("method", "control_call", "control_before", "control_after"))
            if (not all(type(v) is str for v in proof.values())
                    or proof.get("control_call") != rows[parent].get("witness")
                    or proof.get("call") == proof.get("control_call")
                    or repr(proof.get("control_before")) != rows[parent].get("return_literal")
                    or repr(proof.get("control_after")) != rows[parent].get("expected_literal")
                    or proof.get("control_before") == proof.get("control_after")
                    or repr(proof.get("observed")) != rows[child].get("return_literal")
                    or proof.get("observed") != proof.get("caller_before")
                    or proof.get("substitute") != proof.get("caller_after")):
                continue
        if set(proof) != fields:
            continue
        if not all(type(v) in (str, int, float, bool, type(None)) and len(repr(v)) <= 1024 for v in proof.values()):
            continue
        cause = rows[parent]["name"].rsplit(".", 1)[-1]
        if not isinstance(proof["call"], str) or not proof["call"].startswith(cause + "("):
            continue
        if child == parent or proof["observed"] == proof["substitute"] or proof["caller_before"] == proof["caller_after"]:
            continue
        links.append((cases[child], cases[parent], dict(proof, replays=2)))
    return links


def discover(args):
    root = repo_root(args.repo)
    if args.budget < 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
        raise LcbError(
            "Expected a nonnegative module budget and positive timeout",
            EXIT_CLI_ERROR,
            code="invalid_discovery_options",
        )
    directory = args.cache_dir
    if directory:
        directory = directory.resolve()
        if directory.is_relative_to(root):
            raise LcbError("The static cache must be outside the checkout", EXIT_CLI_ERROR, code="invalid_cache_dir")
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise LcbError(str(exc), EXIT_CLI_ERROR, code="invalid_cache_dir") from exc
    schema = f"review-ballot-{getattr(args, 'ballot_version', None) or 'default'}" if args.scope == "public-api" else CACHE_SCHEMA_VERSION
    local = args.scope == "public-api"
    extended_pairing = local and getattr(args, "paired_tests", False) and getattr(args, "ballot_version", 0) == 6
    inventory = Inventory(directory, schema=schema, contracts=extended_pairing)
    mapped = snapshot_map(root, args.ref, analyse=inventory.analyse)
    sha = mapped["sha"]
    planned, findings, gaps = [], [], []
    areas = mapped["areas"]
    reference = getattr(args, "preserve_behavior_from", None) if extended_pairing else None
    partial = extended_pairing and not reference and any(a.get("reason") == "submodule" for a in areas)
    parameter_pairs = {}
    text_pairs = {}
    boolean_pairs = {}
    linked, owners_by_test, fallback = (
        _linked_tests(areas, mapped["edges"], with_owners=True, standalone=not reference and not partial,
                      parameter_pairs=parameter_pairs, text_pairs=text_pairs, boolean_pairs=boolean_pairs)
        if extended_pairing else ({}, {}, {})
    )

    scripts = {}
    saved = {}
    if extended_pairing and not (partial or reference):
        if not _unittest_shadowed(areas):
            saved = _saved_lines(areas)
        scripts = {a["path"]: len(a["assertion_lines"]) for a in areas if a.get("script_lines")}

    def breadth(area):
        # Only primary pairs determine module priority. Repeated calls to one API buy no extra priority.
        owners = set(area.get("example_owners", ()))
        tests = linked.get(area["path"], {})
        return len(owners) + max((extra for extra, _ in tests.values()), default=0)

    # One index of test paths by filename: pairing a module never rescans the inventory.
    test_names = {}
    if getattr(args, "paired_tests", False):
        for area in areas:
            test_path = area["path"]
            if is_test_path(test_path) and test_path.endswith(".py"):
                test_names.setdefault(Path(test_path).name, []).append(test_path)

    def candidates(path):
        module = Path(path)
        return [
            *(test_names.get(f"test_{module.stem}.py", [])),
            *(test_names.get(f"{module.stem}_test.py", [])),
        ]

    # Give each executable boundary at most one slot's worth of priority.
    # Repeated hints never outrank a module with several independent owners.
    tables = {a["path"] for a in areas if "table" in a.get("contract_hints", ())}

    def boundary(area):
        path = area["path"]
        hints = set(area.get("contract_hints", ()))
        return bool(hints - {"suffix", "table"} or ("suffix" in hints and path in linked)
                    or (tables and tables.intersection(candidates(path))))

    if local:
        areas = sorted(
            areas,
            key=lambda area: (
                -max(breadth(area), int(boundary(area))) if extended_pairing else 0,
                extended_pairing and not boundary(area),
                # At equal breadth prefer existing documentation to a speculative pairing.
                extended_pairing and not area.get("documented_examples"),
                -max((lead["rank"] for lead in area.get("example_leads", [])), default=0),
                area["path"].endswith("/__init__.py"),
                -area["priority"],
                area["path"],
            ),
        )

    def eligible(area):
        path = area["path"]
        if not path.endswith(".py"):
            return False
        if area.get("documented_examples"):
            return True
        if not extended_pairing or area["reason"] or is_test_path(path):
            return False
        # A resolved call can identify a package initializer. A basename cannot.
        return path in linked or boundary(area) or (Path(path).stem != "__init__" and bool(candidates(path)))

    if fallback:
        # A nonstandard suite can fill a free slot, never evict an existing module.
        def fallback_priority(area):
            path = area["path"]
            if path not in fallback or eligible(area):
                return 0
            if all(score == (0, 0) for score in fallback[path].values()):
                return 3
            return 2 if all(test in scripts for test in fallback[path]) else 1

        areas.sort(key=fallback_priority)

    # Keep a stable priority between fallback families. Within each family
    # retain the existing area order, and spend at most one slot per path.
    families = (
        (parameter_pairs, "parameter_check", None),
        (text_pairs, "rstrip_check", "text_calls"),
        (boolean_pairs, "boolean_check", "boolean_assertions"),
    )
    pending = {}
    test_areas = {a["path"]: a for a in areas}
    priorities = {}
    for i, (pairs, _, _) in enumerate(families):
        for path in pairs:
            priorities.setdefault(path, i)
    for area in areas:
        path = area["path"]
        for signal in area["evidence"]:
            if signal["kind"] in ("unresolved_import", "external_consumers_unknown", "dynamic_dispatch"):
                gaps.append(
                    {"path": path, "line": signal["line"], "reason": signal["kind"], "detail": signal["detail"]}
                )
        if eligible(area) or (path in fallback and not area["reason"]):
            if len(planned) < args.budget:
                planned.append(path)
                continue
            reason = "budget_exhausted"
        elif path in priorities and not area["reason"] and not is_test_path(path):
            pending[path] = priorities[path]
            continue
        else:
            reason = area["reason"] or "no_executable_docstring"
        gaps.append({"path": path, "reason": reason})

    spare = sorted(pending, key=pending.__getitem__)
    # An explicit preservation request can use spare slots for changed modules
    # without a local test. Never displace a normal blind selection.
    if reference and len(planned) < args.budget:
        for area in areas:
            path = area["path"]
            entry = args.reference_entries.get(path)
            if (entry and path not in planned and path.endswith(".py") and not is_test_path(path)
                    and not area["reason"] and entry[1] != area["blob"]):
                planned.append(path)
                if len(planned) >= args.budget:
                    break
    leads = (
        [
            {"path": area["path"], **lead}
            for area in areas
            if area["path"] in planned
            for lead in area.get("example_leads", [])[:2]
        ]
        if local
        else []
    )
    if not mapped["areas"]:
        gaps.append({"reason": "empty_snapshot"})
    links = []
    problem = None
    if planned or (spare and args.budget):
        with tempfile.TemporaryDirectory(prefix="lcb-discover-") as tmp:
            source = Path(tmp)
            if partial:
                problem = _copy_snapshot(root, sha, source, omit_test_gitlinks=True)
            else:
                problem = _copy_snapshot(root, sha, source)
            if not problem and not _namespace_works(source, args.timeout):
                problem = "isolation_unavailable"
            all_paths = [a["path"] for a in areas]
            primary = {}
            for path in planned:
                if problem:
                    gaps.append({"path": path, "reason": problem})
                else:
                    # A resolved v6 assertion can be the only test in the snapshot.
                    if not partial and (test_names or path in linked or path in fallback):
                        paths = candidates(path) if extended_pairing else all_paths
                        test = _paired_test(path, paths, linked.get(path))
                        if test is None and path in fallback:
                            runners = {t: score for t, score in fallback[path].items() if t not in scripts and score[1]}
                            test = _paired_test(path, (), runners or fallback[path])
                    else:
                        test = None
                    primary[path] = test
                    extra = _script_args(path, test, scripts, owners_by_test.get(path, {}).get(test), gaps)
                    if test in saved:
                        extra["saved_lines"] = saved[test]
                    # The released default passes the paired-tests flag as the
                    # boundary flag, exactly as before; the extended profile
                    # additionally requests verified concrete call witnesses.
                    _observe(
                        source,
                        path,
                        args.timeout,
                        findings,
                        gaps,
                        local,
                        test,
                        boundary=getattr(args, "paired_tests", False) and not partial,
                        witness=extended_pairing,
                        **extra,
                    )
            if extended_pairing and not reference and not partial and not problem:
                remaining = args.budget - len(planned)
                used = set(primary.items())
                for path, test, names in _extra_pairs(primary, owners_by_test, remaining, gaps, scripts):
                    remaining -= 1
                    used.add((path, test))
                    _observe_extra(source, path, test, names, args.timeout, findings, gaps, scripts=scripts,
                                   saved_lines=saved.get(test, ()))
                for path in spare[:remaining]:
                    family, required, field = families[pending[path]]
                    pairs = family[path]
                    test = _paired_test(path, (), {t: len(names) for t, names in pairs.items()})
                    planned.append(path)
                    lines = saved.get(test, [])
                    if field:
                        lines = [*lines, *test_areas[test][field]]
                    _observe_extra(source, path, test, pairs[test], args.timeout, findings, gaps,
                                   saved_lines=lines, require=required)
                if remaining > len(spare) and not _unittest_shadowed(areas):
                    pair = _switch_pair(primary, owners_by_test, test_areas, used, scripts)
                    if pair:
                        _observe_switch(source, pair, args.timeout, findings, gaps, saved)
            if partial and not problem:
                # A missing test tree is never a passing suite. In particular
                # do not infer a defect from an opaque repr or exception.
                confirmed = []
                for row in findings:
                    if _literal_doc_mismatch(row):
                        confirmed.append(row)
                    else:
                        gaps.append({"path": row["path"], "reason": "partial_snapshot_unverified"})
                findings = confirmed
            if extended_pairing and not problem:
                _case_gaps(source, findings, args.timeout, gaps)
                links = _interventions(source, findings, args.timeout, gaps)
                if reference:
                    with tempfile.TemporaryDirectory(prefix="lcb-reference-") as other:
                        base = Path(other)
                        error = _copy_snapshot(root, reference, base)
                        if error:
                            raise ValueError(f"Cannot materialize behavior reference ({error})")
                        for path in planned:
                            review_preservation.compare(base, source, path, reference, findings, gaps, args.timeout)
    if spare:
        selected = set(planned)
        gaps.extend({"path": path, "reason": problem or "budget_exhausted"} for path in spare if path not in selected)
    return {
        **({"interventions": links} if links else {}),
        "schema_version": "1.0",
        "sha": sha,
        "status": "partial" if gaps or not findings else "surveyed",
        "profile": "python-public-api-doctest" if local else "python-cross-package-doctest",
        "budget": args.budget,
        "selected": planned,
        "replayed_dependencies": sorted({p for f in findings for a, _, b, _ in f["edges"] for p in (a, b)}),
        "inventory": {"parsed": inventory.parsed, "reused": inventory.hits},
        **(
            {
                "review_input": _review_input(
                    [r for r in findings if r["status"] not in ("sample", "relation")], gaps, leads
                )
            }
            if local
            else {}
        ),
        "findings": findings,
        "gaps": gaps,
    }


def _discover(args):
    json_emit(discover(args), pretty=args.pretty)
    return 0


def register_discover(actions):
    command = actions.add_parser("discover", help="Find and replay documented Python behavior across packages")
    command.add_argument("--scope", choices=("cross-package", "public-api"), default="cross-package")
    command.add_argument("--ref", required=True)
    command.add_argument("--budget", type=int, default=16, help="Maximum number of documented modules to probe")
    command.add_argument("--timeout", type=float, default=15, help="Timeout per isolated module attempt")
    command.add_argument("--cache-dir", type=Path, help="Trusted external directory for the static inventory")
    command.set_defaults(func=_discover)
