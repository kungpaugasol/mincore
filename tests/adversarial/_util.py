"""Hand-build containers so malformed headers can be tested byte-for-byte."""

import struct

from mincore.container import MAGIC, VERSION


def build(rows, cols, *, magic=MAGIC, version=VERSION, ncols=None, trailer=b""):
    """cols: iterable of (name_bytes, type_tag, enc_tag, payload)."""
    cols = list(cols)
    out = bytearray(magic)
    out += struct.pack("<BQI", version, rows, len(cols) if ncols is None else ncols)
    for name, type_tag, enc_tag, payload in cols:
        out += struct.pack("<B", len(name))
        out += name
        out += struct.pack("<BBI", type_tag, enc_tag, len(payload))
    for _, _, _, payload in cols:
        out += payload
    out += trailer
    return bytes(out)


def simple(payload=b"\x00", *, rows=1, enc_tag=3, type_tag=0, name=b"x", **kwargs):
    return build(rows, [(name, type_tag, enc_tag, payload)], **kwargs)
