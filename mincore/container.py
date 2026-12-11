import struct
from dataclasses import dataclass

MAGIC = b"MINC"
VERSION = 1

# type tags
T_INT = 0
T_FLOAT = 1
T_STR = 2
T_BYTES = 3


@dataclass
class Column:
    name: str
    type_tag: int
    enc_tag: int
    payload: bytes


def _read_exact(f, n: int, what: str) -> bytes:
    data = f.read(n)
    if len(data) != n:
        raise ValueError(f"truncated container: expected {n} bytes for {what}, got {len(data)}")
    return data


def _remaining(f) -> int | None:
    """Bytes left in a seekable stream, or None if we can't tell cheaply."""
    try:
        if not f.seekable():
            return None
        cur = f.tell()
        f.seek(0, 2)
        end = f.tell()
        f.seek(cur)
        return end - cur
    except (AttributeError, OSError):
        return None


def _write_container_to_fileobj(columns, row_count, f):
    if not 0 <= row_count < (1 << 64):
        raise ValueError(f"row_count {row_count} does not fit the 8-byte header field")
    f.write(MAGIC)
    f.write(struct.pack("<BQI", VERSION, row_count, len(columns)))
    for c in columns:
        name = c.name.encode()
        if len(name) > 0xFF:
            raise ValueError(f"column name is {len(name)} bytes (max 255)")
        if not 0 <= c.type_tag <= 0xFF or not 0 <= c.enc_tag <= 0xFF:
            raise ValueError("type_tag/enc_tag must fit one byte")
        if len(c.payload) > 0xFFFFFFFF:
            raise ValueError("column payload exceeds the 4-byte length field")
        f.write(struct.pack("<B", len(name)))
        f.write(name)
        f.write(struct.pack("<BBI", c.type_tag, c.enc_tag, len(c.payload)))
    for c in columns:
        f.write(c.payload)


def write_container(columns, row_count, out_path):
    with open(out_path, "wb") as f:
        _write_container_to_fileobj(columns, row_count, f)


def _read_container_from_fileobj(f):
    if _read_exact(f, 4, "magic") != MAGIC:
        raise ValueError("not a mincore container (bad magic)")
    version, row_count, ncols = struct.unpack("<BQI", _read_exact(f, 13, "header"))
    if version != VERSION:
        raise ValueError(f"unsupported container version {version} (expected {VERSION})")
    cols = []
    for i in range(ncols):
        nlen = struct.unpack("<B", _read_exact(f, 1, f"column {i} name length"))[0]
        name_raw = _read_exact(f, nlen, f"column {i} name")
        try:
            name = name_raw.decode()
        except UnicodeDecodeError as exc:
            raise ValueError(f"column {i} name is not valid utf-8") from exc
        type_tag, enc_tag, plen = struct.unpack(
            "<BBI", _read_exact(f, 6, f"column {i} table entry")
        )
        cols.append((name, type_tag, enc_tag, plen))
    out = []
    for i, (name, type_tag, enc_tag, plen) in enumerate(cols):
        remaining = _remaining(f)
        if remaining is not None and plen > remaining:
            raise ValueError(
                f"column {i} ({name!r}) declares {plen} payload bytes, only {remaining} remain"
            )
        payload = _read_exact(f, plen, f"column {i} ({name!r}) payload")
        out.append(Column(name, type_tag, enc_tag, payload))
    return row_count, out


def read_container(path):
    with open(path, "rb") as f:
        return _read_container_from_fileobj(f)
