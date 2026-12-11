"""Deterministic container layout tests (the property tests are in
tests/test_pbt_container.py; these pin the byte-level header)."""

import io
import struct

from mincore.container import (
    MAGIC,
    VERSION,
    Column,
    _read_container_from_fileobj,
    _write_container_to_fileobj,
    read_container,
    write_container,
)


def _blob(columns, row_count):
    buf = io.BytesIO()
    _write_container_to_fileobj(columns, row_count, buf)
    return buf.getvalue()


def test_header_layout_is_stable():
    col = Column("ts", 0, 0, b"\xaa\xbb")
    blob = _blob([col], 7)

    assert blob[:4] == b"MINC"
    version, row_count, ncols = struct.unpack_from("<BQI", blob, 4)
    assert (version, row_count, ncols) == (VERSION, 7, 1)

    pos = 17
    assert blob[pos] == 2                       # name length
    assert blob[pos + 1:pos + 3] == b"ts"       # name
    type_tag, enc_tag, plen = struct.unpack_from("<BBI", blob, pos + 3)
    assert (type_tag, enc_tag, plen) == (0, 0, 2)
    assert blob[pos + 9:] == b"\xaa\xbb"        # payload last


def test_column_order_is_preserved():
    cols = [Column("b", 1, 2, b"B"), Column("a", 3, 1, b"A")]
    _, got = _read_container_from_fileobj(io.BytesIO(_blob(cols, 1)))
    assert [c.name for c in got] == ["b", "a"]


def test_read_write_paths_agree(tmp_path):
    cols = [Column("x", 0, 3, b"\x00\x01\x02")]
    path = tmp_path / "x.minc"
    write_container(cols, 0, path)
    assert read_container(path) == (0, cols)


def test_magic_constant():
    assert MAGIC == b"MINC"
