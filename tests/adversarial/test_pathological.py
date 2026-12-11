"""Pathological but *valid* input: encoder-killing distributions, extreme
floats, and the sample-vs-full mismatch. The format must stay lossless."""

import struct

import pytest

import mincore.pipeline as pipeline
from mincore.container import T_INT
from mincore.encoders import (
    ENC_NAMES,
    REGISTRY,
    decode_varint,
    encode_dict,
    encode_dod,
)
from mincore.select import select_encoder


def make_rows(ts, closes=None, volumes=None):
    n = len(ts)
    closes = closes or [1.0] * n
    volumes = volumes or [1.0] * n
    return [
        {
            "timestamp": ts[i],
            "open": closes[i],
            "high": closes[i],
            "low": closes[i],
            "close": closes[i],
            "volume": volumes[i],
        }
        for i in range(n)
    ]


def _bits(xs):
    return [struct.pack("<d", x) for x in xs]


def overflow_timestamps(n=3000):
    ts = [1_700_000_000_000 + 60_000 * i for i in range(1000)]
    for i in range(n - 1000):
        ts.append((1 << 62) if i % 2 else -(1 << 62))
    return ts


def test_dod_overflow_is_rejected_with_typed_error():
    with pytest.raises(ValueError):
        encode_dod([0, 1 << 62, 0])


def test_selector_catches_overflow_in_tail():
    # Block sampling must notice that dod cannot encode the tail.
    assert select_encoder(overflow_timestamps()) == "varint"


def test_pipeline_falls_back_when_forced_winner_cannot_encode(monkeypatch):
    monkeypatch.setattr(pipeline, "select_encoder", lambda _values: "dod")
    values = [0, 1 << 62, 0]
    col = pipeline._encode_column("ts", T_INT, values)
    assert col.enc_tag == ENC_NAMES.index("varint")
    assert decode_varint(col.payload, len(values)) == values


def test_full_pipeline_roundtrips_overflowing_timestamps():
    ts = overflow_timestamps()
    data = pipeline.encode_ohlcv(make_rows(ts))
    n, decoded = pipeline.decode_ohlcv(data)
    assert n == len(ts)
    assert decoded["timestamp"] == ts


def test_special_float_payloads_are_bit_exact():
    closes = [
        float("nan"),
        float("inf"),
        float("-inf"),
        -0.0,
        5e-324,
        -5e-324,
        1.7976931348623157e308,
        2.2250738585072014e-308,
    ]
    ts = [i * 60_000 for i in range(len(closes))]
    data = pipeline.encode_ohlcv(make_rows(ts, closes))
    _, decoded = pipeline.decode_ohlcv(data)
    assert _bits(decoded["close"]) == _bits(closes)


def test_all_nan_column_roundtrips():
    closes = [float("nan")] * 200
    ts = [i * 60_000 for i in range(len(closes))]
    _, decoded = pipeline.decode_ohlcv(pipeline.encode_ohlcv(make_rows(ts, closes)))
    assert _bits(decoded["close"]) == _bits(closes)


def test_constant_columns_are_small():
    n = 5000
    ts = [1_700_000_000_000] * n
    closes = [100.0] * n
    volumes = [1.0] * n
    blob = pipeline.encode_ohlcv(make_rows(ts, closes, volumes))
    # six columns * ~0.9 B/value plus the ~100 B header, vs 48 B/row raw.
    assert len(blob) < n * 3


def test_high_entropy_columns_still_roundtrip():
    n = 2000
    ts = [((i * 6364136223846793005) % (1 << 63)) - (1 << 62) for i in range(n)]
    closes = [float((i * 2654435761) % 10_000) / 7.0 for i in range(n)]
    blob = pipeline.encode_ohlcv(make_rows(ts, closes))
    _, decoded = pipeline.decode_ohlcv(blob)
    assert decoded["timestamp"] == ts
    assert decoded["close"] == closes


def test_symbols_with_unicode_and_empty_string():
    n = 50
    ts = [i * 60_000 for i in range(n)]
    alphabet = ["", "αβγ", "BTCUSDT"]
    symbols = [alphabet[i % len(alphabet)] for i in range(n)]
    _, decoded = pipeline.decode_ohlcv(
        pipeline.encode_ohlcv(make_rows(ts), symbols=symbols)
    )
    assert decoded["symbol"] == symbols


def test_mixed_type_column_selects_without_crashing():
    # No typed encoder applies; selection must fall back, not raise.
    assert select_encoder([1, "a", 2.5, None]) == "varint"


def test_dict_symbol_too_long_rejected():
    with pytest.raises(ValueError):
        encode_dict(["a" * 65536])


def test_dict_symbol_at_65535_is_allowed():
    symbol = "a" * 65535
    encoded = encode_dict([symbol])
    from mincore.encoders import decode_dict

    assert decode_dict(encoded, 1) == [symbol]


def test_every_registry_encoder_can_be_looked_up():
    for name in ENC_NAMES:
        encode_fn, decode_fn, applies = REGISTRY[name]
        assert callable(encode_fn) and callable(decode_fn) and callable(applies)
