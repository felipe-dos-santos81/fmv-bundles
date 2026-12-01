#!/usr/bin/env python3
"""Halve the mouse speed of RIPPER.EXE 1.05: python3 patch_mouse.py <folder with RIPPER.EXE>

The game adds raw mickeys to its 640x480 cursor, twice as fast as the pointer in the
1280-wide window. The patch moves the cursor by floor(mickeys / 2) and keeps the
remainder for the next poll, so slow movements are not lost.
Reads RIPPER.EXE.orig (made on the first run). To change the speed, edit SHIFT (0 = original).
"""
import hashlib, pathlib, shutil, sys

SHIFT = 1
SHA = "99583019690c467228043ef28d8ff594f77a352773654783105e8abccb85c484"
M = (1 << SHIFT) - 1
keep = lambda off, n: bytes([0x66, 0x83, 0x60, off, M]).ljust(n, b"\x90")  # and word [eax+off], M
h = bytes.fromhex
PATCHES = [  # (original, replacement), addresses as loaded
    (h("66c740040000 66c740060000 66c7400c0000 c60000 668b5006 66895008 668b500c"),  # 59311, 20 Hz poll
     h("66c740040000") + keep(6, 6) + h("66c7400c0000 c60000") + keep(8, 8) + h("668b500c")),
    (h("c1fb10 c1f910 85db"),                                                         # 5934a
     bytes([0xC1, 0xFB, 0x10 + SHIFT, 0xC1, 0xF9, 0x10 + SHIFT]) + h("85db")),
    (h("66c740040000 66c740080000 668b4804 66894802 668b4808 66894806"),              # 593c7, mouse event
     h("66c740040000") + keep(8, 6) + h("668b4804 66894802") + keep(6, 8)),
]

folder = pathlib.Path(sys.argv[1])
exe, orig = folder / "RIPPER.EXE", folder / "RIPPER.EXE.orig"
src = orig if orig.exists() else exe
data = src.read_bytes()
if hashlib.sha256(data).hexdigest() != SHA:
    sys.exit(f"{src}: not RIPPER.EXE 1.05, nothing changed")
if not orig.exists():
    shutil.copy2(exe, orig)
for old, new in PATCHES if SHIFT else []:
    assert len(old) == len(new) and data.count(old) == 1, old.hex()
    data = data.replace(old, new)
exe.write_bytes(data)
print("patched", exe)
