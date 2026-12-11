"""Property-based tests for the four encoders.

The central invariant is the one encoders.py promises:

    decode(encode(values), len(values)) == values

For floats that means *bit-exact*, including NaN payloads, infinities, -0.0 and
subnormals. Integer tests deliberately exceed the signed-64-bit range, because
the zigzag helper is written for arbitrary-precision Python ints.
"""

import struct

from hypothesis import given, settings
from hypothesis import strategies as st

from mincore.encoders import (
    ENC_NAMES,
    REGISTRY,
    _unzigzag,
    _zigzag,
    decode_dict,
    decode_dod,
    decode_gorilla,
    decode_varint,
    encode_dict,
    encode_dod,
    encode_gorilla,
    encode_varint,
)

INTS = st.integers(min_value=-(1 << 200), max_value=1 << 200)


# ---------------------------------------------------------------------------
# zigzag / varint
# ---------------------------------------------------------------------------

@given(INTS)
@settings(max_examples=300)
def test_zigzag_is_invertible(value):
    assert _unzigzag(_zigzag(value)) == value
    assert _zigzag(value) >= 0


@given(st.lists(INTS, max_size=120))
@settings(max_examples=200)
def test_varint_roundtrip_arbitrary_ints(values):
    assert decode_varint(encode_varint(values), len(values)) == values


@given(st.integers(min_value=-(1 << 63), max_value=(1 << 63) - 1))
@settings(max_examples=300)
def test_varint_single_value_roundtrip(value):
    assert decode_varint(encode_varint([value]), 1) == [value]


@given(st.lists(st.integers(-64, 63), min_size=1, max_size=40))
@settings(max_examples=100)
def test_varint_small_magnitudes_are_one_byte(values):
    assert len(encode_varint(values)) == len(values)


# ---------------------------------------------------------------------------
# delta-of-delta
# ---------------------------------------------------------------------------

@given(
    st.integers(min_value=-(1 << 40), max_value=1 << 40),
    st.integers(min_value=-(1 << 20), max_value=1 << 20),
    st.lists(st.integers(min_value=-(1 << 20), max_value=1 << 20), max_size=120),
)
@settings(max_examples=200)
def test_dod_roundtrip_integrated_sequence(base, step, wobble):
    # Build a sequence whose residuals are all small enough for the 63-bit
    # field, then require an exact round-trip.
    values = [base]
    x, d = base, step
    for w in wobble:
        d += w
        x += d
        values.append(x)

    encoded = encode_dod(values)
    assert decode_dod(encoded, len(values)) == values


@given(st.integers(min_value=-(1 << 40), max_value=1 << 40))
@settings(max_examples=100)
def test_dod_zero_and_one_value_fall_back_to_varint(value):
    assert decode_dod(encode_dod([]), 0) == []
    assert decode_dod(encode_dod([value]), 1) == [value]


@given(st.integers(min_value=-(1 << 40), max_value=1 << 40))
@settings(max_examples=100)
def test_dod_constant_sequence_is_cheap(base):
    values = [base + 60_000 * i for i in range(500)]
    encoded = encode_dod(values)
    assert decode_dod(encoded, len(values)) == values
    # 400-ish bytes, never anywhere near raw 8 B/value
    assert len(encoded) < len(values)


# ---------------------------------------------------------------------------
# gorilla
# ---------------------------------------------------------------------------

def _bits_of(xs):
    return [struct.pack("<d", x) for x in xs]


ARBITRARY_FLOATS = st.integers(min_value=0, max_value=(1 << 64) - 1).map(
    lambda u: struct.unpack("<d", struct.pack("<Q", u))[0]
)


@given(st.lists(ARBITRARY_FLOATS, max_size=80))
@settings(max_examples=200)
def test_gorilla_roundtrip_all_bit_patterns(values):
    decoded = decode_gorilla(encode_gorilla(values), len(values))
    assert _bits_of(decoded) == _bits_of(values)


@given(st.floats(width=64), st.lists(st.floats(width=64), max_size=60))
@settings(max_examples=100)
def test_gorilla_roundtrip_special_values(first, rest):
    values = [first, *rest]
    decoded = decode_gorilla(encode_gorilla(values), len(values))
    assert _bits_of(decoded) == _bits_of(values)


@given(st.floats(width=64, allow_nan=False))
@settings(max_examples=100)
def test_gorilla_duplicates_are_one_bit_each(value):
    values = [value] * 200
    encoded = encode_gorilla(values)
    assert decode_gorilla(encoded, len(values)) == values
    assert len(encoded) <= 8 + (len(values) - 1 + 7) // 8


# ---------------------------------------------------------------------------
# dictionary
# ---------------------------------------------------------------------------

@given(st.lists(st.text(max_size=40), max_size=150))
@settings(max_examples=150)
def test_dict_roundtrip_arbitrary_unicode(values):
    assert decode_dict(encode_dict(values), len(values)) == values


@given(st.lists(st.sampled_from(["", "a", "β", "BTCUSDT"]), max_size=200))
@settings(max_examples=100)
def test_dict_roundtrip_edge_symbols(values):
    assert decode_dict(encode_dict(values), len(values)) == values


@given(st.lists(st.text(max_size=20), max_size=80))
@settings(max_examples=100)
def test_dict_encode_is_deterministic(values):
    assert encode_dict(values) == encode_dict(values)


@given(st.lists(st.sampled_from([f"X{i}" for i in range(10)]), max_size=100))
@settings(max_examples=80)
def test_dict_each_symbol_stored_once(values):
    encoded = encode_dict(values)
    for symbol in set(values):
        assert encoded.count(symbol.encode()) == 1


# ---------------------------------------------------------------------------
# registry invariants
# ---------------------------------------------------------------------------

def test_registry_and_names_agree():
    assert set(ENC_NAMES) == set(REGISTRY)
    assert len(ENC_NAMES) == len(set(ENC_NAMES))


@given(st.lists(st.integers(-1000, 1000), min_size=1, max_size=50))
@settings(max_examples=50)
def test_int_columns_never_select_float_encoder(values):
    # Gorilla would silently truncate ints above 2**53; applicability must
    # exclude it for integer columns.
    from mincore.select import select_encoder

    assert select_encoder(values) != "gorilla"
