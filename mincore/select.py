"""select.py — cost-based encoder selection.

Given a column of values, sample it, run every applicable encoder, and return
the name of the one with the smallest output. The container stores the chosen
encoder tag so decode can dispatch by lookup.

Why *block* sampling instead of a prefix
----------------------------------------
Encoder size depends on local sequence structure (dod and gorilla both predict
the next value from the previous one), so a single random shuffle would
destroy exactly the signal we are trying to measure. But a pure prefix is
front-biased: a column that starts quiet and turns noisy later gets the wrong
encoder for its tail. We therefore take a handful of contiguous blocks spread
across the whole column and sum each encoder's size over those blocks.

Numbers from `bench/select_study.py` (17 columns: 12 real BTC/ETH columns plus
adversarial synthetics, monthly data = 44,640 rows):
  - prefix(10%, cap 10k): 16/17 exact, but infinite regret on the
    "quiet then 64-bit-overflow" column (picks dod, which cannot encode the
    tail at all). median selection time ~9.1 ms.
  - blocks(8, 10%, cap 10k): 17/17 exact, 1.0000 max regret, ~9.1 ms.
  - encoding the whole column to select: 17/17 exact but ~100 ms.
blocks(2/4/8/16) were indistinguishable on this set; 8 is kept because it
covers more of the tail for the same measured cost.

Design notes:
  - Encoders that raise are silently skipped. A buggy encoder doesn't
    kill the whole pipeline; it should just lose the selection. The pipeline
    additionally falls back if the winner later fails on the full column.
  - The default sample size is min(10%, 10_000, len(values)), with SAMPLE_MIN
    making sub-1000-row columns exact (cheap enough to encode in full).
"""

from __future__ import annotations

from mincore.encoders import ENC_NAMES, REGISTRY

SAMPLE_FRACTION = 0.10
SAMPLE_MIN = 1000
SAMPLE_MAX = 10_000
SAMPLE_BLOCKS = 8


def _sample_blocks(values: list) -> list[list]:
    """Contiguous blocks spread across the column, preserving local order."""
    n = len(values)
    target = max(SAMPLE_MIN, min(SAMPLE_MAX, int(n * SAMPLE_FRACTION)))
    target = min(target, n)
    if target >= n or SAMPLE_BLOCKS <= 1:
        return [values]

    nblocks = min(SAMPLE_BLOCKS, target)
    block = max(1, target // nblocks)
    span = n - block
    starts = [i * span // (nblocks - 1) for i in range(nblocks)]
    return [values[s:s + block] for s in starts]


def select_encoder(values: list) -> str:
    """Return the name of the cheapest applicable encoder for `values`."""
    if not values:
        return "varint"  # arbitrary; empty columns encode to nothing

    blocks = _sample_blocks(values)
    best_name = None
    best_size = None

    for name in ENC_NAMES:                        # deterministic order
        enc_fn, _dec_fn, applies = REGISTRY[name]
        if not all(applies(block) for block in blocks):
            continue
        try:
            size = sum(len(enc_fn(block)) for block in blocks)
        except Exception:                         # noqa: BLE001 - loser is skipped
            continue
        if best_size is None or size < best_size:
            best_size = size
            best_name = name

    if best_name is None:
        # nothing applicable: fall back to varint (universal)
        return "varint"
    return best_name
