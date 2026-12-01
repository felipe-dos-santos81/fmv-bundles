#!/usr/bin/env python3
"""Start Mad Dog McCree with "Move Mouse on Reload" off, so that the game leaves the pointer alone (R turns it on).
Usage: patch_reload.py <game folder>   (reads MDM.exe.orig, writes MDM.exe)"""
import hashlib, pathlib, sys
game = pathlib.Path(sys.argv[1])
d = bytearray((game / "MDM.exe.orig").read_bytes())
assert hashlib.sha256(d).hexdigest().startswith("681cf46ded4fa611"), "not the MDM.exe that this was made for"
assert d[0xe010:0xe014] == b"\1\0\0\0" and d[0x10448:0x1044c] == b"\x88\0\x5e\x9c"
d[0xe010] = 0           # the option, at 0x40e010
d[0x10448] = 0x80       # its menu item: MF_END without MF_CHECKED
(game / "MDM.exe").write_bytes(d)
