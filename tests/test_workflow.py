import importlib
import json
import re
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from conftest import FOLDER, GAME, put

from fmvrun.game import InputForm

sys.path.append(str(Path(__file__).resolve().parent.parent / "tools"))
list_games = importlib.import_module("list_games")
smoke_test = importlib.import_module("smoke_test")


ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")


def job(name):
    return re.search(rf"^  {name}:\n((?:    .*\n|\n|  #.*\n)*)", WORKFLOW, re.M).group(1)


def test_jobs_run_only_if_a_cell_needs_them():
    needs = re.search(r"needs: \[matrix, (.*)\]", job("package")).group(1).split(", ")
    words = {name: name for name in needs} | {"dosbox-conf": "dosbox"}
    for name in needs:
        assert f"if: contains(needs.matrix.outputs.cells, '\"{words[name]}\"')\n" in job(name)


def test_only_dosbox_games_need_the_dosbox_job(cells):
    assert '"dosbox"' not in json.dumps(cells(id="a", family="scummvm"))
    assert '"dosbox"' in json.dumps(cells(id="b", family="dosbox"))


def test_cache_of_scummvm():
    """It must not outlive the image, the packages or the commands that it was built with."""
    text = job("scummvm-linux")
    [key] = re.findall("key: (.*)", text)
    assert "steps.source.outputs.sha256" in key and "env.IMAGE" in key
    assert "hashFiles('tools/*_scummvm_linux.sh', '.github/workflows/build.yml')" in key
    assert "IMAGE: ubuntu:22.04\n" in text and text.count('"$IMAGE" bash') == 2


def test_the_release_build_is_pinned():
    lines = (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines()
    assert all(re.fullmatch(r"[a-z-]+==[0-9.]+", line) for line in lines if not line.startswith("#"))
    assert {line.split("==")[0] for line in lines} >= {"pillow", "pyinstaller", "pyinstaller-hooks-contrib", "setuptools"}
    assert "\nenv:\n" in WORKFLOW
    for name in ("PIP_CONSTRAINT", "PIP_BUILD_CONSTRAINT"):
        assert f"\n  {name}: constraints.txt" in WORKFLOW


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


def smoke(tmp_path, launcher=LAUNCHER, runtime="#!/bin/sh\n", family="dosbox"):
    package = tmp_path / "package" / "demo-linux"
    put(package / "demo", launcher.encode()).chmod(0o755)
    put(package / "res" / "runtime" / family, runtime.encode()).chmod(0o755)
    with tarfile.open(tmp_path / "demo-linux.tar.xz", "w:xz") as tar:
        tar.add(package, package.name)
    smoke_test.smoke(replace(GAME, id="demo", family=family), "linux", tmp_path)


def test_smoke(tmp_path, capfd):
    smoke(tmp_path, runtime='#!/bin/sh\necho "dosbox $1"\n')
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
        smoke(tmp_path, runtime="#!/bin/sh\nexit 1\n")


@pytest.fixture
def no_sdl_variables(monkeypatch):
    for name in ("SDL_VIDEODRIVER", "SDL_AUDIODRIVER"):
        monkeypatch.delenv(name, raising=False)


HEADLESS = """#!/bin/sh
# As ScummVM: it starts SDL's video before it reads --version, and the runner has no display.
[ "$SDL_VIDEODRIVER $SDL_AUDIODRIVER" = "dummy dummy" ] || exit 1
echo "scummvm $1"
"""


def test_smoke_on_a_linux_without_display(tmp_path, monkeypatch, capfd, no_sdl_variables):
    check = put(tmp_path / "check.sh", b'#!/bin/sh\n[ -x "$1/scummvm" ] && echo "checked ${1##*/}"\n')
    check.chmod(0o755)
    monkeypatch.setattr(smoke_test, "CHECK_SCUMMVM", check)
    smoke(tmp_path, runtime=HEADLESS, family="scummvm")
    out = capfd.readouterr().out
    assert "scummvm --version" in out and "checked runtime" in out
    check.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(SystemExit, match="check.sh.*exit code 1, not 0"):
        smoke(tmp_path, runtime=HEADLESS, family="scummvm")


@pytest.mark.parametrize("system, launcher, runtime, expected", [
    ("macos", "Demo-Game.app/Contents/MacOS/demo", "Demo-Game.app/Contents/Resources/runtime/Contents/MacOS/scummvm",
     ["ditto", "demo", "demo --self-test", "codesign Demo-Game.app", "codesign scummvm", "scummvm --version"]),
    ("windows", "Demo-Game.exe", "res/runtime/scummvm.exe", ["Demo-Game.exe", "Demo-Game.exe --self-test"]),
])
def test_smoke_of_scummvm_elsewhere(tmp_path, monkeypatch, no_sdl_variables, system, launcher, runtime, expected):
    with zipfile.ZipFile(tmp_path / f"demo-{system}.zip", "w") as z:
        for name in (launcher, runtime):
            z.writestr(f"demo-{system}/{name}", "program")
    ran = []

    def run(argv, env=None, **options):
        first, *rest = map(str, argv)
        if first == "ditto":
            assert rest[:2] == ["-x", "-k"]
            with zipfile.ZipFile(rest[2]) as z:
                z.extractall(rest[3])
            ran.append("ditto")
        else:
            assert "SDL_VIDEODRIVER" not in env and "SDL_AUDIODRIVER" not in env
            ran.append(" ".join([Path(first).name, *(Path(a).name for a in rest if first != "codesign" or a[0] != "-")]))
        if first.endswith(launcher) and not rest:
            put(Path(env["FMVRUN_MESSAGE_FILE"]), b"Edition that works: 1.0")
            return subprocess.CompletedProcess(argv, 2)
        return subprocess.CompletedProcess(argv, 0)
    monkeypatch.setattr(smoke_test.subprocess, "run", run)
    monkeypatch.setattr(smoke_test, "CHECK_SCUMMVM", "not here")
    smoke_test.smoke(replace(GAME, id="demo", family="scummvm"), system, tmp_path)
    assert ran == expected
