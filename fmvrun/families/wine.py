import configparser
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


def _check_rosetta():
    if system() == "macos" and platform.machine() == "arm64":
        if subprocess.run(["arch", "-x86_64", "/usr/bin/true"], check=False, capture_output=True).returncode:
            raise GameNotStarted(NO_ROSETTA)


def _delete_bottle(bottle):
    if not bottle.parent.name.endswith(" (fmv-bundles)"):  # it can be the prefix of another Wine setup, with saves
        raise GameNotStarted(f"This Wine prefix was not made by this package. It was not changed:\n{bottle}")
    _remove(bottle)


def _make_bottle(p, res, bottle, env, wine, wineserver):
    if (bottle / ".fmv-ready").is_file():
        return
    fragments = [res / "fixes" / name for name in p.game.family_config.get("reg", [])]
    for file in fragments:  # regedit ends with 0 for a file that is not there
        if not file.is_file():
            raise GameNotStarted(f"A file is missing:\n{file}\n\nUnpack the package again.")
    notify_preparing(p.game.name)
    if os.path.lexists(bottle):
        _delete_bottle(bottle)
    log_path = p.state / f"{p.game.state_name}.log"
    with log_path.open("ab", buffering=0) as log:
        for argv in ([wine, "wineboot", "-i"], [wineserver, "-w"],
                     *([wine, "regedit", "/S", "Z:" + str(file).replace("/", "\\")] for file in fragments),
                     [wineserver, "-w"]):  # when it ends, the registry is on disk
            try:
                status = subprocess.run(argv, cwd=p.state, env={**os.environ, **env}, check=False,
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT).returncode
            except OSError as e:
                raise GameNotStarted(f"Wine could not be started:\n{argv[0]}\n\n{e}") from e
            if status:
                step = " ".join([Path(argv[0]).name, *argv[1:]])
                raise GameNotStarted(f"Wine could not be set up: {step} ended with status {status}.\n\nLog:\n{log_path}")
    (bottle / ".fmv-ready").touch()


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
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    ini.read_string((res / "fixes" / "ddraw.base.ini").read_text(encoding="utf-8"))
    ini.read(res / "fixes" / "ddraw.ini", encoding="utf-8")  # the game's own lines, if it has any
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
        before=[_check_rosetta, partial(_make_bottle, p, res, bottle, env, wine, wineserver),
                partial(_set_links, p, bottle), partial(_add_files, p, res, bottle)],
        after=[[wineserver, "-w"]] if config.get("wait_wineserver") else [])
