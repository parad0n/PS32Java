# Third-party notices

This project's code is original, but the binary format knowledge comes from
studying two MIT-licensed projects. No source file was copied; formats were
re-implemented in Python.

* **LCEStudio** - MIT, Copyright (c) 2026 mrtitanic777
  https://github.com/mrtitanic777/LCEStudio
  Used as a format reference (GAMEDATA container, region/RLE framing, tile
  storage v8-v11, pre-TU17 NBT chunks) and, through its encoder, to produce
  the cross-check fixtures in `tests/fixtures/`.
  Its LICENSE notes that some bundled third-party components are NOT covered
  by MIT; none of those were used.
* **OpenLCE-Converter** - MIT, Copyright (c) 2026 ASThome00
  https://github.com/lantern-lce/OpenLCE-Converter
  Used to cross-check the v8/v9 tile-storage and region layout.
* **PS3ToJava** - could not be located (no repository found by name), so it was
  neither studied nor used.
* je2be (GPL-3.0) turned up in searches and was deliberately NOT used.
