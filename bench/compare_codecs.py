"""Size and speed against the general-purpose codecs: gzip, zstd, brotli, lz4.

    uv run python -m bench.compare_codecs

Fairness notes:
  - Size is the clean comparison: every codec is handed the same 48-byte
    interleaved rows (`raw_bytes`) and mincore is handed the parsed rows. Both
    reconstruct the same values.
  - Encode time: generic codecs time `compress(raw)`; mincore times
    `encode_ohlcv(rows)`. The generic codecs do not pay for the `struct` pass
    here (unlike bench/compare_ops.py), so their encode numbers are optimistic.
  - Decode time: generic codecs time `decompress -> bytes`; mincore times
    `decode_ohlcv -> Python column lists`. Those are not the same finish line;
    the col "decode ms" for mincore includes materializing Python objects and
    is labelled accordingly in the README.

Times are medians of REPEATS warm runs on this machine. Sizes are exact.
"""

import gzip
import statistics
import time

import brotli
import lz4.frame
import zstandard

from bench.compare_gzip import raw_bytes
from bench.datasets.load import load_binance_klines
from mincore.pipeline import decode_ohlcv, encode_ohlcv

PATH = "bench/datasets/BTCUSDT-1m-2026-08.csv"
REPEATS = 5


def _median_ms(fn) -> float:
    samples = []
    for _ in range(REPEATS):
        t0 = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - t0)
    return statistics.median(samples) * 1000


def _codecs():
    zstd = zstandard
    return [
        ("gzip -1", lambda b: gzip.compress(b, 1), gzip.decompress),
        ("gzip -6", lambda b: gzip.compress(b, 6), gzip.decompress),
        ("gzip -9", lambda b: gzip.compress(b, 9), gzip.decompress),
        ("zstd -1", zstd.ZstdCompressor(level=1).compress, zstd.ZstdDecompressor().decompress),
        ("zstd -3", zstd.ZstdCompressor(level=3).compress, zstd.ZstdDecompressor().decompress),
        ("zstd -9", zstd.ZstdCompressor(level=9).compress, zstd.ZstdDecompressor().decompress),
        ("zstd -19", zstd.ZstdCompressor(level=19).compress, zstd.ZstdDecompressor().decompress),
        ("brotli -1", lambda b: brotli.compress(b, quality=1), brotli.decompress),
        ("brotli -6", lambda b: brotli.compress(b, quality=6), brotli.decompress),
        ("brotli -11", lambda b: brotli.compress(b, quality=11), brotli.decompress),
        ("lz4 frame", lz4.frame.compress, lz4.frame.decompress),
        (
            "lz4 frame -9",
            lambda b: lz4.frame.compress(b, compression_level=9),
            lz4.frame.decompress,
        ),
    ]


def main():
    rows = load_binance_klines(PATH)
    raw = raw_bytes(rows)
    mincore_blob = encode_ohlcv(rows)
    n = len(rows)
    print(f"rows: {n:,}   raw: {len(raw):,} bytes ({len(raw) / n:.1f} B/row)\n")

    header = (
        f"{'codec':<15}{'size':>12}{'vs raw':>9}{'B/row':>8}"
        f"{'encode ms':>11}{'decode ms':>11}"
    )
    print(header)
    print("-" * len(header))

    for label, compress, decompress in _codecs():
        blob = compress(raw)
        assert decompress(blob) == raw
        enc_ms = _median_ms(lambda c=compress: c(raw))
        dec_ms = _median_ms(lambda d=decompress, b=blob: d(b))
        print(
            f"{label:<15}{len(blob):>12,}{len(raw) / len(blob):>8.2f}x"
            f"{len(blob) / n:>8.2f}{enc_ms:>11.1f}{dec_ms:>11.1f}"
        )

    enc_ms = _median_ms(lambda: encode_ohlcv(rows))
    dec_ms = _median_ms(lambda: decode_ohlcv(mincore_blob))
    print(
        f"{'mincore*':<15}{len(mincore_blob):>12,}{len(raw) / len(mincore_blob):>8.2f}x"
        f"{len(mincore_blob) / n:>8.2f}{enc_ms:>11.1f}{dec_ms:>11.1f}"
    )
    print("\n* mincore decode returns Python column lists; generic decode returns bytes.")
    print("  Encode is rows->bytes for mincore, bytes->bytes for the others.")


if __name__ == "__main__":
    main()
