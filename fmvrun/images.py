"""Disc images: .iso, and .cue with its .bin."""
import io
import re
import shutil
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import BinaryIO

import pycdlib
from pycdlib import dr

from fmvrun.game import check_path, matches, resolve, speller

BLOCK = 2048
CHUNK = 1 << 20
MODES = {"MODE1/2048": (2048, 0), "MODE1/2352": (2352, 16), "MODE2/2352": (2352, 24)}  # sector size, start of the data
MULTI_EXTENT = 0x80


class BadImage(OSError):
    pass


class _Record(dr.DirectoryRecord):
    """Accepts a big-endian extent that disagrees (Ripper's disc 4), and keeps the entry as it is on the disc:
    pycdlib shortens the size when the image is truncated."""

    def parse(self, vd, record, *args):
        version = super().parse(vd, record[:6] + record[5:1:-1] + record[10:], *args)
        self.size, self.continues = self.data_length, bool(self.file_flags & MULTI_EXTENT)
        return version


dr.DirectoryRecord = _Record  # pycdlib has no option for either


class _Sectors(io.RawIOBase):
    """The user data of a track."""
    # shortcut: form 2 sectors (video CDs) are read as form 1; check the subheader when a game has them

    def __init__(self, file, start, size, offset):
        self._file, self._start, self._size, self._offset = file, start, size, offset
        self._end = (file.seek(0, io.SEEK_END) - start) // size * BLOCK
        self._at = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=io.SEEK_SET):
        self._at = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._at, io.SEEK_END: self._end}[whence]
        return self._at

    def readinto(self, buffer):
        first, skip = divmod(self._at, BLOCK)
        self._file.seek(self._start + first * self._size)
        raw = self._file.read((skip + len(buffer) + BLOCK - 1) // BLOCK * self._size)
        data = b"".join(raw[i:i + BLOCK] for i in range(self._offset, len(raw), self._size))
        data = data[skip:skip + len(buffer)]
        buffer[:len(data)] = data
        self._at += len(data)
        return len(data)


class _File(io.RawIOBase):
    """A file in an image. Ends early if the image does."""

    def __init__(self, stream, extents):
        self._stream, self._left = stream, [e for e in extents if e[1]]

    def readable(self):
        return True

    def readinto(self, buffer):
        if not self._left:
            return 0
        start, size = self._left.pop(0)
        self._stream.seek(start)
        data = self._stream.read(min(size, len(buffer)))
        if len(data) < size:
            self._left.insert(0, (start + len(data), size - len(data)))
        buffer[:len(data)] = data
        return len(data)


def _track(cue):
    """The first data track: its file, where it starts there, the size of its sectors and their data's offset."""
    with cue.open("rb") as f:
        raw = f.read(CHUNK)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    name = mode = None
    # shortcut: the file system's addresses are taken to start at this track; that fails after an audio track
    # whose sectors they count
    for line in text.splitlines():
        if m := re.match(r'\s*FILE\s+(?:"([^"]*)"|(.*?))\s+\S+\s*$', line, re.I):
            name = m[2] if m[1] is None else m[1]
            sector = position = width = 0
        elif m := re.match(r"\s*TRACK\s+\d+\s+(\S+)", line, re.I):
            mode = m[1].upper()
            if mode not in MODES and mode not in ("AUDIO", "CDG"):
                raise BadImage(f"{cue.name}: tracks of the type {mode} are not supported")
        elif (m := re.match(r"\s*INDEX\s+(\d+)\s+(\d+):(\d+):(\d+)", line, re.I)) and name is not None and mode:
            number, minutes, seconds, frames = map(int, m.groups())
            now = (minutes * 60 + seconds) * 75 + frames
            current, offset = MODES.get(mode, (2352, 0))
            position += (now - sector) * (width or current)  # up to here, the sectors of the track before
            sector, width = now, current
            if mode in MODES and number == 1:
                return _named(cue, name), position, current, offset
    raise BadImage(f"{cue.name}: there is no data track")


def _named(cue, name):
    name = name.replace("\\", "/")
    try:
        check_path(name, cue.name)
    except ValueError as e:
        raise BadImage(str(e)) from e
    path = resolve(cue.parent, name) or cue.parent / name
    if not path.is_file():
        raise BadImage(f"{cue.name}: {name} is missing")
    return path


def is_track(path: Path) -> bool:
    """Whether the file looks like the .bin of a data track."""
    try:
        with path.open("rb") as f:
            sync = f.read(12)
            f.seek(16 * BLOCK + 1)
            return sync == b"\0" + b"\xff" * 10 + b"\0" or f.read(5) == b"CD001"
    except OSError:
        return False


def _name(record):
    """The name without ';1'. It is untrusted: it must not lead out of a folder, on any system."""
    name = record.file_identifier().decode("latin-1")
    name = re.sub(r";\d*$", "", name).rstrip(" .")  # Windows drops these at the end
    if not name or re.search(r"[\x00-\x1f/\\:]", name):
        raise BadImage(f"unsafe file name {name!r}")
    return name


class Disc:
    def __init__(self, path: Path):
        self.path = path
        self.sources = [path]  # the files that the image consists of
        track = _track(path) if path.suffix.lower() == ".cue" else None
        if track:
            self.sources.append(track[0])
        self._file = self.sources[-1].open("rb")
        try:
            self._stream = _Sectors(self._file, *track[1:]) if track else self._file
            self._entries = {}  # lower-case name -> (name, [(start, size)])
            self._read_index()
        except Exception as e:  # pycdlib raises almost anything on a broken image
            self.close()
            raise BadImage(f"{path.name} is not a disc image that can be read "
                           f"({type(e).__name__}: {e})") from e

    def _read_index(self):
        iso = pycdlib.PyCdlib()
        iso.open_fp(self._stream)
        self.label = iso.pvd.volume_identifier.decode("latin-1").rstrip(" \0")
        block = iso.logical_block_size

        def walk(folder, prefix):
            before = None
            for record in folder.children:
                if record.is_dot() or record.is_dotdot() or record.is_associated_file():
                    continue
                name = prefix + _name(record)
                if record.is_dir():
                    walk(record, name + "/")
                    continue
                extent = ((record.extent_location() + record.xattr_len) * block, record.size)
                if before and before.continues and before.file_ident == record.file_ident:
                    self._entries[name.lower()][1].append(extent)
                else:
                    self._entries.setdefault(name.lower(), (name, [extent]))
                before = record

        walk(iso.pvd.root_directory_record(), "")

    def close(self) -> None:
        self._file.close()

    def files(self) -> Iterator[tuple[str, int]]:
        """Name and size of every file, spelled as on the disc, without ';1'."""
        for name, extents in self._entries.values():
            yield name, sum(size for _, size in extents)

    def size(self, name: str) -> int | None:
        entry = self._entries.get(name.lower())
        return sum(size for _, size in entry[1]) if entry else None

    def open(self, name: str) -> BinaryIO:
        entry = self._entries.get(name.lower())
        if entry is None:
            raise FileNotFoundError(f"{name} is not on the disc {self.path.name}")
        return _File(self._stream, entry[1])

    def copy(self, name: str, target: Path) -> None:
        """Write one file of the disc to target. Never leaves a short one."""
        with self.open(name) as source:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.unlink(missing_ok=True)  # it may be a link
            try:
                with target.open("wb") as out:
                    shutil.copyfileobj(source, out, CHUNK)
                    written = out.tell()
                if written != self.size(name):
                    raise BadImage(f"{self.path.name} is damaged: {name} has {written} of {self.size(name)} bytes")
            except BaseException:
                target.unlink(missing_ok=True)
                raise

    def extract(self, name: str, dest: Path, names: Mapping[str, str] = {}) -> None:
        """Write one file to its path under the folder dest. names: lower-case path -> spelling."""
        if self.size(name) is not None:
            name = self._entries[name.lower()][0]
        self.copy(name, dest / speller(names)(name))

    def extract_all(self, dest: Path, skip: Iterable[str] = (), progress=None, names: Mapping[str, str] = {},
                    path: str = "") -> None:
        """Write the disc, or its folder path, to the folder dest. What dest already has stays.

        skip and names are relative to path.
        """
        prefix, skip, spell = f"{path}/" if path else "", list(skip), speller(names)
        for name, _ in self.files():
            rel = name[len(prefix):]
            target = dest / spell(rel)
            if name.lower().startswith(prefix.lower()) and not matches(rel, skip) and not target.exists(
                    follow_symlinks=False):
                if progress:
                    progress(f"Copying {name}")
                self.copy(name, target)
