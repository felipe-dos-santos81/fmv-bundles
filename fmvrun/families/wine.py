import hashlib
import json
import os
import platform
import subprocess
from functools import partial
from pathlib import Path

from fmvrun.dialog import notify_preparing
from fmvrun.families import GameNotStarted, Launch
from fmvrun.families.native import place_files
from fmvrun.paths import system
from fmvrun.prepare import Prepared, _copy, _remove

NO_PROMPTS = "mscoree,mshtml=;winemenubuilder.exe="  # without it a new prefix stops to offer Wine Mono

NO_ROSETTA = """\
This game needs Rosetta. Run this in Terminal and start the game again:
softwareupdate --install-rosetta"""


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
                              stderr=subprocess.STDOUT, **options)
    except OSError as e:
        raise GameNotStarted(f"Wine could not be started:\n{argv[0]}\n\n{e}") from e


def check_state(state: Path) -> None:
    """Refuse a state folder that links to another setup's, which has its own prefix and saves."""
    real = os.path.realpath(state)
    if not real.endswith(" (fmv-bundles)"):
        raise GameNotStarted(f"This folder was not made by this package. It was not changed:\n{real}")


def _programs(res):
    return [str(res / "runtime" / "bin" / name) for name in ("wine", "wineserver")]


def _check_not_running(env, wineserver):
    # asks, and ends nothing
    done = _run([wineserver, "-k0"], env, stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
    if done.returncode == 0:
        raise GameNotStarted("The game is still running. Close it, then start it again.\n\n"
                             "If you cannot see it, restart the computer.")
    if done.returncode != 1:  # it did not answer
        raise GameNotStarted(f"Wine could not be started:\n{wineserver}\n\n"
                             f"It ended with status {done.returncode}.\n{done.stdout}".rstrip())


def check_launch(state: Path, res: Path) -> None:
    """Refuse what cannot start, before the game's files are copied or replaced."""
    _check_rosetta()
    bottle = state / "bottle"
    if (bottle / ".fmv-ready").exists():  # a game whose launcher was killed can still run in it
        _check_not_running({"WINEPREFIX": str(bottle)}, _programs(res)[1])


def _delete_bottle(bottle, env, wineserver):
    check_state(bottle.parent)
    if bottle.is_dir() and not bottle.is_symlink():
        ready = bottle / ".fmv-ready"
        # what still runs in it would write into the new one; the status is 1 when nothing runs
        if not ready.exists():  # only a setup that was cut short can run
            _run([wineserver, "-k"], env, stdout=subprocess.DEVNULL)
        else:
            _check_not_running(env, wineserver)
        ready.unlink(missing_ok=True)  # first, in case the deletion is cut short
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
            status = _run(argv, env, cwd=p.state, stdout=log).returncode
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


def _add_files(p, res, bottle):
    place_files(p, res)
    if p.game.family_config.get("wow64cpu") and system() == "macos":
        _copy(res / "shims" / "wow64cpu.dll", bottle / "drive_c" / "windows" / "system32" / "wow64cpu.dll")


def command(p: Prepared, res: Path) -> Launch:
    config = p.game.family_config
    wine, wineserver = _programs(res)
    bottle = p.state / "bottle"
    folder = bottle / "drive_c" / config["dir"]
    env = {"WINEPREFIX": str(bottle), "WINEDLLOVERRIDES": NO_PROMPTS, "WINEDEBUG": "fixme-all"}
    overrides = [NO_PROMPTS, config["overrides"]] if config.get("overrides") else [NO_PROMPTS]
    return Launch(
        argv=[wine, config["exe"]],
        # Wine follows the links in its folder unless PWD names it: the game would not run in C:\<dir>
        env={**env, "WINEDLLOVERRIDES": ";".join(overrides), "PWD": str(folder)},
        cwd=folder,
        before=[_clean_environment, partial(_make_bottle, p, res, bottle, env, wine, wineserver),
                partial(_set_links, p, bottle), partial(_add_files, p, res, bottle)],
        after=[[wineserver, "-w"]] if config.get("wait_wineserver") else [])
