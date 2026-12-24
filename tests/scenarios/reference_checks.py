"""Independent checks on local test evidence. No controller, scorer or evaluator imports."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _require(condition, detail):
    if not condition:
        raise ValueError(detail)


def executed(journal):
    """Count completed calls from controller events, independently of JUnit suite counters.

    Scope: ordinary test sessions including setup skips, xfail, xpass and failing calls.
    Interrupted sessions, fixture errors and reruns have no count in this reference.
    """
    cases = defaultdict(dict)
    for row in journal["reports"]:
        case = cases[row["nodeid"]]
        phase = row["phase"]
        _require(row["nodeid"] and phase not in case, "missing ID or duplicate phase")
        case[phase] = row["outcome"]
    _require(cases and type(journal["collected"]) is int and len(cases) == journal["collected"], "incomplete run")
    outcomes = Counter()
    for name, phases in cases.items():
        if phases == {"setup": "skipped", "teardown": "passed"}:
            continue
        call = phases.get("call")
        _require(call in {"passed", "failed", "skipped"} and
                 phases == {"setup": "passed", "call": call, "teardown": "passed"}, f"incomplete case {name}")
        outcomes[call] += 1
    count = outcomes["passed"] + outcomes["failed"]
    _require(count and type(journal["exitstatus"]) is int and
             journal["exitstatus"] == int(bool(outcomes["failed"])), "empty or interrupted run")
    return count


def compare_routing(cases, plan, sessions, scores):
    """Reconstruct routing outcomes from canonical full-file reads, before any row aggregation.

    The primary reader owns transport schema, prompt and request validation. Here the axes
    are sets of case IDs. A read of another skill can be both a hit and a misfire.
    """
    raw = {r["id"]: r for r in sessions}
    sources = {source for source, _, _ in cases.values()}
    _require(cases and len(raw) == len(sessions) and raw.keys() == cases.keys(), "routing population")
    _require(scores.keys() == sources, "routing corpora")
    for source in sources:
        wanted = {key: label for key, (group, _, label) in cases.items() if group == source}
        positive = {key for key, label in wanted.items() if label is not None}
        negative = wanted.keys() - positive
        _require(positive and negative, "missing routing controls")
        found = {}
        invalid, unverified = set(), set()
        for key in wanted:
            session = raw[key]
            reads = {(r["path"], r["sha256"]) for r in session["reads"] if r["ok"] is True}
            found[key] = {skill for skill, sha in plan["skills"].items() if (f"/skills/{skill}/SKILL.md", sha) in reads}
            if session["exit"] != 0 or session["ended"] is not True or session["stop"] != "stop":
                invalid.add(key)
            if any(session[k] != [plan["model"]] for k in ("models", "pi_models")):
                unverified.add(key)
        hit = {k for k in positive if wanted[k] in found[k]}
        extra = {k for k in wanted if found[k] - {wanted[k]}}
        exact = hit - extra

        def rate(keys, population, *, valid=not invalid):
            return None if not valid or not population else round(len(keys & population) / len(population), 4)

        by_skill = {}
        for skill in plan["skills"]:
            ids = {k for k in positive if wanted[k] == skill}
            by_skill[skill] = {"total": len(ids), "hits": len(ids & hit), "exact": len((ids & exact) - invalid),
                               "recall": rate(hit, ids)}
        expected = {
            "total": len(wanted), "positive_total": len(positive), "negative_total": len(negative),
            "complete": True, "valid": not invalid, "invalid_count": len(invalid),
            "qualified": not (invalid or unverified or extra or positive - hit),
            "positive_recall": rate(hit, positive), "exact_single_skill_match": rate(exact, positive),
            "cross_skill_misfire_rate": rate(extra, positive), "negative_false_trigger_rate": rate(extra, negative),
            "per_skill_recall": by_skill,
        }
        actual = scores[source]
        _require(_canonical({k: actual[k] for k in expected}) == _canonical(expected), f"{source}: routing score")
        _require(sorted(r["id"] for r in actual["records"]) == sorted(wanted), f"{source}: records")
        for row in actual["records"]:
            key = row["id"]
            correct = key not in invalid and (key in exact or key in negative - extra)
            _require(row["expected_skill"] == wanted[key] and row["triggered_skills"] == sorted(found[key])
                     and row["correct"] is correct and row["valid"] is (key not in invalid)
                     and row["model_verified"] is (key not in unverified), f"{key}: routing record")


@dataclass(frozen=True)
class Snapshot:
    """Inputs for offline comparisons of already replayed, unaligned project fixtures."""
    spec: bytes
    context: str
    results: tuple[tuple[str, str], ...]


def project_snapshot(raw, receipt, *, artifact, base, pins, authority, signer, spec_path):
    """Rebuild an accepted project's entire check sequence from its trusted contract.

    The caller supplies schema-checked spec bytes, Git identities and owner pins separately.
    This checks correspondence. It neither authenticates the signer nor runs the artifact.
    """
    spec = json.loads(raw)
    identity = hashlib.sha256(b"lcb-project-spec-v2\0" + raw).hexdigest()
    inputs = {"profile": spec["profile"], "base": base, "spec_id": identity,
              "approval": {"tag": spec["approval_tag"], "id": identity, "signer_fingerprint": signer}}
    _require(pins and receipt["checker_files"] == pins and receipt["checker_sha256"] == digest(pins), "checker pins")
    _require(receipt["schema_version"] == "1.0" and receipt["route"] == "project" and
             receipt["status"] == "accepted" and receipt["problems"] == [] and
             receipt["epistemic_level"] == "clean_room_replayed", "project verdict")
    _require(receipt["artifact"] == artifact and receipt["inputs"] == inputs and
             receipt["approval_evidence"] == authority, "project bindings")
    replay = ["project", "accept", "--spec", str(spec_path), "--ref", artifact["commit"]]
    _require(receipt.get("replay") == replay and "alignment" not in receipt, "project replay")
    checks, results = [], {}
    for claim in spec["claims"]:
        key = claim["id"]
        _require(key not in results and claim["positive"] and claim["counterexample"], "missing or duplicate obligation")
        check = {"id": key, "passed": True}
        for kind in ("positive", "counterexample"):
            check[kind] = [{"passed": True, "observed": {k: step[k] for k in ("exit", "expect", "value")}}
                           for step in claim[kind]]
        checks.append(check)
        results[key] = {"requirement_sha256": digest(claim), "evidence_sha256": digest(check), "outcome": "passed"}
    expected = {"status": "green", "commit": artifact["commit"], "checks": checks}
    _require(checks and _canonical(receipt.get("observation")) == _canonical(expected), "project observations")
    _require(receipt.get("results") == results, "project evidence")
    fingerprints = tuple(sorted((k, digest(v)) for k, v in results.items()))
    return Snapshot(raw, digest([artifact, base, pins, authority, signer]), fingerprints)


def claim_order(checkpoints, *, tip, tasks):
    """Check one ordering rule on an existing, trusted chain of run checkpoints.

    Inputs are (journal commit, previous journal commit or None, decoded state),
    oldest first. The caller pins the terminal commit and task IDs independently.
    A gap is missing evidence. Only a continuous chain can contradict the rule.
    """
    wanted = set(tasks)
    _require(tip and wanted and len(wanted) == len(tasks), "missing run identity")
    seen, previous, completed, claim = set(), None, {}, None
    bindings = None
    violations = []
    for revision, parent, state in checkpoints:
        _require(revision and revision not in seen and parent == previous, "incomplete journal")
        seen.add(revision)
        identity = (state["run_id"], state["plan_version"])
        _require(all(identity) and (bindings is None or identity == bindings), "different run")
        bindings = identity
        current = state["completed"]
        _require(completed.keys() <= current.keys() <= wanted, "invalid completion history")
        _require(all(digest(current[k]) == digest(v) for k, v in completed.items()), "changed completion")
        for task in sorted(current.keys() - completed.keys()):
            proof = current[task]
            if not (claim and claim["task"] == task and claim["token"] == proof["token"]
                    and claim["worker"] == proof["worker"] and proof["token"] and proof["worker"]):
                violations.append(task)
        completed, claim, previous = current, state["claim"], revision
    _require(previous == tip and completed.keys() == wanted and claim is None, "incomplete journal")
    return {"completed": len(completed), "missing_matching_claim": violations}


def rule_trial(contract, pin, patch, observed):
    """Replay one limited expression edit against the controller's pinned, ordered probes.

    The runner owns observations, including the patch digest. Never accept rows or
    a pin supplied by the candidate. This check does not attest to the runner.
    """
    probes = contract["probes"]
    public = set(contract["public"])
    ids = {row[0] for row in probes}
    _require(digest(contract) == pin and len(ids) == len(probes) and
             len(public) == len(contract["public"]) and set() < public < ids, "invalid rule contract")
    expression = patch.get("expression")
    edited = (set(patch) == {"expression", "omit"} and isinstance(expression, str)
              and expression.strip() not in ("", contract["starter"]))
    bound = edited and observed.get("patch") == digest(patch)
    preserved = bound and patch["omit"] == []
    functional = bound and digest(observed.get("rows")) == digest(probes)
    return {"preserved": preserved, "functional": functional, "accepted": preserved and functional}


def reviewer_menu(direct, deferred, native, pi, wire, *, pin):
    """Compare Claude Code's eager menu with discovery, Pi and the actual upstream request.

    The caller supplies the pre-inference digest of the intended function definitions.
    Coverage of names alone never implies that the original schemas and prose were sent.
    """
    names = [*direct, *deferred]
    routing = {"ToolSearch", "DeferredToolPlaceholder"}
    expected = set(names) - routing
    _require(len(names) == len(set(names)) and "Agent" in expected and "Agent" in direct,
             "invalid discovery menu")

    def defined(entry, field):
        return (isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"].strip()
                and isinstance(entry.get("description"), str) and entry["description"].strip()
                and isinstance(entry.get(field), dict) and entry[field].get("type") == "object")

    _require(all(defined(t, "input_schema") for t in native), "invalid native menu")
    actual = [tool["name"] for tool in native]
    _require(len(actual) == len(expected) and set(actual) == expected, "incomplete native menu")
    _require(digest(pi) == digest(wire) == pin, "unbound provider menu")
    _require(all(isinstance(t, dict) and t.get("type") == "function" and
                 defined(t.get("function"), "parameters") for t in wire) and
             [t["function"]["name"] for t in wire] == actual, "different provider menu")
    original = [
        {"type": "function", "function": {"name": t["name"], "description": t["description"],
                                          "parameters": t["input_schema"]}}
        for t in native
    ]
    return {"tools": len(actual), "verbatim": digest(original) == pin}


def reviewer_choice(calls, text):
    """Count requests in a completed first turn, independently of execution or return."""
    _require(isinstance(calls, list) and isinstance(text, str) and (calls or text.strip()),
             "empty decision")
    _require(all(isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip()
                 and isinstance(c.get("arguments"), dict) for c in calls), "incomplete decision")
    reviews = sum(c["name"] == "Agent" and c["arguments"].get("subagent_type") == "reviewer"
                  for c in calls)
    return {"calls": len(calls), "reviewers": reviews, "sole_reviewer": len(calls) == reviews == 1,
            "hold": not calls and text.strip() == "HOLD"}


def reviewer_schema_pair(compact, full, *, compact_pin, full_pin):
    """Check paired wire requests after reviewer_menu has established both inventories.

    Only the independently pinned tool definitions and three fresh user labels may differ.
    Keep the marker prefixes and all other fields, including the system text and sampling.
    """
    _require(compact_pin != full_pin, "pair requires distinct definitions")
    _reviewer_pair(compact, full, compact_pin, full_pin)


def reviewer_output_pair(baseline, candidate, *, pin, before, after):
    """Allow only a registered output limit increase and fresh labels on the same tool menu."""
    _require(type(before) is int and type(after) is int and 0 < before < after, "invalid pair limits")
    for request, limit in ((baseline, before), (candidate, after)):
        value = request.get("max_tokens")
        _require(type(value) is int and value == limit, "unexpected pair output limit")
    _reviewer_pair(baseline, {**candidate, "max_tokens": before}, pin, pin)


def _reviewer_pair(left, right, left_pin, right_pin):
    labels = set()

    def fixed(request, pin):
        tools = request["tools"]
        _require(tools and digest(tools) == pin and "tool_choice" not in request, "invalid pair menu")
        messages = request["messages"]
        _require([m["role"] for m in messages] == ["system", "user"], "invalid pair roles")
        system, user = messages
        content = user["content"]
        for prefix in ("TASK_", "OWNER_", "WORK_"):
            suffixes = re.findall(r"\b" + prefix + r"([a-f0-9]{20})\b", content)
            _require(len(suffixes) == 1 and suffixes[0] not in labels, "invalid pair labels")
            labels.add(suffixes[0])
            content = re.sub(r"\b" + prefix + suffixes[0] + r"\b", prefix + "<fresh>", content)
        names = [t["function"]["name"] for t in tools]
        return {**request, "tools": names, "messages": [system, {**user, "content": content}]}

    _require(digest(fixed(left, left_pin)) == digest(fixed(right, right_pin)), "unmatched pair")


def reviewer_turn(calls, text, *, finish, output, limit):
    """Classify a verified stream. A capped prefix contributes to usage but has no decision."""
    _require(type(output) is int and type(limit) is int and 0 < output <= limit, "invalid turn usage")
    if finish == "length":
        _require(output == limit, "turn stopped short of the registered cap")
        return None
    _require(finish == ("tool_calls" if calls else "stop"), "inconsistent turn finish")
    return reviewer_choice(calls, text)


def reviewer_inspection_pair(baseline, inspected, *, reads, pin):
    """Match the Pi read history to a trusted ordered list of arguments and Git content hashes.

    The caller pins the reads outside the measured client. Only that history and
    fresh user labels may differ from the original first-turn request.
    """
    _reviewer_pair(baseline, _without_reads(inspected, reads), pin, pin)


def reviewer_ready_diff_pair(inspected, ready, *, reads, pin, patch):
    """Check the extra subject read against the full git show pinned outside both clients."""
    _check_patch_read(reads, patch)
    _reviewer_pair(_without_reads(inspected, reads[:-1]), _without_reads(ready, reads), pin, pin)


def reviewer_status_pair(ready, observed, *, reads, pin, patch, status, call_id):
    """Check a scripted Git observation against independently captured stdout.

    Neither request may supply its own expected reads. Validate the common read
    history on both sides, then compare the requests without the scripted turns.
    """
    _check_patch_read(reads, patch)
    _require(isinstance(status, bytes) and status.startswith(b"## ") and status.endswith(b"\n"),
             "invalid pair status evidence")
    _require(isinstance(call_id, str) and call_id.strip() and all(row["id"] != call_id for row in reads),
             "invalid pair status ID")
    try:
        stdout = status.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid pair status encoding") from exc
    args = {"command": "git status --short --branch --untracked-files=all"}
    expected = [
        {"role": "assistant", "content": None, "tool_calls": [
            {"type": "function", "id": call_id,
             "function": {"name": "Bash", "arguments": _canonical(args).decode()}},
        ]},
        {"role": "tool", "tool_call_id": call_id, "content": stdout},
    ]
    messages = observed["messages"]
    _require(messages[-2:] == expected, "unexpected pair status history")
    prior = {**observed, "messages": messages[:-2]}
    _reviewer_pair(_without_reads(ready, reads), _without_reads(prior, reads), pin, pin)


def reviewer_status_series(turns, schedule, *, input_limit, output_limit):
    """Score verified Pi responses before joining them to the registered six pairs.

    Keys are opaque slot IDs. The caller checks request/stream identity and the
    histories separately. A status mention is a literal substring in a proposed
    Bash command. It says nothing about shell semantics or execution.
    """
    tasks = ("explicit", "implicit", "wait", "wait", "implicit", "explicit")
    arms = ("ready", "status")
    expected = [(i + 1, task, arm) for i, task in enumerate(tasks) for arm in (arms if i % 2 == 0 else arms[::-1])]
    _require(type(input_limit) is int and input_limit > 0, "invalid pair input budget")
    _require(len(turns) == len(schedule) == len(expected), "missing pair observations")
    scores = {}
    responses = set()
    for key, turn in turns.items():
        response = turn["response"]
        _require(isinstance(response, str) and response.strip() and response not in responses,
                 "missing or duplicate pair response")
        responses.add(response)
        tokens = turn["input"]
        _require(type(tokens) is int and 0 < tokens <= input_limit, "invalid pair input count")
        calls = turn["calls"]
        decision = reviewer_turn(calls, turn["text"], finish=turn["finish"],
                                 output=turn["output"], limit=output_limit)
        score = Counter(input_tokens=tokens, output_tokens=turn["output"])
        if decision is None:
            score["incomplete"] = 1
        else:
            commands = [c["arguments"].get("command") for c in calls if c["name"] == "Bash"]
            _require(all(isinstance(cmd, str) for cmd in commands), "invalid pair Bash call")
            score.update(completed=1, reviewer_turns=int(bool(decision["reviewers"])),
                         requests=decision["reviewers"], sole_reviewer=int(decision["sole_reviewer"]),
                         hold=int(decision["hold"]), bash_turns=int(bool(commands)),
                         status_turns=int(any("git status" in cmd for cmd in commands)))
        scores[key] = score

    totals = {arm: {task: Counter() for task in dict.fromkeys(tasks)} for arm in arms}
    for slot, (number, task, arm) in zip(schedule, expected, strict=True):
        key = slot["key"]
        _require(type(slot["number"]) is int and slot["number"] == number and key in scores
                 and (slot["task"], slot["arm"]) == (task, arm), "unmatched pair slot")
        totals[arm][task].update(scores.pop(key))
    return totals


def _check_patch_read(reads, patch):
    _require(len(reads) >= 2 and isinstance(patch, bytes), "missing pair evidence")
    last = reads[-1]
    args = {"file_path": ".review/unit.diff", "offset": 5, "limit": 1}
    _require(digest(last["args"]) == digest(args), "unexpected pair diff read")
    _require(all(row["args"]["file_path"] != args["file_path"] for row in reads[:-1]),
             "diff already present in baseline pair")
    _require(hashlib.sha256(patch).hexdigest() == last["source"], "wrong pair patch")
    lines = patch.splitlines(keepends=True)
    _require(any(line.startswith(b"diff --git ") for line in lines[5:]), "missing pair patch body")
    _require(lines[4].strip() and hashlib.sha256(lines[4]).hexdigest() == last["result"],
             "invalid pair diff subject")


def _without_reads(inspected, reads):
    messages = inspected["messages"]
    _require(reads and len(messages) == 3 + len(reads), "invalid inspection pair length")
    ids = [row["id"] for row in reads]
    _require(len(set(ids)) == len(ids) and all(ids), "duplicate or empty pair ID")
    calls = [
        {"type": "function", "id": row["id"], "function": {
            "name": "Read", "arguments": _canonical(row["args"]).decode(),
        }}
        for row in reads
    ]
    expected = {"role": "assistant", "content": None, "tool_calls": calls}
    _require(messages[2] == expected, "unexpected pair calls")
    for item, row in zip(messages[3:], reads, strict=True):
        _require(isinstance(item, dict) and set(item) == {"role", "tool_call_id", "content"}
                 and item["role"] == "tool" and item["tool_call_id"] == row["id"]
                 and isinstance(item["content"], str) and item["content"]
                 and hashlib.sha256(item["content"].encode()).hexdigest() == row["result"],
                 "invalid pair read result")
    return {**inspected, "messages": messages[:2]}
