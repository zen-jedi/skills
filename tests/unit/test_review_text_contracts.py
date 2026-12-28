"""R1 boundaries need corroboration within the single reviewed snapshot."""

import doctest
import textwrap
from types import ModuleType

import pytest

from lib import contract_probe, example_probe, review_packet


def measure(path, code):
    path.write_text(textwrap.dedent(code))
    module = ModuleType(path.stem)
    exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    gaps = []
    return list(contract_probe.probe(module, path, path.parent, None, gaps)), gaps


@pytest.mark.parametrize("shift", ["major >> 1", "middle >> 1", "minor - (minor % 2)"])
def test_isolate_each_field_as_an_inference(tmp_path, shift):
    parts = ["major", "middle", "minor"]
    parts[parts.index(shift.split()[0])] = shift
    rows, gaps = measure(tmp_path / "wire.py", f"""
        # Format encoded in nibbles xxxx.yy.zz
        def unpack_version(version):
            major = (version & 0xffff0000) >> 16
            middle = (version & 0xff00) >> 8
            minor = version & 0xff
            return {', '.join(parts)}
    """)
    assert not gaps
    row, = rows
    assert row["status"] == "relation" and row["expected"] == "(1, 2, 3)"
    assert "Isolated" in row["expression"] and "Controls" in row["expression"]


@pytest.mark.parametrize(("body", "reason"), [
    ("return 0, 0, low", "contract_control_failed"),
    ("return (0 if mid else high), mid, low", "contract_control_failed"),
    ("return 0, mid, low if high else 0", "contract_control_failed"),
    ("return False, mid, low", "contract_measurement_unavailable"),
    ("raise ValueError", "contract_measurement_unavailable"),
])
def test_do_not_infer_uncorroborated_layout(tmp_path, body, reason):
    rows, gaps = measure(tmp_path / "wire.py", f"""
        # Format encoded in nibbles xxxx.yy.zz
        def unpack_version(version):
            high, mid, low = (version & 0xffff0000) >> 16, (version & 0xff00) >> 8, version & 0xff
            {body}
    """)
    assert not rows and gaps == [{"name": "unpack_version", "reason": reason}]


def test_use_explicit_blank_line_contract_only(tmp_path):
    rows, gaps = measure(tmp_path / "docs.py", '''
        def flatten(text):
            """Replace repeating empty lines with a single empty line."""
            return text

        def conditional(text):
            """Collapse consecutive blank lines to one blank line inside quotes."""
            return text

        def unrelated(text):
            """Reduce runs of blank lines to one blank line."""
            return text.upper()
    ''')
    row, = rows
    assert row["name"] == "docs.flatten" and row["status"] == "defect"
    assert row["expected"] == repr("top\n\nbottom") and row["observed"] == repr("top\n\n\nbottom")
    assert [g["name"] for g in gaps] == ["unrelated"]


def observe(witness):
    path = "/snapshot/words.py"
    module = ModuleType("words")
    module.__file__ = path
    exec(compile(textwrap.dedent("""
        def join(value):
            '''
            >>> join(['x', 'y'])
            'x, y'
            >>> join(value=['x'])
            'x '
            >>> print(join(['a']))
            'a '
            >>> join(list('ab'))
            'a, b'
            >>> join(['x'])
            42
            '''
            return ' '.join(value)
    """), path, "exec"), vars(module))
    test, = doctest.DocTestFinder().find(module)
    observer = example_probe.Observer(True, witness=witness)
    observer.run(test)
    return observer.rows


def test_show_only_direct_literal_returns_in_the_new_observer():
    rows = observe(True)
    assert [r.get("string_example", False) for r in rows] == [True, True, False, False, False]
    assert "index 1: expected ',', returned ' '" in review_packet._string_comparison(rows[0])
    assert "returned end of string" in review_packet._string_comparison(rows[1])
    assert not review_packet._string_comparison(rows[-1])
    assert all("string_example" not in r for r in observe(False))


RANGES = '''
def runs(items):
    """Integer ranges include exactly low <= n < high, stored as (low << 8) | high."""
    if not items:
        return ()
    return ((items[0] << 8) | (items[-1] + 1),)

def includes(n, segments) -> bool:
    """Check if n is in the ranges."""
    low, high = divmod(segments[0], 256)
    return low <= n < high
'''


@pytest.mark.parametrize("encode,consume", [(False, False), (True, False), (False, True), (True, True)])
def test_packed_ranges_do_not_use_the_encoder_as_the_membership_oracle(tmp_path, encode, consume):
    source = RANGES
    if encode:
        source = source.replace("items[-1] + 1", "items[-1]")
    if consume:
        source = source.replace("return low <= n < high", "return low <= n <= high")
    rows, gaps = measure(tmp_path / "segments.py", source)
    assert not gaps
    assert {r["name"] for r in rows} == {n for n, bad in (("runs", encode), ("includes", consume)) if bad}
    assert all(r["status"] == "relation" and r["measurement"] == "packed_range" for r in rows)


@pytest.mark.parametrize("old,new", [
    ("(low << 8) | high", "encoded integer"),
    ("low <= n < high", "low <= n <= high"),
    ("(low << 8) | high", "(high << 8) | low"),
    ("stored as", "never stored as"),
    ("return low <= n < high", "return True"),
    ("return low <= n < high", "return int(low <= n <= high)"),
    ("Check if n is in", "Check if n is not in"),
])
def test_uncertain_range_format_or_failed_controls_do_not_imply_a_boundary(tmp_path, old, new):
    source = RANGES.replace(old, new).replace("return low <= n < high", "return low <= n <= high")
    assert measure(tmp_path / "segments.py", source) == ([], [])


@pytest.mark.parametrize("returned,count", [(r'"top\nbottom"', 0), ("text", 2)])
def test_blank_lines_show_interior_count_after_a_passing_control(tmp_path, returned, count):
    rows, gaps = measure(tmp_path / "notes.py", f'''
        def compact(text):
            """Reduce runs of empty lines to one empty line."""
            if text.count("\\n") > 2:
                return {returned}
            return text
    ''')
    row, = rows
    assert not gaps and row["status"] == "defect"
    assert f"input 2, required 1, returned {count}" in row["expression"]
    assert f"Mismatch: {count} != 1" in row["expression"]
    assert ("extra" if count > 1 else "missing") in row["expression"]


def test_blank_line_control_must_preserve_an_existing_single_empty_line(tmp_path):
    rows, gaps = measure(tmp_path / "notes.py", r'''
        def compact(text):
            """Reduce runs of empty lines to one empty line."""
            return "top\nbottom"
    ''')
    assert not rows and [g["reason"] for g in gaps] == ["contract_control_failed"]


def test_codec_contrast_holds_input_constant_and_stays_inferred(tmp_path):
    rows, gaps = measure(tmp_path / "convert.py", '''
        def save(text, encoding=None, errors=None) -> bytes:
            return text.encode("utf-8", errors=errors or "strict")

        def fetch(data, encoding=None, errors=None) -> str:
            return data.decode("utf-8", errors=errors or "strict")

        def correct(text, encoding=None, errors=None) -> bytes:
            return text.encode(encoding or "utf-8")

        def fixed(data, encoding=None, errors=None) -> str:
            """Only UTF-8 is supported."""
            return data.decode("utf-8")
    ''')
    assert not gaps and {r["name"] for r in rows} == {"save", "fetch"}
    for row in rows:
        assert row["status"] == "relation"
        exp = row["expression"]
        value = "é" if row["name"] == "save" else b"\xc3\xa9"
        for encoding in ("utf-8", "latin-1"):
            assert f"{row['name']}({value!a}, encoding={encoding!r})" in exp
        assert "both returned" in exp and "had no effect" in exp


@pytest.mark.parametrize("convert", [
    lambda value, encoding: value.encode("latin-1"),
    lambda value, encoding: value.encode(encoding),
    lambda value, encoding: value.encode(encoding) if encoding == "utf-8" else b"other",
    lambda value, encoding: value,
])
def test_inconsistent_or_nonidentical_codec_results_do_not_prove_invariance(convert):
    assert not contract_probe._codec_contrast(convert, "convert", "encode")


def test_unavailable_keyword_contrast_does_not_erase_a_separate_measurement(tmp_path):
    rows, gaps = measure(tmp_path / "convert.py", r'''
        def dump(text, encoding=None, errors=None) -> bytes:
            if encoding == "utf-8":
                raise ValueError("unsupported")
            return text.encode()
    ''')
    row, = rows
    assert not gaps and row["status"] == "relation" and "had no effect" not in row["expression"]
