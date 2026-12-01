import io
import json
import os
import struct
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pycdlib
import pytest

from fmvrun import prepare as prepare_module
from fmvrun.game import FileCheck, InputForm, NoGameFound, WrongEdition, find_input, message_for, unchanged
from fmvrun.images import BadImage, Disc
from fmvrun.prepare import CannotPrepare, prepare

from conftest import GAME, put, sha

MAKE_MANIFEST = Path(__file__).resolve().parent.parent / "tools" / "make_manifest.py"
MOVIE = bytes(range(256)) * 20  # more than one sector
FILES = {"/README.TXT;1": b"hello", "/EMPTY.;1": b"", "/DATA/MOVIE.AVI;1": MOVIE}
LISTED = {"README.TXT": 5, "EMPTY": 0, "DATA/MOVIE.AVI": len(MOVIE)}
MODES = {"MODE1/2048": (2048, 0), "MODE1/2352": (2352, 16), "MODE2/2352": (2352, 24)}


def iso_bytes(label="TESTCD", files=FILES, **kwargs):
    iso = pycdlib.PyCdlib()
    iso.new(vol_ident=label, interchange_level=3, **kwargs)
    folders = {"/"}
    for path, data in files.items():
        folder = path.rsplit("/", 1)[0] or "/"
        if folder not in folders:
            folders.add(folder)
            iso.add_directory(folder, **({"joliet_path": folder.lower()} if kwargs.get("joliet") else {}))
        iso.add_fp(io.BytesIO(data), len(data), path,
                   **({"joliet_path": path[:-2].lower().rstrip(".")} if kwargs.get("joliet") else {}))
    out = io.BytesIO()
    iso.write_fp(out)
    iso.close()
    return out.getvalue()


def put_iso(path, **kwargs):
    return put(path, iso_bytes(**kwargs))


def sectors(data, mode):
    size, offset = MODES[mode]
    assert len(data) % 2048 == 0
    return b"".join(b"\xaa" * offset + data[i:i + 2048] + b"\xbb" * (size - offset - 2048)
                    for i in range(0, len(data), 2048))


def put_cue(cue, mode="MODE1/2352", text=None, data=None, bin_name=None):
    put(cue.parent / (bin_name or cue.stem + ".bin"), sectors(data or iso_bytes(), mode))
    text = text or f'FILE "{cue.stem}.bin" BINARY\r\n  TRACK 01 {mode}\r\n    INDEX 01 00:00:00\r\n'
    return put(cue, text if isinstance(text, bytes) else text.encode())


def check_disc(path, tmp_path):
    disc = Disc(path)
    try:
        assert disc.label == "TESTCD"
        assert dict(disc.files()) == LISTED
        for name in LISTED:
            disc.extract(name, tmp_path / "out")
        assert (tmp_path / "out" / "README.TXT").read_bytes() == b"hello"
        assert (tmp_path / "out" / "EMPTY").read_bytes() == b""
        assert (tmp_path / "out" / "DATA" / "MOVIE.AVI").read_bytes() == MOVIE
    finally:
        disc.close()


# Disc

def test_iso(tmp_path):
    check_disc(put_iso(tmp_path / "whatever.iso"), tmp_path)


def test_joliet_names_are_not_used(tmp_path):
    check_disc(put_iso(tmp_path / "x.iso", joliet=3), tmp_path)


@pytest.mark.parametrize("mode", MODES)
def test_cue(tmp_path, mode):
    check_disc(put_cue(tmp_path / "x.CUE", mode), tmp_path)


@pytest.mark.parametrize("text", [
    b"\xef\xbb\xbffile X.BIN binary\ntrack 1 mode1/2352\nindex 1 0:0:0",
    b'REM GENRE x\nCATALOG 1\nFILE "x.BIN" BINARY\nTRACK 01 MODE1/2352\nFLAGS DCP\nINDEX 01 00:00:00 ;x\n'
    b"TRACK 02 AUDIO\nINDEX 01 10:00:00\n",
])
def test_cue_spellings(tmp_path, text):
    check_disc(put_cue(tmp_path / "x.cue", text=text), tmp_path)


@pytest.mark.parametrize("line", ['FILE "Día 1.bin" BINARY', "FILE día 1.BIN BINARY"])
@pytest.mark.parametrize("encoding", ["utf-8", "cp1252"])
def test_cue_file_name_with_spaces_and_accents(tmp_path, line, encoding):
    text = f"{line}\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n".encode(encoding)
    check_disc(put_cue(tmp_path / "x.cue", text=text, bin_name="Día 1.bin"), tmp_path)


def test_cue_file_in_a_folder_below(tmp_path):
    text = 'FILE "bin\\x.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n'
    put(tmp_path / "BIN" / "X.bin", sectors(iso_bytes(), "MODE1/2352"))
    check_disc(put(tmp_path / "x.cue", text.encode()), tmp_path)


def test_first_data_track_at_its_index(tmp_path):
    """Three audio sectors in one file, then two pregap sectors of another size before the data track."""
    put(tmp_path / "a.wav", b"sound")
    put(tmp_path / "x.bin", b"a" * 3 * 2352 + b"p" * 2 * 2048 + iso_bytes())
    check_disc(put(tmp_path / "x.cue", b'FILE "a.wav" WAVE\nTRACK 01 AUDIO\nINDEX 01 00:00:00\n'
                                       b'FILE "x.bin" BINARY\nTRACK 02 AUDIO\nINDEX 01 00:00:00\n'
                                       b"TRACK 03 MODE1/2048\nINDEX 00 00:00:03\nINDEX 01 00:00:05\n"
                                       b"TRACK 04 MODE1/2352\nINDEX 01 59:00:00\n"), tmp_path)


def test_first_index_that_is_not_zero(tmp_path):
    put(tmp_path / "x.bin", b"p" * 150 * 2352 + sectors(iso_bytes(), "MODE1/2352"))
    check_disc(put(tmp_path / "x.cue", b"FILE x.bin BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:02:00\n"), tmp_path)


@pytest.mark.parametrize("name", ["../x.bin", "..\\x.bin", "/x.bin", "C:\\x.bin", "a/../../x.bin"])
def test_cue_file_outside_the_folder(tmp_path, name):
    put(tmp_path / "x.bin", sectors(iso_bytes(), "MODE1/2352"))
    cue = put(tmp_path / "game" / "x.cue", f'FILE "{name}" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00'.encode())
    with pytest.raises(BadImage, match="x.cue"):
        Disc(cue)


def test_cue_without_its_bin_names_it(tmp_path):
    cue = put_cue(tmp_path / "x.cue")
    (tmp_path / "x.bin").unlink()
    with pytest.raises(BadImage, match="x.cue.*x.bin.*missing"):
        Disc(cue)


@pytest.mark.parametrize("text, reason", [
    (b"FILE x.bin BINARY\nTRACK 01 AUDIO\nINDEX 01 00:00:00", "data track"),
    (b"FILE x.bin BINARY\nTRACK 01 MODE2/2336\nINDEX 01 00:00:00", "MODE2/2336"),
    (b"TRACK 01 MODE1/2352\nINDEX 01 00:00:00", "data track"),
    (b"", "data track"), (bytes(range(256)) * 9, "data track"),
    (b"FILE x.bin BINARY\nTRACK 01 MODE1/2352\nINDEX 01 " + b"1" * 5000 + b":00:00", "data track"),
    (b"FILE x.bin BINARY\nTRACK 01 MODE1/2352\nINDEX " + b"1" * 5000 + b" 00:00:00", "data track"),
    (b"FILE x.bin BINARY\nTRACK 01 " + b"A" * 500_000, "not supported"),
    (b"FILE" + b" " * 500_000 + b"\n" + b"FILE x" + b" " * 500_000 + b"y\x00\n", "data track"),
    (b"FILE" + b" " * 20_000 + b"x" * 20_000 + b" BINARY\nTRACK 1 MODE1/2352\nINDEX 1 0:0:0", "not valid"),
    (b"FILE \"a\0b\" BINARY\nTRACK 1 MODE1/2352\nINDEX 1 0:0:0", "not valid"),
    (b"FILE \"\" BINARY\nTRACK 1 MODE1/2352\nINDEX 1 0:0:0", "relative"),
    (b"FILE x.bin BINARY\nTRACK 1 MODE1/2352\nINDEX 1 999:59:74", "data CD"),
    (b"FILE x.bin BINARY\nTRACK 1 MODE1/2352\nINDEX 1 0:0:100", "data track"),
    (b"FILE x.bin BINARY\nTRACK 1 AUDIO\nINDEX 1 0:0:5\nTRACK 2 MODE1/2352\nINDEX 1 0:0:2\n"
     b"FILE y.bin BINARY", "order"),
    (b"FILE x.bin BINARY\nTRACK 1 MODE1/2048\nINDEX 0 50:0:0\nTRACK 2 MODE1/2352\nINDEX 0 49:0:0\n"
     b"INDEX 1 0:0:0", "order"),  # the track would start before its file
])
def test_bad_cue(tmp_path, text, reason):
    with pytest.raises(BadImage, match=f"x.cue.*{reason}"):
        Disc(put_cue(tmp_path / "x.cue", text=text or b"\n"))
    game = game_with(FORM)
    put_iso(tmp_path / "good.iso")
    assert find_input(game, tmp_path).discs == {"TESTCD": tmp_path / "good.iso"}
    (tmp_path / "good.iso").unlink()
    with pytest.raises(NoGameFound) as e:
        find_input(game, tmp_path)
    assert len(message_for(e.value, game)) < 1500


def test_folder_named_as_an_image(folder):
    (folder / "x.iso").mkdir()
    (folder / "y.cue").mkdir()
    game = game_with(FORM)
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    text = message_for(e.value, game)
    assert "x.iso: this is a folder" in text and "y.cue: this is a folder" in text and "Errno" not in text


def test_unreadable_image_is_named(folder, monkeypatch):
    put_iso(folder / "x.iso")
    real = Path.open
    monkeypatch.setattr(Path, "open", lambda p, *a, **k: real(folder / "gone", *a, **k) if p.suffix == ".iso"
                        else real(p, *a, **k))
    with pytest.raises(BadImage, match="^x.iso: No such file"):
        Disc(folder / "x.iso")


@pytest.mark.parametrize("data", [b"", b"junk" * 20000, iso_bytes()[:34000]])
def test_bad_iso(tmp_path, data, monkeypatch):
    path = put(tmp_path / "bad.iso", data)
    opened, real = [], Path.open
    monkeypatch.setattr(Path, "open", lambda p, *a, **k: opened.append(real(p, *a, **k)) or opened[-1])
    with pytest.raises(BadImage, match="bad.iso"):
        Disc(path)
    assert opened[0].closed  # Windows cannot rename or delete an open file


def patched(data, old, new):
    assert len(old) == len(new) and old in data
    return data.replace(old, new)


def test_big_endian_extent_that_disagrees(tmp_path):  # as on the fourth disc of Ripper
    data = iso_bytes()
    both = [struct.pack("<I", n) + struct.pack(">I", n) for n in range(16, 64)]
    at = data.index(b"\x22\x00", data.index(b"MOVIE.AVI;1") - 200)  # an entry of DATA: its "." or ".."
    assert data[at + 2:at + 10] in both
    check_disc(put(tmp_path / "x.iso", data[:at + 6] + b"\x00\x00\x00\x77" + data[at + 10:]), tmp_path)


def entry_at(data, name):
    """Where the directory entry of a name starts."""
    return data.index(bytes([len(name)]) + name) - 32


def with_number(data, entry, offset, value):
    at = entry + offset
    return data[:at] + struct.pack("<I", value) + data[at + 4:]


def test_pycdlib_is_not_needed():
    code = "import sys, fmvrun.__main__, fmvrun.images; sys.exit('pycdlib' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def entry(name, start, size, flags=0):
    data = struct.pack("<I", start) + struct.pack(">I", start) + struct.pack("<I", size) + struct.pack(">I", size)
    data = b"\0" + data + b"\0" * 7 + bytes([flags]) + b"\0" * 6 + bytes([len(name)]) + name
    data += b"\0" * (len(data) % 2 == 0)
    return bytes([len(data) + 1]) + data


def raw_iso(path, sectors, root_size=2048, length=200):
    """An image whose root is sector 20; sectors: number -> its data."""
    sectors = {17: b"\xffCD001", **sectors}
    sectors[16] = b"\1CD001" + b"\0" * 34 + b"TESTCD".ljust(32) + b"\0" * 56 + struct.pack("<H", 2048)
    sectors[16] = sectors[16].ljust(156, b"\0") + entry(b"\0", 20, root_size, 2)
    data = bytearray(length * 2048)
    for number, content in sectors.items():
        data[number * 2048:number * 2048 + len(content)] = content
    return put(path, bytes(data))


def test_folder_loop_is_read_once(tmp_path):
    data = iso_bytes()
    root = struct.unpack("<I", data[16 * 2048 + 158:][:4])[0]
    disc = Disc(put(tmp_path / "x.iso", with_number(data, entry_at(data, b"DATA"), 2, root)))
    disc.close()
    assert dict(disc.files()) == {"README.TXT": 5, "EMPTY": 0}


def test_two_folders_with_one_address(tmp_path):
    disc = Disc(raw_iso(tmp_path / "x.iso", {20: entry(b"A", 21, 2048, 2) + entry(b"B", 21, 2048, 2),
                                             21: entry(b"X.TXT;1", 30, 5)}))
    disc.close()
    assert dict(disc.files()) == {"A/X.TXT": 5}


def test_deep_folders_are_refused(tmp_path):
    chain = {20 + i: entry(b"D", 21 + i, 2048, 2) for i in range(300)}
    with pytest.raises(BadImage, match="x.iso.*too long"):
        Disc(raw_iso(tmp_path / "x.iso", chain, length=400))


def spy_on_reads(monkeypatch):
    reads, real = [], Disc._read
    monkeypatch.setattr(Disc, "_read", lambda self, start, size: reads.append(size) or real(self, start, size))
    return reads


def test_overlapping_folders_are_refused(tmp_path, monkeypatch):
    reads = spy_on_reads(monkeypatch)
    root = b"".join(entry(b"F%02d" % i, 21 + i, 100 * 2048, 2) for i in range(40))
    with pytest.raises(BadImage, match="x.iso.*too large"):
        Disc(raw_iso(tmp_path / "x.iso", {20: root}))
    assert sum(reads) <= 5 << 20


@pytest.mark.parametrize("where", ["root", "folder"])
def test_huge_folder_is_refused_before_it_is_read(tmp_path, monkeypatch, where):
    huge = 600_000_000
    path = raw_iso(tmp_path / "x.iso", {20: entry(b"D", 21, huge, 2)}, huge if where == "root" else 2048)
    os.truncate(path, 650_000_000)  # sparse
    reads = spy_on_reads(monkeypatch)
    with pytest.raises(BadImage, match="x.iso.*too large"):
        Disc(path)
    assert max(reads) == 2048


def test_endless_descriptors_are_refused(tmp_path, monkeypatch):
    path = raw_iso(tmp_path / "x.iso", {i: b"\2CD001" for i in range(18, 1000)}, length=1000)
    data = bytearray(path.read_bytes())
    data[16 * 2048] = data[17 * 2048] = 2
    path.write_bytes(data)
    reads = spy_on_reads(monkeypatch)
    with pytest.raises(BadImage, match="x.iso"):
        Disc(path)
    assert len(reads) <= 100


@pytest.mark.parametrize("length", [10, 33, 200])
def test_entry_that_does_not_fit_is_refused(tmp_path, length):  # it is too short, or runs past its folder
    data = iso_bytes()
    at = entry_at(data, b"README.TXT;1")
    data = with_number(data, 16 * 2048 + 156, 10, at % 2048 + 100)  # the size of the root
    data = data[:at] + bytes([length]) + data[at + 1:]
    with pytest.raises(BadImage, match="x.iso"):
        Disc(put(tmp_path / "x.iso", data))


def test_name_longer_than_its_entry_is_refused(tmp_path):
    data = iso_bytes()
    at = entry_at(data, b"MOVIE.AVI;1")  # no padding follows this name
    with pytest.raises(BadImage, match="x.iso"):
        Disc(put(tmp_path / "x.iso", data[:at + 32] + b"\xff" + data[at + 33:]))


@pytest.mark.parametrize("size", [1_000_000])
def test_folder_past_the_end_is_refused(tmp_path, size):
    data = iso_bytes()
    with pytest.raises(BadImage, match="x.iso.*incomplete"):
        Disc(put(tmp_path / "x.iso", with_number(data, entry_at(data, b"DATA"), 10, size)))


def test_entries_in_the_second_sector_of_a_folder(tmp_path):
    files = {f"/F{i:07}.DAT;1": b"x" for i in range(100)}
    disc = Disc(put_iso(tmp_path / "x.iso", files=files))
    assert dict(disc.files()) == {name[1:-2]: 1 for name in files}
    disc.close()


def test_joliet_only_descriptor_is_no_volume(tmp_path):
    data = iso_bytes(joliet=3)
    with pytest.raises(BadImage, match="x.iso"):
        Disc(put(tmp_path / "x.iso", data[:16 * 2048] + b"\2" + data[16 * 2048 + 1:]))


@pytest.mark.parametrize("size", [0, 3, 65535])
def test_bad_block_size_is_refused(tmp_path, size):
    data = iso_bytes()
    at = 16 * 2048 + 128
    with pytest.raises(BadImage, match="x.iso"):
        Disc(put(tmp_path / "x.iso", data[:at] + struct.pack("<H", size) + data[at + 2:]))


@pytest.mark.parametrize("name", [b"../../E.TXT", b"A/../../E.T", b"..\\..\\E.TXT", b"C:EVIL1.TXT", b"A\0B\0\0\0\0\0\0\0\0"])
def test_unsafe_name_hides_only_that_file(tmp_path, name):
    data = iso_bytes(files={"/ABCDEFGH.TX;1": b"x", "/OTHER.TXT;1": b"other"})
    assert len(name) == 11
    disc = Disc(put(tmp_path / "x.iso", data.replace(b"ABCDEFGH.TX", name)))
    disc.extract_all(tmp_path / "a" / "out")
    disc.close()
    assert tree(tmp_path) == ["a/out/OTHER.TXT", "x.iso"]
    assert dict(disc.files()) == {"OTHER.TXT": 5}


@pytest.mark.parametrize("name", [b".. ", b"...", b"CON", b"nul", b"A:B"])
def test_unsafe_folder_name_hides_only_that_folder(tmp_path, name):
    data = iso_bytes(files={"/ABC/X.TXT;1": b"x", "/OTHER.TXT;1": b"other"})
    disc = Disc(put(tmp_path / "x.iso", data.replace(b"\x03ABC", b"\x03" + name)))
    disc.close()
    assert dict(disc.files()) == {"OTHER.TXT": 5}


@pytest.mark.parametrize("name, safe", [
    *[(n, False) for n in ("CON", "con.txt", "NUL.A.B", "AUX .TXT", "PRN", "COM1.DAT", "LPT9", "COM\xb9", "CONIN$", "conout$",
                           "A*B", "A?B", 'A"B', "A<B", "A>B", "A|B")],
    *[(n, True) for n in ("CONSOLE.TXT", "COM.DAT", "COM10", "NULL", "A.CON", "_CON", "A B", "A'B", "\xc9T\xc9.TXT")]])
def test_names_that_windows_cannot_write(tmp_path, name, safe):
    disc = Disc(raw_iso(tmp_path / "x.iso", {20: entry(name.encode("latin-1") + b";1", 30, 0)}))
    disc.close()
    assert [n for n, _ in disc.files()] == [name] * safe


def test_associated_file_is_not_listed(tmp_path):  # the resource fork on a Mac disc
    data = bytearray(iso_bytes(files={"/A.TXT;1": b"fork", "/B.TXT;1": b"data"}))
    data[data.index(b"A.TXT;1") - 8] = 4
    data[data.index(b"B.TXT;1")] = ord("A")
    disc = Disc(put(tmp_path / "x.iso", bytes(data)))
    assert list(disc.files()) == [("A.TXT", 4)]
    disc.extract("A.TXT", tmp_path)
    disc.close()
    assert (tmp_path / "A.TXT").read_bytes() == b"data"


def test_file_in_two_extents(tmp_path):
    data = bytearray(iso_bytes(files={"/A.TXT;1": b"first " * 400, "/B.TXT;1": b"second"}))
    at = data.index(b"B.TXT;1")
    data[at:at + 1] = b"A"
    data[data.index(b"A.TXT;1") - 8] = 0x80
    disc = Disc(put(tmp_path / "x.iso", bytes(data)))
    disc.extract("A.TXT", tmp_path)
    assert list(disc.files()) == [("A.TXT", 2406)]
    disc.close()
    assert (tmp_path / "A.TXT").read_bytes() == b"first " * 400 + b"second"


def test_first_of_two_files_with_one_name(tmp_path):
    data = bytearray(iso_bytes(files={"/A.TXT;1": b"first", "/B.TXT;1": b"second"}))
    data[data.index(b"B.TXT;1")] = ord("A")
    disc = Disc(put(tmp_path / "x.iso", bytes(data)))
    assert list(disc.files()) == [("A.TXT", 5)]
    disc.close()


def test_empty_file_with_an_address_past_the_end_is_complete(tmp_path):
    data = iso_bytes()
    disc = Disc(put(tmp_path / "x.iso", with_number(data, entry_at(data, b"EMPTY.;1"), 2, 0xffff)))
    assert disc.complete("EMPTY")
    disc.close()


def test_data_starts_after_the_extended_attributes(tmp_path):
    data = iso_bytes()
    at = entry_at(data, b"README.TXT;1")
    data = with_number(data, at, 2, struct.unpack_from("<I", data, at + 2)[0] - 1)
    check_disc(put(tmp_path / "x.iso", data[:at + 1] + b"\1" + data[at + 2:]), tmp_path)


def test_image_that_shrinks_while_it_is_read_never_gives_a_short_file(tmp_path):
    path = put_iso(tmp_path / "x.iso", files={"/ZBIG.AVI;1": b"z" * 900_000})
    disc = Disc(path)
    with path.open("r+b") as f:
        f.truncate(400_000)
    with pytest.raises(BadImage, match="ZBIG.AVI"):
        disc.extract("ZBIG.AVI", tmp_path / "out")
    disc.close()
    assert tree(tmp_path / "out") == []


def test_extract_ignores_case_and_writes_the_wanted_spelling(tmp_path):
    disc = Disc(put_iso(tmp_path / "x.iso"))
    disc.extract("data/movie.AVI", tmp_path / "a", {"data/movie.avi": "Data/Movie.avi"})
    disc.extract("data/movie.AVI", tmp_path / "b")
    with pytest.raises(FileNotFoundError, match="x.iso"):
        disc.extract("NONE", tmp_path)
    disc.close()
    assert [p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.*") if p.parent != tmp_path] == [
        "a/Data/Movie.avi", "b/DATA/MOVIE.AVI"]


def tree(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def test_extract_all(tmp_path):
    disc, lines = Disc(put_iso(tmp_path / "x.iso")), []
    disc.extract_all(tmp_path / "all", progress=lines.append, names={"data/movie.avi": "Data/Movie.avi"})
    disc.extract_all(tmp_path / "some", skip=["*.txt", "data"])
    disc.extract_all(tmp_path / "folder", path="data", names={"movie.avi": "Movie.avi"})
    disc.close()
    assert tree(tmp_path / "all") == ["Data/Movie.avi", "EMPTY", "README.TXT"]
    assert len(lines) == 3 and any("MOVIE.AVI" in line for line in lines)
    assert tree(tmp_path / "some") == ["EMPTY"]
    assert tree(tmp_path / "folder") == ["Movie.avi"]


def test_extract_all_refuses_more_than_a_disc_holds(tmp_path, monkeypatch):
    disc = Disc(put_iso(tmp_path / "x.iso"))
    monkeypatch.setattr("fmvrun.images.MAX_EXTRACTED", len(MOVIE) + 4)
    with pytest.raises(BadImage, match="x.iso.*too large"):
        disc.extract_all(tmp_path / "out")
    assert not (tmp_path / "out").exists()
    disc.extract_all(tmp_path / "out", skip=["readme.txt"])
    disc.extract_all(tmp_path / "folder", path="data")
    disc.close()
    assert tree(tmp_path / "out") == ["DATA/MOVIE.AVI", "EMPTY"] and tree(tmp_path / "folder") == ["MOVIE.AVI"]


def test_extract_never_writes_through_a_link(tmp_path):
    players = put(tmp_path / "players.txt", b"mine")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "README.TXT").symlink_to(players)
    disc = Disc(put_iso(tmp_path / "x.iso"))
    disc.extract("README.TXT", tmp_path / "out")
    disc.close()
    assert players.read_bytes() == b"mine" and (tmp_path / "out" / "README.TXT").read_bytes() == b"hello"


def truncated(tmp_path, label="TESTCD"):
    big = {"/README.TXT;1": b"hello", "/ZBIG.AVI;1": b"z" * 900_000}
    return put(tmp_path / "x.iso", iso_bytes(label, big)[:-600_000])


@pytest.mark.parametrize("mode", [None, "MODE1/2352"])
def test_truncated_image_never_gives_a_short_file(tmp_path, mode):
    path = truncated(tmp_path)
    if mode:
        data = path.read_bytes()
        path = put_cue(tmp_path / "y.cue", data=data[:len(data) // 2048 * 2048])
    disc = Disc(path)
    assert dict(disc.files())["ZBIG.AVI"] == 900_000
    with pytest.raises(BadImage, match="the image is incomplete.*ZBIG.AVI"):
        disc.extract("ZBIG.AVI", tmp_path / "out")
    disc.extract("README.TXT", tmp_path / "out")
    disc.close()
    assert tree(tmp_path / "out") == ["README.TXT"]


def test_reads_in_parts(tmp_path):
    disc = Disc(put_cue(tmp_path / "x.cue", data=iso_bytes(files={"/BIG.AVI;1": b"z" * 5_000_000})))
    reads, real = [], disc._stream.readinto
    disc._stream.readinto = lambda b: reads.append(len(b)) or real(b)
    disc.extract("BIG.AVI", tmp_path / "out")
    disc.close()
    assert max(reads) <= 1 << 20 and (tmp_path / "out" / "BIG.AVI").stat().st_size == 5_000_000


# find_input

def images_form(*entries, assemble=()):
    return InputForm("images", "disc images", list(entries), list(assemble))


README = FileCheck("README.TXT", 5, sha(b"hello"), "TESTCD")
MOVIE_CHECK = FileCheck("data/movie.avi", len(MOVIE), sha(MOVIE), "TESTCD")
FORM = images_form(README, MOVIE_CHECK)


def game_with(form, **kwargs):
    return replace(GAME, inputs=[form], patches=[], writable=[], **kwargs)


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "game"
    d.mkdir()
    return d


def put_folder_disc(folder):
    put(folder / "ReadMe.txt", b"hello")
    put(folder / "Data" / "Movie.AVI", MOVIE)


def test_finds_a_renamed_iso(folder):
    iso = put_iso(folder / "whatever.ISO")
    found = find_input(game_with(FORM), folder)
    assert (found.form, found.root, found.discs) == (FORM, folder, {"TESTCD": iso})
    iso.rename(folder / "closed.iso")


def test_finds_a_cue(folder):
    cue = put_cue(folder / "x.cue", "MODE2/2352")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": cue}


def test_finds_a_disc_one_level_deeper(folder):
    iso = put_iso(folder / "Demo" / "x.iso")
    found = find_input(game_with(FORM), folder)
    assert found.discs == {"TESTCD": iso}
    put(folder / "Demo" / "PATCH.EXE", b"patch")
    found = find_input(game_with(images_form(README, FileCheck("PATCH.EXE", 5))), folder)
    assert (found.root, found.discs) == (folder / "Demo", {"TESTCD": iso})


@pytest.mark.parametrize("below", [".", "Disc 1"])
def test_finds_a_disc_given_as_a_folder(folder, below):
    put_folder_disc(folder / below)
    put(folder / "Other" / "x", b"")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": folder / below}


def test_image_and_folder_together(folder):
    second = FileCheck("SECOND.DAT", 3, sha(b"two"), "SECOND")
    iso = put_iso(folder / "a.iso")
    put(folder / "disc2" / "second.dat", b"two")
    found = find_input(game_with(images_form(README, second)), folder)
    assert found.discs == {"TESTCD": iso, "SECOND": folder / "disc2"}


def test_image_is_used_before_a_folder(folder):
    put_folder_disc(folder / "d")
    iso = put_iso(folder / "z.iso")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": iso}


@pytest.mark.parametrize("extra", [None, "z.iso"])
def test_finds_images_in_folders_of_their_own(folder, extra):
    first = put_iso(folder / "Disc 1" / "x.iso", label="ONE", files={"/X.DAT;1": b"1"})
    second = put_cue(folder / "Disc 2" / "x.cue", data=iso_bytes(label="TWO", files={"/X.DAT;1": b"2"}))
    put_iso(folder / "Disc 1" / "deeper" / "z.iso", label="THREE")
    if extra:
        put_iso(folder / extra, label="OTHER")
    form = images_form(FileCheck("X.DAT", 1, sha(b"1"), "ONE"), FileCheck("X.DAT", 1, sha(b"2"), "TWO"))
    found = find_input(game_with(form), folder)
    assert (found.root, found.discs) == (folder, {"ONE": first, "TWO": second})
    assert unchanged(found)
    with pytest.raises(NoGameFound):
        find_input(game_with(images_form(replace(README, disc="THREE"))), folder)


def test_image_beside_the_files_is_used_before_one_in_a_folder(folder):
    put_iso(folder / "a" / "x.iso")
    top = put_iso(folder / "z.iso")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": top}


@pytest.fixture
def lock():
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("every folder can be read")
    locked = []
    yield lambda path: locked.append(path) or path.chmod(0)
    for path in locked:
        path.chmod(0o700)


@pytest.mark.parametrize("name", ["lost+found", "a", "Data"])
@pytest.mark.parametrize("place", [".", "Disc 1"])
def test_unreadable_folder_does_not_hide_an_image(folder, lock, name, place):
    iso = put_iso(folder / place / "x.iso")
    (folder / name).mkdir()
    lock(folder / name)
    game = game_with(FORM)
    assert find_input(game, folder).discs == {"TESTCD": iso}
    iso.unlink()
    (folder / "Other").mkdir(exist_ok=True)
    put(folder / "README.TXT", b"hello")
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert message_for(e.value, game).count(f"{name}: Permission denied") == 1


def test_unreadable_folder_in_another_folder_does_not_hide_an_image(folder, lock):
    put_iso(folder / "x.iso")
    (folder / "Other" / "Data").mkdir(parents=True)
    lock(folder / "Other" / "Data")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": folder / "x.iso"}


def test_unreadable_folder_of_a_file_beside_the_images(folder, lock):
    put_iso(folder / "x.iso")
    (folder / "a" / "b").mkdir(parents=True)
    (folder / "c").mkdir()
    lock(folder / "a" / "b")
    game = game_with(images_form(README, FileCheck("a/b/PATCH.EXE", 5)))
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    assert "Permission denied" in message_for(e.value, game)


def test_two_labels_name_an_unreadable_folder_once(folder, lock):
    (folder / "Other" / "Data").mkdir(parents=True)
    lock(folder / "Other" / "Data")
    (folder / "c").mkdir()
    game = game_with(images_form(MOVIE_CHECK, replace(MOVIE_CHECK, disc="SECOND")))
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    assert message_for(e.value, game).count("Permission denied") == 1


def test_unreadable_folder_of_the_only_copy(folder, lock):
    (folder / "lost+found").mkdir()
    (folder / "Other").mkdir()
    lock(folder / "lost+found")
    with pytest.raises(NoGameFound) as e:
        find_input(game_with(FORM), folder)
    assert "lost+found" in message_for(e.value, GAME)


def test_copy_that_cannot_be_read_does_not_hide_the_next(folder, lock):
    put_folder_disc(folder / "a")
    put_folder_disc(folder / "b")
    lock(folder / "a" / "ReadMe.txt")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": folder / "b"}


def test_same_path_on_two_discs(folder):
    put_iso(folder / "a.iso", label="ONE", files={"/X.DAT;1": b"1"})
    put_iso(folder / "b.iso", label="TWO", files={"/X.DAT;1": b"2"})
    form = images_form(FileCheck("X.DAT", 1, sha(b"2"), "TWO"), FileCheck("X.DAT", 1, sha(b"1"), "ONE"))
    assert find_input(game_with(form), folder).discs == {"ONE": folder / "a.iso", "TWO": folder / "b.iso"}


def test_the_image_that_matches_more_is_used(folder):
    put_iso(folder / "a.iso", files={"/README.TXT;1": b"other edition"})
    good = put_iso(folder / "b.iso")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": good}


def test_entry_without_a_disc_is_a_file_beside_the_images(folder):
    put_iso(folder / "a.iso")
    game = game_with(images_form(README, FileCheck("PATCH.EXE", 5, sha(b"patch"))))
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("PATCH.EXE", "missing")
    put(folder / "patch.exe", b"patch")
    assert find_input(game, folder).discs == {"TESTCD": folder / "a.iso"}


def test_other_label_is_no_match(folder):
    put_iso(folder / "a.iso", label="OTHER")
    with pytest.raises(NoGameFound):
        find_input(game_with(FORM), folder)


def test_missing_disc_is_named(folder):
    put_iso(folder / "a.iso")
    with pytest.raises(WrongEdition) as e:
        find_input(game_with(images_form(README, FileCheck("X.DAT", 1, None, "SECOND"))), folder)
    assert e.value.reason == "missing" and "SECOND" in e.value.path and "X.DAT" in e.value.path


@pytest.mark.parametrize("check, reason", [
    (FileCheck("README.TXT", 6, None, "TESTCD"), "size"), (FileCheck("README.TXT", 5, sha(b"HELLO"), "TESTCD"), "hash")])
def test_wrong_file_in_an_image(folder, check, reason):
    put_iso(folder / "a.iso")
    with pytest.raises(WrongEdition) as e:
        find_input(game_with(images_form(check)), folder)
    assert e.value.reason == reason


@pytest.mark.parametrize("kind", ["iso", "cue"])
def test_incomplete_image_is_refused_by_size_alone(folder, tmp_path, kind):
    data = truncated(tmp_path).read_bytes()
    if kind == "iso":
        put(folder / "x.iso", data)
    else:
        put_cue(folder / "x.cue", data=data[:len(data) // 2048 * 2048])
    game = game_with(images_form(README, FileCheck("ZBIG.AVI", 900_000, None, "TESTCD")))
    for hashes in (True, False):
        with pytest.raises(WrongEdition) as e:
            find_input(game, folder, hashes=hashes)
        assert (e.value.path, e.value.reason) == ("TESTCD: ZBIG.AVI", "incomplete")
        assert "the image is incomplete" in message_for(e.value, game)


def test_incomplete_file_that_is_not_listed_does_not_matter(folder, tmp_path):
    put(folder / "x.iso", truncated(tmp_path).read_bytes())
    assert find_input(game_with(images_form(README)), folder).discs == {"TESTCD": folder / "x.iso"}


def test_complete_copy_is_used_instead_of_an_incomplete_one(folder, tmp_path):
    whole = iso_bytes(files={"/README.TXT;1": b"hello", "/ZBIG.AVI;1": b"z" * 900_000})
    put(folder / "a.iso", truncated(tmp_path).read_bytes())
    put(folder / "b.iso", whole)
    game = game_with(images_form(README, FileCheck("ZBIG.AVI", 900_000, None, "TESTCD")))
    assert find_input(game, folder).discs == {"TESTCD": folder / "b.iso"}


def test_second_image_with_the_label_is_used_when_the_first_has_other_contents(folder):
    put_iso(folder / "a.iso", files={"/README.TXT;1": b"HELLO", "/DATA/MOVIE.AVI;1": MOVIE})
    put_iso(folder / "b.iso")
    put_iso(folder / "c.iso")
    lines = []
    found = find_input(game_with(FORM), folder, progress=lines.append)
    assert found.discs == {"TESTCD": folder / "b.iso"}
    assert set(found.image_sizes) == {str(folder / "b.iso")}
    assert len(lines) == 3  # README of a, both files of b: nothing is hashed twice
    (folder / "b.iso").unlink()
    (folder / "c.iso").unlink()
    with pytest.raises(WrongEdition) as e:
        find_input(game_with(FORM), folder)
    assert e.value.reason == "hash"


def test_folder_is_used_when_the_image_has_other_contents(folder):
    put_iso(folder / "a.iso", files={"/README.TXT;1": b"HELLO", "/DATA/MOVIE.AVI;1": MOVIE})
    put_folder_disc(folder / "d")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": folder / "d"}


def test_two_images_with_the_label_are_not_hashed_when_another_disc_is_missing(folder, monkeypatch):
    put_iso(folder / "a.iso")
    put_iso(folder / "b.iso")
    monkeypatch.setattr("fmvrun.game._hash_differs", lambda *a: pytest.fail("hashed"))
    with pytest.raises(WrongEdition):
        find_input(game_with(images_form(README, FileCheck("X.DAT", 1, None, "SECOND"))), folder)


def test_unreadable_images_do_not_stop_the_search(folder):
    put(folder / "a.iso", b"junk" * 20000)
    put(folder / "b.cue", b"FILE b.bin BINARY")
    put_iso(folder / "c.iso")
    assert find_input(game_with(FORM), folder).discs == {"TESTCD": folder / "c.iso"}


def test_message_names_unreadable_images(folder):
    put(folder / "a.iso", b"junk" * 20000)
    put(folder / "b.cue", b"FILE b.bin BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00")
    put(folder / "c.bin", sectors(iso_bytes(), "MODE1/2048"))
    put(folder / "setup.bin", b"not a disc")
    game = game_with(FORM)
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    text = message_for(e.value, game)
    assert all(name in text for name in ("a.iso", "b.cue: b.bin is missing", "c.bin: its .cue file is missing"))
    assert "setup.bin" not in text
    put(folder / "README.TXT", b"hello")
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert "a.iso" in message_for(e.value, game)


@pytest.mark.parametrize("mode", ["MODE1/2048", "MODE1/2352"])
def test_message_names_a_bin_without_a_cue(folder, mode):
    data = sectors(iso_bytes(), mode)
    if mode == "MODE1/2352":
        data = b"\0" + b"\xff" * 10 + b"\0" + data[12:]
    put(folder / "c.bin", data)
    game = game_with(FORM)
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    assert "c.bin" in message_for(e.value, game) and ".cue" in message_for(e.value, game)


def test_message_does_not_name_a_bin_that_has_a_cue(folder):
    put_cue(folder / "a.cue", data=iso_bytes(label="OTHER"))
    put(folder / "b.cue", b"")
    put(folder / "b.BIN", sectors(iso_bytes(), "MODE1/2048"))
    put_cue(folder / "c.cue", "MODE1/2048", data=iso_bytes(label="OTHER"), bin_name="d.bin",
            text="FILE d.bin BINARY\nTRACK 01 MODE1/2048\nINDEX 01 00:00:00")
    game = game_with(FORM)
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    assert ".bin" not in message_for(e.value, game).lower()


def test_each_image_is_opened_once_and_closed(folder, monkeypatch):
    names = [f"F{i:04}.DAT" for i in range(300)]
    put_iso(folder / "a.iso", files={f"/{n};1": b"x" for n in names})
    form = images_form(*[FileCheck(n, 1, sha(b"x"), "TESTCD") for n in names])
    opened, real = [], Path.open
    monkeypatch.setattr(Path, "open", lambda p, *a, **k: opened.append(real(p, *a, **k)) or opened[-1])
    find_input(replace(game_with(form), inputs=[images_form(FileCheck("NONE", 1, None, "TESTCD")), form]), folder)
    assert len(opened) == 1 and opened[0].closed


def test_images_are_closed_after_an_error(folder, monkeypatch):
    put_iso(folder / "a.iso")
    opened, real = [], Path.open
    monkeypatch.setattr(Path, "open", lambda p, *a, **k: opened.append(real(p, *a, **k)) or opened[-1])
    with pytest.raises(WrongEdition):
        find_input(game_with(images_form(README, FileCheck("X", 1, None, "SECOND"))), folder)
    assert opened and all(f.closed for f in opened)


# unchanged

def test_unchanged_does_not_open_images(folder, monkeypatch):
    put_cue(folder / "x.cue")
    put(folder / "patch.exe", b"patch")
    found = find_input(game_with(images_form(README, FileCheck("PATCH.EXE", 5))), folder)
    monkeypatch.setattr(Path, "open", lambda *a, **k: pytest.fail("opened"))
    assert unchanged(found)


@pytest.mark.parametrize("change", [
    lambda d: (d / "x.bin").unlink(), lambda d: (d / "x.cue").unlink(), lambda d: put(d / "x.bin", b"other"),
    lambda d: put(d / "x.cue", b"other"), lambda d: put(d / "patch.exe", b"other size"),
])
def test_changed_images(folder, change):
    put_cue(folder / "x.cue")
    put(folder / "patch.exe", b"patch")
    found = find_input(game_with(images_form(README, FileCheck("PATCH.EXE", 5))), folder)
    change(folder)
    assert not unchanged(found)


def test_changed_folder_disc(folder):
    put_folder_disc(folder / "d")
    found = find_input(game_with(FORM), folder)
    assert unchanged(found)
    put(folder / "d" / "ReadMe.txt", b"other size")
    assert not unchanged(found)


# from_disc

def run(env, game):
    return prepare(game, env.game_dir, env.res, lambda line: None)


def step(path="", to="cd", **kwargs):
    return {"from_disc": "TESTCD", "path": path, "to": to, "skip": [], **kwargs}


def assembled(*steps):
    return game_with(images_form(FileCheck("readme.txt", 5, None, "TESTCD"),
                                 FileCheck("Data/Movie.avi", len(MOVIE), None, "TESTCD"), assemble=steps))


@pytest.fixture(params=["iso", "folder"])
def disc_env(env, request):
    if request.param == "iso":
        put_iso(env.game_dir / "x.iso")
    else:
        for name, data in (("README.TXT", b"hello"), ("EMPTY", b""), ("DATA/MOVIE.AVI", MOVIE)):
            put(env.game_dir / "d" / name, data)
    return env


@pytest.mark.parametrize("steps, files", [
    ([step()], ["cd/Data/Movie.avi", "cd/EMPTY", "cd/readme.txt"]),
    ([step(to=".", skip=["DATA", "empty"])], ["readme.txt"]),
    ([step("data", "c/movies")], ["c/movies/Movie.avi"]),
    ([step("DATA/movie.avi", "c/INTRO.AVI"), step("data", "c", skip=["MOVIE.*"])], ["c/INTRO.AVI"]),
])
def test_from_disc(disc_env, steps, files):
    p = run(disc_env, assembled(*steps))
    assert tree(p.work) == files
    assert all(f.read_bytes() in (b"hello", b"", MOVIE) for f in p.work.rglob("*") if f.is_file())


def test_from_disc_keeps_what_an_earlier_step_wrote(disc_env):
    p = run(disc_env, assembled(step("data/movie.avi", "cd/readme.txt"), step()))
    assert (p.work / "cd" / "readme.txt").read_bytes() == MOVIE


def test_from_disc_links_a_folder_and_copies_writable(env):
    put_folder_disc(env.game_dir / "d")
    p = run(env, replace(assembled(step(), step("readme.txt", "one.txt")), writable=["cd/readme.txt"]))
    assert (p.work / "cd" / "Data" / "Movie.avi").is_symlink() and (p.work / "one.txt").is_symlink()
    assert not (p.work / "cd" / "readme.txt").is_symlink()


def test_from_disc_replaces_a_link(disc_env):
    p = run(disc_env, assembled(step(), step("data/movie.avi", "cd/readme.txt")))
    assert (p.work / "cd" / "readme.txt").read_bytes() == MOVIE
    assert (p.work / "cd" / "readme.txt").is_symlink() == (disc_env.game_dir / "d").is_dir()
    players = disc_env.game_dir / "d" / "README.TXT"
    assert not players.exists() or players.read_bytes() == b"hello"


@pytest.mark.parametrize("bad, reason", [
    (step("NONE"), "NONE"), (step("../x"), r"\.\./x"), (step(to="../x"), r"\.\./x"), (step(to=""), "relative"),
    ({**step(), "from_disc": "OTHER"}, "OTHER"), (step("/etc"), "/etc"),
])
def test_bad_from_disc(disc_env, bad, reason):
    with pytest.raises(CannotPrepare, match=reason):
        run(disc_env, assembled(bad))
    assert not (disc_env.state / "work").exists()


@pytest.mark.parametrize("to", [".", "cd", "cd/Data"])
def test_file_never_replaces_a_folder(disc_env, to):
    with pytest.raises(CannotPrepare, match="folder"):
        run(disc_env, assembled(step(), step("readme.txt", to)))


@pytest.mark.parametrize("listed", [(), ("data/EMPTY.exe",)])
@pytest.mark.parametrize("steps, patched", [
    ([step()], "cd/Data/Empty.Exe"), ([step(to=".")], "data/Empty.Exe"), ([step("data", "c")], "c/Empty.Exe")])
def test_patched_file_gets_the_patch_spelling(env, steps, patched, listed):
    put_iso(env.game_dir / "x.iso", files={"/README.TXT;1": b"hello", "/DATA/EMPTY.EXE;1": b"OLD!",
                                           "/DATA/MOVIE.AVI;1": MOVIE})
    folder, name = patched.rsplit("/", 1)
    env.script(f"import pathlib, sys\n(pathlib.Path(sys.argv[1]) / '{name}').write_bytes(b'NEW!')")
    game = replace(assembled(*steps), patches=[{"script": "patch.py", "dir": folder, "files": {name: sha(b"OLD!")}}])
    game.inputs[0].identify.extend(FileCheck(path, 4, None, "TESTCD") for path in listed)
    p = run(env, game)
    assert (p.work / patched).read_bytes() == b"NEW!" and patched in tree(p.work)
    assert (p.work / folder / "Movie.avi").read_bytes() == MOVIE


def test_patched_file_of_a_folder_disc_gets_the_patch_spelling(env):
    put(env.game_dir / "d" / "README.TXT", b"hello")
    put(env.game_dir / "d" / "DATA" / "MOVIE.AVI", MOVIE)
    put(env.game_dir / "d" / "empty.exe", b"OLD!")
    env.script("import pathlib, sys\n(pathlib.Path(sys.argv[1]) / 'EMPTY.EXE').write_bytes(b'NEW!')")
    game = replace(assembled(step()), patches=[
        {"script": "patch.py", "dir": "cd", "files": {"EMPTY.EXE": sha(b"OLD!")}}])
    assert (run(env, game).work / "cd" / "EMPTY.EXE").read_bytes() == b"NEW!"
    assert (env.game_dir / "d" / "empty.exe").read_bytes() == b"OLD!"


def test_damaged_image_cannot_be_prepared(env):
    truncated(env.game_dir)
    with pytest.raises(CannotPrepare, match="ZBIG.AVI"):
        run(env, game_with(images_form(README, assemble=[step()])))
    assert not (env.state / "work.tmp").exists()


def test_image_is_closed_after_prepare(env, monkeypatch):
    put_iso(env.game_dir / "x.iso")
    opened, real = [], Path.open
    monkeypatch.setattr(Path, "open", lambda p, *a, **k: opened.append(real(p, *a, **k)) or opened[-1])
    run(env, assembled(step()))
    assert len(opened) > 1 and all(f.closed for f in opened)


def test_second_launch_does_not_open_images(env, monkeypatch):
    put_cue(env.game_dir / "x.cue")
    game = assembled(step())
    first = run(env, game)
    import fmvrun.images
    monkeypatch.setattr(fmvrun.images, "Disc", lambda *a: pytest.fail("opened"))
    monkeypatch.setattr(prepare_module, "Disc", lambda *a: pytest.fail("opened"), raising=False)
    monkeypatch.setattr(prepare_module, "find_input", lambda *a, **k: pytest.fail("searched"))
    assert run(env, game) == first


@pytest.mark.parametrize("change", [lambda d: put(d / "x.bin", b"other"), lambda d: (d / "x.bin").unlink()])
def test_changed_image_means_redo(env, change):
    put_cue(env.game_dir / "x.cue")
    run(env, assembled(step()))
    change(env.game_dir)
    with pytest.raises((NoGameFound, WrongEdition)):
        run(env, assembled(step()))


# make_manifest

def manifest(*args):
    out = subprocess.run([sys.executable, str(MAKE_MANIFEST), *map(str, args)], capture_output=True, text=True)
    return out.returncode, out.stdout, out.stderr


def test_manifest_of_images(folder, tmp_path):
    put_iso(tmp_path / "a.iso")
    put_iso(tmp_path / "b.iso", label="SECOND", files={"/README.TXT;1": b"two"})
    put(tmp_path / "plain" / "PATCH.EXE", b"patch")
    code, out, err = manifest(tmp_path / "a.iso", tmp_path / "b.iso", tmp_path / "plain", "--hash", "readme.*", "data/*")
    assert code == 0, err
    listed = json.loads(out)
    assert listed == [
        {"path": "PATCH.EXE", "size": 5},
        {"path": "README.TXT", "size": 3, "sha256": sha(b"two"), "disc": "SECOND"},
        {"path": "DATA/MOVIE.AVI", "size": len(MOVIE), "sha256": sha(MOVIE), "disc": "TESTCD"},
        {"path": "EMPTY", "size": 0, "disc": "TESTCD"},
        {"path": "README.TXT", "size": 5, "sha256": sha(b"hello"), "disc": "TESTCD"},
    ]
    put_iso(folder / "1.iso")
    put_iso(folder / "2.iso", label="SECOND", files={"/README.TXT;1": b"two"})
    put(folder / "PATCH.EXE", b"patch")
    form = images_form(*[FileCheck(**e) for e in listed])
    assert set(find_input(game_with(form), folder).discs) == {"TESTCD", "SECOND"}


def test_manifest_of_a_cue(tmp_path):
    code, out, err = manifest(put_cue(tmp_path / "x.cue"))
    assert code == 0 and {e["path"]: e["size"] for e in json.loads(out)} == LISTED


@pytest.mark.parametrize("args", [(), ("--hash", "*")])
def test_manifest_refuses_an_incomplete_image(tmp_path, args):
    code, out, err = manifest(truncated(tmp_path), *args)
    assert code != 0 and out == "" and "the image is incomplete" in err and "Traceback" not in err


def test_manifest_refuses_a_disc_listed_twice(tmp_path):
    code, out, err = manifest(put_iso(tmp_path / "a.iso"), put_iso(tmp_path / "b.iso"))
    assert code != 0 and out == "" and "listed twice" in err
