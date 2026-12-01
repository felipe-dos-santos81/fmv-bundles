"""A Wine game on Windows: its own program runs, and only the working copy is changed."""
import configparser
from functools import partial
from pathlib import Path

from fmvrun.families import Launch
from fmvrun.game import resolve
from fmvrun.prepare import Prepared, _copy, _remove, inside

ALWAYS = ("windowed", "fullscreen", "devmode")  # lines of ddraw.base.ini that a game cannot change


def _write_ddraw_ini(target, res):
    ini = configparser.ConfigParser(interpolation=None, default_section="")
    ini.optionxform = str
    ini.read_string((res / "fixes" / "ddraw.base.ini").read_text(encoding="utf-8"))
    always = {key: ini["ddraw"][key] for key in ALWAYS}
    own = res / "fixes" / "ddraw.ini"  # the game's own lines, if it has any
    if own.is_file():  # an indented line would continue the value before it, but cnc-ddraw ignores the indent
        ini.read_string("\n".join(map(str.strip, own.read_text(encoding="utf-8").splitlines())))
    for section in ini.sections():  # cnc-ddraw ignores the case, and prefers the section of the program
        for key in ini.options(section):
            if key.lower() in ALWAYS:
                ini.remove_option(section, key)
    ini["ddraw"].update(always)
    _remove(target)
    with target.open("w", encoding="utf-8") as f:
        ini.write(f, space_around_delimiters=False)


def place_files(p: Prepared, res: Path) -> None:
    """The DLLs of the game, and cnc-ddraw's settings."""
    def target(rel):
        path = inside(p.work, rel)
        return resolve(p.work, rel) or path

    config = p.game.family_config
    for name, rel in config.get("dlls", {}).items():
        _copy(res / "shims" / name, target(rel))
        if Path(rel).name.lower() == "ddraw.dll":
            _write_ddraw_ini(target(Path(rel).with_name("ddraw.ini").as_posix()), res)


def command(p: Prepared, res: Path) -> Launch:
    folder = p.work / p.game.family_config["dir"]  # Windows loads the DLLs from here
    return Launch(argv=[str(folder / p.game.family_config["exe"])], env={}, cwd=folder,
                  before=[partial(place_files, p, res)], after=[])
