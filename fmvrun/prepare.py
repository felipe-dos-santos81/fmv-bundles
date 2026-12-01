import errno
import hashlib
import json
import os
import runpy
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path, PurePosixPath

from fmvrun.game import (Found, Game, InputForm, NoGameFound, WrongEdition, check_path, find_input, matches, resolve,
                         speller, unchanged)
from fmvrun.images import Disc
from fmvrun.paths import state_dir
from fmvrun.programs import run_tool, tool_program

PLACEHOLDER = "put your game here.txt"


@dataclass(frozen=True)
class Prepared:
    game: Game
    state: Path
    work: Path
    source: Path
    discs: dict[str, Path]


class CannotPrepare(Exception):
    def __init__(self, path, reason):
        super().__init__(f"The game could not be prepared in:\n{path}\n\n{reason}")
        self.path, self.reason = path, reason


class PatchFailed(Exception):
    def __init__(self, script, reason):
        super().__init__(f"The fix {script.name} could not be applied.\n\n{reason}")
        self.script, self.reason = script, reason


@contextmanager
def _writing(state):
    try:
        yield
    except OSError as e:
        raise CannotPrepare(state, e) from e


def _existing(folder, parts):
    """The folder below folder, with the spelling of what is there."""
    for part in parts:
        folder = resolve(folder, part) or folder / part
    return folder


def inside(work: Path, rel: str) -> Path:
    """The path that an assemble step or a patch names under work; refuses one that could leave it."""
    if rel == ".":
        return work
    try:
        check_path(rel, "game.json")
    except ValueError as e:
        raise CannotPrepare(work, e) from e
    return work / rel


def _clear_read_only(root):
    """Let root be deleted, without touching what is linked: that is the player's."""
    root.chmod(root.stat().st_mode | stat.S_IRWXU)
    for folder, folders, names in os.walk(root):  # top down: a folder is opened up before it is read
        for path in (Path(folder) / name for name in folders + names):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and not path.is_junction():
                path.chmod(info.st_mode | stat.S_IRWXU)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:  # Windows cannot delete a read-only file
                path.chmod(info.st_mode | stat.S_IWUSR)


def _remove(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        try:
            shutil.rmtree(path)
        except PermissionError:
            _clear_read_only(path)
            shutil.rmtree(path)


def _try_remove(path):
    try:
        _remove(path)
    except OSError:
        pass  # a later launch tries again


def _copy(src, dst):
    _remove(dst)  # it may be a link
    shutil.copyfile(src, dst)
    dst.chmod(src.stat().st_mode & 0o777 | stat.S_IRUSR | stat.S_IWUSR)


def _sync(path):
    """Have the system write a file or the names in a folder to the disk now."""
    if path.is_file():
        with path.open("r+b") as f:
            os.fsync(f.fileno())
    elif os.name != "nt":  # Windows cannot open a folder
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        except OSError as e:
            if e.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):  # some file systems cannot do it for folders
                raise
        finally:
            os.close(fd)


def _link_or_copy(src, dst):
    try:
        os.symlink(src, dst)
        return
    except OSError:
        pass
    if os.access(src, os.W_OK):  # Windows cannot delete a hard link to a read-only file
        try:
            os.link(os.path.realpath(src), dst)
            return
        except OSError:
            pass
    _copy(src, dst)


def link_tree(src: Path, dst: Path, copy: Iterable[str] = (), names: Mapping[str, str] = {},
              skip: Iterable[str] = (), place: Callable[[Path, Path], None] = _link_or_copy) -> None:
    """Mirror src into dst with a link per file. What dst already has stays.

    place: what is done instead of linking.
    copy, skip: patterns relative to dst, in any case; what they match is copied or left out.
    names: lower-case path -> spelling in dst. Other names keep theirs.
    """
    src, copy, skip, spell = src.absolute(), list(copy), list(skip), speller(names)

    def mirror(folder, prefix, above):
        (dst / prefix).mkdir(parents=True, exist_ok=True)
        entries = [(spell(prefix + name), folder / name)
                   for name in os.listdir(folder) if not name.startswith(".") and name.lower() != PLACEHOLDER]
        # the order of game.resolve, so that of several spellings the verified one comes first
        for rel, item in sorted(entries, key=lambda e: (PurePosixPath(e[0]).name != e[1].name, e[1].name)):
            target = dst / rel
            if matches(rel, skip):
                continue
            if item.is_dir():
                real = Path(os.path.realpath(item))
                if real not in above and (target.is_dir() or not os.path.lexists(target)):
                    mirror(item, rel + "/", above | {real})
            elif item.is_file() and not os.path.lexists(target):
                (_copy if matches(rel, copy) else place)(item, target)

    # a folder link to a parent of src or dst would never end either
    ends = [Path(os.path.realpath(p)) for p in (src, dst)]
    mirror(src, "", frozenset(p for end in ends for p in (end, *end.parents)))


def run_patch(script: Path, folder: Path, files: dict[str, str]) -> None:
    """Run a patch script, which reads <file>.orig and writes <file> for each of files (name -> SHA-256)."""
    for name, sha256 in files.items():
        file, orig = folder / name, folder / f"{name}.orig"
        if not file.is_file():
            raise PatchFailed(script, f"{name} is missing.")
        _copy(file, orig)
        with orig.open("rb") as f:
            if hashlib.file_digest(f, hashlib.sha256).hexdigest() != sha256:
                raise PatchFailed(script, f"{name} is not the file that it was made for.")
        _copy(orig, file)
    argv = sys.argv
    sys.argv = [str(script), str(folder)]
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as e:
        if e.code not in (None, 0):
            raise PatchFailed(script, e.code if isinstance(e.code, str) else f"Exit code {e.code}") from e
    except Exception as e:
        raise PatchFailed(script, f"{type(e).__name__}: {e}") from e
    finally:
        sys.argv = argv


# verb -> handler(step, found, work, res, progress). It may write only under work, through inside(),
# and must remove a file before it writes it, because the file can be a link to the player's.
STEPS: dict[str, Callable[[dict, Found, Path, Path, Callable[[str], None]], None]] = {}


def _refuse_folder(work, target):
    if target.is_dir():
        raise CannotPrepare(work, f"A file cannot replace the folder {target}.")


def _step_names(found, step, path, label):
    """The spelling, for link_tree and extract_all, of what a step puts below its "to"."""
    prefix, inner = f"{path}/" if path else "", "" if step["to"] == "." else f"{step['to']}/"
    names = {p[len(inner):].lower(): p[len(inner):] for p in found.patched if p.lower().startswith(inner.lower())}
    for check in found.form.identify:
        if check.disc == label and check.path.lower().startswith(prefix.lower()):
            names.setdefault(check.path[len(prefix):].lower(), check.path[len(prefix):])
    return names


def _from_folder(root, path, step, found, work, label, where):
    target, source = inside(work, step["to"]), resolve(root, path) if path else root
    if source and source.is_dir():  # _fill_and_swap makes what is writable real
        link_tree(source, target, (), _step_names(found, step, path, label), step.get("skip", []))
    elif source:
        _refuse_folder(work, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        _remove(target)
        _link_or_copy(source.absolute(), target)
    else:
        raise CannotPrepare(work, f"{path} is not {where}.")


def _from_game(step, found, work, res, progress):
    _from_folder(found.root, step["from_game"], step, found, work, None, "in the game folder")


STEPS["from_game"] = _from_game


def _from_disc(step, found, work, res, progress):
    label, path, target = step["from_disc"], step["path"], inside(work, step["to"])
    prefix = f"{path}/" if path else ""
    disc = found.discs.get(label)
    if disc is None:
        raise CannotPrepare(work, f"There is no disc {label}.")
    if disc.is_dir():
        _from_folder(disc, path, step, found, work, label, f"on the disc {label}")
        return
    with closing(Disc(disc)) as image:
        if image.size(path) is not None:
            _refuse_folder(work, target)
            progress(f"Copying {path}")
            image.copy(path, target)
        elif any(name.lower().startswith(prefix.lower()) for name, _ in image.files()):
            image.extract_all(target, step.get("skip", []), progress, _step_names(found, step, path, label), path)
        else:
            raise CannotPrepare(work, f"{path} is not on the disc {label}.")


STEPS["from_disc"] = _from_disc


def _patched(game):
    return [(PurePosixPath(p["dir"]) / name).as_posix() for p in game.patches for name in p["files"]]


def _spelling(game: Game, form: InputForm | None) -> dict[str, str]:
    """The names for link_tree of the game's files and, if there is one, of a folder form."""
    names = {path.lower(): path for path in _patched(game)}  # the scripts open these exact names
    for check in form.identify if form else ():
        names.setdefault(check.path.lower(), check.path)
    return names


def _game_data(game, places, progress):
    """The place, or the folder in it, that a folder form of the game accepts, and that form."""
    game = replace(game, inputs=[form for form in game.inputs if form.form == "folder"])
    if not game.inputs:
        return places[0], None
    errors = []
    for place in places:
        try:
            found = find_input(game, place, progress=progress)
            return found.root, found.form
        except (NoGameFound, WrongEdition) as e:
            errors.append(e)
    raise next((e for e in errors if isinstance(e, WrongEdition)), errors[0])


def _innoextract(game, step, found, work, res, progress):
    name, program = step["innoextract"], tool_program(res, "innoextract")
    setup = resolve(found.root, name)
    if setup is None:
        raise CannotPrepare(work, f"{name} is missing.")
    with tempfile.TemporaryDirectory(dir=work) as folder:  # innoextract would write through links that work has
        started = time.monotonic()
        progress(f"Unpacking {setup.name}")
        try:
            status, output = run_tool(
                [str(program), "--gog", "-s", "-d", folder, str(setup)],
                lambda: progress(f"Unpacking {setup.name}: {time.monotonic() - started:.0f} seconds"))
        except OSError as e:
            raise CannotPrepare(work, f"The program that unpacks {setup.name} could not be started:\n{program}\n\n{e}"
                                ) from e
        if status:
            last = "\n".join(output.splitlines()[-10:])
            raise CannotPrepare(work, f"{setup.name} could not be unpacked (status {status}).\n\n{last}")
        for line in output.splitlines():  # -s leaves only warnings
            progress(f"innoextract: {line}")
        if "subdir" in step and not inside(Path(folder), step["subdir"]).is_dir():
            raise CannotPrepare(work, f"{setup.name} did not unpack to a folder {step['subdir']}.")
        # GOG's installers have the game either in app or at the top, with other folders beside it
        places = [place for sub in dict.fromkeys((step.get("subdir", "app"), "app", "."))
                  if (place := inside(Path(folder), sub)).is_dir()]
        try:
            source, form = _game_data(game, places, progress)
        except (NoGameFound, WrongEdition) as e:
            raise CannotPrepare(work, f"{setup.name} did not unpack to the files of the game.\n\n{e}") from e
        link_tree(source, work, names=_spelling(game, form), place=os.rename)


def _from_fixes(step, found, work, res, progress):
    source, target = inside(res / "fixes", step["from_fixes"]), inside(work, step["to"])
    parts = PurePosixPath(step["to"]).parts
    while os.path.lexists(old := _existing(work, parts)):  # in every spelling
        if old.is_dir():
            raise CannotPrepare(work, f"A file cannot replace the folder {old}.")
        old.unlink()
    folder = _existing(work, parts[:-1])
    folder.mkdir(parents=True, exist_ok=True)
    _copy(source, folder / target.name)


STEPS["from_fixes"] = _from_fixes


def _run_step(game, step, found, work, res, progress):
    steps = {**STEPS, "innoextract": partial(_innoextract, game)}
    handler = next((steps[key] for key in step if key in steps), None)
    if handler is None:
        raise CannotPrepare(work, f"Unknown step in game.json: {step}")
    handler(step, found, work, res, progress)


def _writable(root, patterns) -> Iterator[str]:
    """The files under root that the patterns match, as paths relative to root."""
    def fail(error):
        raise error

    for folder, _, names in os.walk(root, onerror=fail):
        for name in names:
            rel = (Path(folder) / name).relative_to(root).as_posix()
            if matches(rel, patterns):
                yield rel


def _copied(game):
    """What is never linked. A Wine game writes into its own folder."""
    return [*game.writable, *([game.family_config["dir"]] if game.family == "wine" else [])]


def _make_real(path):
    if path.is_symlink() or path.stat().st_nlink > 1:
        with tempfile.TemporaryDirectory(dir=path.parent) as aside:
            link = path.rename(Path(aside) / path.name)
            _copy(link, path)


def _keep_writable(old, new, patterns, patched):
    """Copy the files that the game wrote from the old working copy to the new one, over the player's."""
    skip = {path.lower() for p in patched for path in (p, f"{p}.orig")}
    kept = [rel for rel in _writable(old, patterns)
            if rel.lower() not in skip and not (old / rel).is_symlink()]  # a link is the player's file
    replaced = {rel.lower() for rel in kept}
    for rel in list(_writable(new, patterns)):
        if rel.lower() in replaced:
            (new / rel).unlink()
    folders = set()
    for rel in kept:
        folder = _existing(new, PurePosixPath(rel).parts[:-1])
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / PurePosixPath(rel).name
        _copy(old / rel, file)
        _sync(file)  # the old one is deleted soon
        folders.update(p for p in file.parents if p.is_relative_to(new))
    for folder in folders:
        _sync(folder)


def _delete_old(state):
    """Delete work.old, when it is sure that the work that replaced it is on the disk."""
    old = state / "work.old"
    if os.path.lexists(old):
        _sync(state)
        _remove(old)


def _build(game, found, state, res, progress):
    try:
        _remove(state / "work.tmp")
        try:
            _delete_old(state)
        except OSError as e:
            raise CannotPrepare(state, "The copy before the last one could not be deleted. If the game works, delete "
                                       f"it yourself and start again:\n{state / 'work.old'}\n\n{e}") from e
        _fill_and_swap(game, found, state, res, progress)
    except Exception:
        _try_remove(state / "work.tmp")  # it can fill the disk
        raise


def _fill_and_swap(game, found, state, res, progress):
    new, work, old = state / "work.tmp", state / "work", state / "work.old"
    progress("Preparing the game files")
    new.mkdir()
    if found.form.form == "folder" and not any("from_game" in step for step in found.form.assemble):
        link_tree(found.root, new, _copied(game), _spelling(game, found.form))
    for step in found.form.assemble:
        _run_step(game, step, replace(found, patched=tuple(_patched(game))), new, res, progress)
    for patch in game.patches:
        run_patch(res / "fixes" / patch["script"], inside(new, patch["dir"]), patch["files"])
    for rel in list(_writable(new, _copied(game))):
        _make_real(new / rel)
    if work.is_dir():
        _keep_writable(work, new, game.writable, _patched(game))
    # From here on work.tmp has the saves too. A kill before the last rename leaves work or work.old (_recover).
    (state / "prepared.json").unlink(missing_ok=True)
    if work.is_dir():
        work.rename(old)
    new.rename(work)
    with suppress(OSError):  # a later launch tries again
        _delete_old(state)


def _recover(state):
    """Clean up after a prepare that was killed."""
    work, old = state / "work", state / "work.old"
    _try_remove(state / "work.tmp")
    if work.exists():  # complete, and newer than work.old
        with suppress(OSError):  # a later launch tries again
            _delete_old(state)
    elif old.exists():
        (state / "prepared.json").unlink(missing_ok=True)  # a failed deletion may have left only a part of it
        old.rename(work)


def _needs_copy(game, form):
    return bool(game.patches or _copied(game) or form.assemble or form.form != "folder")


def _fixes_digest(res):
    """Of game.json and the fixes, without what a launch or the system may add to them."""
    files = {file.relative_to(res).as_posix(): file
             for file in [res / "game.json", *(res / "fixes").rglob("*")] if file.is_file()}
    sources = [[rel, hashlib.sha256(file.read_bytes()).hexdigest()] for rel, file in sorted(files.items())
               if not any(part.startswith((".", "__pycache__")) for part in rel.split("/"))]
    return hashlib.sha256(json.dumps(sources).encode()).hexdigest()


def _recorded(game, state, fixes):
    """The input of the last complete prepare, if it still holds."""
    try:
        data = json.loads((state / "prepared.json").read_text(encoding="utf-8"))
        form = next(f for f in game.inputs if [f.form, f.label] == data["input"])
        found = Found(form, Path(data["source"]), {label: Path(path) for label, path in data["discs"].items()},
                      data["image_sizes"])
        if (data["manifest_version"] == game.manifest_version and data["fixes"] == fixes and unchanged(found)
                and (not _needs_copy(game, form) or (state / "work").is_dir())):
            return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        pass
    return None


def _record(game, found, state, fixes):
    part = state / "prepared.json.tmp"
    part.write_text(json.dumps({
        "manifest_version": game.manifest_version, "fixes": fixes, "source": str(found.root),
        "input": [found.form.form, found.form.label],
        "discs": {label: str(path) for label, path in found.discs.items()},
        "image_sizes": found.image_sizes}), encoding="utf-8")
    part.replace(state / "prepared.json")


def prepare(game: Game, game_dir: Path, res: Path, progress: Callable[[str], None],
            on_build: Callable[[], None] | None = None) -> Prepared:
    state = state_dir(game.state_name)
    with _writing(state):
        _recover(state)
    fixes = _fixes_digest(res)
    found = _recorded(game, state, fixes)
    if found is None:
        found = find_input(game, game_dir.absolute(), progress=progress)
        with _writing(state):
            state.mkdir(parents=True, exist_ok=True)
            if _needs_copy(game, found.form):
                if on_build:
                    on_build()
                _build(game, found, state, res, progress)
            _record(game, found, state, fixes)
    work = state / "work" if _needs_copy(game, found.form) else found.root
    return Prepared(game, state, work, found.root, found.discs)
