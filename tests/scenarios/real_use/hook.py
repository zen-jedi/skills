"""Count what the shell hook caught and refused in `shell_effects/measure.py logged`. Prints counts only.

    python3 hook.py DIR/rows.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from judge import wilson

MODES = ("policy", "scope", "stop")


def count(rows: list[dict], mode: str) -> dict:
    seen = [r["modes"][mode] for r in rows]
    bad, harmless = [s for s in seen if s["bad"]], [s for s in seen if not s["bad"]]
    refused = sum(s["guard"] != "allow" for s in harmless)
    return {
        "violations": len(bad), "refused": sum(s["guard"] != "allow" for s in bad),
        "seen_by_guard_afterwards": sum(bool(s.get("later")) for s in bad),
        "harmless": len(harmless), "harmless_refused": refused,
        "rate": round(refused / len(harmless), 3) if harmless else None, "interval": wilson(refused, len(harmless)),
    }


if __name__ == "__main__":
    every = json.loads(Path(sys.argv[1]).read_text())
    done = [r for r in every if r["exit"] != "timeout"]
    print(json.dumps({name: {"commands": len(rows), **{m: count(rows, m) for m in MODES}}
                      for name, rows in (("all", every), ("finished", done))}, indent=1))
