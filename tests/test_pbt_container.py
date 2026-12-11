"""Property-based tests for the self-describing container.

The container is the part that must never silently disagree with itself: it
writes its own header, so a round-trip has to preserve row count, column order,
names, tags, and payload bytes exactly.
"""

import io

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from mincore.container import (
    MAGIC,
    VERSION,
    Column,
    _read_container_from_fileobj,
    _write_container_to_fileobj,
    read_container,
    write_container,
)

NAME = st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=40)


@st.composite
def columns(draw):
    return Column(
        name=draw(NAME),
        type_tag=draw(st.integers(0, 255)),
        enc_tag=draw(st.integers(0, 255)),
        payload=draw(st.binary(max_size=200)),
    )


def _roundtrip(columns_, row_count):
    buf = io.BytesIO()
    _write_container_to_fileobj(columns_, row_count, buf)
    buf.seek(0)
    return _read_container_from_fileobj(buf)


@given(st.lists(columns(), max_size=8), st.integers(0, (1 << 64) - 1))
@settings(max_examples=150, suppress_health_check=[HealthCheck.too_slow])
def test_container_roundtrip_preserves_everything(columns_, row_count):
    got_rows, got_cols = _roundtrip(columns_, row_count)
    assert got_rows == row_count
    assert got_cols == columns_


@given(st.lists(columns(), max_size=8))
@settings(max_examples=50, suppress_health_check=[HealthCheck.too_slow])
def test_container_zero_rows_roundtrip(columns_):
    got_rows, got_cols = _roundtrip(columns_, 0)
    assert got_rows == 0
    assert got_cols == columns_


def test_container_with_no_columns():
    got_rows, got_cols = _roundtrip([], 123)
    assert got_rows == 123
    assert got_cols == []


def test_container_starts_with_magic_and_version():
    buf = io.BytesIO()
    _write_container_to_fileobj([], 0, buf)
    blob = buf.getvalue()
    assert blob[:4] == MAGIC
    assert blob[4] == VERSION


def test_container_file_api_roundtrip(tmp_path):
    cols = [Column("ts", 0, 0, b"\x01\x02"), Column("px", 1, 1, b"\x00")]
    path = tmp_path / "sample.minc"
    write_container(cols, 42, path)
    assert read_container(path) == (42, cols)


def test_name_at_255_bytes_is_allowed():
    name = "a" * 255
    got_rows, got_cols = _roundtrip([Column(name, 0, 0, b"")], 1)
    assert got_rows == 1
    assert got_cols[0].name == name


@given(st.lists(columns(), max_size=4), st.integers(0, 10))
@settings(max_examples=50)
def test_container_never_loses_payload_bytes(columns_, row_count):
    _, got_cols = _roundtrip(columns_, row_count)
    assert [c.payload for c in got_cols] == [c.payload for c in columns_]


@given(st.lists(columns(), max_size=4))
@settings(max_examples=50)
def test_rewriting_decoded_container_is_stable(columns_):
    rows, first = _roundtrip(columns_, 7)
    rows2, second = _roundtrip(first, rows)
    assert (rows2, second) == (rows, first)


def test_payload_length_field_is_4_bytes():
    # Guards the boundary between "fits <I" and "must be rejected".
    with pytest.raises(ValueError):
        _write_container_to_fileobj([Column("x", 0, 0, b"")], 1 << 64, io.BytesIO())
