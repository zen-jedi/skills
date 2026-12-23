"""Create the published addendum for the two colliding IDs in the frozen boltons fixture."""

import argparse
import json
from pathlib import Path

from prepare import order_cases, save, write_cases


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
    ordered = order_cases(corpus["cases"], repeat=True)
    save(owners / "review-oracles.json", rows)
    write_cases(owners, corpus, ordered)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    prepare_addendum(parser.parse_args().workspace.resolve())
