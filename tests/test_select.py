"""Deterministic selector tests; the cost-model study lives in
bench/select_study.py and the property tests in tests/test_pbt_encoders.py."""

from mincore.select import (
    SAMPLE_BLOCKS,
    SAMPLE_MAX,
    _sample_blocks,
    select_encoder,
)


def test_small_column_uses_whole_column():
    values = list(range(500))
    assert _sample_blocks(values) == [values]


def test_empty_column():
    assert _sample_blocks([]) == [[]]


def test_large_column_is_block_sampled():
    values = list(range(SAMPLE_MAX * 3))
    blocks = _sample_blocks(values)
    assert len(blocks) == SAMPLE_BLOCKS
    bounds = [(values.index(b[0]), values.index(b[-1])) for b in blocks]
    assert bounds[0][0] == 0
    assert bounds[-1][1] == len(values) - 1
    for (_, end), (start, _) in zip(bounds, bounds[1:]):
        assert start > end          # disjoint, in order


def test_sampling_does_not_mutate_input():
    values = list(range(20_000))
    snapshot = list(values)
    _sample_blocks(values)
    assert values == snapshot


def test_selection_is_deterministic():
    values = [i * i % 997 for i in range(5000)]
    assert select_encoder(values) == select_encoder(values)


def test_empty_selects_varint():
    assert select_encoder([]) == "varint"


def test_front_bias_is_caught():
    quiet = [1_700_000_000_000 + 60_000 * i for i in range(2000)]
    tail = [(1 << 62) if i % 2 else -(1 << 62) for i in range(8000)]
    assert select_encoder(quiet) == "dod"
    assert select_encoder(quiet + tail) == "varint"


def test_strings_select_dict():
    assert select_encoder(["BTC", "ETH"] * 1000) == "dict"


def test_regular_ints_select_dod():
    assert select_encoder([1_700_000_000_000 + 60_000 * i for i in range(5000)]) == "dod"
