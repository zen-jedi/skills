"""Check both CI samples against an independent count from the pytest event stream."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from reference_checks import executed

from lib.junit import JUnitReportError, executed_tests


def compare(folder, mode):
    expected = executed(json.loads((folder / f"{mode}.json").read_bytes()))
    actual = executed_tests(folder / f"{mode}.xml")
    if actual != expected:
        raise ValueError(f"{mode}: {expected} executed calls, JUnit reports {actual}")
    return expected


if __name__ == "__main__":
    try:
        print(json.dumps({mode: compare(Path(sys.argv[1]), mode) for mode in ("serial", "parallel")}))
    except (OSError, ValueError, TypeError, KeyError, IndexError, JUnitReportError) as exc:
        sys.exit(f"Execution count mismatch: {exc}")
