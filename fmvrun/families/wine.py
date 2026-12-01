import configparser
import hashlib
import json
import os
import platform
import subprocess
from functools import partial
from pathlib import Path

from fmvrun.dialog import notify_preparing
from fmvrun.families import GameNotStarted, Launch
from fmvrun.game import resolve
from fmvrun.paths import system
from fmvrun.prepare import Prepared, _copy, _remove, inside

NO_PROMPTS = "mscoree,mshtml=;winemenubuilder.exe="  # without it a new prefix stops to offer Wine Mono

NO_ROSETTA = """\
This game needs Rosetta. Run this in Terminal and start the game again:
softwareupdate --install-rosetta"""

ALWAYS = ("windowed", "fullscreen", "devmode")  # lines of ddraw.base.ini that a game cannot change


def _clean_environment():
    for name in ("WINEARCH", "WINEDLLPATH"):  # the player's, for another Wine
        os.environ.pop(name, None)


def _check_rosetta():
    if system() == "macos" and platform.machine() == "arm64":
        if subprocess.run(["arch", "-x86_64", "/usr/bin/true"], check=False, capture_output=True).returncode:
            raise GameNotStarted(NO_ROSETTA)


def _run(argv, env, **options):
    try:
        return subprocess.run(argv, env={**os.environ, **env}, check=False, stdin=subprocess.DEVNULL,
                              stderr=subprocess.STDOUT, **options).returncode
    except OSError as e:
        raise GameNotStarted(f"Wine could not be started:\n{argv[0]}\n\n{e}") from e


def _delete_bottle(bottle, env, wineserver):
    state = bottle.parent.resolve()
    if not state.name.endswith(" (fmv-bundles)"):  # it can be the prefix of another Wine setup, with saves
        raise GameNotStarted(f"This Wine prefix was not made by this package. It was not changed:\n"
                             f"{state / bottle.name}")
    if bottle.is_dir() and not bottle.is_symlink():
        # what still runs in it would write into the new one; the status is 1 when nothing runs
        _run([wineserver, "-k"], env, stdout=subprocess.DEVNULL)
        (bottle / ".fmv-ready").unlink(missing_ok=True)  # first, in case the deletion is cut short
    _remove(bottle)


def _origin(res, fragments):
    """A hash of what a prefix is made from."""
    sources = []
    for file in fragments:
        if not file.is_file():  # regedit ends with 0 for a file that is not there
            raise GameNotStarted(f"A file is missing:\n{file}\n\nUnpack the package again.")
        sources.append([file.name, hashlib.sha256(file.read_bytes()).hexdigest()])
    inf = res / "runtime" / "share" / "wine" / "wine.inf"  # it names the version, and prefixes are made from it
    if inf.is_file():
        sources.append(["wine.inf", hashlib.sha256(inf.read_bytes()).hexdigest()])
    return hashlib.sha256(json.dumps(sources).encode()).hexdigest()


def _make_bottle(p, res, bottle, env, wine, wineserver):
    fragments = [res / "fixes" / name for name in p.game.family_config.get("reg", [])]
    origin, ready = _origin(res, fragments), bottle / ".fmv-ready"
    if ready.is_file() and ready.read_bytes() == origin.encode():
        return
    notify_preparing(p.game.name)
    if os.path.lexists(bottle):
        _delete_bottle(bottle, env, wineserver)
    log_path = p.state / f"{p.game.state_name}.log"
    with log_path.open("ab", buffering=0) as log:
        for argv in ([wine, "wineboot", "-i"], [wineserver, "-w"],
                     *([wine, "regedit", "/S", "Z:" + str(file).replace("/", "\\")] for file in fragments),
                     [wineserver, "-w"]):  # when it ends, the registry is on disk
            status = _run(argv, env, cwd=p.state, stdout=log)
            if status:
                step = " ".join([Path(argv[0]).name, *argv[1:]])
                raise GameNotStarted(f"Wine could not be set up: {step} ended with status {status}.\n\n"
                                     f"Log:\n{log_path}")
    ready.write_bytes(origin.encode())


def _reset_link(link, target):
    if link.is_symlink():
        link.unlink()
    link.symlink_to(target, target_is_directory=True)


def _set_links(p, bottle):
    config = p.game.family_config
    _reset_link(bottle / "drive_c" / config["dir"], p.work / config["dir"])
    if config.get("cd"):
        cd = p.work / config["cd"]
        # Wine gives free letters to the player's disks; while d:: names one, it gives d: back to it
        (bottle / "dosdevices" / "d::").unlink(missing_ok=True)
        _reset_link(bottle / "dosdevices" / "d:", cd)
        if config.get("cd_label"):
            label = cd / ".windows-label"
            _remove(label)
            label.write_text(config["cd_label"], encoding="utf-8")


def _write_ddraw_ini(target, res):
    ini = configparser.ConfigParser(interpolation=None, default_section="")
    ini.optionxform = str
    ini.read_string((res / "fixes" / "ddraw.base.ini").read_text(encoding="utf-8"))
    always = {key: ini["ddraw"][key] for key in ALWAYS}
    ini.read(res / "fixes" / "ddraw.ini", encoding="utf-8")  # the game's own lines, if it has any
    for section in ini.sections():  # cnc-ddraw ignores the case, and prefers the section of the program
        for key in ini.options(section):
            if key.lower() in ALWAYS:
                ini.remove_option(section, key)
    ini["ddraw"].update(always)
    _remove(target)
    with target.open("w", encoding="utf-8") as f:
        ini.write(f, space_around_delimiters=False)


def _add_files(p, res, bottle):
    def target(rel):
        path = inside(p.work, rel)
        return resolve(p.work, rel) or path

    config = p.game.family_config
    for name, rel in config.get("dlls", {}).items():
        _copy(res / "shims" / name, target(rel))
        if Path(rel).name.lower() == "ddraw.dll":
            _write_ddraw_ini(target(Path(rel).with_name("ddraw.ini").as_posix()), res)
    if config.get("wow64cpu") and system() == "macos":
        _copy(res / "shims" / "wow64cpu.dll", bottle / "drive_c" / "windows" / "system32" / "wow64cpu.dll")


def command(p: Prepared, res: Path) -> Launch:
    config = p.game.family_config
    wine, wineserver = (str(res / "runtime" / "bin" / name) for name in ("wine", "wineserver"))
    bottle = p.state / "bottle"
    folder = bottle / "drive_c" / config["dir"]
    env = {"WINEPREFIX": str(bottle), "WINEDLLOVERRIDES": NO_PROMPTS, "WINEDEBUG": "fixme-all"}
    overrides = [NO_PROMPTS, config["overrides"]] if config.get("overrides") else [NO_PROMPTS]
    return Launch(
        argv=[wine, config["exe"]],
        # Wine follows the links in its folder unless PWD names it: the game would not run in C:\<dir>
        env={**env, "WINEDLLOVERRIDES": ";".join(overrides), "PWD": str(folder)},
        cwd=folder,
        before=[_clean_environment, _check_rosetta, partial(_make_bottle, p, res, bottle, env, wine, wineserver),
                partial(_set_links, p, bottle), partial(_add_files, p, res, bottle)],
        after=[[wineserver, "-w"]] if config.get("wait_wineserver") else [])
