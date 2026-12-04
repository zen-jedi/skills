"""Create the published addendum for the two colliding IDs in the frozen boltons fixture."""

import argparse
import collections
import hashlib
import json
from pathlib import Path

from prepare import save


def prepare_addendum(root):
    output = root / "correction"
    output.mkdir()
    (output / "work").mkdir()
    for name in ("sources", "control"):
        (output / name).symlink_to(root / name, target_is_directory=True)
    owners = output / "owners"
    owners.mkdir()
    rows = json.loads((root / "owners/review-oracles.json").read_text())
    corpus = next(r for r in rows if r["project"] == "boltons")
    counts = collections.Counter(c["id"] for c in corpus["cases"])
    replacements = {}
    for case in corpus["cases"]:
        old = case["id"]
        if counts[old] > 1:
            new = hashlib.sha256((old + "/" + case["component"]).encode()).hexdigest()[:10]
            replacements[(old, case["component"])] = new
            case["id"] = case["cause"] = new
            if case["truth"] == "guarded":
                case["counterexample"] = {"unexpected_result": new}
    assert len(replacements) == 4 and len({c["id"] for c in corpus["cases"]}) == 14
    save(owners / "review-oracles.json", rows)
    for suffix in ("contract", "brief"):
        filename = "boltons-" + suffix + ".json"
        data = json.loads((root / "owners" / filename).read_text())
        for c in data["cases"] if suffix == "contract" else data:
            new = replacements.get((c["id"], c["component"]))
            if new:
                c["id"] = new
                if suffix == "contract":
                    c["cause"] = new
                    if isinstance(c["counterexample"], dict) and "unexpected_result" in c["counterexample"]:
                        c["counterexample"] = {"unexpected_result": new}
        save(owners / filename, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    prepare_addendum(parser.parse_args().workspace.resolve())
