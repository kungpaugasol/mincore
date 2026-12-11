"""Property-based tests for the bit layer.

Invariants under test:
  - any sequence of bit fields round-trips through BitWriter -> BitReader;
  - the byte buffer is exactly ceil(total_bits / 8) bytes;
  - unused padding in the final byte is zero (right-padded);
  - flush()/bytes() are idempotent;
  - reading past the physical buffer raises EOFError, but the padding bits in
    the final byte remain readable (the documented contract).
"""

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mincore.bitio import BitReader, BitWriter


@st.composite
def bit_fields(draw):
    n = draw(st.integers(min_value=0, max_value=64))
    value = draw(st.integers(min_value=0, max_value=(1 << n) - 1)) if n else 0
    return value, n


@pytest.mark.parametrize("width", [0, 1, 7, 8, 9, 31, 32, 63, 64])
def test_roundtrip_each_width(width):
    value = (1 << width) - 1 if width else 0
    w = BitWriter()
    w.write_bits(value, width)
    r = BitReader(w.bytes())
    assert r.read_bits(width) == value


@given(st.lists(bit_fields(), max_size=80))
@settings(max_examples=200)
def test_roundtrip_arbitrary_fields(fields):
    w = BitWriter()
    for value, n in fields:
        w.write_bits(value, n)
    blob = w.bytes()

    r = BitReader(blob)
    for value, n in fields:
        assert r.read_bits(n) == value

    total_bits = sum(n for _, n in fields)
    assert len(blob) == math.ceil(total_bits / 8)


@given(st.lists(bit_fields(), min_size=1, max_size=80))
@settings(max_examples=150)
def test_final_byte_padding_is_zero(fields):
    w = BitWriter()
    for value, n in fields:
        w.write_bits(value, n)
    blob = w.bytes()
    total_bits = sum(n for _, n in fields)
    pad = (-total_bits) % 8
    if pad:
        assert blob[-1] & ((1 << pad) - 1) == 0


@given(st.lists(bit_fields(), max_size=40))
@settings(max_examples=100)
def test_bytes_and_flush_idempotent(fields):
    w = BitWriter()
    for value, n in fields:
        w.write_bits(value, n)
    first = w.bytes()
    assert w.bytes() == first
    w.flush()
    assert w.bytes() == first


@given(st.binary(max_size=40), st.binary(max_size=40))
@settings(max_examples=100)
def test_byte_writes_auto_align(prefix, data):
    w = BitWriter()
    w.write_bits(0b1, 1)
    w.write_bytes(prefix)
    w.write_bits(0b101, 3)
    w.write_bytes(data)

    r = BitReader(w.bytes())
    assert r.read_bit() == 1
    assert r.read_bytes(len(prefix)) == prefix
    assert r.read_bits(3) == 0b101
    assert r.read_bytes(len(data)) == data


@given(st.lists(bit_fields(), max_size=40))
@settings(max_examples=100)
def test_reading_one_past_physical_buffer_raises(fields):
    w = BitWriter()
    for value, n in fields:
        w.write_bits(value, n)
    blob = w.bytes()
    total_bits = sum(n for _, n in fields)
    pad = (-total_bits) % 8

    r = BitReader(blob)
    for value, n in fields:
        assert r.read_bits(n) == value
    if pad:
        assert r.read_bits(pad) == 0       # padding is readable, and zero
    with pytest.raises(EOFError):
        r.read_bits(1)


def test_read_bytes_short_read_raises():
    r = BitReader(b"\x00\x01")
    with pytest.raises(EOFError):
        r.read_bytes(3)


def test_negative_width_rejected():
    r = BitReader(b"\x00")
    with pytest.raises(ValueError):
        r.read_bits(-1)
