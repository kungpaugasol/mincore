"""Malformed containers must fail loudly and predictably — never hang, never
return a half-decoded column as if it were valid."""

import io
import struct

import pytest

from mincore.container import MAGIC, VERSION, _read_container_from_fileobj
from mincore.encoders import ENC_NAMES, encode_varint
from mincore.pipeline import decode_ohlcv
from tests.adversarial._util import build, simple

VARINT = ENC_NAMES.index("varint")


def test_empty_input_rejected():
    with pytest.raises(ValueError):
        decode_ohlcv(b"")


def test_bad_magic_rejected():
    with pytest.raises(ValueError):
        decode_ohlcv(simple(magic=b"XXXX"))


def test_truncated_after_magic_rejected():
    with pytest.raises(ValueError):
        decode_ohlcv(MAGIC)


def test_truncated_header_rejected():
    with pytest.raises(ValueError):
        decode_ohlcv(MAGIC + b"\x01\x00")


def test_wrong_version_rejected():
    with pytest.raises(ValueError):
        decode_ohlcv(simple(version=VERSION + 1))


def test_truncated_column_name_rejected():
    blob = MAGIC + struct.pack("<BQI", VERSION, 1, 1) + struct.pack("<B", 5) + b"ab"
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_truncated_table_entry_rejected():
    blob = (
        MAGIC
        + struct.pack("<BQI", VERSION, 1, 1)
        + struct.pack("<B", 1)
        + b"x"
        + b"\x00\x03"
    )
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_declared_ncols_beyond_data_rejected():
    blob = build(1, [(b"x", 0, VARINT, encode_varint([7]))], ncols=2)
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_payload_longer_than_file_rejected():
    blob = (
        MAGIC
        + struct.pack("<BQI", VERSION, 1, 1)
        + struct.pack("<B", 1)
        + b"x"
        + struct.pack("<BBI", 0, VARINT, 100)
        + b"short"
    )
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_payload_shorter_than_file_rejected_by_reader():
    # plen says 2 but only 1 payload byte is present.
    blob = (
        MAGIC
        + struct.pack("<BQI", VERSION, 1, 1)
        + struct.pack("<B", 1)
        + b"x"
        + struct.pack("<BBI", 0, VARINT, 2)
        + b"\x00"
    )
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_unknown_encoder_tag_rejected():
    blob = simple(enc_tag=200)
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_invalid_utf8_column_name_rejected():
    blob = build(1, [(b"\xff\xfe", 0, VARINT, encode_varint([1]))])
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_huge_row_count_with_tiny_payload_rejected():
    blob = build((1 << 64) - 1, [(b"x", 0, VARINT, encode_varint([1]))])
    with pytest.raises(ValueError):
        decode_ohlcv(blob)


def test_trailing_bytes_are_ignored():
    blob = simple(encode_varint([5]), rows=1) + b"future-extension"
    n, cols = decode_ohlcv(blob)
    assert n == 1
    assert cols["x"] == [5]


def test_reader_rejects_missing_payload_on_seekable_stream():
    blob = (
        MAGIC
        + struct.pack("<BQI", VERSION, 1, 1)
        + struct.pack("<B", 1)
        + b"x"
        + struct.pack("<BBI", 0, VARINT, 3)
        + b"\x00"
    )
    with pytest.raises(ValueError):
        _read_container_from_fileobj(io.BytesIO(blob))
