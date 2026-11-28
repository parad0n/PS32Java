from collections import Counter
from dataclasses import dataclass

AIR = 0


@dataclass(frozen=True)
class TargetProfile:
    name: str
    missing_ids: frozenset


def _range(a, b):
    return frozenset(range(a, b + 1))


TARGETS = {
    "1.7.10": TargetProfile("1.7.10", _range(165, 169) | _range(176, 255)),
    "1.8.9": TargetProfile("1.8.9", _range(198, 255)),
    "1.12.2": TargetProfile("1.12.2", frozenset({253, 254})),
}
DEFAULT_TARGET = "1.12.2"


class BlockConversionResult:
    def __init__(self, blocks, data, replaced):
        self.blocks = blocks
        self.data = data
        self.replaced = replaced


def convert_blocks(chunk, profile):
    blocks = bytearray(chunk.blocks)
    data = bytearray(chunk.data)
    replaced = Counter()
    for bid in profile.missing_ids:
        needle = bytes([bid])
        n = blocks.count(needle)
        if not n:
            continue
        replaced[bid] = n
        pos = blocks.find(needle)
        while pos != -1:
            blocks[pos] = AIR
            data[pos] = 0
            pos = blocks.find(needle, pos + 1)
    return BlockConversionResult(blocks, data, replaced)


def compute_height_map(blocks):
    out = [0] * 256
    for x in range(16):
        for z in range(16):
            col = blocks[(x * 16 + z) * 256:(x * 16 + z) * 256 + 256]
            top = 0
            for y in range(255, -1, -1):
                if col[y]:
                    top = y + 1
                    break
            out[z * 16 + x] = top
    return out
