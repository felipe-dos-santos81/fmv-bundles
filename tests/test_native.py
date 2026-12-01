import configparser
import json
import os
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from conftest import GAME, put, sha

import fmvrun.__main__ as main_module
from fmvrun import paths
from fmvrun.families import native, wine
from fmvrun.game import FileCheck, InputForm
from fmvrun.prepare import Prepared

FAMILY_FILES = Path(__file__).resolve().parent.parent / "families" / "wine"
EXE = b"#!/bin/sh\npwd\nenv\n"
CONFIG = {"dir": "MDM", "exe": "MDM.exe", "overrides": "ddraw,dinput=n,b", "reg": ["gone.reg"],
          "dlls": {"cnc.dll": "MDM/ddraw.dll", "player.dll": "MDM/player.dll"}, "cd": "cd", "cd_label": "DISC1",
          "wait_wineserver": True, "wow64cpu": True}
WINE = replace(GAME, family="wine", state_name="Demo (fmv-bundles)", patches=[], writable=["MDM/*.SAV"], inputs=[
    InputForm("folder", "installed folder", [FileCheck("MDM/MDM.exe", len(EXE), sha(EXE)),
                                             FileCheck("cd/MOVIE.AVI", 5)], [])], family_config=CONFIG)


@pytest.fixture
def package(env, monkeypatch, tmp_path):
    """The package of WINE on Windows. It has no runtime and no registry file."""
    on(monkeypatch, "windows")
    monkeypatch.setenv("FMVRUN_PACKAGE", str(tmp_path))
    monkeypatch.setenv("FMVRUN_RESOURCES", str(env.res))
    monkeypatch.setenv("FMVRUN_NO_DIALOG", "1")
    monkeypatch.setenv("FMVRUN_MESSAGE_FILE", str(tmp_path / "messages"))
    (env.game_dir / "A.EXE").unlink()
    put(env.game_dir / "MDM" / "MDM.exe", EXE).chmod(0o755)
    put(env.game_dir / "cd" / "MOVIE.AVI", b"movie")
    put(env.res / "game.json", json.dumps(asdict(WINE)).encode())
    put(env.res / "shims" / "cnc.dll", b"cnc")
    put(env.res / "shims" / "player.dll", b"player")
    put(env.res / "fixes" / "ddraw.base.ini", (FAMILY_FILES / "ddraw.base.ini").read_bytes())
    put(env.res / "fixes" / "ddraw.ini", b"[ddraw]\nwidth=800\nfullscreen=true\n[MDM]\nwindowed=false\n")
    env.state = paths.state_dir(WINE.state_name)
    return env


def on(monkeypatch, system):
    for module in (paths, main_module):
        monkeypatch.setattr(module, "system", lambda: system)


def test_command(package):
    p = Prepared(WINE, package.state, package.state / "work", package.game_dir, {})
    launch = native.command(p, package.res)
    folder = package.state / "work" / "MDM"
    assert launch.argv == [str(folder / "MDM.exe")] and launch.cwd == folder
    assert launch.env == {} and launch.after == []


@pytest.mark.parametrize("system, program", [
    ("windows", "work/MDM/MDM.exe"), ("linux", "runtime/bin/wine"), ("macos", "runtime/bin/wine")])
def test_only_windows_runs_the_program_itself(package, monkeypatch, capsys, system, program):
    on(monkeypatch, system)
    assert main_module.main(["--print-command"]) == 0
    base = paths.state_dir(WINE.state_name) if system == "windows" else package.res
    assert json.loads(capsys.readouterr().out)[0] == str(base / program)


@pytest.mark.skipif(os.name == "nt", reason="the fake game is a shell script")
def test_launch(package, monkeypatch, tmp_path):
    def refuse(*args):
        raise AssertionError("Wine code on Windows")
    for name in ("command", "_make_bottle", "_set_links", "_run"):
        monkeypatch.setattr(wine, name, refuse)
    for name in [name for name in os.environ if name.startswith("WINE")]:
        monkeypatch.delenv(name)
    assert main_module.main([]) == 0, (tmp_path / "messages").read_text()
    work = package.state / "work"
    folder, *variables = (package.state / "Demo (fmv-bundles).log").read_text().splitlines()
    assert folder == str(work / "MDM") and not [v for v in variables if v.startswith("WINE")]
    assert {p.name for p in package.state.iterdir()} == {"lock", "prepared.json", "work", "Demo (fmv-bundles).log"}
    assert {p.name for p in (work / "MDM").iterdir()} == {"MDM.exe", "ddraw.dll", "ddraw.ini", "player.dll"}
    assert (work / "MDM/ddraw.dll").read_bytes() == b"cnc" and (work / "MDM/player.dll").read_bytes() == b"player"
    assert {p.name for p in (work / "cd").iterdir()} == {"MOVIE.AVI"}
    assert {p.name for p in (package.game_dir / "MDM").iterdir()} == {"MDM.exe"}


@pytest.mark.skipif(os.name == "nt", reason="symbolic links")
def test_a_moved_state_folder_is_accepted(package, tmp_path):  # there is no prefix
    (tmp_path / "other disk").mkdir()
    package.state.parent.mkdir(parents=True, exist_ok=True)
    package.state.symlink_to(tmp_path / "other disk")
    assert main_module.main(["--prepare-only"]) == 0
    assert (tmp_path / "other disk" / "work" / "MDM" / "MDM.exe").read_bytes() == EXE


def test_the_windowed_keys_are_enforced(package):
    put(package.state / "work" / "MDM" / "MDM.exe", EXE)
    put(package.state / "work" / "MDM" / "ddraw.ini", b"[ddraw]\nfullscreen=true\n")
    for step in native.command(Prepared(WINE, package.state, package.state / "work", package.game_dir, {}),
                               package.res).before:
        step()
    ini = configparser.ConfigParser()
    ini.read(package.state / "work" / "MDM" / "ddraw.ini")
    assert {key: ini["ddraw"][key] for key in ("windowed", "fullscreen", "devmode", "width")} == {
        "windowed": "true", "fullscreen": "false", "devmode": "true", "width": "800"}
    assert not ini.has_section("MDM") or not ini.options("MDM")
