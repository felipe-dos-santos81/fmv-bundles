import importlib
import json
import sys
import tarfile
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from conftest import FOLDER, GAME, put

from fmvrun.game import InputForm

sys.path.append(str(Path(__file__).resolve().parent.parent / "tools"))
list_games = importlib.import_module("list_games")
smoke_test = importlib.import_module("smoke_test")


@pytest.fixture
def cells(monkeypatch, tmp_path, capsys):
    """Adds a game and returns its cells, by system."""
    monkeypatch.setattr(list_games, "GAMES", tmp_path)

    def add(**changes):
        game = replace(GAME, systems=["macos", "linux", "windows"], **changes)
        put(tmp_path / game.id / "game.json", json.dumps(asdict(game)).encode())
        list_games.main([])
        out = capsys.readouterr().out
        assert out.count("\n") == 1 and " " not in out.replace("Demo Game", "")
        return {cell["system"]: cell for cell in json.loads(out) if cell["game"] == game.id}

    return add


def built(cells):
    return {system: cell["built"] for system, cell in cells.items()}


def test_cells_of_a_game(cells):
    assert cells(family="scummvm", state_name="Demo Game (fmv-bundles)") == {
        "macos": {"os": "macos-latest", "system": "macos", "game": "demo", "name": "Demo Game",
                  "runtimes": ["scummvm"], "built": []},
        "linux": {"os": "ubuntu-22.04", "system": "linux", "game": "demo", "name": "Demo Game",
                  "runtimes": ["scummvm"], "built": ["scummvm-linux"]},
        "windows": {"os": "windows-latest", "system": "windows", "game": "demo", "name": "Demo Game",
                    "runtimes": ["scummvm"], "built": []}}


def test_cells_of_a_game_with_an_installer(cells):
    installer = InputForm("gog-installer", "the installer", FOLDER.identify, [])
    got = cells(inputs=[FOLDER, installer])
    assert built(got) == {"macos": ["innoextract-macos"], "linux": [], "windows": []}
    assert got["macos"]["runtimes"] == ["dosbox", "innoextract"]


def test_cells_of_wine_games(cells):
    wine = {"family": "wine"}
    assert built(cells(id="a", family_config={"dir": "D", "dlls": {"ddraw.dll": "D/ddraw.dll"}}, **wine)) == {
        "macos": [], "linux": [], "windows": []}
    assert built(cells(id="b", family_config={"dir": "D", "dlls": {"player.dll": "D/player.dll"}}, **wine)) == {
        "macos": ["shims"], "linux": ["shims"], "windows": ["shims"]}
    assert built(cells(id="c", family_config={"dir": "D", "wow64cpu": True}, **wine)) == {
        "macos": ["wow64cpu"], "linux": [], "windows": []}


def test_cells_of_the_chosen_game_only(cells, capsys):
    cells(id="a")
    cells(id="b")
    list_games.main(["--game", "b"])
    assert {cell["game"] for cell in json.loads(capsys.readouterr().out)} == {"b"}


def test_no_cells(monkeypatch, tmp_path, capsys):
    """The workflow compares this with []."""
    monkeypatch.setattr(list_games, "GAMES", tmp_path)
    list_games.main([])
    assert capsys.readouterr().out == "[]\n"


LAUNCHER = """#!/bin/sh
[ "$1" = --self-test ] && exit 0
echo "Edition that works: 1.0" >> "$FMVRUN_MESSAGE_FILE"
exit 2
"""


def smoke(tmp_path, launcher=LAUNCHER, dosbox="#!/bin/sh\n"):
    package = tmp_path / "package" / "Demo-Game-linux"
    put(package / "demo", launcher.encode()).chmod(0o755)
    put(package / "res" / "runtime" / "dosbox", dosbox.encode()).chmod(0o755)
    with tarfile.open(tmp_path / "Demo-Game-linux.tar.xz", "w:xz") as tar:
        tar.add(package, package.name)
    smoke_test.smoke(replace(GAME, id="demo"), "linux", tmp_path)


def test_smoke(tmp_path, capfd):
    smoke(tmp_path, dosbox='#!/bin/sh\necho "dosbox $1"\n')
    assert "dosbox --version" in capfd.readouterr().out


@pytest.mark.parametrize("launcher, message", [
    ("#!/bin/sh\nexit 0\n", "exit code 0, not 2"),
    ("#!/bin/sh\nexit 2\n", "does not name the edition"),
    (LAUNCHER.replace("exit 0", "exit 1"), "--self-test: exit code 1, not 0"),
    (LAUNCHER.replace("exit 2", 'touch "${0%/*}/new"; exit 2'), "changed: .*new"),
    (LAUNCHER.replace("exit 2", 'chmod 700 "$0"; exit 2'), "changed: .*demo"),
])
def test_smoke_refuses(tmp_path, launcher, message):
    with pytest.raises(SystemExit, match=message):
        smoke(tmp_path, launcher)


def test_smoke_starts_the_runtime(tmp_path):
    with pytest.raises(SystemExit, match="dosbox.*exit code 1, not 0"):
        smoke(tmp_path, dosbox="#!/bin/sh\nexit 1\n")
