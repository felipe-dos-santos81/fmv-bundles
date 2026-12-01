import struct
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "compare_shim.py"
PE = 0x80                                  # e_lfanew
OPTIONAL = PE + 24
SECTIONS = OPTIONAL + 224
TEXT, EDATA = 0x200, 0x400                 # in the file; loaded at 0x1000 and 0x2000


def dll(**fields):
    """A PE32 file of two sections. The fields are written over it: offset name -> 32-bit value."""
    data = bytearray(0x600)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, PE)
    struct.pack_into("<4sHHIIIHH", data, PE, b"PE\0\0", 0x14C, 2, 1111, 0, 0, 224, 0x2102)
    struct.pack_into("<H", data, OPTIONAL, 0x10B)
    struct.pack_into("<I", data, OPTIONAL + 28, 0x6B100000)
    struct.pack_into("<I", data, OPTIONAL + 64, 2222)
    struct.pack_into("<III", data, OPTIONAL + 92, 16, 0x2000, 40)
    struct.pack_into("<8sIIII", data, SECTIONS, b".text", 0x200, 0x1000, 0x200, TEXT)
    struct.pack_into("<8sIIII", data, SECTIONS + 40, b".edata", 0x200, 0x2000, 0x200, EDATA)
    data[TEXT:TEXT + 4] = b"\x55\x89\xe5\xc3"
    struct.pack_into("<II", data, EDATA, 0, 3333)
    offsets = {"timestamp": PE + 8, "checksum": OPTIONAL + 64, "image_base": OPTIONAL + 28, "subsystem": OPTIONAL + 68,
               "code": TEXT, "export_flags": EDATA, "export_timestamp": EDATA + 4, "export_version": EDATA + 8,
               "export_name": EDATA + 12}
    for name, value in fields.items():
        struct.pack_into("<I", data, offsets[name], value)
    return bytes(data)


@pytest.fixture
def compare(tmp_path):
    def run(built, bundled):
        files = tmp_path / "built.dll", tmp_path / "bundled.dll"
        for file, data in zip(files, (built, bundled)):
            file.write_bytes(data)
        return subprocess.run([sys.executable, str(TOOL), *map(str, files)], capture_output=True, text=True)
    return run


def test_same_bytes_pass(compare):
    assert compare(dll(), dll()).returncode == 0


def test_timestamps_and_checksum_may_differ(compare):
    assert compare(dll(), dll(timestamp=9, checksum=9, export_timestamp=9)).returncode == 0


@pytest.mark.parametrize("field, where", [("code", ".text"), ("image_base", "headers"), ("subsystem", "headers"),
                                          ("export_flags", ".edata"), ("export_version", ".edata"),
                                          ("export_name", ".edata")])
def test_any_other_difference_fails_and_is_named(compare, field, where):
    result = compare(dll(), dll(**{field: 0x12345678}))
    assert result.returncode == 1
    assert where in result.stdout


def test_another_length_fails(compare):
    assert compare(dll(), dll() + b"\0").returncode == 1


@pytest.mark.parametrize("data", [b"", b"MZ", b"not a DLL" * 100, dll()[:0x1A0]])
def test_not_a_pe_file_fails(compare, data):
    result = compare(data, data)
    assert result.returncode == 1
    assert "not a PE32 file" in result.stderr
    assert "Traceback" not in result.stderr


def test_dll_without_exports_passes(compare):
    data = bytearray(dll())
    struct.pack_into("<II", data, OPTIONAL + 96, 0, 0)
    assert compare(data, data).returncode == 0
