"""Boundary values: exactly-at-the-limit is valid, one-past is rejected."""

import io
import struct

import pytest

from mincore.bitio import BitReader, BitWriter
from mincore.container import Column, _write_container_to_fileobj
from mincore.encoders import (
    decode_dict,
    decode_dod,
    decode_gorilla,
    decode_varint,
    encode_dict,
    encode_dod,
    encode_gorilla,
    encode_varint,
)


def _bits(xs):
    return [struct.pack("<d", x) for x in xs]


def _f(u):
    return struct.unpack("<d", struct.pack("<Q", u))[0]


# ---------------------------------------------------------------------------
# bit layer
# ---------------------------------------------------------------------------

def test_full_64_bit_field():
    w = BitWriter()
    w.write_bits((1 << 64) - 1, 64)
    assert BitReader(w.bytes()).read_bits(64) == (1 << 64) - 1


def test_zero_bit_field_is_noop():
    w = BitWriter()
    w.write_bits(123, 0)
    assert w.bytes() == b""


# ---------------------------------------------------------------------------
# varint
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value",
    [
        0,
        1,
        -1,
        63,
        64,
        -64,
        -65,
        (1 << 63) - 1,
        -(1 << 63),
        1 << 63,
        1 << 64,
        -(1 << 64),
        1 << 200,
        -(1 << 200),
    ],
)
def test_varint_boundary_magnitudes(value):
    assert decode_varint(encode_varint([value]), 1) == [value]


def test_varint_truncated_mid_continuation():
    data = encode_varint([1000])
    with pytest.raises(ValueError):
        decode_varint(data[:-1], 1)


def test_varint_truncated_single_continuation_byte():
    with pytest.raises(ValueError):
        decode_varint(b"\x80", 1)


# ---------------------------------------------------------------------------
# delta-of-delta
# ---------------------------------------------------------------------------

def test_dod_widest_allowed_residual():
    # zigzag(2**62 - 1) has bit_length 63: the largest field the 6-bit prefix
    # can describe.
    values = [(1 << 62) - 1, (1 << 62) - 1]
    assert decode_dod(encode_dod(values), len(values)) == values


def test_dod_one_bit_too_wide_rejected():
    with pytest.raises(ValueError):
        encode_dod([1 << 62, 0])


def test_dod_truncated_payload():
    with pytest.raises(EOFError):
        decode_dod(b"", 2)
    with pytest.raises(EOFError):
        decode_dod(b"\x00", 5)


# ---------------------------------------------------------------------------
# gorilla
# ---------------------------------------------------------------------------

def test_gorilla_extreme_windows_roundtrip():
    # xor == 1 -> leading 63, trailing 0; xor == 2**63 -> leading 0, trailing 63.
    for other in (1, 1 << 63, (1 << 64) - 1):
        values = [_f(0), _f(other)]
        decoded = decode_gorilla(encode_gorilla(values), 2)
        assert _bits(decoded) == _bits(values)


def test_gorilla_truncated_payload():
    with pytest.raises(EOFError):
        decode_gorilla(b"", 1)
    with pytest.raises(EOFError):
        decode_gorilla(b"\x00" * 8, 2)


def test_gorilla_zero_count_ignores_payload():
    assert decode_gorilla(b"", 0) == []


# ---------------------------------------------------------------------------
# dictionary
# ---------------------------------------------------------------------------

def test_dict_zero_vocab():
    encoded = encode_dict([])
    assert decode_dict(encoded, 0) == []


@pytest.mark.parametrize("count", [1, 255, 256, 1000])
def test_dict_vocab_sizes(count):
    values = [f"S{i}" for i in range(count)]
    encoded = encode_dict(values)
    assert decode_dict(encoded, count) == values


def test_dict_empty_data_rejected():
    with pytest.raises(ValueError):
        decode_dict(b"", 0)


def test_dict_truncated_vocab_length_rejected():
    with pytest.raises(ValueError):
        decode_dict(struct.pack("<I", 1), 0)


def test_dict_truncated_vocab_string_rejected():
    data = struct.pack("<I", 1) + struct.pack("<H", 5) + b"ab"
    with pytest.raises(ValueError):
        decode_dict(data, 0)


def test_dict_invalid_utf8_rejected():
    data = struct.pack("<I", 1) + struct.pack("<H", 1) + b"\xff" + b"\x00"
    with pytest.raises(ValueError):
        decode_dict(data, 1)


def test_dict_code_out_of_range_rejected():
    data = struct.pack("<I", 0) + b"\x00"  # vocab empty, code 0
    with pytest.raises(ValueError):
        decode_dict(data, 1)


def test_dict_zero_count_ignores_codes():
    data = struct.pack("<I", 0)
    assert decode_dict(data, 0) == []


# ---------------------------------------------------------------------------
# container field widths
# ---------------------------------------------------------------------------

def test_name_of_256_bytes_rejected():
    with pytest.raises(ValueError):
        _write_container_to_fileobj([Column("a" * 256, 0, 0, b"")], 1, io.BytesIO())


def test_negative_row_count_rejected():
    with pytest.raises(ValueError):
        _write_container_to_fileobj([], -1, io.BytesIO())


def test_too_large_type_tag_rejected():
    with pytest.raises(ValueError):
        _write_container_to_fileobj([Column("x", 256, 0, b"")], 1, io.BytesIO())


def test_too_large_encoder_tag_rejected():
    with pytest.raises(ValueError):
        _write_container_to_fileobj([Column("x", 0, 256, b"")], 1, io.BytesIO())
