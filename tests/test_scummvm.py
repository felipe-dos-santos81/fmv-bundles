import configparser
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import PLAIN, put

from fmvrun import paths
from fmvrun.families import scummvm
from fmvrun.game import load_game
from fmvrun.prepare import Prepared

GAMES = Path(__file__).resolve().parent.parent / "games"
IDS = ["phantasmagoria", "phantasmagoria2", "t7g", "11h", "gk2"]
DEMO = replace(PLAIN, family="scummvm", family_config={"target": "demo"})


def prepared(tmp_path, game=DEMO):
    state, work = tmp_path / "my state", tmp_path / "my game"
    return Prepared(game, state, work, work, {})


def test_command_in_paths_with_spaces(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "system", lambda: "linux")
    p, res = prepared(tmp_path), tmp_path / "my res"
    launch = scummvm.command(p, res)
    assert launch.argv == [
        str(res / "runtime" / "scummvm"), f"--config={p.state / 'scummvm.ini'}", f"--savepath={p.state / 'saves'}",
        "--no-fullscreen", "-p", str(p.work), "demo"]
    assert (launch.env, launch.cwd, launch.after) == ({}, p.state, [])
    assert not p.state.exists()


@pytest.mark.parametrize("system, program", [
    ("macos", "runtime/Contents/MacOS/scummvm"), ("linux", "runtime/scummvm"), ("windows", "runtime/scummvm.exe")])
def test_runtime_program(monkeypatch, tmp_path, system, program):
    monkeypatch.setattr(paths, "system", lambda: system)
    assert paths.runtime_program(tmp_path, "scummvm") == tmp_path / program


def test_settings_are_created_once(tmp_path):
    p, res = prepared(tmp_path), tmp_path / "res"
    put(res / "fixes" / "scummvm.ini", b"template")
    for step in scummvm.command(p, res).before:
        step()
    assert (p.state / "scummvm.ini").read_bytes() == b"template"
    assert sorted(f.name for f in p.state.iterdir()) == ["saves", "scummvm.ini"]
    (p.state / "scummvm.ini").write_bytes(b"the player's")
    for step in scummvm.command(p, res).before:
        step()
    assert (p.state / "scummvm.ini").read_bytes() == b"the player's"


@pytest.mark.parametrize("game_id", IDS)
def test_game(tmp_path, game_id):
    game = load_game(GAMES / game_id / "game.json")
    assert (game.id, game.family, game.systems) == (game_id, "scummvm", ["macos", "linux", "windows"])
    launch = scummvm.command(prepared(tmp_path, game), tmp_path)
    assert "--no-fullscreen" in launch.argv and launch.argv[-1] == game_id  # the ids are ScummVM's targets
    assert (GAMES / game_id / "README.md").is_file()
    for patch in game.patches:
        assert (GAMES / game_id / "fixes" / patch["script"]).is_file()


def test_all_templates_are_known():
    assert {f.parent.parent.name for f in GAMES.glob("*/fixes/scummvm.ini")} == set(IDS)


@pytest.mark.parametrize("game_id", IDS)
def test_template(game_id):
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(GAMES / game_id / "fixes" / "scummvm.ini", encoding="utf-8")
    assert ini["scummvm"]["fullscreen"] == "false"
    assert game_id in ini
    machine_state = {"path", "savepath", "versioninfo"}
    assert not any(machine_state & set(ini[section]) for section in ini.sections())
