"""pipeline.py — registry-driven pipeline.

This replaces the Phase 1 hardcoded pipeline. Every column goes through
select_encoder, which samples the column and picks the cheapest applicable
encoder. The chosen encoder is stored in the container header, so decode
dispatches by tag lookup.

Schema-specific handling:
  - Volume is stored as scaled integers (×1e8) to enable DoD. Future updates will eventually push
    this into the encoder itself (i.e. an 'int_scaled' wrapper) but for now
    the pipeline handles it.
"""

from __future__ import annotations

import io

from mincore.container import (
    T_FLOAT,
    T_INT,
    T_STR,
    Column,
    _read_container_from_fileobj,
    _write_container_to_fileobj,
)
from mincore.encoders import ENC_NAMES, REGISTRY
from mincore.select import select_encoder

#The registry doesn't need this,
#the container does for self-description.
_SCHEMA_TYPES = {
    "timestamp": T_INT,
    "open":      T_FLOAT,
    "high":      T_FLOAT,
    "low":       T_FLOAT,
    "close":     T_FLOAT,
    "volume":    T_FLOAT,   # declared float; encoded as scaled int internally
    "symbol":    T_STR,
}


def _scaled_volume(rows: list[dict]) -> list[int]:
    """Volume × 1e8 as ints, so DoD/varint can operate on it."""
    return [int(round(r["volume"] * 1e8)) for r in rows]


def _fallback_order(type_tag: int, preferred: str) -> list[str]:
    """Encoders to try if `preferred` fails on the *full* column.

    Selection only sees a sample, so a column that looks smooth up front can
    still contain a dod-killing outlier later. Falling back by declared type
    keeps decode lossless and the tag honest. Order mirrors ENC_NAMES.
    """
    if type_tag == T_STR:
        allowed = {"dict"}
    elif type_tag == T_INT:
        allowed = {"dod", "varint"}
    else:
        allowed = {"gorilla"}
    order = [preferred] + [n for n in ENC_NAMES if n != preferred and n in allowed]
    return order


def _encode_column(name: str, type_tag: int, values: list) -> Column:
    preferred = select_encoder(values)
    last_exc: Exception | None = None
    for enc_name in _fallback_order(type_tag, preferred):
        enc_fn, _dec_fn, _applies = REGISTRY[enc_name]
        try:
            payload = enc_fn(values)
        except Exception as exc:       # noqa: BLE001 - fall back, don't abort the file
            last_exc = exc
            continue
        return Column(name, type_tag, ENC_NAMES.index(enc_name), payload)
    raise ValueError(f"no encoder could represent column {name!r}") from last_exc


def encode_ohlcv(rows: list[dict], symbols: list[str] | None = None) -> bytes:
    if not rows:
        raise ValueError("no rows")

    n = len(rows)
    cols: list[Column] = []

    # core OHLCV columns
    for name in ("timestamp", "open", "high", "low", "close"):
        vals = [r[name] for r in rows]
        cols.append(_encode_column(name, _SCHEMA_TYPES[name], vals))

    # volume — scaled int treatment
    vol_int = _scaled_volume(rows)
    cols.append(_encode_column("volume", T_INT, vol_int))

    # optional symbol column
    if symbols is not None:
        if len(symbols) != n:
            raise ValueError(f"got {len(symbols)} symbols for {n} rows")
        cols.append(_encode_column("symbol", T_STR, symbols))

    buf = io.BytesIO()
    _write_container_to_fileobj(cols, n, buf)
    return buf.getvalue()


def decode_ohlcv(data: bytes) -> tuple[int, dict[str, list]]:
    buf = io.BytesIO(data)
    row_count, cols = _read_container_from_fileobj(buf)

    out: dict[str, list] = {}
    for c in cols:
        if not 0 <= c.enc_tag < len(ENC_NAMES):
            raise ValueError(f"column {c.name!r} has unknown encoder tag {c.enc_tag}")
        enc_name = ENC_NAMES[c.enc_tag]
        _, dec_fn, _ = REGISTRY[enc_name]
        out[c.name] = dec_fn(c.payload, row_count)

    # undid the preciously used volume scale hack
    if "volume" in out:
        out["volume"] = [v / 1e8 for v in out["volume"]]

    return row_count, out
