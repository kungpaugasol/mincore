"""encoders.py pure function pairs: encode(values) -> bytes, decode(bytes, count) -> values.

Every encoder in this module follows the same contract:
  - encode takes a list of values (int, float, or str)
  - decode takes the byte payload and the count of values to produce
  - decode(encode(values), len(values)) == values, always

The container stores the encoder tag per column, so decode is dispatched by
looking up the tag in the REGISTRY at the bottom of this file. No encoder
knows about any other encoder. No encoder knows about the container format.
"""

from __future__ import annotations

import struct

from mincore.bitio import BitReader, BitWriter

# ---------------------------------------------------------------------------
# zigzag: map any signed Python int to an unsigned one so small magnitudes
# stay small. The naive `(v << 1) ^ (v >> 63)` form only works for values that
# fit a signed 64-bit word; this pair is correct for arbitrary precision, which
# is what encode_varint promises (see tests/test_pbt_encoders.py).
# ---------------------------------------------------------------------------

def _zigzag(v: int) -> int:
    return (v << 1) if v >= 0 else ((-v << 1) - 1)


def _unzigzag(z: int) -> int:
    return (z >> 1) if not (z & 1) else -((z >> 1) + 1)


# ---------------------------------------------------------------------------
# varint LEB128 with zigzag. The fallback for any integer column.
# ---------------------------------------------------------------------------

def encode_varint(values: list[int]) -> bytes:
    out = bytearray()
    for v in values:
        # zigzag: map signed ints to unsigned so small magnitudes stay small
        z = _zigzag(v)
        while True:
            b = z & 0x7F
            z >>= 7
            if z:
                out.append(b | 0x80)
            else:
                out.append(b)
                break
    return bytes(out)


def decode_varint(data: bytes, count: int) -> list[int]:
    out = []
    i = 0
    for _ in range(count):
        shift = 0
        z = 0
        while True:
            if i >= len(data):
                raise ValueError("truncated varint payload")
            b = data[i]
            i += 1
            z |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        out.append(_unzigzag(z))
    return out

# ---------------------------------------------------------------------------
# delta-of-delta for evenly-spaced integer sequences (timestamps, counters).
# ---------------------------------------------------------------------------

def encode_dod(values: list[int]) -> bytes:
    """Encode a monotonic integer sequence via second differences.

    Layout (all bit-packed, MSB-first within each field):
      6 bits: bit-width of the first delta-of-delta
      N bits: the first dod value (zigzag, bit-width N)
      ... repeated for each subsequent dod
    """
    if len(values) < 2:
        return encode_varint(values)

    deltas = [values[0]]
    for i in range(1, len(values)):
        deltas.append(values[i] - values[i - 1])

    dods = [deltas[0], deltas[1]]
    for i in range(2, len(deltas)):
        dods.append(deltas[i] - deltas[i - 1])

    w = BitWriter()
    for d in dods:
        z = _zigzag(d)
        nbits = max(1, z.bit_length())
        # The on-wire width prefix is 6 bits, so 63 is the largest representable
        # field. A residual at or above 2**63 is a *selection* failure, not a
        # format crash: raise a typed error and let the pipeline fall back
        # (see mincore/pipeline.py::_encode_column and the adversarial tests).
        if nbits > 63:
            raise ValueError(f"dod residual {d} needs {nbits} bits (max 63)")
        w.write_bits(nbits, 6)
        w.write_bits(z, nbits)
    return w.bytes()


def decode_dod(data: bytes, count: int) -> list[int]:
    if count < 2:
        return decode_varint(data, count)

    r = BitReader(data)
    dods = []
    for _ in range(count):
        nbits = r.read_bits(6)
        z = r.read_bits(nbits)
        d = (z >> 1) ^ -(z & 1)
        dods.append(d)

    deltas = [dods[0], dods[1]]
    for i in range(2, len(dods)):
        deltas.append(deltas[i - 1] + dods[i])

    ts = [deltas[0]]
    for i in range(1, len(deltas)):
        ts.append(ts[i - 1] + deltas[i])
    return ts

# ---------------------------------------------------------------------------
# gorilla XOR for slowly-changing float sequences.
# Based on the Facebook Gorilla TSDB paper. Exploits the fact that
# consecutive floats in a series share exponent and high mantissa bits.
# ---------------------------------------------------------------------------

def _f2i(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def _i2f(x: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", x))[0]


def encode_gorilla(values: list[float]) -> bytes:
    w = BitWriter()
    if not values:
        return w.bytes()

    prev = _f2i(values[0])
    w.write_bits(prev, 64)

    prev_leading = 64
    prev_trailing = 0

    for v in values[1:]:
        cur = _f2i(v)
        xor = cur ^ prev
        if xor == 0:
            w.write_bit(0)
        else:
            w.write_bit(1)
            leading = 64 - xor.bit_length()
            trailing = (xor & -xor).bit_length() - 1
            if leading >= prev_leading and trailing >= prev_trailing:
                # reuse previous window
                w.write_bit(0)
                meaningful = 64 - prev_leading - prev_trailing
                w.write_bits(xor >> prev_trailing, meaningful)
            else:
                w.write_bit(1)
                meaningful = 64 - leading - trailing
                w.write_bits(leading, 6)
                # 64 meaningful bits do not fit in the 6-bit field. xor != 0
                # here, so a written 0 is unambiguous; decode expands it to 64.
                w.write_bits(meaningful if meaningful < 64 else 0, 6)
                w.write_bits(xor >> trailing, meaningful)
                prev_leading = leading
                prev_trailing = trailing
        prev = cur

    return w.bytes()


def decode_gorilla(data: bytes, count: int) -> list[float]:
    r = BitReader(data)
    out = []
    if count == 0:
        return out

    prev = r.read_bits(64)
    out.append(_i2f(prev))

    prev_leading = 64
    prev_trailing = 0

    for _ in range(1, count):
        if r.read_bit() == 0:
            cur = prev
        else:
            if r.read_bit() == 0:
                meaningful = 64 - prev_leading - prev_trailing
                if not 0 <= meaningful <= 64:
                    raise ValueError("corrupt gorilla window (reused)")
                xor = r.read_bits(meaningful) << prev_trailing
            else:
                leading = r.read_bits(6)
                meaningful = r.read_bits(6)
                if meaningful == 0:      # sentinel for a full 64-bit window
                    meaningful = 64
                trailing = 64 - leading - meaningful
                if not (0 <= trailing <= 64 and 0 <= meaningful <= 64):
                    raise ValueError("corrupt gorilla window (new)")
                xor = r.read_bits(meaningful) << trailing
                prev_leading = leading
                prev_trailing = trailing
            cur = prev ^ xor
        out.append(_i2f(cur))
        prev = cur

    return out

# ---------------------------------------------------------------------------
# dictionary for low cardinality string columns (symbols, exchanges, etc.)
# ---------------------------------------------------------------------------

def encode_dict(values: list[str]) -> bytes:
    vocab: dict[str, int] = {}
    codes: list[int] = []
    for v in values:
        if v not in vocab:
            vocab[v] = len(vocab)
        codes.append(vocab[v])

    out = bytearray()
    out += struct.pack("<I", len(vocab))
    # stable order: sort by string so encode is deterministic across runs
    for s in sorted(vocab, key=vocab.get):
        b = s.encode()
        if len(b) > 0xFFFF:
            raise ValueError(f"dict symbol is {len(b)} bytes (max 65535)")
        out += struct.pack("<H", len(b))
        out += b
    out += encode_varint(codes)
    return bytes(out)


def decode_dict(data: bytes, count: int) -> list[str]:
    if len(data) < 4:
        raise ValueError("truncated dict header")
    n = struct.unpack_from("<I", data, 0)[0]
    pos = 4
    vocab = []
    for _ in range(n):
        if pos + 2 > len(data):
            raise ValueError("truncated dict vocab length")
        slen = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if pos + slen > len(data):
            raise ValueError("truncated dict vocab string")
        try:
            vocab.append(data[pos:pos + slen].decode())
        except UnicodeDecodeError as exc:
            raise ValueError("dict vocab is not valid utf-8") from exc
        pos += slen
    codes = decode_varint(data[pos:], count)
    try:
        return [vocab[c] for c in codes]
    except IndexError as exc:
        raise ValueError("dict code out of range") from exc

def _is_int_col(values) -> bool:
    return all(isinstance(v, int) and not isinstance(v, bool) for v in values[:64])


def _is_float_col(values) -> bool:
    # Gorilla packs IEEE-754 bit patterns and decodes them back as floats.
    # Ints are deliberately excluded: a 64-bit timestamp cast to a double
    # silently loses low bits above 2**53. Int columns use dod/varint instead.
    sample = values[:64]
    if not sample:
        return True
    return all(isinstance(v, float) for v in sample)


def _is_str_col(values) -> bool:
    return all(isinstance(v, str) for v in values[:64])


# name: (encode_fn, decode_fn, applicability_check)
REGISTRY: dict[str, tuple] = {
    "dod":     (encode_dod,     decode_dod,     _is_int_col),
    "gorilla": (encode_gorilla, decode_gorilla, _is_float_col),
    "dict":    (encode_dict,    decode_dict,    _is_str_col),
    "varint":  (encode_varint,  decode_varint,  lambda vs: True),  # universal fallback
}

# Canonical ordering index into this list is what gets stored as enc_tag
# in the container header.
ENC_NAMES: list[str] = ["dod", "gorilla", "dict", "varint"]

assert set(ENC_NAMES) == set(REGISTRY.keys()), "ENC_NAMES and REGISTRY out of sync"
