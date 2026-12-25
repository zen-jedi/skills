"""The short snapshot is a pointer to the exact full result, including incomplete coverage."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from types import SimpleNamespace

import pytest

from conftest import SCRIPTS_DIR, git_run, init_git_repo

sys.path.insert(0, str(SCRIPTS_DIR))

from lib import review_output  # noqa: E402
from lib.git_ops import LcbError  # noqa: E402


@pytest.mark.parametrize("command", [
    ("review", "start"),
    ("goldfish", "pack", "--pretty"),
    ("review", "start", "--budget", "0"),
    ("review", "start", "--polyglot", "--budget", "0"),
    ("review", "start", "--shard-size", "2"),
    ("review", "start", "--shard-size", "2", "--shard", "0", "--budget", "1", "--pretty"),
])
def test_full_file_matches_normal_stdout_and_summary_counts(tmp_path, run_lcb, command):
    root = init_git_repo(tmp_path / "repo", files={
        "a.py": "import b\nb.f()\n", "b.py": "def f(): pass\n", "c.py": "# code\n",
        "d.go": "package d\n", "é.py": "# UTF-8\n", "guide.md": "# Notes\n",
    })
    args = ("--repo", str(root), *command, "--ref", "HEAD")
    normal = run_lcb(*args, cwd=tmp_path)
    assert normal.returncode == 0, normal.stdout
    full = json.loads(normal.stdout)
    dest = tmp_path / "карта.json"
    assert not dest.exists()
    result = run_lcb(*args, "--compact", dest.name, cwd=tmp_path)
    assert result.returncode == 0, result.stdout
    data = dest.read_bytes()
    assert data == normal.stdout.encode()
    assert len(result.stdout.encode()) <= 50_000
    summary = json.loads(result.stdout)
    assert summary["format"] == "review-summary-v1"
    assert summary["full_json"] == {"path": str(dest), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    for key in ("ok", "sha", "status", "budget", "inspected"):
        assert summary[key] == full[key]
    for key in ("areas", "packages", "edges", "remaining", "shard_excluded", "polyglot_pending"):
        assert summary["counts"][key] == len(full.get(key, []))
    assert summary["area_statuses"] == Counter(a["status"] for a in full["areas"])
    assert summary["area_reasons"] == Counter(a["reason"] for a in full["areas"] if a["reason"])
    assert summary["edge_kinds"] == Counter(e["kind"] for e in full["edges"])
    assert [a["path"] for a in summary["top_areas"]] == [a["path"] for a in full["areas"]]
    assert "areas" not in summary and "edges" not in summary and "remaining" not in summary
    if "--shard-size" in command:
        assert summary["shards"]["coverage"] == full["shards"]["coverage"]
        assert "shards" not in summary["shards"]
    if "--shard" in command:
        assert summary["counts"]["shard_excluded"] > 0 and summary["counts"]["remaining"] > 0
        assert summary["blob_reads"] == len(full["blob_reads"]) == 1
        assert summary["shards"]["selected"]["shard_id"] == full["shards"]["selected"]["shard_id"]
        assert "paths" not in summary["shards"]["selected"]
    else:
        assert summary["blob_reads"] == full["blob_reads"]
    assert not git_run(root, "status", "--porcelain").stdout


@pytest.mark.parametrize("options", [(), ("--no-scope",), ("--spec", "foo", "--ref", "HEAD")])
def test_compact_requires_goldfish_snapshot(temp_repo, tmp_path, run_lcb, options):
    dest = tmp_path / "map.json"
    result = run_lcb("--repo", str(temp_repo), "goldfish", "pack", *options, "--compact", str(dest))
    assert result.returncode == 2 and json.loads(result.stdout)["code"] == "cli_error"
    assert not dest.exists() and not (temp_repo / ".lcb").exists()


def test_refuse_existing_files_and_paths_inside_checkout(temp_repo, tmp_path, run_lcb):
    old = tmp_path / "kept"
    old.write_bytes(b"keep")
    alias = tmp_path / "alias"
    alias.symlink_to(temp_repo, target_is_directory=True)
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "absent")
    for path in (old, temp_repo / "x", alias / "x", dangling, tmp_path / "absent" / "x"):
        result = run_lcb("--repo", str(temp_repo), "review", "start", "--ref", "HEAD", "--compact", str(path))
        assert result.returncode == 2 and json.loads(result.stdout)["code"] == "invalid_snapshot_output"
    assert old.read_bytes() == b"keep" and dangling.is_symlink()
    assert not (temp_repo / "x").exists() and not (tmp_path / "absent").exists()


def _large_snapshot():
    paths = ["\x01😃" * 450 + str(i) for i in range(100)]
    areas = [dict(path=p, priority=0, status="deferred", reason="budget_exhausted", consumers=[]) for p in paths]
    return dict(ok=True, sha="a" * 40, status="partial", budget=0, inspected=0, blob_reads=0,
                areas=areas, remaining=paths, edges=[], packages=[], polyglot_pending=[])


def test_pretty_summary_bounds_escaped_paths_without_losing_any_in_file(tmp_path, capsys):
    snapshot = _large_snapshot()
    args = SimpleNamespace(pretty=True, compact=tmp_path / "snapshot.json")
    review_output.emit_snapshot(tmp_path / "repo", args, snapshot)
    output = capsys.readouterr().out
    summary = json.loads(output)
    assert len(output.encode()) <= 50_000
    assert len((json.dumps(summary, indent=2, ensure_ascii=True) + "\n").encode()) <= 50_000
    assert 0 < len(summary["top_areas"]) < 10
    assert summary["counts"]["remaining"] == 100
    assert json.loads(args.compact.read_bytes()) == snapshot


@pytest.mark.parametrize("failure", ["race", "recheck", "fsync"])
def test_failed_publication_leaves_no_temporary_file_or_success(tmp_path, monkeypatch, capsys, failure):
    dest = tmp_path / "snapshot.json"

    def fail(*args):
        if failure == "race":
            dest.write_bytes(b"other writer")
            raise FileExistsError
        if failure == "recheck":
            raise LcbError("git metadata changed", code="unexpected_commondir")
        raise OSError("disk full")

    if failure == "recheck":
        monkeypatch.setattr(review_output, "recheck_git_dirs", fail)
    else:
        monkeypatch.setattr(review_output.os, "link" if failure == "race" else "fsync", fail)
    with pytest.raises(LcbError) as err:
        review_output.emit_snapshot(tmp_path / "repo", SimpleNamespace(pretty=False, compact=dest), _large_snapshot())
    assert err.value.code == ("unexpected_commondir" if failure == "recheck" else "invalid_snapshot_output")
    assert not capsys.readouterr().out
    if failure == "race":
        assert list(tmp_path.iterdir()) == [dest] and dest.read_bytes() == b"other writer"
    else:
        assert not list(tmp_path.iterdir())


def test_goldfish_ref_equals_leaves_embedded_cli_untouched(temp_repo, tmp_path, clean_home):
    tools = temp_repo / "tools"
    shutil.copytree(SCRIPTS_DIR, tools, ignore=shutil.ignore_patterns("__pycache__"))
    env = dict(os.environ, HOME=str(clean_home))
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    dest = tmp_path / "map.json"
    result = subprocess.run(
        [sys.executable, str(tools / "lcb.py"), "goldfish", "pack", "--ref=HEAD", "--compact", str(dest)],
        cwd=temp_repo, env=env, capture_output=True,
    )
    assert result.returncode == 0, result.stdout
    assert dest.is_file()
    assert not list(tools.rglob("__pycache__"))


@pytest.mark.parametrize("pretty", [False, True])
@pytest.mark.parametrize("last", ["🚀", "\udcfe"])
def test_compact_hashes_exact_bytes_without_reading_back_the_report(
    tmp_path, monkeypatch, capsys, pretty, last,
):
    # An unencodable filename after the first block makes even earlier Unicode
    # use the CLI's ASCII fallback. Neither the prefix nor its hash may survive.
    report = {"rows": ["путь/🚀" * 30000, "after", last]}
    dest = tmp_path / "report.json"
    args = SimpleNamespace(compact=dest, pretty=pretty)

    def write_only(*args, **kwargs):
        file = new_file(*args, **kwargs)
        assert not file.readable(), "compact output must not need a second pass over the file"
        return file

    new_file = review_output.tempfile.NamedTemporaryFile
    monkeypatch.setattr(review_output.tempfile, "NamedTemporaryFile", write_only)
    review_output.emit_report(tmp_path / "repo", args, report, lambda _, meta: {"full_json": meta})
    fmt = {"indent": 2} if pretty else {"separators": (",", ":")}
    expected = (json.dumps(report, ensure_ascii=last == "\udcfe", **fmt) + "\n").encode("utf-8")
    assert dest.read_bytes() == expected
    assert json.loads(capsys.readouterr().out)["full_json"] == {
        "path": str(dest), "bytes": len(expected), "sha256": hashlib.sha256(expected).hexdigest(),
    }
    assert list(tmp_path.iterdir()) == [dest]


def test_failed_block_write_does_not_publish_a_partial_report(tmp_path, monkeypatch, capsys):
    dest = tmp_path / "report.json"
    write_json = review_output._write_full_json

    def interrupted(stream, report, pretty):
        write = stream.write

        def write_first_block_only(block):
            if stream.tell():
                raise OSError("disk full after first block")
            return write(block)

        stream.write = write_first_block_only
        return write_json(stream, report, pretty)

    monkeypatch.setattr(review_output, "_write_full_json", interrupted)
    with pytest.raises(LcbError, match="disk full after first block") as err:
        review_output.emit_report(tmp_path / "repo", SimpleNamespace(compact=dest),
                                  {"path": "x" * 150000}, lambda _, meta: meta)
    assert err.value.code == "invalid_snapshot_output"
    assert not capsys.readouterr().out and not list(tmp_path.iterdir())


@pytest.mark.parametrize("pretty", [False, True])
def test_full_report_is_written_before_the_last_row_is_visited(tmp_path, pretty):
    # The old writer split one fully serialized string into small writes.
    # Counting writes alone would let it pass.
    row = {"файл": 'src/🚀"\\\n.py', "value": [1.5, -0.0, True, None, {}, []]}
    rows = [row] * 4096

    class ObservedRows(list):
        def __iter__(self):
            for index, item in enumerate(super().__iter__()):
                if index == len(self) - 1:
                    assert stream.tell() > 0, "the encoder consumed every row before starting to write"
                yield item

    dest = tmp_path / "full.json"
    with dest.open("wb") as stream:
        size, digest = review_output._write_full_json(stream, {"rows": ObservedRows(rows)}, pretty)
    fmt = {"indent": 2} if pretty else {"separators": (",", ":")}
    expected = (json.dumps({"rows": rows}, ensure_ascii=False, **fmt) + "\n").encode()
    assert dest.read_bytes() == expected
    assert (size, digest) == (len(expected), hashlib.sha256(expected).hexdigest())


@pytest.mark.parametrize("pretty", [False, True])
def test_stream_splits_long_tokens_and_restarts_for_a_late_invalid_key(tmp_path, pretty):
    report = {"начало": ["🚀" * 70000, "a\nb", 0], "tail": {"\udcff": None}}
    dest = tmp_path / "streamed.json"

    class LimitedWriter:
        def write(self, data):
            assert 0 < len(data) <= 65536
            return stream.write(data)

        def __getattr__(self, name):
            return getattr(stream, name)

    with dest.open("wb") as stream:
        size, digest = review_output._write_full_json(LimitedWriter(), report, pretty)
    fmt = {"indent": 2} if pretty else {"separators": (",", ":")}
    expected = (json.dumps(report, ensure_ascii=True, **fmt) + "\n").encode()
    assert dest.read_bytes() == expected
    assert (size, digest) == (len(expected), hashlib.sha256(expected).hexdigest())


def test_preview_stops_counting_when_a_nested_row_exceeds_the_limit():
    class OversizedRow(list):
        def __iter__(self):
            yield "x" * 4097
            pytest.fail("the preview kept serializing an omitted row")

    assert review_output._preview([OversizedRow([1])]) == {"items": [], "omitted": 1}


@pytest.mark.parametrize("pretty", [False, True])
def test_small_json_tokens_are_batched_before_utf8_encoding(monkeypatch, pretty):
    """Count direct token encodings so a per-token conversion regression fails deterministically."""
    encoder = review_output.json_encoder(pretty=pretty, ensure_ascii=False)
    original = encoder.iterencode
    conversions = 0

    class Token(str):
        def encode(self, *args, **kwargs):
            nonlocal conversions
            conversions += 1
            return super().encode(*args, **kwargs)

    monkeypatch.setattr(encoder, "iterencode", lambda obj: map(Token, original(obj)))
    monkeypatch.setattr(review_output, "json_encoder", lambda **kwargs: encoder)
    report = {"rows": [{"city": "Алматы", "n": n, "flag": n % 2 == 0} for n in range(500)]}
    blocks = list(review_output._json_blocks(report, pretty, False))
    fmt = {"indent": 2} if pretty else {"separators": (",", ":")}
    assert b"".join(blocks) == (json.dumps(report, ensure_ascii=False, **fmt) + "\n").encode()
    assert conversions <= len(blocks) < len(report["rows"])


def test_long_unicode_token_between_batches_keeps_order_and_byte_limit():
    report = {"head": [1, 2, 3], "text": "🐟" * 40000, "tail": ["ё", "\n", None]}
    blocks = list(review_output._json_blocks(report, False, False))
    assert all(0 < len(block) <= 65536 for block in blocks)
    expected = json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n"
    assert b"".join(blocks) == expected.encode()


def test_short_string_previews_skip_the_extra_encoder(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("a bounded string preview should not need another JSON pass")

    monkeypatch.setattr(review_output, "json_encoder", unexpected)
    rows = ["🐟" * 66, "a" * 68, "ё" * 68, "\n" * 68, '"' * 68, "omitted"]
    assert review_output._preview(rows) == {"items": rows[:5], "omitted": 1}


@pytest.mark.parametrize(
    "row", ["a" * 4088, "a" * 4089, "🐟" * 341, {"key": ["🐟" * 342]}],
    ids=["exact-limit", "one-over", "surrogate-pairs", "nested"],
)
def test_preview_falls_back_to_exact_escaped_size(row):
    rows = [row]
    size = len(json.dumps(rows, indent=2, ensure_ascii=True))
    expected = rows if size <= 4096 else []
    assert review_output._preview(rows) == {"items": expected, "omitted": 1 - len(expected)}
