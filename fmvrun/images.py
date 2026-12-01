"""Disc images: .iso, and .cue with its .bin."""
import io
import re
import shutil
import struct
from collections import deque
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import BinaryIO

from fmvrun.game import check_path, matches, resolve, speller

BLOCK = 2048
CHUNK = 1 << 20
MODES = {"MODE1/2048": (2048, 0), "MODE1/2352": (2352, 16), "MODE2/2352": (2352, 24)}  # sector size, start of the data
FOLDER, ASSOCIATED, CONTINUES = 0x02, 0x04, 0x80  # flags of a directory entry
# a broken or hostile image must not cost much work or memory; Ripper's discs have up to 712 files
MAX_DESCRIPTORS, MAX_FOLDER_BYTES, MAX_PATH = 64, 4 << 20, 255
MAX_EXTRACTED = 16 << 30  # nearly twice a double-layer DVD (8.5 GB): files of a real disc can share sectors
UNSAFE = re.compile(r'.*[\x00-\x1f/\\:*?"<>|].*|(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(COM|LPT)[1-9¹²³])\s*(\..*)?',
                    re.I | re.S)  # it leads out of a folder, or Windows cannot write it


class BadImage(OSError):
    pass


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
        self._at = offset + {io.SEEK_SET: 0, io.SEEK_END: self._end}[whence]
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
    """A file in an image."""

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
    for line in map(str.strip, text.splitlines()):
        if re.match(r"FILE\s", line, re.I):
            rest = line[5:].strip()
            name = rest[1:].partition('"')[0] if rest.startswith('"') else rest.rsplit(None, 1)[0]
            sector = position = width = 0
        elif m := re.match(r"TRACK\s+\d+\s+(\S+)", line, re.I):
            mode = m[1].upper()
            if mode not in MODES and mode not in ("AUDIO", "CDG"):
                raise BadImage(f"tracks of the type {mode[:20]} are not supported")
        elif ((m := re.match(r"INDEX\s+(\d{1,2})\s+(\d{1,3}):(\d{1,2}):(\d{1,2})(?!\d)", line, re.I))
              and name is not None and mode):
            number, minutes, seconds, frames = map(int, m.groups())
            now = (minutes * 60 + seconds) * 75 + frames
            if now < sector:
                raise BadImage("its indexes are not in order")
            current, offset = MODES.get(mode, (2352, 0))
            position += (now - sector) * (width or current)  # up to here, the sectors of the track before
            sector, width = now, current
            if mode in MODES and number == 1:
                return _named(cue, name), position, current, offset
    raise BadImage("there is no data track")


def _named(cue, name):
    name = name.replace("\\", "/")
    if len(name) > MAX_PATH or re.search(r"[\x00-\x1f]", name):
        raise BadImage("the file name in it is not valid")
    check_path(name, "FILE")
    path = resolve(cue.parent, name) or cue.parent / name
    if not path.is_file():
        raise BadImage(f"{name} is missing")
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


def _name(raw):
    """The name without ';1'; None if it is unsafe."""
    name = re.sub(r";\d*$", "", raw.decode("latin-1")).rstrip(" .")  # Windows drops these at the end
    return name if name and not UNSAFE.fullmatch(name) else None


def _number(data, at):
    return struct.unpack_from("<I", data, at)[0]  # the big-endian copy that follows it can be wrong


class Disc:
    def __init__(self, path: Path):
        self.path = path
        self.sources = [path]  # the files that the image consists of
        self._file = None
        self._entries = {}  # lower-case name -> (name, [(start, size)])
        try:
            if path.is_dir():
                raise BadImage("this is a folder, not an image")
            track = _track(path) if path.suffix.lower() == ".cue" else None
            if track:
                self.sources.append(track[0])
            self._file = self.sources[-1].open("rb")
            self._stream = _Sectors(self._file, *track[1:]) if track else self._file
            self._end = self._stream.seek(0, io.SEEK_END)
            self._read_index()
        except Exception as e:  # whatever is wrong with one image must not stop the search for others
            self.close()
            raise BadImage(f"{path.name}: {getattr(e, 'strerror', None) or e}") from e

    def _read(self, start, size):
        self._stream.seek(start)
        data = self._stream.read(size) if start + size <= self._end else b""
        if len(data) < size:
            raise BadImage("the image is incomplete")
        return data

    def _volume(self):
        """The primary volume descriptor."""
        for start in range(16 * BLOCK, min(self._end, (16 + MAX_DESCRIPTORS) * BLOCK), BLOCK):
            descriptor = self._read(start, BLOCK)
            if descriptor[1:6] != b"CD001" or descriptor[0] == 255:
                break
            if descriptor[0] == 1:
                return descriptor
        raise BadImage("this is not an image of a data CD")

    def _read_index(self):
        volume = self._volume()
        self.label = volume[40:72].decode("latin-1").rstrip(" \0")
        block = struct.unpack_from("<H", volume, 128)[0]
        if block not in (512, 1024, 2048):
            raise BadImage(f"blocks of {block} bytes")
        todo, seen, total = deque([(_number(volume, 158), _number(volume, 166), "")]), set(), 0
        while todo:
            start, size, prefix = todo.popleft()
            if start in seen:
                continue
            seen.add(start)
            total += size
            if total > MAX_FOLDER_BYTES:
                raise BadImage("its folders are too large")
            data = self._read(start * block, size)
            joined = continued = None  # the extents of the file before, and its name if it has more
            at = 0
            while at < size:
                length = data[at]
                if length == 0:  # an entry does not cross sectors: the rest of this one is empty
                    at = (at // BLOCK + 1) * BLOCK
                    continue
                entry = data[at:at + length]
                if length < 34 or len(entry) < length or 33 + entry[32] > length:
                    raise BadImage("a directory entry is broken")
                at += length
                flags, raw = entry[25], entry[33:33 + entry[32]]
                if raw in (b"\0", b"\1") or flags & ASSOCIATED:  # ".", ".." and a Mac resource fork
                    continue
                name = _name(raw)
                if name is None:
                    continue
                name = prefix + name
                if len(name) > MAX_PATH:
                    raise BadImage("a path in it is too long")
                first = _number(entry, 2) + entry[1]  # after the extended attributes
                if flags & FOLDER:
                    todo.append((first, _number(entry, 10), name + "/"))
                    continue
                if raw != continued:
                    joined = []
                    self._entries.setdefault(name.lower(), (name, joined))
                joined.append((first * block, _number(entry, 10)))
                continued = raw if flags & CONTINUES else None

    def close(self) -> None:
        if self._file:
            self._file.close()

    def files(self) -> Iterator[tuple[str, int]]:
        """Name and size of every file, spelled as on the disc, without ';1'."""
        for name, extents in self._entries.values():
            yield name, sum(size for _, size in extents)

    def size(self, name: str) -> int | None:
        entry = self._entries.get(name.lower())
        return sum(size for _, size in entry[1]) if entry else None

    def complete(self, name: str) -> bool:
        """Whether the image goes on to the end of the file."""
        return all(start + size <= self._end for start, size in self._entries[name.lower()][1] if size)

    def open(self, name: str) -> BinaryIO:
        entry = self._entries.get(name.lower())
        if entry is None:
            raise FileNotFoundError(f"{name} is not on the disc {self.path.name}")
        if not self.complete(name):
            raise BadImage(f"{self.path.name}: the image is incomplete, it does not have all of {entry[0]}")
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
                    raise BadImage(f"{self.path.name}: only {written} of {self.size(name)} bytes of {name} were read")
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
        wanted = {name: size for name, size in self.files()
                  if name.lower().startswith(prefix.lower()) and not matches(name[len(prefix):], skip)}
        if sum(wanted.values()) > MAX_EXTRACTED:
            raise BadImage(f"{self.path.name}: its files are too large for a disc")
        for name in wanted:
            target = dest / spell(name[len(prefix):])
            if not target.exists(follow_symlinks=False):
                if progress:
                    progress(f"Copying {name}")
                self.copy(name, target)
