import hashlib
import json
import os
import re
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import MISSING, dataclass, field, fields
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import UnionType
from typing import BinaryIO, get_origin

FAMILIES = {"scummvm", "dosbox", "wine"}
SYSTEMS = {"macos", "linux", "windows"}
FORMS = {"folder", "gog-installer", "images"}


@dataclass(frozen=True)
class FileCheck:
    path: str
    size: int
    sha256: str | None = None  # None: name and size only
    disc: str | None = None    # volume label of the disc that holds the file


@dataclass(frozen=True)
class InputForm:
    form: str
    label: str
    identify: list[FileCheck]
    assemble: list[dict]
    images_only: bool = False  # a folder is not a disc


@dataclass(frozen=True)
class Game:
    id: str
    name: str
    state_name: str
    family: str
    systems: list[str]
    edition: str
    manifest_version: int
    inputs: list[InputForm]
    patches: list[dict]
    writable: list[str]
    family_config: dict


@dataclass(frozen=True)
class Found:
    form: InputForm
    root: Path
    discs: dict[str, Path]  # volume label -> image or folder
    image_sizes: dict[str, int] = field(default_factory=dict)  # every file that the images consist of
    patched: tuple[str, ...] = ()  # paths in the working copy that patch scripts open


class NoGameFound(Exception):
    def __init__(self, game_dir, unread=()):
        super().__init__(f"no game files in {game_dir}")
        self.game_dir, self.unread = game_dir, unread


class WrongEdition(Exception):
    def __init__(self, game, path, reason, unread=()):
        super().__init__(f"{path}: {reason}")
        self.game, self.path, self.reason, self.unread = game, path, reason, unread


def _build(cls, data, where):
    if not isinstance(data, dict):
        raise ValueError(f"{where}: expected an object")
    known = {f.name: f for f in fields(cls)}
    missing = [n for n, f in known.items() if f.default is MISSING and n not in data]
    unknown = [n for n in data if n not in known]
    if missing or unknown:
        raise ValueError(f"{where}: missing fields {missing}, unknown fields {unknown}")
    for name, value in data.items():
        hint = known[name].type
        if not isinstance(value, hint if isinstance(hint, UnionType) else get_origin(hint) or hint):
            raise ValueError(f"{where}: wrong type for {name}: {value!r}")
    return cls(**data)


def check_path(path, where):
    # PureWindowsPath also sees drive letters, which would leave the folder on Windows
    if (not isinstance(path, str) or "\\" in path or PureWindowsPath(path).drive
            or any(part in ("", ".", "..") for part in path.split("/"))):
        raise ValueError(f"{where}: not a relative path with '/': {path!r}")


def _check_sha256(value, where):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError(f"{where}: not a lower-case SHA-256: {value!r}")


def _check_known(values, known, where):
    for value in values:
        if value not in known:
            raise ValueError(f"{where}: {value!r} is not one of {sorted(known)}")


def _load_file(data, where):
    check = _build(FileCheck, data, where)
    check_path(check.path, where)
    if check.sha256 is not None:
        _check_sha256(check.sha256, f"{where} {check.path}")
    return check


def _load_form(data, where):
    form = _build(InputForm, data, where)
    _check_known([form.form], FORMS, f"{where} form")
    if not form.identify:  # it would match any folder
        raise ValueError(f"{where}: identify is empty")
    form.identify[:] = [_load_file(f, f"{where} identify {i}") for i, f in enumerate(form.identify)]
    return form


def _check_patch(patch, where):
    if not isinstance(patch, dict) or not {"script", "dir", "files"} <= patch.keys():
        raise ValueError(f"{where}: expected an object with script, dir and files")
    check_path(patch["script"], where)
    if patch["dir"] != ".":
        check_path(patch["dir"], where)
    if not isinstance(patch["files"], dict):
        raise ValueError(f"{where}: files is not an object")
    for name, sha256 in patch["files"].items():
        check_path(name, where)
        _check_sha256(sha256, f"{where} {name}")


def load_game(path: Path) -> Game:
    try:
        game = _build(Game, json.loads(path.read_text(encoding="utf-8")), "game")
        _check_known([game.family], FAMILIES, "family")
        _check_known(game.systems, SYSTEMS, "systems")
        check_path(game.state_name, "state_name")
        for pattern in game.writable:
            check_path(pattern, "writable")
        for i, patch in enumerate(game.patches):
            _check_patch(patch, f"patches {i}")
        game.inputs[:] = [_load_form(f, f"inputs {i}") for i, f in enumerate(game.inputs)]
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from e
    return game


def _names(folder, listings):
    """Lower-case name -> sorted spellings in folder; each folder is read once per listings."""
    if folder not in listings:
        names = listings[folder] = {}
        try:
            found = sorted(os.listdir(folder))
        except (FileNotFoundError, NotADirectoryError):
            found = []
        for name in found:
            names.setdefault(name.lower(), []).append(name)
    return listings[folder]


def resolve(root: Path, rel: str, listings: dict | None = None) -> Path | None:
    """The file or folder that a manifest path names under root, in any case; the exact spelling wins.

    Pass one dict as listings to several calls to read each folder only once.
    """
    listings = {} if listings is None else listings
    found = [root]
    for part in rel.split("/"):
        found = [folder / name for folder in found
                 for name in sorted(_names(folder, listings).get(part.lower(), ()), key=lambda n: n != part)]
    return found[0] if found else None


def matches(rel: str, patterns: Iterable[str]) -> bool:
    """Whether a pattern names rel or a folder that holds it. As in fnmatch, * also matches a /."""
    path = PurePosixPath(rel.lower())
    return any(fnmatchcase(str(p), pattern.lower()) for p in (path, *path.parents[:-1]) for pattern in patterns)


def speller(names: Mapping[str, str]) -> Callable[[str], str]:
    """A function that gives a path the spelling that names (lower-case path -> spelling) has for it."""
    spelling = dict(names)
    for path in names.values():  # the first path that names a folder spells it
        for parent in PurePosixPath(path).parents:
            spelling.setdefault(str(parent).lower(), str(parent))

    def spell(path):
        done = ""
        for part in path.split("/"):
            done += PurePosixPath(spelling.get((done + part).lower(), part)).name + "/"
        return done[:-1]

    return spell


@dataclass
class _Item:
    size: int
    open: Callable[[], BinaryIO]
    complete: bool = True
    sha256: str | None = None  # once it was read


class _Images:
    """The disc images in the folders that are searched; each is opened once."""

    def __init__(self):
        self._discs, self.unread = {}, []  # unread: what could not be read, for the player

    def in_folder(self, folder, listings):
        if folder not in self._discs:
            from fmvrun.images import Disc, is_track  # that module imports this one
            discs = self._discs[folder] = []
            names = [name for names in _names(folder, listings).values() for name in names if name[0] != "."]
            for path in sorted(folder / name for name in names if name.lower().endswith((".iso", ".cue"))):
                try:
                    discs.append(Disc(path))
                except OSError as e:
                    self.unread.append(str(e))
            used = {source for disc in discs for source in disc.sources}
            for path in sorted(folder / name for name in names if name.lower().endswith(".bin")):
                if path not in used and not resolve(folder, f"{path.stem}.cue", listings) and is_track(path):
                    self.unread.append(f"{path.name}: its .cue file is missing")
        return self._discs[folder]

    @contextmanager
    def skipping(self, path):
        """One place that cannot be read does not end the search."""
        try:
            yield
        except OSError as e:
            line = f"{e.filename or path.name}: {e.strerror or e}"
            if line not in self.unread:
                self.unread.append(line)

    def close(self):
        for disc in (d for discs in self._discs.values() for d in discs):
            disc.close()


def _folders(folder, listings):
    return [folder / name for names in _names(folder, listings).values() for name in names
            if not name.startswith(".") and (folder / name).is_dir()]


def _in_folder(folder, path, listings):
    found = resolve(folder, path, listings)
    try:
        return _Item(found.stat().st_size, lambda: found.open("rb")) if found and found.is_file() else None
    except OSError:
        listings[found.parent] = {}  # as if it could not be listed: one error for each folder is enough
        raise


def _in_image(disc, path):
    size = disc.size(path)
    return None if size is None else _Item(size, lambda: disc.open(path), disc.complete(path))


def _locate_discs(form, root, listings, images, hashes, progress):
    tried = {}  # label -> [(path, Disc or None, its pairs of check and item, those that differ)], the best first
    folders = []
    for folder in _folders(root, listings):
        with images.skipping(folder):
            _names(folder, listings)
            folders.append(folder)
    for label in {check.disc: None for check in form.identify}:
        checks = [check for check in form.identify if check.disc == label]
        places = [(root, None)]
        if label is not None:
            places = [(disc.path, disc) for folder in (root, *folders) for disc in images.in_folder(folder, listings)
                      if disc.label == label]
            places += [(folder, None) for folder in (root, *folders)]
        tried[label] = []
        for path, disc in places:
            with images.skipping(path):
                pairs = [(c, _in_image(disc, c.path) if disc else None if form.images_only and label is not None
                          else _in_folder(path, c.path, listings)) for c in checks]
                tried[label].append((path, disc, pairs, _differences(pairs)))
        tried[label].sort(key=lambda t: (len(t[3]), sum(item is None for _, item in t[2])))
    if not all(tried.values()):
        return [None] * len(form.identify), {}, {}
    located, discs, sizes = {}, {}, {}
    verify = hashes and not any(places[0][3] for places in tried.values())  # no disc is missing
    for label, places in tried.items():
        same = [place for place in places if not place[3]]
        best = places[0]
        if verify and len(same) > 1:
            for place in same:
                with images.skipping(place[0]):
                    if not any(_hash_differs(check, item, progress) for check, item in place[2]):
                        best = place
                        break
        path, disc, pairs, _ = best
        located |= {id(check): item for check, item in pairs}
        if label is not None:
            discs[label] = path
            if disc:
                sizes |= {str(p): p.stat().st_size for p in disc.sources}
    return [located[id(check)] for check in form.identify], discs, sizes


def _locate(form, root, listings, images, hashes, progress):
    """The input's items, in the order of form.identify (None: not there), its discs and the sizes of their images."""
    items = [None] * len(form.identify)
    if form.form == "images":
        with images.skipping(root):
            return _locate_discs(form, root, listings, images, hashes, progress)
    else:
        for n, check in enumerate(form.identify):
            with images.skipping(root):
                items[n] = _in_folder(root, check.path, listings)
    return items, {}, {}


def _shown(check):
    return f"{check.disc}: {check.path}" if check.disc else check.path


def _differences(pairs):
    """(path, reason) of every file that is missing, has another size or is cut off."""
    reasons = ((c, "missing" if not i else "size" if i.size != c.size else None if i.complete else "incomplete")
               for c, i in pairs)
    return [(_shown(c), reason) for c, reason in reasons if reason]


def _hash_differs(check, item, progress):
    if check.sha256 is None:
        return False
    if item.sha256 is None:
        if progress:
            progress(f"Checking {_shown(check)}")
        with item.open() as f:
            item.sha256 = hashlib.file_digest(f, hashlib.sha256).hexdigest()
    return item.sha256 != check.sha256


def find_input(game: Game, game_dir: Path, hashes: bool = True,
               progress: Callable[[str], None] | None = None) -> Found:
    images = _Images()
    try:
        return _find_input(game, game_dir, hashes, progress, images)
    finally:
        images.close()


def _find_input(game, game_dir, hashes, progress, images):
    listings = {}

    def levels():
        yield game_dir
        folders = []
        with images.skipping(game_dir):
            folders = _folders(game_dir, listings)
        if len(folders) == 1:
            yield folders[0]

    def differs(check, item):
        with images.skipping(Path(check.path)):
            return "hash" if _hash_differs(check, item, progress) else None
        return "unreadable"

    failures = []
    for root in levels():
        for form in game.inputs:
            items, discs, sizes = _locate(form, root, listings, images, hashes, progress)
            pairs = list(zip(form.identify, items))
            wrong = _differences(pairs)
            matched = len(pairs) - len(wrong)
            if not wrong and hashes:
                wrong = next(([(_shown(c), reason)] for c, i in pairs if (reason := differs(c, i))), [])
            if not wrong:
                return Found(form, root, discs, sizes)
            present = sum(i is not None for i in items)
            if present:
                failures.append(((matched, present), wrong[0]))
    if not failures:
        raise NoGameFound(game_dir, images.unread)
    raise WrongEdition(game, *max(failures, key=lambda f: f[0])[1], images.unread)


def unchanged(found: Found) -> bool:
    """Whether an input found earlier is still there, by names and sizes only. Images are not opened."""
    if any(not os.path.isfile(path) or os.path.getsize(path) != size for path, size in found.image_sizes.items()):
        return False
    listings, pairs = {}, []
    for check in found.form.identify:
        in_disc = found.form.form == "images" and check.disc is not None
        root = found.discs[check.disc] if in_disc else found.root
        if str(root) not in found.image_sizes:
            pairs.append((check, _in_folder(root, check.path, listings)))
    return not _differences(pairs)


_REASONS = {
    "missing": "is missing",
    "size": "has another size",
    "hash": "has other contents",
    "incomplete": "is cut off: the image is incomplete",
    "unreadable": "could not be read",
}


def message_for(err: Exception, game: Game) -> str:
    unread = "\n\nFiles and folders that could not be read:\n" + "\n".join(err.unread) if getattr(err, "unread", ()) else ""
    if isinstance(err, NoGameFound):
        labels = "; ".join(form.label for form in game.inputs)
        return (f"No files of {game.name} were found in:\n{err.game_dir}\n\n"
                f"Put your own copy of the game there.\nEdition that works: {game.edition}\nAccepted: {labels}{unread}")
    if isinstance(err, WrongEdition):
        return (f"This is not the copy of {game.name} that this package works with.\n\n"
                f"Edition that works: {game.edition}\n"
                f"First file that differs: {err.path} ({_REASONS[err.reason]}){unread}")
    return str(err)
