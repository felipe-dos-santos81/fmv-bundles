import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import MISSING, dataclass, fields
from pathlib import Path, PureWindowsPath
from types import UnionType
from typing import BinaryIO, get_origin

FAMILIES = {"scummvm", "dosbox", "wine", "native"}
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


class NoGameFound(Exception):
    def __init__(self, game_dir):
        super().__init__(f"no game files in {game_dir}")
        self.game_dir = game_dir


class WrongEdition(Exception):
    def __init__(self, game, path, reason):
        super().__init__(f"{path}: {reason}")
        self.game, self.path, self.reason = game, path, reason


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


@dataclass(frozen=True)
class _Item:
    size: int
    open: Callable[[], BinaryIO]


def _locate(form, root, listings):
    """The input's items, in the order of form.identify (None: not there), and its discs."""
    items = []
    for check in form.identify:
        path = None if form.form == "images" else resolve(root, check.path, listings)
        items.append(_Item(path.stat().st_size, lambda p=path: p.open("rb")) if path and path.is_file() else None)
    return items, {}


def _differences(pairs):
    """(path, reason) of every file that is missing or has another size."""
    return [(c.path, "size" if i else "missing") for c, i in pairs if not i or i.size != c.size]


def _hash_differs(check, item, progress):
    if check.sha256 is None:
        return False
    if progress:
        progress(f"Checking {check.path}")
    with item.open() as f:
        return hashlib.file_digest(f, hashlib.sha256).hexdigest() != check.sha256


def find_input(game: Game, game_dir: Path, hashes: bool = True,
               progress: Callable[[str], None] | None = None) -> Found:
    listings = {}

    def levels():
        yield game_dir
        folders = [game_dir / name for names in _names(game_dir, listings).values() for name in names
                   if not name.startswith(".") and (game_dir / name).is_dir()]
        if len(folders) == 1:
            yield folders[0]

    failures = []
    for root in levels():
        for form in game.inputs:
            items, discs = _locate(form, root, listings)
            pairs = list(zip(form.identify, items))
            wrong = _differences(pairs)
            matched = len(pairs) - len(wrong)
            if not wrong and hashes:
                wrong = next(([(c.path, "hash")] for c, i in pairs if _hash_differs(c, i, progress)), [])
            if not wrong:
                return Found(form, root, discs)
            present = sum(i is not None for i in items)
            if present:
                failures.append(((matched, present), wrong[0]))
    if not failures:
        raise NoGameFound(game_dir)
    raise WrongEdition(game, *max(failures, key=lambda f: f[0])[1])


def unchanged(found: Found) -> bool:
    """Whether an input found earlier is still there, by names and sizes only."""
    if found.form.form == "images":
        # shortcut: sizes are not compared, so a replaced image goes unnoticed; record them if that matters
        return bool(found.discs) and all(path.exists() for path in found.discs.values())
    items, _ = _locate(found.form, found.root, {})
    return not _differences(zip(found.form.identify, items))


_REASONS = {
    "missing": "is missing",
    "size": "has another size",
    "hash": "has other contents",
}


def message_for(err: Exception, game: Game) -> str:
    if isinstance(err, NoGameFound):
        labels = "; ".join(form.label for form in game.inputs)
        return (f"No files of {game.name} were found in:\n{err.game_dir}\n\n"
                f"Put your own copy of the game there.\nEdition that works: {game.edition}\nAccepted: {labels}")
    if isinstance(err, WrongEdition):
        return (f"This is not the copy of {game.name} that this package works with.\n\n"
                f"Edition that works: {game.edition}\n"
                f"First file that differs: {err.path} ({_REASONS[err.reason]})")
    return str(err)
