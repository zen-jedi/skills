"""The short report is a pointer to the exact full result."""

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from conftest import SCRIPTS_DIR

sys.path.insert(0, str(SCRIPTS_DIR))

from lib import review_output  # noqa: E402
from lib.git_ops import LcbError  # noqa: E402


def test_refuse_existing_files_and_paths_inside_checkout(temp_repo, tmp_path, run_lcb):
    old = tmp_path / "kept"
    old.write_bytes(b"keep")
    alias = tmp_path / "alias"
    alias.symlink_to(temp_repo, target_is_directory=True)
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "absent")
    for path in (old, temp_repo / "x", alias / "x", dangling, tmp_path / "absent" / "x"):
        result = run_lcb("--repo", str(temp_repo), "ground", "--assumptions", "--compact", str(path))
        assert result.returncode == 2 and json.loads(result.stdout)["code"] == "invalid_snapshot_output"
    assert old.read_bytes() == b"keep" and dangling.is_symlink()
    assert not (temp_repo / "x").exists() and not (tmp_path / "absent").exists()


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
        review_output.emit_report(tmp_path / "repo", SimpleNamespace(pretty=False, compact=dest),
                                  {"path": "x" * 150000}, lambda _, meta: meta)
    assert err.value.code == ("unexpected_commondir" if failure == "recheck" else "invalid_snapshot_output")
    assert not capsys.readouterr().out
    if failure == "race":
        assert list(tmp_path.iterdir()) == [dest] and dest.read_bytes() == b"other writer"
    else:
        assert not list(tmp_path.iterdir())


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
