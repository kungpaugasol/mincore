"""Benchmark the *selector* itself: how much sample do we need to pick well?

For every test column we compute the true optimum (encode the whole column with
each applicable encoder, keep the smallest) and compare it with the choice made
from a sample. Two strategies are compared:

  prefix(k)      — first k values (the old behaviour)
  blocks(B, k)   — B contiguous blocks of size k//B spread across the column

Reported per strategy: exact-match accuracy, mean/max size regret (chosen full
size / optimal full size), and selection wall time. The constants in
mincore/select.py are set from the block rows that win here.

    uv run python -m bench.select_study
"""

import gc
import random
import statistics
import time

from bench.datasets.load import load_binance_klines
from mincore.encoders import ENC_NAMES, REGISTRY

BTC = "bench/datasets/BTCUSDT-1m-2026-08.csv"
ETH = "bench/datasets/ETHUSDT-1m-2026-08.csv"


def _spread(values, target, nblocks):
    n = len(values)
    target = min(target, n)
    if target >= n or nblocks <= 1:
        return [values]
    nblocks = min(nblocks, target)
    block = max(1, target // nblocks)
    span = n - block
    starts = [i * span // (nblocks - 1) for i in range(nblocks)]
    return [values[s:s + block] for s in starts]


def _applicable(name, blocks):
    applies = REGISTRY[name][2]
    return all(applies(b) for b in blocks)


def _choose(blocks):
    best_name, best_size = "varint", None
    for name in ENC_NAMES:
        if not _applicable(name, blocks):
            continue
        enc_fn = REGISTRY[name][0]
        try:
            size = sum(len(enc_fn(b)) for b in blocks)
        except Exception:  # noqa: BLE001 - mirrors select.py
            continue
        if best_size is None or size < best_size:
            best_name, best_size = name, size
    return best_name


def _full_size(values, name):
    if not _applicable(name, [values]):
        return None
    try:
        return len(REGISTRY[name][0](values))
    except Exception:  # noqa: BLE001
        return None


def _columns():
    rows = load_binance_klines(BTC)
    eth = load_binance_klines(ETH)
    out = {}
    for tag, rs in (("btc", rows), ("eth", eth)):
        for name in ("timestamp", "open", "high", "low", "close"):
            out[f"{tag}.{name}"] = [r[name] for r in rs]
        out[f"{tag}.volume"] = [int(round(r["volume"] * 1e8)) for r in rs]

    rng = random.Random(7)
    # front-biased: smooth then adversarial tail (the documented failure mode)
    quiet = [1_700_000_000_000 + 60_000 * i for i in range(2_000)]
    overflow_tail = [(1 << 62) if i % 2 else -(1 << 62) for i in range(8_000)]
    out["synth.quiet_then_overflow"] = quiet + overflow_tail
    noisy = [quiet[-1]]
    for _ in range(9_000):
        noisy.append(noisy[-1] + rng.randint(1, 1 << 40))
    out["synth.quiet_then_noisy"] = quiet + noisy[1:]

    close = [r["close"] for r in rows[:3_000]]
    out["synth.price_regime_shift"] = close + [
        close[-1] * (1 + rng.gauss(0, 0.01)) for _ in range(6_000)
    ]
    out["synth.ints_noisy"] = [rng.randint(0, 1 << 30) for _ in range(10_000)]
    out["synth.strings"] = [rng.choice(["BTC", "ETH", "SOL", "AVAX"]) for _ in range(10_000)]
    return out


def _strategies():
    out = []
    for k in (100, 500, 1_000, 5_000):
        out.append((f"prefix({k})", lambda v, k=k: [v[:k]]))
    out.append(("prefix(10%,cap10k)", lambda v: [v[:min(10_000, max(1, int(len(v) * 0.10)))]]))
    out.append(("prefix(full)", lambda v: [v]))
    for b in (2, 4, 8, 16):
        out.append(
            (
                f"blocks({b},10%,cap10k)",
                lambda v, b=b: _spread(v, max(1_000, min(10_000, int(len(v) * 0.10))), b),
            )
        )
    return out


def main():
    cols = _columns()
    optimum = {}
    best_size = {}
    for key, vals in cols.items():
        sizes = {n: _full_size(vals, n) for n in ENC_NAMES}
        sizes = {n: s for n, s in sizes.items() if s is not None}
        best = min(sizes, key=sizes.get)
        optimum[key] = best
        best_size[key] = sizes[best]
    print(f"columns: {len(cols)}  (optimum shown per column)\n")
    for key in cols:
        print(f"  {key:<28} {optimum[key]:<7} {best_size[key]:>10,} B")
    print()

    header = f"{'strategy':<24}{'exact':>8}{'mean regret':>13}{'max regret':>11}{'sel ms':>9}"
    print(header)
    print("-" * len(header))
    for label, make_blocks in _strategies():
        matches = 0
        regrets = []
        samples = []
        for key, vals in cols.items():
            gc.collect()
            t0 = time.perf_counter()
            chosen = _choose(make_blocks(vals))
            samples.append(time.perf_counter() - t0)
            full = _full_size(vals, chosen)
            if chosen == optimum[key]:
                matches += 1
            if full is None:  # chosen encoder cannot represent the full column
                regrets.append(float("inf"))
            else:
                regrets.append(full / best_size[key])
        mean_regret = statistics.mean(regrets)
        max_regret = max(regrets)
        print(
            f"{label:<24}{matches:>4}/{len(cols):<3}"
            f"{mean_regret:>13.4f}{max_regret:>11.4f}"
            f"{statistics.median(samples) * 1000:>9.2f}"
        )

    print("\nRead: blocks() should match the full optimum more often than the same")
    print("budget of prefix(), especially on synth.quiet_then_overflow, without")
    print("measurably increasing selection time on the 44,640-row real columns.")


if __name__ == "__main__":
    main()
