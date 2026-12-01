import configparser
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import GAME, put, sha

from fmvrun import dialog, paths
from fmvrun.__main__ import main
from fmvrun.families import GameNotStarted, wine
from fmvrun.game import FileCheck, InputForm
from fmvrun.lock import locked
from fmvrun.prepare import prepare

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake Wine is a shell script")

FAMILY_FILES = Path(__file__).resolve().parent.parent / "families" / "wine"
BASE = "mscoree,mshtml=;winemenubuilder.exe="
CONFIG = {"dir": "MDM", "exe": "MDM.exe", "overrides": "dinput8=n,b", "reg": ["game.reg"],
          "dlls": {"player.dll": "MDM/player.dll"}, "cd": "cd", "cd_label": "DISC1",
          "wait_wineserver": True, "wow64cpu": True}
FOLDER = InputForm("folder", "installed folder", [
    FileCheck("MDM/MDM.exe", 4, sha(b"OLD!")), FileCheck("MDM/STATE.INI", 5), FileCheck("cd/MOVIE.AVI", 5)], [])
DISCS = InputForm("images", "discs", [
    FileCheck("MDM.exe", 4, sha(b"OLD!"), "GAME"), FileCheck("STATE.INI", 5, disc="GAME"),
    FileCheck("MOVIE.AVI", 5, disc="DISC1")], [
    {"from_disc": "GAME", "path": "", "to": "MDM"}, {"from_disc": "DISC1", "path": "", "to": "cd"}])
WINE = replace(GAME, family="wine", state_name="Demo (fmv-bundles)", inputs=[FOLDER], writable=["MDM/*.SAV"],
               patches=[{"script": "patch.py", "dir": "MDM", "files": {"MDM.exe": sha(b"OLD!")}}],
               family_config=CONFIG)
PATCH = """\
import pathlib, sys
(pathlib.Path(sys.argv[1]) / "MDM.exe").write_bytes(b"NEW!")
"""

# Like Wine, sh takes PWD from its environment if that names the folder that it runs in.
# Like Wine, a new prefix gives d: to one of the player's disks.
FAKE_WINE = r"""#!/bin/sh
printf '%%s\n' "$(basename "$0") $*|$WINEPREFIX|$WINEDLLOVERRIDES|$WINEDEBUG|$PWD" >> '%s'
echo "output of $1"
[ "$1" = "$FAKE_FAIL" ] && exit 3
[ "$1" = -k0 ] && eval "${FAKE_K0:-exit 1}"
if [ "$1" = wineboot ]; then
  mkdir -p "$WINEPREFIX/dosdevices" "$WINEPREFIX/drive_c/windows/system32"
  ln -s / "$WINEPREFIX/dosdevices/d:"
  ln -s /dev/null "$WINEPREFIX/dosdevices/d::"
  echo wine > "$WINEPREFIX/drive_c/windows/system32/wow64cpu.dll"
  tries=0
  while [ -n "$FAKE_WAIT" ] && [ ! -e "$FAKE_WAIT" ] && [ $tries -lt 200 ]; do sleep 0.05; tries=$((tries + 1)); done
  touch "$WINEPREFIX/system.reg"
fi
exit 0
"""


@pytest.fixture
def package(env, monkeypatch, tmp_path):
    """The package of WINE with a fake Wine, on Linux."""
    for module in (paths, wine):
        monkeypatch.setattr(module, "system", lambda: "linux")
    monkeypatch.setenv("FMVRUN_PACKAGE", str(tmp_path))
    monkeypatch.setenv("FMVRUN_RESOURCES", str(env.res))
    monkeypatch.setenv("FMVRUN_NO_DIALOG", "1")
    monkeypatch.setenv("FMVRUN_MESSAGE_FILE", str(tmp_path / "messages"))
    for name in ("FAKE_FAIL", "FAKE_WAIT", "FAKE_K0"):
        monkeypatch.delenv(name, raising=False)
    (env.game_dir / "A.EXE").unlink()
    put(env.game_dir / "MDM" / "MDM.exe", b"OLD!")
    put(env.game_dir / "MDM" / "STATE.INI", b"state")
    put(env.game_dir / "cd" / "MOVIE.AVI", b"movie")
    env.script(PATCH)
    put(env.res / "fixes" / "game.reg", b"Windows Registry Editor Version 5.00\n")
    put(env.res / "shims" / "player.dll", b"player")
    put(env.res / "shims" / "wow64cpu.dll", b"patched")
    for name in ("wine", "wineserver"):
        put(env.res / "runtime" / "bin" / name, (FAKE_WINE % (tmp_path / "calls")).encode()).chmod(0o755)
    use(env, WINE)
    env.state = paths.state_dir(WINE.state_name)
    env.bottle = env.state / "bottle"
    env.calls = lambda: ([line.split("|") for line in (tmp_path / "calls").read_text().splitlines()]
                         if (tmp_path / "calls").exists() else [])
    env.messages = lambda: (tmp_path / "messages").read_text() if (tmp_path / "messages").exists() else ""
    return env


def use(env, game):
    put(env.res / "game.json", json.dumps(asdict(game)).encode())


def configured(**changes):
    return replace(WINE, family_config={**CONFIG, **changes})


def programs(package):
    return [call[0] for call in package.calls()]


def run(package):
    assert main([]) == 0, package.messages()


SETUP = ["wine wineboot -i", "wineserver -w", "wine regedit /S Z:{fixes}\\game.reg", "wineserver -w"]


def setup_calls(package):
    return [line.format(fixes=str(package.res / "fixes").replace("/", "\\")) for line in SETUP]


def test_prepare_only_starts_nothing(package, capsys):
    assert main(["--prepare-only", "--print-command"]) == 0
    assert json.loads(capsys.readouterr().out) == [str(package.res / "runtime/bin/wine"), "MDM.exe"]
    assert package.calls() == [] and not package.bottle.exists()


def test_launch(package):
    run(package)
    assert programs(package) == [*setup_calls(package), "wine MDM.exe", "wineserver -w"]
    assert {tuple(call[1:4]) for call in package.calls()[:4]} == {(str(package.bottle), BASE, "fixme-all")}
    # with another working folder Wine would give the game a path on Z: or on one of the player's disks
    assert package.calls()[4][1:] == [
        str(package.bottle), f"{BASE};dinput8=n,b", "fixme-all", str(package.bottle / "drive_c" / "MDM")]
    assert (package.bottle / ".fmv-ready").is_file()
    assert (package.state / "work/MDM/player.dll").read_bytes() == b"player"
    log = (package.state / "Demo (fmv-bundles).log").read_text()
    assert [line.split()[-1] for line in log.splitlines()] == ["wineboot", "-w", "regedit", "-w", "MDM.exe", "-w"]


def test_the_prefix_is_made_once(package):
    run(package)
    before = len(package.calls())
    run(package)
    assert programs(package)[before:] == ["wineserver -k0", "wine MDM.exe", "wineserver -w"]


def change_fragment(package):
    put(package.res / "fixes" / "game.reg", b"other contents")


def change_list(package):
    put(package.res / "fixes" / "other.reg", b"")
    use(package, configured(reg=["game.reg", "other.reg"]))


def change_wine(package):
    put(package.res / "runtime/share/wine/wine.inf", b"another version")


def forget(package):
    (package.bottle / ".fmv-ready").write_bytes(b"\xff")


@pytest.mark.parametrize("answer, message", [
    ("exit 0", "still running"), ("exit 127", "Wine could not be started"), ("exit 2", "Wine could not be started"),
    ("kill -9 $$", "Wine could not be started")])
def test_a_running_game_is_not_ended(package, monkeypatch, answer, message):  # its launcher was killed, so nothing holds the lock
    run(package)
    save = put(package.bottle / "drive_c/KEEP.SAV", b"save")
    change_fragment(package)
    monkeypatch.setenv("FAKE_K0", answer)
    assert main([]) == 4
    assert message in package.messages() and "wineserver -k" not in programs(package)
    assert save.read_bytes() == b"save" and (package.bottle / ".fmv-ready").is_file()
    monkeypatch.delenv("FAKE_K0")
    run(package)
    assert not save.exists() and "wineserver -k" not in programs(package)


@pytest.mark.parametrize("answer, message", [("exit 0", "still running"), ("exit 2", "Wine could not be started")])
def test_the_files_of_a_running_game_are_not_rebuilt(package, monkeypatch, answer, message):
    run(package)
    kept = put(package.state / "work/MDM/OTHER.DAT", b"written by the game")
    use(package, replace(WINE, manifest_version=2))
    monkeypatch.setenv("FAKE_K0", answer)
    assert main([]) == 4
    assert message in package.messages() and kept.exists()
    assert ("output of -k0" in package.messages()) == (answer == "exit 2")  # what Wine said
    monkeypatch.delenv("FAKE_K0")
    run(package)
    assert not kept.exists()


@pytest.mark.parametrize("option", ["--prepare-only", "--print-command"])
def test_options_need_no_wine_with_a_finished_prefix(package, option):
    run(package)
    shutil.rmtree(package.res / "runtime")
    assert main([option]) == 0


def test_a_running_launcher_is_named_before_its_game(package, monkeypatch):
    run(package)
    before = package.calls()
    monkeypatch.setenv("FAKE_K0", "exit 0")
    with locked(package.state):
        assert main([]) == 3
    assert "already starting or running" in package.messages() and package.calls() == before


@pytest.mark.parametrize("change", [change_fragment, change_list, change_wine, forget])
def test_a_prefix_made_from_something_else_is_made_again(package, change):
    put(package.res / "runtime/share/wine/wine.inf", b"version")
    run(package)
    put(package.bottle / "leftover", b"")
    change(package)
    run(package)
    assert programs(package).count("wine wineboot -i") == 2 and not (package.bottle / "leftover").exists()
    run(package)
    assert programs(package).count("wine wineboot -i") == 2


def test_other_changes_keep_the_prefix(package):
    run(package)
    use(package, configured(overrides="ddraw=n,b"))
    put(package.res / "shims" / "player.dll", b"newer")
    run(package)
    assert programs(package).count("wine wineboot -i") == 1


@contextmanager
def started(tmp_path):
    with subprocess.Popen([sys.executable, "-m", "fmvrun"], cwd=tmp_path, stderr=subprocess.DEVNULL) as launcher:
        try:
            yield launcher
        finally:
            launcher.kill()


def wait_for_call(package, number):
    end = time.monotonic() + 20
    while len(package.calls()) < number:
        assert time.monotonic() < end
        time.sleep(0.02)


linux_only = pytest.mark.skipif(sys.platform != "linux", reason="the launcher runs as on Linux")


@linux_only
def test_two_launches_at_once(package, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_WAIT", str(tmp_path / "go"))
    with started(tmp_path) as first:
        wait_for_call(package, 1)
        with started(tmp_path) as second:
            assert second.wait(20) == 3
        assert "Demo Game is already starting or running." in package.messages()
        assert programs(package) == ["wine wineboot -i"]
        put(tmp_path / "go", b"")
        assert first.wait(20) == 0
    assert programs(package) == [*setup_calls(package), "wine MDM.exe", "wineserver -w"]
    assert {"dosdevices", "drive_c", "system.reg", ".fmv-ready"} <= set(os.listdir(package.bottle))


@linux_only
def test_a_killed_launcher_is_followed_by_a_new_prefix(package, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_WAIT", str(tmp_path / "go"))
    with started(tmp_path) as first:
        wait_for_call(package, 1)
        first.kill()
    monkeypatch.delenv("FAKE_WAIT")
    run(package)
    put(tmp_path / "go", b"")  # ends the wineboot that stayed behind
    assert programs(package)[:3] == ["wine wineboot -i", "wineserver -k", "wine wineboot -i"]


@pytest.mark.parametrize("name", ["WINEARCH", "WINEDLLPATH"])
def test_the_players_wine_settings_are_not_passed_on(package, monkeypatch, name):
    monkeypatch.setenv(name, "player's")
    for program in ("wine", "wineserver"):
        file = package.res / "runtime/bin" / program
        file.write_text(file.read_text().replace('echo "output of $1"', f'echo "${{{name}-unset}}"'))
    run(package)
    assert set((package.state / "Demo (fmv-bundles).log").read_text().split()) == {"unset"}


def test_only_what_is_configured(package):
    use(package, replace(WINE, family_config={"dir": "MDM", "exe": "MDM.exe"}))
    run(package)
    assert programs(package) == ["wine wineboot -i", "wineserver -w", "wineserver -w", "wine MDM.exe"]
    assert package.calls()[-1][2] == BASE
    assert os.readlink(package.bottle / "dosdevices/d:") == "/"  # Wine's
    assert not (package.state / "work/MDM/player.dll").exists()


def test_an_unfinished_prefix_is_made_again(package, tmp_path):
    put(package.bottle / "leftover", b"")
    run(package)
    # what still runs in the old prefix would write into the new one
    assert programs(package)[:2] == ["wineserver -k", "wine wineboot -i"]
    assert not (package.bottle / "leftover").exists()


def unfinished(bottle, outside):
    """A prefix with links to outside and to the working copy, some of it read-only."""
    work = bottle.parent / "work"
    for folder in (outside, work / "MDM", work / "cd"):
        put(folder / "KEEP.SAV", b"save")
    for link, target in (("drive_c/MDM", work / "MDM"), ("dosdevices/d:", work / "cd"), ("dosdevices/z:", Path("/")),
                         ("drive_c/users/me/Documents", outside), ("closed/link", outside)):
        (bottle / link).parent.mkdir(parents=True, exist_ok=True)
        (bottle / link).symlink_to(target, target_is_directory=True)
    (bottle / "closed").chmod(0o500)
    return [folder / "KEEP.SAV" for folder in (outside, work / "MDM", work / "cd")]


def delete(package, bottle):
    wine._delete_bottle(bottle, {"WINEPREFIX": str(bottle)}, str(package.res / "runtime/bin/wineserver"))


def test_deleting_a_prefix_follows_no_link(package, tmp_path):
    saves = unfinished(package.bottle, tmp_path / "outside")
    modes = [(f.parent.stat().st_mode, f.stat().st_mode) for f in saves]
    delete(package, package.bottle)
    assert not package.bottle.exists()
    assert [f.read_bytes() for f in saves] == [b"save"] * 3
    assert [(f.parent.stat().st_mode, f.stat().st_mode) for f in saves] == modes


def test_a_linked_prefix_loses_only_the_link(package, tmp_path):
    save = put(tmp_path / "other" / "drive_c" / "KEEP.SAV", b"save")
    package.state.mkdir(parents=True)
    package.bottle.symlink_to(tmp_path / "other")
    delete(package, package.bottle)
    assert not package.bottle.is_symlink() and save.read_bytes() == b"save"
    assert package.calls() == []  # wineserver -k would end the games of the other prefix


def test_a_state_folder_that_links_to_another_one_is_refused(package, tmp_path):
    save = put(tmp_path / "Black Dahlia" / "bottle" / "drive_c" / "KEEP.SAV", b"save")
    package.state.parent.mkdir(parents=True)
    package.state.symlink_to(tmp_path / "Black Dahlia")
    assert main([]) == 4
    assert str(save.parents[2]) in package.messages()
    assert save.read_bytes() == b"save" and package.calls() == []
    assert os.listdir(save.parents[2]) == ["bottle"]  # it is refused before anything is written


@pytest.mark.parametrize("name", ["Demo", "Demo (fmv-bundles) 2", "(fmv-bundles)", "Demo(fmv-bundles)"])
def test_a_prefix_in_another_state_folder_is_never_deleted(package, name):
    use(package, replace(WINE, state_name=name))
    save = put(paths.state_dir(name) / "bottle" / "drive_c" / "KEEP.SAV", b"save")
    assert main([]) == 4
    assert str(save.parents[2]) in package.messages()
    assert save.read_bytes() == b"save" and package.calls() == []


@pytest.mark.parametrize("program", ["wineboot", "regedit", "-w"])
def test_a_setup_that_fails(package, monkeypatch, program):
    monkeypatch.setenv("FAKE_FAIL", program)
    assert main([]) == 4
    assert "status 3" in package.messages() and program in package.messages()
    log = package.state / "Demo (fmv-bundles).log"
    assert str(log) in package.messages() and f"output of {program}" in log.read_text()
    assert not (package.bottle / ".fmv-ready").exists() and "wine MDM.exe" not in programs(package)
    monkeypatch.delenv("FAKE_FAIL")
    run(package)


def test_a_missing_wineserver(package):
    (package.res / "runtime/bin/wineserver").unlink()
    assert main([]) == 4
    assert main([]) == 4  # with the prefix that the first launch began
    assert package.messages().count(str(package.res / "runtime/bin/wineserver")) >= 2
    assert not (package.bottle / ".fmv-ready").exists()


def test_a_missing_registry_file(package):  # regedit reports no error for one
    (package.res / "fixes/game.reg").unlink()
    assert main([]) == 4
    assert "game.reg" in package.messages() and package.calls() == []


# links

def test_links(package):
    run(package)
    devices = package.bottle / "dosdevices"
    assert os.readlink(package.bottle / "drive_c/MDM") == str(package.state / "work/MDM")
    assert os.readlink(devices / "d:") == str(package.state / "work/cd")
    assert not os.path.lexists(devices / "d::")  # Wine would give d: back to that device
    assert (devices / "d:/.windows-label").read_bytes() == b"DISC1"
    assert not (package.game_dir / "cd/.windows-label").exists()


def test_links_are_reset_at_every_launch(package, tmp_path):
    run(package)
    for link in (package.bottle / "drive_c/MDM", package.bottle / "dosdevices/d:"):
        link.unlink()
        link.symlink_to(tmp_path / "gone")
    (package.bottle / "dosdevices/d::").symlink_to("/dev/null")
    test_links(package)


def test_links_resolve_after_the_game_folder_moved(package, monkeypatch, tmp_path):
    run(package)
    moved = tmp_path / "moved"
    moved.mkdir()
    package.game_dir.rename(moved / "game")
    monkeypatch.setenv("FMVRUN_PACKAGE", str(moved))
    run(package)
    assert (package.bottle / "dosdevices/d:/MOVIE.AVI").read_bytes() == b"movie"
    assert (package.bottle / "drive_c/MDM/MDM.exe").read_bytes() == b"NEW!"
    assert programs(package).count("wine wineboot -i") == 1


def test_a_real_folder_in_place_of_the_link_is_kept(package):
    run(package)
    link = package.bottle / "drive_c/MDM"
    link.unlink()
    save = put(link / "KEEP.SAV", b"save")
    assert main([]) == 3
    assert save.read_bytes() == b"save"


# the working copy

def prepared(package, game=WINE):
    return prepare(game, package.game_dir, package.res, lambda line: None).work


def check_copied(work, source):
    for file in (work / "MDM").rglob("*"):
        assert not file.is_symlink() and file.stat().st_nlink == 1
    (work / "MDM/STATE.INI").write_bytes(b"written by the game")
    assert (source / "STATE.INI").read_bytes() == b"state"
    assert os.path.realpath(work / "cd/MOVIE.AVI") != str(work / "cd/MOVIE.AVI")


def test_the_game_folder_is_copied_and_the_cd_linked(package):
    check_copied(prepared(package), package.game_dir / "MDM")


def test_the_game_folder_from_disc_folders_is_copied(package):
    (package.game_dir / "MDM").rename(package.game_dir / "first disc")
    check_copied(prepared(package, replace(WINE, inputs=[DISCS])), package.game_dir / "first disc")


def test_the_game_folder_is_copied_without_symbolic_links(package, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no links here")
    monkeypatch.setattr(os, "symlink", refuse)
    work = prepared(package)
    assert not os.path.samefile(work / "MDM/STATE.INI", package.game_dir / "MDM/STATE.INI")
    assert os.path.samefile(work / "cd/MOVIE.AVI", package.game_dir / "cd/MOVIE.AVI")


def test_a_game_without_fixes_is_copied_too(package):
    game = replace(WINE, patches=[], writable=[])
    work = prepared(package, game)
    assert work == package.state / "work"
    check_copied(work, package.game_dir / "MDM")


def test_a_rebuild_keeps_only_what_is_writable(package):
    work = prepared(package)
    for name in ("GAME.SAV", "MDM.exe", "STATE.INI", "OTHER.DAT"):
        put(work / "MDM" / name, b"written by the game")
    prepared(package, replace(WINE, manifest_version=2))
    assert {f.name: f.read_bytes() for f in (work / "MDM").iterdir()} == {
        "GAME.SAV": b"written by the game", "MDM.exe": b"NEW!", "MDM.exe.orig": b"OLD!", "STATE.INI": b"state"}


def test_other_families_link(package):
    work = prepared(package, replace(WINE, family="dosbox"))
    assert (work / "MDM/STATE.INI").is_symlink()


# files that are added at every launch

def test_dll_replaces_another_spelling(package):
    put(package.game_dir / "MDM" / "PLAYER.DLL", b"the game's")
    run(package)
    run(package)
    assert [f.read_bytes() for f in (package.state / "work/MDM").iterdir() if f.suffix.lower() == ".dll"] == [b"player"]
    assert (package.game_dir / "MDM/PLAYER.DLL").read_bytes() == b"the game's"


def from_game(package, **changes):
    """WINE, whose input is the contents of a disc."""
    (package.game_dir / "cd" / "MOVIE.AVI").unlink()
    form = InputForm("folder", "the disc's contents", [FileCheck("MDM.exe", 4, sha(b"OLD!")), FileCheck("STATE.INI", 5)],
                     [{"from_game": "", "to": "MDM"}])
    config = {**CONFIG, "cd": None, "cd_label": None}
    use(package, replace(WINE, inputs=[form], family_config=config, **changes))
    (package.game_dir / "MDM").rename(package.game_dir.with_name("disc"))
    shutil.rmtree(package.game_dir)
    package.game_dir.with_name("disc").rename(package.game_dir)


def test_dll_replaces_one_from_the_disc(package):
    put(package.game_dir / "MDM" / "Player.dll", b"old")
    from_game(package)
    run(package)
    assert [f.read_bytes() for f in (package.state / "work/MDM").iterdir() if f.suffix == ".dll"] == [b"player"]
    assert (package.game_dir / "Player.dll").read_bytes() == b"old"


def test_patched_program_is_another_edition(package):
    put(package.game_dir / "MDM" / "MDM.exe", b"NEW!")
    put(package.game_dir / "MDM" / "MDM.exe.orig", b"OLD!")
    from_game(package)
    assert main([]) == 2
    assert "MDM.exe (has other contents)" in package.messages()
    assert not (package.state / "work").exists()


def test_dll_outside_the_working_copy_is_refused(package):
    use(package, configured(dlls={"player.dll": "../player.dll"}))
    assert main([]) == 3
    assert not (package.state / "player.dll").exists()


@pytest.mark.parametrize("system, wanted, expected", [
    ("macos", True, b"patched"), ("macos", False, b"wine\n"), ("linux", True, b"wine\n")])
def test_wow64cpu(package, monkeypatch, system, wanted, expected):
    monkeypatch.setattr(wine, "system", lambda: system)
    monkeypatch.setattr(wine.platform, "machine", lambda: "x86_64")
    use(package, configured(wow64cpu=wanted))
    run(package)
    dll = package.bottle / "drive_c/windows/system32/wow64cpu.dll"
    assert dll.read_bytes() == expected
    dll.write_bytes(b"wine\n")  # Wine copies its own when it updates the prefix
    run(package)
    assert dll.read_bytes() == expected


def ddraw(package, **lines):
    put(package.res / "shims" / "ddraw.dll", b"cnc")
    put(package.res / "fixes" / "ddraw.base.ini", (FAMILY_FILES / "ddraw.base.ini").read_bytes())
    if lines:
        put(package.res / "fixes" / "ddraw.ini",
            ("[ddraw]\n" + "".join(f"{k}={v}\n" for k, v in lines.items())).encode())
    use(package, configured(dlls={"ddraw.dll": "MDM/ddraw.dll"}))
    run(package)
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(package.state / "work/MDM/ddraw.ini")
    return dict(ini["ddraw"])


SHARED = {"windowed": "true", "fullscreen": "false", "border": "true", "resizable": "true", "devmode": "true",
          "maintas": "true", "width": "960", "height": "720", "renderer": "auto"}


def test_ddraw_ini(package):
    assert ddraw(package) == SHARED
    assert (package.state / "work/MDM/ddraw.dll").read_bytes() == b"cnc"
    text = (package.state / "work/MDM/ddraw.ini").read_text()
    assert "\nwindowed=true\n" in text  # no spaces, as in cnc-ddraw's own file


def test_ddraw_ini_with_lines_of_the_game(package):
    assert ddraw(package, width="800", noactivateapp="true") == {**SHARED, "width": "800", "noactivateapp": "true"}


@pytest.mark.parametrize("text", [
    "[ddraw]\nwindowed=false\nfullscreen=true\ndevmode=false\n",
    "[ddraw]\nWindowed=false\nFULLSCREEN = true\nDevMode=false\n",
    "[DDraw]\nwindowed=false\nfullscreen=true\ndevmode=false\n",
    "[MDM]\nwindowed=false\nfullscreen=true\ndevmode=false\n",  # cnc-ddraw prefers the section of the program
    "[DEFAULT]\nwindowed=false\nfullscreen=true\ndevmode=false\n",
    "[ddraw]\nrenderer=auto\n windowed=false\n\tfullscreen=true\n  devmode=false\n",
    " [ddraw]\n renderer=auto\n\n  windowed=false\n  fullscreen=true\n  devmode=false\n",
    "[MDM]\nmaxfps=1\n windowed=false\n fullscreen=true\n devmode=false\n",
])
def test_a_game_cannot_leave_the_window_or_lock_the_mouse(package, text):
    put(package.res / "fixes" / "ddraw.ini", text.encode())
    assert ddraw(package) == SHARED
    lines = (package.state / "work/MDM/ddraw.ini").read_text().lower().split()
    assert sorted(line for line in lines if line.startswith(("windowed", "fullscreen", "devmode"))) == [
        "devmode=true", "fullscreen=false", "windowed=true"]


def test_fullscreen_does_not_stay(package):
    ddraw(package)
    (package.state / "work/MDM/ddraw.ini").write_text("[ddraw]\nfullscreen=true\n")
    assert ddraw(package) == SHARED


def test_no_ddraw_ini_without_cnc_ddraw(package):
    run(package)
    assert not (package.state / "work/MDM/ddraw.ini").exists()


# Rosetta

def rosetta(monkeypatch, system, machine, status):
    calls = []

    def fake(argv, **kwargs):
        calls.append(argv)
        return type("Done", (), {"returncode": status})
    monkeypatch.setattr(wine, "system", lambda: system)
    monkeypatch.setattr(wine.platform, "machine", lambda: machine)
    monkeypatch.setattr(wine.subprocess, "run", fake)
    return calls


def test_without_rosetta(monkeypatch):
    calls = rosetta(monkeypatch, "macos", "arm64", 1)
    with pytest.raises(GameNotStarted, match="softwareupdate --install-rosetta"):
        wine._check_rosetta()
    assert calls == [["arch", "-x86_64", "/usr/bin/true"]]


def test_with_rosetta(monkeypatch):
    calls = rosetta(monkeypatch, "macos", "arm64", 0)
    wine._check_rosetta()
    assert len(calls) == 1


@pytest.mark.parametrize("system, machine", [("macos", "x86_64"), ("linux", "aarch64"), ("linux", "arm64")])
def test_rosetta_is_not_needed(monkeypatch, system, machine):
    calls = rosetta(monkeypatch, system, machine, 1)
    wine._check_rosetta()
    assert calls == []


def test_rosetta_comes_first(package, monkeypatch):
    def refuse():
        raise GameNotStarted("no Rosetta")
    monkeypatch.setattr(wine, "_check_rosetta", refuse)
    assert main([]) == 4
    assert "no Rosetta" in package.messages() and package.calls() == []
    assert not (package.state / "work").exists()  # the game is not copied first
    assert main(["--prepare-only"]) == 0


# templates

def test_wsjrplay_reg():
    text = (FAMILY_FILES / "wsjrplay.reg").read_text(encoding="ascii")
    assert text.startswith("Windows Registry Editor Version 5.00\n")
    key = r"[HKEY_LOCAL_MACHINE\Software\Classes\Wow6432Node\CLSID\{E436EBB3-524F-11CE-9F53-0020AF0BA770}\InprocServer32]"
    assert [line for line in text.splitlines() if line.startswith("[")] == [key]
    assert '@="C:\\\\<dir>\\\\wsjrplay.dll"\n"ThreadingModel"="Both"\n' in text


# the notice

@pytest.fixture
def notices(monkeypatch):
    started = []
    monkeypatch.setattr(dialog, "subprocess", SimpleNamespace(
        Popen=lambda cmd, **kwargs: started.append(cmd), DEVNULL=subprocess.DEVNULL))
    monkeypatch.setattr(dialog.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    dialog.notify_preparing.cache_clear()
    yield started
    dialog.notify_preparing.cache_clear()


def on(monkeypatch, system):
    monkeypatch.setattr(dialog, "system", lambda: system)


def test_one_notice_at_the_first_launch(package, monkeypatch, notices):
    on(monkeypatch, "linux")
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    run(package)
    assert notices == [["notify-send", "Demo Game", dialog.PREPARING]]
    dialog.notify_preparing.cache_clear()
    run(package)
    assert len(notices) == 1


@pytest.mark.parametrize("options", [["--prepare-only"], ["--print-command"]])
def test_no_notice_without_a_launch(package, monkeypatch, notices, options):
    on(monkeypatch, "linux")
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    assert main(options) == 0
    assert notices == []


def test_no_notice_for_a_wrong_edition(package, monkeypatch, notices):
    on(monkeypatch, "linux")
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    monkeypatch.setattr("fmvrun.__main__.alert", lambda title, message: None)
    put(package.game_dir / "MDM" / "MDM.exe", b"BAD!")  # found while the hashes are checked
    assert main([]) == 2
    assert notices == []


def test_notice_while_only_the_prefix_is_made(package, monkeypatch, notices):
    assert main(["--prepare-only"]) == 0
    dialog.notify_preparing.cache_clear()
    notices.clear()
    on(monkeypatch, "linux")
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    run(package)
    assert len(notices) == 1


def test_notice_on_macos_passes_the_text_as_arguments(monkeypatch, notices):
    on(monkeypatch, "macos")
    dialog.notify_preparing('A "quoted" name')
    (cmd,) = notices
    assert cmd[0] == "osascript" and cmd[-2:] == ['A "quoted" name', dialog.PREPARING]
    assert "quoted" not in cmd[2] and "display notification" in cmd[2]


def test_notice_with_zenity(monkeypatch, notices):
    on(monkeypatch, "linux")
    monkeypatch.setattr(dialog.shutil, "which", lambda name: name == "zenity")
    dialog.notify_preparing("Demo")
    assert notices == [["zenity", "--notification", "--text", f"Demo\n{dialog.PREPARING}"]]


def test_no_notice_on_windows(monkeypatch, notices):
    on(monkeypatch, "windows")
    dialog.notify_preparing("Demo")
    assert notices == []


def test_no_notice_without_dialogs(monkeypatch, notices, capsys):
    on(monkeypatch, "linux")
    monkeypatch.setenv("FMVRUN_NO_DIALOG", "1")
    dialog.notify_preparing("Demo")
    assert notices == [] and dialog.PREPARING in capsys.readouterr().err


def test_a_failing_notice_is_ignored(monkeypatch, notices):
    on(monkeypatch, "linux")
    monkeypatch.setattr(dialog, "subprocess", None)
    monkeypatch.setattr("sys.stderr", None)
    dialog.notify_preparing("Demo")
