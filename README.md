# mincore

**Built a columnar codec from scratch; on price data it loses to gzip — here's what that taught me about delta encoding and column layout.**

mincore is a small, dependency-light compressor for time-series rows. It stores every column independently, picks an encoder per column by actually trying them, and writes a self-describing container that decodes by tag. No Arrow, no pandas, no C — just `struct`, hand-rolled bit packing, and a registry.

It compresses a month of 1-minute candles **1.72×** versus the naive binary layout; `gzip -9` gets **2.13×**. That gap is the interesting part, so I'm leading with it.

## The benchmark (honest version)

Data: Binance spot klines, `BTCUSDT` 1m, 2026-08 — **44,640 rows**, 6 numeric columns.
Baseline: 6 fields × 8 bytes = 48 B/row = **2,142,720 bytes** of naive little-endian binary.

| codec | size | vs raw | B/row |
|---|---:|---:|---:|
| raw (`<qddddd`, 48 B/row) | 2,142,720 | 1.00× | 48.0 |
| `gzip -9` over interleaved rows | 1,003,982 | **2.13×** | 22.5 |
| **mincore** container | 1,243,961 | 1.72× | 27.9 |

`gzip` produces a file **~19% smaller** than mincore (mincore is ~24% larger).
The round trip is lossless: all 44,640 rows, every column, byte-for-byte.

Size is only one axis. The CPU, memory, and decompression picture is next — and it is *not* flattering.

## mincore vs gzip: CPU, memory, decompression

Same month, same machine, median of 9 warm runs (times via `perf_counter`, memory via `tracemalloc`). Encode is measured **rows → compressed bytes** (gzip includes the `struct` serialization it needs; mincore takes the rows directly). Decode is **bytes → column lists** (gzip includes unpacks back into Python lists, so it isn't being flattered).

| metric | gzip -1 | gzip -6 | gzip -9 | mincore |
|---|---:|---:|---:|---:|
| compressed size | 1,016,666 | 1,003,901 | 1,003,982 | 1,243,961 |
| ratio vs raw | 2.11× | 2.13× | 2.13× | 1.72× |
| encode (rows → bytes) | 90 ms | 245 ms | 659 ms | 556 ms |
| decode (bytes → cols) | 38 ms | 36 ms | 36 ms | **472 ms** |
| peak Python heap: encode | 4.6 MB | 4.6 MB | 4.6 MB | 7.3 MB |
| peak Python heap: decode | 11.3 MB | 11.3 MB | 11.3 MB | 14.6 MB |

**CPU cost.** Note first that gzip `-9` is a bad operating point: `-6` produces a marginally *smaller* file and compresses **2.6× faster**. Against that sane default, mincore's encode is ~2.3× slower and its decode is ~13× slower. Against raw `zlib` decompress by itself (18 ms) the decode gap is ~26×. Encode is roughly a wash only because gzip `-9` is needlessly expensive; at `-6` gzip wins outright.

**Decompression speed is the real cost.** gzip turns 44k rows back into Python lists in 36 ms; mincore needs 472 ms, because every field is decoded bit-by-bit in interpreted code and every value becomes a Python object. For a storage format this matters more than the ratio — people read far more often than they write.

**Memory footprint.** mincore carries ~1.6× the encode heap and ~1.3× the decode heap of gzip-plus-unpack. The difference is representation: gzip moves packed 8-byte values plus a small, fixed zlib state, while mincore materializes a Python `int`/`float` object per cell (~28/24 bytes) with a list slot for each, so its peak grows ~3–4× faster per value before any codec work. The absolute numbers are modest at 44k rows; a million-row column is where it bites. (Measured as peak Python heap; zlib's C buffers add a few hundred KB and don't change the shape.)

**The honest caveat.** These gaps are mostly a *language* gap, not an algorithm gap: gzip is zlib in C; mincore is pure Python. A Rust/C core doing column-at-a-time, vectorized decode would move these numbers by an order of magnitude. So read this as "the cost of the current implementation," not a fundamental ceiling — and as the honest reason to use gzip today if speed is what you need. It is also why the next section is a *size* fix, not a speed fix.

## Trade-offs & Failure Modes

Same data, split by column. "mincore" is the payload from whichever encoder the selector chose; "gzip" is `gzip -9` on the same column's raw 8-byte values.

| column | encoder | mincore B/value | gzip B/value |
|---|---|---:|---:|
| `timestamp` | delta-of-delta | **0.88** | 3.71 |
| `open` | Gorilla XOR | 5.94 | **2.90** |
| `high` | Gorilla XOR | 5.28 | **2.69** |
| `low` | Gorilla XOR | 5.27 | **2.67** |
| `close` | Gorilla XOR | 5.95 | **2.91** |
| `volume` (×1e8 → int) | delta-of-delta | 4.55 | 4.56 |

The delta encoder and the column layout are real wins. Gorilla on prices is the mistake. The rest of this section is the honest ledger — including how the format can *fail*, which matters more than the ratios.

**Wins**
- **Delta-of-delta on regular time.** 0.88 B/value vs 3.71 for gzip — roughly 4×, because a 1-minute series has an almost-constant second difference.
- **Column layout helps any compressor.** Per-column gzip sums to 867,761 bytes vs 1,003,982 for interleaved rows — ~14% before a single custom encoder is written.
- **Lossless and self-describing.** The encoding tag is stored per column, decode dispatches through the registry, and the full month round-trips exactly (NaN bit patterns included). Adding an encoder doesn't break old files.
- **No heavy dependencies.** Stdlib only, a few hundred lines, and the container is inspectable by hand.

**Losses**
- **Gorilla XOR on the price columns.** 5.3–6.0 B/value vs gzip's 2.7–2.9. XOR is built for stable bit patterns; tick-quantized doubles are not stable. (See the lessons below.)
- **No entropy stage.** A good part of gzip's float edge is Huffman over the residual bytes; mincore stops at the transform.
- **Bottom line.** 1.72× vs 2.13× — about 24% larger, and the four float columns are the entire deficit.

**Failure modes / sharp edges**
- **DoD's 6-bit width prefix caps a residual at <2^63.** `encode_dod` asserts `nbits <= 63`; one wild outlier raises `AssertionError`. Selection guards the *sample*, but the pipeline applies the chosen encoder to the *full* column outside that guard — so a column that looks smooth in its first 10% can still blow up later.
- **Selection is front-biased.** It samples only `values[:min(10%, 10_000)]`. A column that starts quiet and turns noisy can get the wrong encoder for its tail. Correctness survives (the tag is stored and every encoder round-trips), but size regresses — a silent failure.
- **Encoder errors are swallowed.** `select_encoder` catches `Exception` and moves on, so a crashing encoder just looks "not chosen." Fine for a prototype; not something to trust blindly.
- **Fixed field widths.** Names are 1 byte (≤255), dict strings 2 bytes (≤65,535), vocab/column/row counts 4–8 bytes. A long symbol or a wide schema hits `struct.error`.
- **No nulls.** Any `None` breaks the applicability checks and then `varint`; Gorilla preserves NaN *bit patterns*, which is not missing-value support.
- **Volume scaling is schema-coupled.** `int(round(v*1e8))` lives in `pipeline.py` and silently rounds sources with finer precision.
- **Throughput is incidental.** Pure Python, bit-at-a-time; ~0.6 s for 44k rows. Fine for a study, not for a stream.
- **The thinnest tests guard the riskiest parts.** `test_container.py` and `test_select.py` are empty, and the format plus the chooser are exactly where a silent regression would hide.

## What this taught me

**1. Delta encoding is a bet on smoothness, and timestamps are almost perfectly smooth.**
The second difference of a 1-minute series is 0 nearly everywhere. My encoder spends 6 bits on a width prefix plus ~1–2 bits of payload and lands at 0.88 B/value. `gzip`, which only sees absolute microsecond integers, manages 3.71 — a **4× win** for a transform over a general-purpose compressor, on data that is genuinely arithmetic. The same trick on `volume` barely ties (4.55 vs 4.56) because volume actually moves. Delta encoding pays off only when the residual is small; it is not magic.

**2. Column layout is a measurable win — even for gzip.**
If I `gzip` each column separately and sum the results, I get **867,761 bytes** (19.4 B/row) versus **1,003,982** for whole interleaved rows. Grouping same-typed, same-magnitude values improves locality for *any* compressor, not just mine. So the columnar premise is sound. mincore's loss is not "columnar was wrong" — it's that one columnar encoder is matched to the wrong data.

**3. Gorilla XOR is for stable bit patterns, not fixed-point prices.**
The Gorilla paper targets slowly varying metrics where consecutive doubles share exponent and high mantissa bits, so the XOR is mostly zeros and the leading/trailing-zero window gets reused. Binance prices are ~5 significant figures stored as doubles at tick granularity: a one-tick move flips low mantissa bits, the XOR is wide, and the previous window almost never fits. Result: 5.3–6.0 B/value. gzip gets 2.7–2.9 on the exact same floats because it exploits byte-level structure that XOR scrambles. **A transform doesn't create compressibility; it exposes it.** Match it to the structure or it fights you.

**4. The remaining wins are a better transform for prices, then entropy coding.**
Gorilla is the wrong transform for tick-quantized prices; the fix reuses the delta + zigzag machinery that already wins on timestamps and ties on volume (see *What I'd do next*). On top of that, gzip's float edge is largely Huffman over a skewed byte distribution, so entropy-coding the residuals (Phase 3) and adding a price-aware predictor (Phase 4) is where the rest of the gap closes. I shaped the code so each step is one new registry entry, not a rewrite.

## How it works

```
rows ──► select.py ──► encoders.py ──► container.py ──► bytes
         (sample,      (varint |        (MINC header,
          try all,      dod | gorilla |  column table,
          keep min)     dict)           payloads)
```

- **`bitio.py`** — MSB-first bit reader/writer. The only place raw bit twiddling lives. Documented contract: `flush()` right-pads the last byte with zeros; byte writes auto-align; the reader needs an explicit element count to know when to stop (padding bits are indistinguishable from data).
- **`encoders.py`** — four pure encoders behind one registry: `varint` (LEB128 + zigzag, universal fallback), `dod` (delta-of-delta, bit-packed), `gorilla` (XOR floats), `dict` (string dictionary + varint codes). Each entry is `(encode, decode, applicability_check)`. No encoder knows about any other encoder or about the container.
- **`container.py`** — `MINC` magic, version, row count, a column table of `(name, type_tag, enc_tag, payload_len)`, then the payloads. Decode dispatches `enc_tag` through the registry, so the file describes how to read itself.
- **`select.py`** — samples the front of a column (`min(10%, 10_000)`), runs every applicable encoder, keeps the smallest. A buggy encoder is skipped, not fatal. Ordering is deterministic so tags are reproducible.
- **`pipeline.py`** — `encode_ohlcv` / `decode_ohlcv` for a fixed OHLCV schema. Volume is scaled ×1e8 to make it integer-valued so delta encoding applies, then divided back on decode. That scale is a documented hack; it belongs in an encoder wrapper eventually.

## Usage

```python
from bench.datasets.load import load_binance_klines
from mincore.pipeline import encode_ohlcv, decode_ohlcv

rows = load_binance_klines("BTCUSDT-1m-2026-08.csv")
blob = encode_ohlcv(rows, symbols=["BTCUSDT"] * len(rows))

n, cols = decode_ohlcv(blob)
assert n == len(rows)
assert cols["close"] == [r["close"] for r in rows]   # lossless
```

## Reproduce it

```bash
uv sync --group bench --group dev

# One month of 1m klines from data.binance.vision (free, no API key)
curl -O https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/1m/BTCUSDT-1m-2026-08.zip
unzip BTCUSDT-1m-2026-08.zip -d bench/datasets/

uv run python -m bench.compare_gzip   # size table above
uv run python -m bench.compare_ops    # CPU / memory / decode table above
uv run pytest                         # data-dependent tests skip if CSV absent
```

Datasets are gitignored; the benchmark needs the CSV present. Sizes are deterministic run to run; wall-clock timings are machine-dependent and, for mincore, pure-Python (see the CPU table above).

## What I'd do next

**1. Fix the price columns with tick-scaled delta + zigzag.** This is the highest-leverage change and it reuses machinery the codec already has. The volume column already proves the pattern — make the values integer, then delta them. Prices are the same shape once you quantize to the instrument's tick: for BTCUSDT that is `0.01`, *not* the `1e-8` the CSV prints.

```
tick  = 0.01                          # per symbol, stored in the container
p_i   = round(price_i / tick)         # exact integer ticks (assert no remainder)
d_i   = p_i - p_{i-1}                 # small signed step
bytes = varint(d_i)                   # existing encoder: zigzag + LEB128
```

The implementation is deliberately boring: a new `ENC_NAMES` entry (`tick_delta`) that wraps the existing `varint` encoder with a scale + first-difference preprocessor, plus the `int_scaled` wrapper the volume hack should become. Selection picks it on cost like any other encoder; the tick rides in the column payload, so decode stays self-describing and old files are unaffected.

Measured offline on the same month (prototype, not shipped):

| plan | `close` B/value |
|---|---:|
| Gorilla XOR (current) | 5.95 |
| gzip -9 on the doubles | 2.91 |
| tick-scaled delta + zigzag varint | **1.87** |
| … then gzip over the varint stream | 1.75 |

The scale is the whole game: `×1e2` (the real tick) gives 1.87 B/value; `×1e8` gives 4.52 — still better than Gorilla, but it throws the win away because you're encoding noise in the low digits. Scale to the tick, store the scale, and require it to divide the price exactly.

**2. Expected impact.** Swapping all four price columns to this (timestamp and volume untouched) projects to **~570 KB vs gzip's 1.00 MB**: 3.76× vs raw and ~43% smaller than gzip, flipping today's ~24% deficit into a clear win. Definition of done: all four price columns select `tick_delta`, the full month round-trips bit-exact, `close` lands ≤ 2.0 B/value, and the container grows by only the tick header.

**3. …but this is a size fix, not a speed fix.** It replaces Gorilla with a cheaper transform; decode still pays a Python-object-per-value cost, so the ~13× decode gap from the section above stays until the core is compiled.

**4. Two things fell out of the prototype.**
- **First difference beats second on prices** (1.87 vs 2.17 B/value). Timestamps are arithmetic (constant delta → DoD); prices are a random walk (i.i.d. steps → first delta). Pick the order to match the data, not by habit.
- **Order of work.** Land `tick_delta` first — biggest, simplest win. Then (Phase 3) entropy-code the residuals: gzip over the varint stream already shaves 1.87 → 1.75. Then (Phase 4) a cheap predictor (prior close, per-symbol tick) ahead of it. In parallel, pay down the warts above: move volume scaling into `int_scaled`, add real container/selector tests, and a `make check` target.

## Repo status

- Phase 1 & 2 complete; Phase 3 not started.
- `pyarrow` is declared but unused — reserved for Parquet dataset loading.
- No CLI and no streaming API; only `encode_ohlcv` / `decode_ohlcv`.
- No `make check` target yet; `uv run pytest` is the current gate.
