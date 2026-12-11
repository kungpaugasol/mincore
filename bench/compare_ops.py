"""Operational comparison: mincore vs gzip on size, CPU, and memory.

Measures the numbers in the README's "mincore vs gzip: CPU, memory,
decompression" table:

    uv run python -m bench.compare_ops

Both codecs are measured on the same rows and machine. Encode is
rows -> compressed bytes (gzip pays for its `struct` serialization; mincore
takes the rows directly). Decode is bytes -> column lists (gzip pays to unpack
the bytes back into Python lists). Times are wall-clock medians over several
warm runs; memory is peak Python heap via tracemalloc (zlib's C buffers are
not counted).
"""

import gc
import gzip
import os
import statistics
import struct
import time
import tracemalloc

from bench.compare_gzip import raw_bytes
from bench.datasets.load import load_binance_klines
from mincore.pipeline import decode_ohlcv, encode_ohlcv

PATH = "bench/datasets/BTCUSDT-1m-2026-08.csv"
REPEATS = 9
GZIP_LEVELS = (1, 6, 9)
COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")


def unpack_columns(raw: bytes) -> dict[str, list]:
    """Inverse of raw_bytes: turn the naive binary back into column lists."""
    out: dict[str, list] = {name: [] for name in COLUMNS}
    ts, op, hi, lo, cl, vo = (out[name] for name in COLUMNS)
    for t, o, h, low, c, v in struct.iter_unpack("<qddddd", raw):
        ts.append(t)
        op.append(o)
        hi.append(h)
        lo.append(low)
        cl.append(c)
        vo.append(v)
    return out


def median_seconds(fn) -> float:
    samples = []
    for _ in range(REPEATS):
        gc.collect()
        t0 = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - t0)
    return statistics.median(samples)


def peak_heap(fn) -> int:
    gc.collect()
    tracemalloc.start()
    try:
        fn()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak


def print_row(name, size, raw_size, encode_ms, decode_ms, enc_peak, dec_peak):
    print(
        f"{name:<22}{size:>12,}{raw_size / size:>7.2f}x"
        f"{encode_ms:>11.1f}{decode_ms:>11.1f}"
        f"{enc_peak / 1e6:>8.1f}{dec_peak / 1e6:>8.1f}"
    )


def main():
    if not os.path.exists(PATH):
        raise SystemExit(
            f"{PATH} missing. Fetch it first, e.g.:\n"
            "  curl -O https://data.binance.vision/data/spot/monthly/"
            "klines/BTCUSDT/1m/BTCUSDT-1m-2026-08.zip\n"
            "  unzip BTCUSDT-1m-2026-08.zip -d bench/datasets/"
        )

    rows = load_binance_klines(PATH)
    raw = raw_bytes(rows)
    mincore_blob = encode_ohlcv(rows)

    print(f"rows: {len(rows):,}   raw: {len(raw):,} bytes\n")
    header = (
        f"{'codec':<22}{'size':>12}{'ratio':>8}"
        f"{'encode ms':>11}{'decode ms':>11}{'enc MB':>8}{'dec MB':>8}"
    )
    print(header)
    print("-" * len(header))

    for level in GZIP_LEVELS:
        gz = gzip.compress(raw, level)
        encode_ms = median_seconds(lambda: gzip.compress(raw_bytes(rows), level)) * 1000
        decode_ms = median_seconds(lambda: unpack_columns(gzip.decompress(gz))) * 1000
        enc_peak = peak_heap(lambda: gzip.compress(raw_bytes(rows), level))
        dec_peak = peak_heap(lambda: unpack_columns(gzip.decompress(gz)))
        print_row(f"gzip-{level}", len(gz), len(raw), encode_ms, decode_ms, enc_peak, dec_peak)

    encode_ms = median_seconds(lambda: encode_ohlcv(rows)) * 1000
    decode_ms = median_seconds(lambda: decode_ohlcv(mincore_blob)) * 1000
    enc_peak = peak_heap(lambda: encode_ohlcv(rows))
    dec_peak = peak_heap(lambda: decode_ohlcv(mincore_blob))
    print_row("mincore", len(mincore_blob), len(raw), encode_ms, decode_ms, enc_peak, dec_peak)

    gz6 = gzip.compress(raw, 6)
    floor_ms = median_seconds(lambda: gzip.decompress(gz6)) * 1000
    print(f"\ngzip-6 decompress alone (no unpack): {floor_ms:.1f} ms")

    assert gzip.decompress(gz6) == raw
    n, cols = decode_ohlcv(mincore_blob)
    assert n == len(rows)
    assert cols["close"] == [r["close"] for r in rows]


if __name__ == "__main__":
    main()
