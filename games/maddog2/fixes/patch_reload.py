#!/usr/bin/env python3
"""Start Mad Dog II with "Move Mouse on Reload" off, so that the game leaves the pointer alone (R turns it on).
Usage: patch_reload.py <game folder>   (reads MD2.exe.orig, writes MD2.exe)"""
import hashlib, pathlib, sys
game = pathlib.Path(sys.argv[1])
d = bytearray((game / "MD2.exe.orig").read_bytes())
assert hashlib.sha256(d).hexdigest().startswith("5dd0e29c8cf1745d"), "not the MD2.exe that this was made for"
assert d[0xd010:0xd014] == b"\1\0\0\0" and d[0xf448:0xf44c] == b"\x88\0\x5e\x9c"
d[0xd010] = 0           # the option, at 0x40d010
d[0xf448] = 0x80        # its menu item: MF_END without MF_CHECKED
(game / "MD2.exe").write_bytes(d)
