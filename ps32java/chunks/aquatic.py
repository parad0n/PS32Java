import struct

from . import ChunkDecodeError, UnsupportedChunkFormat

VERSION = 12


def peek_header(payload):
    if len(payload) < 10:
        return None
    return struct.unpack_from(">ii", payload, 2)


def decode_aquatic_chunk(payload):
    pos = peek_header(payload)
    where = f" at chunk {pos}" if pos else ""
    raise UnsupportedChunkFormat(
        f"chunk version 12 (sectioned tile storage, TU69-TU75){where} is not "
        "supported: its layout could not be verified, so it is skipped "
        "rather than risk a corrupt conversion")
