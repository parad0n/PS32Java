# Test fixtures

`lcestudio_chunk_v8/9/10/11.bin.z`, `lcestudio_nbt_256/128.bin.z` are chunk payloads
produced by LCEStudio's independent encoder (`lce/converter/lce_recode.py`,
MIT License, (c) 2026 mrtitanic777, https://github.com/mrtitanic777/LCEStudio)
from a synthetic terrain chunk (chunk x=-3, z=5, lastUpdate=123456,
inhabitedTime=777, terrainPopulated=2).  `expected_arrays.bin.z` holds that
chunk's source arrays (blocks, data, sky, block light: 65536 bytes each in
console order, then height map 256 and biomes 256).  All files are
zlib-compressed.

They are NOT real PS3 saves.  They show that this project's decoder agrees
with a second, independently written implementation of the same format.
