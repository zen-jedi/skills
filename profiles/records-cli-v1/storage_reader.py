"""Read a store written by the candidate through the owner's requested public format."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path


def read_store(path, kind):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing regular store")
    if kind == "sqlite":
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("SELECT type FROM sqlite_master WHERE name='records' COLLATE NOCASE").fetchone() != (
                "table",
            ):
                raise ValueError("missing records table")
            fields = {r[1].lower(): r[2].upper() for r in db.execute("PRAGMA table_info(records)")}
            if fields.get("id") != "TEXT" or fields.get("value") != "TEXT":
                raise ValueError("expected TEXT id and value")
            return [dict(id=k, value=v) for k, v in db.execute("SELECT id,value FROM records LIMIT 3")]
    text = path.read_text(encoding="utf-8")
    if kind == "jsonl":
        return [json.loads(line) for line in text.splitlines()]
    if kind == "json":
        return json.loads(text)
    raise ValueError("unsupported storage format")


def main():
    request = json.load(sys.stdin)
    store = Path("/tmp/records.store")
    source = Path("/tmp/records-input.jsonl")
    rows = request["records"]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-E", "-S", "-B", "/snapshot/records.py", "--store", str(store), "import", str(source)],
        cwd="/tmp",
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=8,
    )
    if result.returncode:
        return {"error": "import_failed", "exit": result.returncode}
    try:
        observed = read_store(store, request["format"])
        if not isinstance(observed, list) or len(observed) != len(rows):
            return {"error": "unexpected_row_count"}
        return {"rows": sorted(observed, key=lambda row: row["id"])}
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError) as exc:
        return {"error": str(exc)[:256]}


if __name__ == "__main__":
    print(json.dumps(main()))
