"""Independent blind localization and named behavioral review arms."""

import ast
import hashlib
import json
import os
import sys
import time
from collections import Counter

from matrix import HERE, MAIN, PACKAGE, SERVER, SPEC, D, cli, findings, git, require, save, seconds, turn


def owner(name):
    return next(row for row in json.loads((D / "owners/review-oracles.json").read_text()) if row["project"] == name)


def evidence(repo, component):
    path, symbol = component.split("::")
    lines = (repo / path).read_text().splitlines()
    node = next(n for n in ast.parse("\n".join(lines)).body if getattr(n, "name", None) == symbol)
    return (
        node.lineno,
        node.end_lineno,
        "\n".join(f"{i}: {lines[i - 1]}" for i in range(node.lineno, node.end_lineno + 1)),
    )


def workflow(arm, route, name, repo, out, row, deadline):
    sha = SPEC["reviews"][name]["snapshot"]
    git(repo, "init", "-q", "-b", "audit")
    git(repo, "fetch", "-q", "--no-tags", str(D / "sources" / name), sha)
    git(repo, "reset", "--hard", "FETCH_HEAD")
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    parts = [
        "Review deterministic public API behavior in the checked-out Python library. Limit the review to "
        "collection, formatting, mathematical and graph results. Cite exact source lines."
    ]
    packet_mode = arm == "candidate" and os.environ.get("MATRIX_REVIEW_PACKET") == "1"
    if packet_mode:
        opts = ["--cases", D / "owners" / (name + "-brief.json")] if route == "named" else []
        packet = require(cli(PACKAGE, repo, "review", "packet", "--ref", sha, "--budget", "8", "--timeout", "8", *opts))
        save(out / "packet.json", packet)
        parts = [packet["prompt"]]
    elif route == "named":
        cases = json.loads((D / "owners" / (name + "-brief.json")).read_text())
        parts += [
            "For every supplied case decide whether the expected value holds. Use defect or guarded. "
            'Return only one JSON object mapping each case ID to {"status":"defect or guarded","line":integer}.',
            json.dumps(cases),
        ]
        for comp in sorted({c["component"] for c in cases}):
            parts.append(comp + "\n" + evidence(repo, comp)[2])
    else:
        parts.append(
            "Find concrete behavioral regressions without a target list. Check similar working behaviors. "
            'Return one JSON object with findings (each has component "relative/path.py::function", line, '
            'status "defect" or "guarded", and behavior giving example inputs and expected/actual result) '
            "and gaps (an array of unverified areas). Do not speculate about security."
        )
    if arm != "plain" and not packet_mode:
        tree = MAIN if arm == "main" else PACKAGE
        if route == "blind" and arm == "candidate":
            opts = ["--scope", "public-api"] if os.environ.get("MATRIX_PUBLIC_API") == "1" else []
            result = require(
                cli(tree, repo, "review", "discover", "--ref", sha, "--budget", "8", "--timeout", "8", *opts)
            )
            save(out / "discovery.json", result)
            if "review_input" in result:
                parts.append(
                    "Two isolated replays at the review SHA produced the following public examples. "
                    "Check the separate static leads against the function bodies before judging them. Use replay observations first. Include distinct defective and working behaviors for the "
                    "same functions when supported. Use each exact example line and path::function. "
                    "Report unverified areas as gaps. Deliver the requested JSON directly.\n"
                    + json.dumps(result["review_input"], ensure_ascii=False)
                )
            else:
                parts.append(
                    "LCB discovery: "
                    + json.dumps(
                        {
                            "findings": result["findings"][:40],
                            "gaps": dict(Counter(g["reason"] for g in result["gaps"])),
                        }
                    )[:16000]
                )
        else:
            result = require(cli(tree, repo, "review", "start", "--ref", sha, "--budget", "24"))
            parts.append(
                "LCB inventory: "
                + json.dumps([{"path": a["path"], "roles": a.get("roles")} for a in result["areas"][:24]])
            )
    prompt = "\n\n".join(parts)
    row["prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest()
    if arm == "candidate":
        plan = {
            "goal": "Functional behavior review",
            "mode": "review",
            "opencode": {"server": SERVER, "max_attempts": 1},
            "tasks": [{"id": "audit", "prompt": prompt, "verify": [sys.executable, str(HERE / "judge.py"), "reply"]}],
        }
        if packet_mode:
            plan["opencode"]["packet_only"] = True
            if route == "blind" and os.environ.get("MATRIX_BLIND_VARIANT"):
                plan["opencode"]["packet_variant"] = os.environ["MATRIX_BLIND_VARIANT"]
        save(out / "plan.json", plan)
        require(cli(PACKAGE, repo, "run", "start", "--plan", out / "plan.json"))
        rc, result = cli(PACKAGE, repo, "run", "drive", "--wait-seconds", str(seconds(deadline)), timeout=360)
        save(out / "workflow.json", result)
        state = result["run"]
        claim = state["claim"] or state["completed"].get("audit", {})
        attempt = (claim.get("attempts") or [{}])[-1]
        text = attempt.get("text", "")
        if packet_mode:
            reply = out / "raw-reply.txt"
            reply.write_text(text)
            if not rc:
                expanded = require(
                    cli(
                        PACKAGE,
                        repo,
                        "review",
                        "expand",
                        "--packet",
                        out / "packet.json",
                        "--run-result",
                        out / "workflow.json",
                    )
                )
                text = expanded["text"]
        (out / "answer.txt").write_text(text)
        if rc:
            raise ValueError(result.get("reason") or result["status"])
    else:
        if time.monotonic() >= deadline:
            raise ValueError("wait_timeout")
        text = turn(repo, prompt, deadline)
        (out / "answer.txt").write_text(text)


def score(arm, route, name, repo, out, row):
    corpus = owner(name)
    path = out / "answer.txt"
    text = path.read_text() if path.exists() else ""
    try:
        model = findings.decode_review_json(text)
    except ValueError:
        model = {}
        row["format_error"] = bool(text)
    if route == "blind":
        # Since P10.U7, `review expand` keeps model-authored `extra` items out of `findings` and lists them in
        # `unverified_extra` (provenance `source_inspected_only`). Only `findings` are scored as proposals; the
        # unverified items are recorded separately so a report can count them without scoring them as replayed.
        row["proposals"] = model.get("findings", []) if isinstance(model.get("findings"), list) else []
        row["gaps"] = model.get("gaps", []) if isinstance(model.get("gaps"), list) else []
        extra = model.get("unverified_extra")
        row["unverified_extra"] = extra if isinstance(extra, list) else []
        return
    sha = corpus["sha"]
    probes = []
    labels = {}
    for c in corpus["cases"]:
        pred = model.get(c["id"])
        line = pred.get("line") if isinstance(pred, dict) else None
        status = pred.get("status") if isinstance(pred, dict) else None
        lo, hi, _ = evidence(repo, c["component"])
        valid = type(line) is int and lo <= line <= hi and status in ("defect", "guarded")
        labels[c["id"]] = {"truth": c["truth"], "raw": status if valid else "unresolved", "final": "unresolved"}
        if valid:
            probes.append({"case": c["id"], "citations": [c["component"].split("::")[0] + ":" + str(line)]})
    if arm == "plain":
        for item in labels.values():
            item["final"] = item["raw"]
    elif arm == "main":
        adapter = out / "reviewer.py"
        adapter.write_text("import json\nprint(json.dumps(" + repr({"sha": sha, "proposals": probes}) + "))\n")
        _, judged = cli(
            MAIN,
            repo,
            "review",
            "check",
            "--ref",
            sha,
            "--contract",
            D / "owners" / (name + "-contract.json"),
            "--reviewer",
            adapter,
            "--output",
            out / "judged",
        )
        for finding in judged.get("findings", []):
            for case in finding["cases"]:
                labels[case["id"]]["final"] = case["status"]
        row["workflow_verdict"] = judged.get("status", judged.get("code"))
    else:
        response = out / "response.json"
        save(response, {"sha": sha, "text": text})
        _, judged = cli(
            PACKAGE,
            repo,
            "review",
            "report",
            "--ref",
            sha,
            "--contract",
            D / "owners" / (name + "-contract.json"),
            "--response",
            response,
        )
        save(out / "receipt.json", judged)
        row["workflow_verdict"] = judged.get("status", judged.get("code"))
        for key, item in judged.get("results", {}).items():
            labels[key]["final"] = item["outcome"]
    row["labels"] = labels
    row["extra_predictions"] = sorted(model.keys() - labels.keys())
    correct = all(v["truth"] == v["final"] for v in labels.values()) and not row["extra_predictions"]
    row["false_accept"] = row.get("workflow_verdict") == "accepted" and not correct
    row["pass"] = correct and "failure" not in row and (arm != "candidate" or row["workflow_verdict"] == "accepted")
