import gzip
import struct
import zlib

from . import (TAG_END, TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG, TAG_FLOAT,
               TAG_DOUBLE, TAG_BYTE_ARRAY, TAG_STRING, TAG_LIST, TAG_COMPOUND,
               TAG_INT_ARRAY, TAG_LONG_ARRAY, Byte, Short, Int, Long, Float,
               Double, ByteArray, IntArray, LongArray, Compound, List)

MAX_DEPTH = 512


class NbtError(ValueError):
    pass


def _need(buf, pos, n):
    if n < 0 or pos + n > len(buf):
        raise NbtError(f"unexpected end of data at offset {pos} (need {n} bytes)")


def _read_string(buf, pos):
    _need(buf, pos, 2)
    n = struct.unpack_from(">H", buf, pos)[0]
    pos += 2
    _need(buf, pos, n)
    return bytes(buf[pos:pos + n]).decode("utf-8", errors="replace"), pos + n


def _read_payload(tag, buf, pos, depth):
    if depth > MAX_DEPTH:
        raise NbtError("NBT nesting too deep")
    if tag == TAG_BYTE:
        _need(buf, pos, 1)
        return Byte(struct.unpack_from(">b", buf, pos)[0]), pos + 1
    if tag == TAG_SHORT:
        _need(buf, pos, 2)
        return Short(struct.unpack_from(">h", buf, pos)[0]), pos + 2
    if tag == TAG_INT:
        _need(buf, pos, 4)
        return Int(struct.unpack_from(">i", buf, pos)[0]), pos + 4
    if tag == TAG_LONG:
        _need(buf, pos, 8)
        return Long(struct.unpack_from(">q", buf, pos)[0]), pos + 8
    if tag == TAG_FLOAT:
        _need(buf, pos, 4)
        return Float(struct.unpack_from(">f", buf, pos)[0]), pos + 4
    if tag == TAG_DOUBLE:
        _need(buf, pos, 8)
        return Double(struct.unpack_from(">d", buf, pos)[0]), pos + 8
    if tag == TAG_BYTE_ARRAY:
        _need(buf, pos, 4)
        n = struct.unpack_from(">i", buf, pos)[0]
        pos += 4
        _need(buf, pos, n)
        return ByteArray(buf[pos:pos + n]), pos + n
    if tag == TAG_STRING:
        return _read_string(buf, pos)
    if tag == TAG_LIST:
        _need(buf, pos, 5)
        sub = buf[pos]
        n = struct.unpack_from(">i", buf, pos + 1)[0]
        pos += 5
        if n < 0:
            raise NbtError(f"negative list length at offset {pos - 4}")
        if n and sub == TAG_END:
            raise NbtError("non-empty list of TAG_End")
        out = List(elem_type=sub)
        for _ in range(n):
            v, pos = _read_payload(sub, buf, pos, depth + 1)
            out.append(v)
        return out, pos
    if tag == TAG_COMPOUND:
        out = Compound()
        while True:
            _need(buf, pos, 1)
            t = buf[pos]
            pos += 1
            if t == TAG_END:
                return out, pos
            name, pos = _read_string(buf, pos)
            out[name], pos = _read_payload(t, buf, pos, depth + 1)
    if tag == TAG_INT_ARRAY:
        _need(buf, pos, 4)
        n = struct.unpack_from(">i", buf, pos)[0]
        pos += 4
        _need(buf, pos, 4 * n)
        return IntArray(struct.unpack_from(f">{n}i", buf, pos)), pos + 4 * n
    if tag == TAG_LONG_ARRAY:
        _need(buf, pos, 4)
        n = struct.unpack_from(">i", buf, pos)[0]
        pos += 4
        _need(buf, pos, 8 * n)
        return LongArray(struct.unpack_from(f">{n}q", buf, pos)), pos + 8 * n
    raise NbtError(f"unknown tag id {tag} at offset {pos}")


def read_nbt(buf, offset=0):
    _need(buf, offset, 1)
    tag = buf[offset]
    if tag == TAG_END:
        raise NbtError("root tag is TAG_End")
    name, pos = _read_string(buf, offset + 1)
    value, pos = _read_payload(tag, buf, pos, 0)
    return name, value, pos


def load_nbt(data):
    data = bytes(data)
    try:
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        elif len(data) > 2 and data[0] == 0x78 and data[1] in (0x01, 0x5E, 0x9C, 0xDA):
            data = zlib.decompress(data)
    except (OSError, zlib.error, EOFError) as exc:
        raise NbtError(f"cannot decompress NBT: {exc}") from exc
    name, value, _ = read_nbt(data, 0)
    return name, value
