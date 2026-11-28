import gzip
import struct

from . import (TAG_END, TAG_BYTE, TAG_SHORT, TAG_INT, TAG_LONG, TAG_FLOAT,
               TAG_DOUBLE, TAG_BYTE_ARRAY, TAG_STRING, TAG_LIST, TAG_COMPOUND,
               TAG_INT_ARRAY, TAG_LONG_ARRAY, tag_id_of)


def _string(s):
    b = s.encode("utf-8")
    if len(b) > 0xFFFF:
        raise ValueError("NBT string longer than 65535 bytes")
    return struct.pack(">H", len(b)) + b


def _payload(tag, value, out):
    if tag == TAG_BYTE:
        out += struct.pack(">b", int(value))
    elif tag == TAG_SHORT:
        out += struct.pack(">h", int(value))
    elif tag == TAG_INT:
        out += struct.pack(">i", int(value))
    elif tag == TAG_LONG:
        out += struct.pack(">q", int(value))
    elif tag == TAG_FLOAT:
        out += struct.pack(">f", float(value))
    elif tag == TAG_DOUBLE:
        out += struct.pack(">d", float(value))
    elif tag == TAG_BYTE_ARRAY:
        out += struct.pack(">i", len(value)) + bytes(value)
    elif tag == TAG_STRING:
        out += _string(value)
    elif tag == TAG_INT_ARRAY:
        out += struct.pack(">i", len(value)) + struct.pack(f">{len(value)}i", *value)
    elif tag == TAG_LONG_ARRAY:
        out += struct.pack(">i", len(value)) + struct.pack(f">{len(value)}q", *value)
    elif tag == TAG_LIST:
        sub = getattr(value, "elem_type", None)
        if (sub is None or sub == TAG_END) and len(value):
            sub = tag_id_of(value[0])
        if sub is None:
            sub = TAG_END
        out += struct.pack(">bi", sub, len(value))
        for item in value:
            _payload(sub, item, out)
    elif tag == TAG_COMPOUND:
        for k, v in value.items():
            t = tag_id_of(v)
            out += bytes([t]) + _string(k)
            _payload(t, v, out)
        out.append(TAG_END)
    else:
        raise ValueError(f"cannot write tag id {tag}")


def write_nbt(value, name=""):
    out = bytearray()
    t = tag_id_of(value)
    out.append(t)
    out += _string(name)
    _payload(t, value, out)
    return bytes(out)


def write_gzip(value, name=""):
    return gzip.compress(write_nbt(value, name), 6, mtime=0)
