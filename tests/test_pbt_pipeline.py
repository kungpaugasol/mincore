"""End-to-end property tests for the OHLCV pipeline.

These exercise the promise that matters most for a storage format: whatever the
selector picks, encoding then decoding is lossless. Timestamps deliberately
include 64-bit magnitudes so the dod -> varint fallback is exercised; prices use
arbitrary IEEE-754 bit patterns (NaN, inf, -0.0 included).
"""

import struct

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mincore.pipeline import decode_ohlcv, encode_ohlcv

ARBITRARY_FLOATS = st.integers(min_value=0, max_value=(1 << 64) - 1).map(
    lambda u: struct.unpack("<d", struct.pack("<Q", u))[0]
)


def _bits(xs):
    return [struct.pack("<d", x) for x in xs]


@st.composite
def ohlcv_rows(draw):
    n = draw(st.integers(min_value=1, max_value=30))
    ts = draw(st.lists(st.integers(-(1 << 62), 1 << 62), min_size=n, max_size=n))
    prices = [
        draw(st.lists(ARBITRARY_FLOATS, min_size=n, max_size=n)) for _ in range(4)
    ]
    ticks = draw(st.lists(st.integers(0, 10**15), min_size=n, max_size=n))
    rows = [
        {
            "timestamp": ts[i],
            "open": prices[0][i],
            "high": prices[1][i],
            "low": prices[2][i],
            "close": prices[3][i],
            "volume": ticks[i] / 1e8,
        }
        for i in range(n)
    ]
    return rows, ticks


@given(ohlcv_rows())
@settings(max_examples=120, deadline=None)
def test_pipeline_roundtrip_is_lossless(case):
    rows, ticks = case
    n, decoded = decode_ohlcv(encode_ohlcv(rows))

    assert n == len(rows)
    assert decoded["timestamp"] == [r["timestamp"] for r in rows]
    for name in ("open", "high", "low", "close"):
        assert _bits(decoded[name]) == _bits([r[name] for r in rows])
    assert decoded["volume"] == [t / 1e8 for t in ticks]


@given(ohlcv_rows())
@settings(max_examples=60, deadline=None)
def test_pipeline_encode_is_deterministic(case):
    rows, _ = case
    assert encode_ohlcv(rows) == encode_ohlcv(rows)


@given(ohlcv_rows(), st.lists(st.text(max_size=20), min_size=1, max_size=1))
@settings(max_examples=40, deadline=None)
def test_pipeline_symbols_roundtrip(case, symbol_seed):
    rows, _ = case
    symbols = [symbol_seed[0]] * len(rows)
    n, decoded = decode_ohlcv(encode_ohlcv(rows, symbols=symbols))
    assert n == len(rows)
    assert decoded["symbol"] == symbols


def test_pipeline_rejects_empty_input():
    with pytest.raises(ValueError):
        encode_ohlcv([])


def test_pipeline_rejects_symbol_length_mismatch():
    rows = [
        {
            "timestamp": i,
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
            "volume": 1.0,
        }
        for i in range(3)
    ]
    with pytest.raises(ValueError):
        encode_ohlcv(rows, symbols=["BTC"])
