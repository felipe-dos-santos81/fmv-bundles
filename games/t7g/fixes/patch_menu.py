#!/usr/bin/env python3
"""Draw a text start menu into sphinx.vdx inside INTRO.GJD (needs Pillow).

The 25th Anniversary data blanks the start menu because its own engine draws it; stock
ScummVM shows black there. sphinx.vdx is one uncompressed 640x320 still (shown at y=80),
so it is overwritten in place, same size. Hotspots come from script.grv (640x480 coords).
usage: patch_menu.py GAME_DIR   (reads INTRO.GJD.orig, writes INTRO.GJD)"""
import struct, sys
from PIL import Image, ImageDraw, ImageFont
g = sys.argv[1]
rl = open(g + '/INTRO.RL', 'rb').read()
e = next(rl[i:i+20] for i in range(0, len(rl), 20) if rl[i:i+12].rstrip(b'\0').lower() == b'sphinx.vdx')
off, size = struct.unpack('<II', e[12:])
gjd = bytearray(open(g + '/INTRO.GJD.orig', 'rb').read())
d = gjd[off:off+size]
assert d[:2] == b'\x67\x92' and d[8] == 0x20 and d[14] == 0, 'not an uncompressed still'
w, h, bpp = struct.unpack_from('<HHH', d, 16)
assert (w, h, bpp) == (160, 80, 8) and size == 8 + 8 + 6 + 768 + w*h*4
F = __file__.removesuffix('patch_menu.py') + 'font.ttf'
im = Image.new('P', (640, 320), 0); dr = ImageDraw.Draw(im); dr.fontmode = '1'
def text(y, s, px, col): dr.text((320, y), s, fill=col, font=ImageFont.truetype(F, px), anchor='mm')
text(70, 'The 7th Guest', 64, 2)
text(264-80, 'Continue', 30, 1)      # hotspot 259,245-381,284 (only when a save exists)
text(312-80, 'New Game', 30, 1)      # hotspot 203,298-434,327
text(363-80, 'Quit (click twice)', 26, 1)  # hotspot 213,353-426,374, then the same spot confirms
pal = bytes([0,0,0, 225,215,190, 170,25,20]) + bytes(768-9)
px = im.load(); out = bytearray()
for by in range(h):
    for bx in range(w):
        b = [px[bx*4+k % 4, by*4+k//4] for k in range(16)]
        c1 = max(b); m = sum(1 << (15-k) for k in range(16) if b[k] == c1)
        c0 = min(b); out += bytes([c1, c0]) + struct.pack('<H', m)
new = d[:22] + pal + out
assert len(new) == size
gjd[off:off+size] = new
open(g + '/INTRO.GJD', 'wb').write(gjd)
