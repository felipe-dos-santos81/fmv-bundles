"""Compare two 32-bit DLLs, apart from their timestamps and checksums: compare_shim.py BUILT BUNDLED"""
import struct
import sys
from pathlib import Path


class Image:
    def __init__(self, path):
        self.data = bytearray(Path(path).read_bytes())
        try:
            pe, = struct.unpack_from("<I", self.data, 0x3C)
            signature, _, count, _, _, _, optional_size = struct.unpack_from("<4sHHIIIH", self.data, pe)
            optional = pe + 24
            magic, = struct.unpack_from("<H", self.data, optional)
            exports, = struct.unpack_from("<I", self.data, optional + 96)
            self.sections = []                  # name, start and end in the file
            stamps = [pe + 8, optional + 64]    # link time, checksum
            for at in range(optional + optional_size, optional + optional_size + 40 * count, 40):
                name, _, rva, size, offset = struct.unpack_from("<8sIIII", self.data, at)
                self.sections.append((name.rstrip(b"\0").decode("latin-1"), offset, offset + size))
                if rva <= exports < rva + size:
                    stamps.append(exports - rva + offset + 4)
            for at in stamps:
                struct.pack_into("<I", self.data, at, 0)
        except struct.error:
            signature = magic = None
        if signature != b"PE\0\0" or magic != 0x10B:
            sys.exit(f"{path}: not a PE32 file")

    def section_at(self, offset):
        return next((name for name, start, end in self.sections if start <= offset < end), "headers")


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    built, bundled = map(Image, sys.argv[1:])
    differ = {}
    for i, (a, b) in enumerate(zip(built.data, bundled.data)):
        if a != b:
            differ.setdefault(built.section_at(i), []).append(i)
    for name, places in differ.items():
        print(f"{name}: {len(places)} bytes differ, the first at file offset {places[0]:#x}")
    if len(built.data) != len(bundled.data):
        print(f"lengths: {len(built.data)} and {len(bundled.data)}")
    return 1 if built.data != bundled.data else 0


if __name__ == "__main__":
    sys.exit(main())
