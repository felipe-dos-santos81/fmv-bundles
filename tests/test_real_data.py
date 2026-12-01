import hashlib
import json
import os
import runpy
import shutil
import struct
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from fmvrun.families import dosbox
from fmvrun.game import load_game
from fmvrun.images import Disc
from fmvrun.prepare import prepare as prepare_game
from fmvrun.prepare import run_patch

ROOT = Path(__file__).resolve().parent.parent
BUNDLES = Path(os.environ.get("FMV_BUNDLES", "/mnt/sandisk/gog/fmv"))
DATA = {
    "phantasmagoria": "Phantasmagoria.app/Contents/Resources/game",
    "phantasmagoria2": "Phantasmagoria2.app/Contents/Resources/game",
    "t7g": "The 7th Guest.app/Contents/Resources/game",
    "11h": "The 11th Hour.app/Contents/Resources/game/11th Hour.app/Contents/Resources/drive_c/Program Files/"
           "The 11th Hour",
    "gk2": "Gabriel-Knight2.app/Contents/Resources/game",
}

pytestmark = pytest.mark.skipif(not BUNDLES.is_dir(), reason="no game data here")
scan = runpy.run_path(str(ROOT / "tools" / "make_manifest.py"))["scan"]


def pristine_view(folder, view):
    """Links to the files of folder, in which X.orig appears as X."""
    for rel, file in scan(folder):
        (view / rel).parent.mkdir(parents=True, exist_ok=True)
        (view / rel).symlink_to(file)


def listing(folder):
    return {p.relative_to(folder): (p.lstat().st_size, p.lstat().st_mtime_ns) for p in folder.rglob("*")}


def prepare(game_id, tmp_path):
    """The result of fmvrun --prepare-only --print-command, and the state folder."""
    package, home, res = tmp_path / "package", tmp_path / "home", ROOT / "games" / game_id
    pristine_view(BUNDLES / DATA[game_id], package / "game")
    before = listing(package), listing(res), listing(BUNDLES / DATA[game_id])
    done = subprocess.run(
        [sys.executable, "-m", "fmvrun", "--prepare-only", "--print-command"], cwd=ROOT, capture_output=True,
        text=True, env={**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home), "LOCALAPPDATA": str(home),
                        "FMVRUN_PACKAGE": str(package), "FMVRUN_RESOURCES": str(res), "FMVRUN_NO_DIALOG": "1"})
    assert done.returncode == 0, done.stderr
    assert (listing(package), listing(res), listing(BUNDLES / DATA[game_id])) == before
    name = json.loads((res / "game.json").read_text(encoding="utf-8"))["state_name"]
    [state] = home.rglob(name)
    return json.loads(done.stdout), state


@pytest.mark.parametrize("game_id", DATA)
def test_prepares(game_id, tmp_path):
    argv, state = prepare(game_id, tmp_path)
    work = state / "work" if game_id == "t7g" else tmp_path / "package" / "game"
    assert argv[1:] == [f"--config={state / 'scummvm.ini'}", f"--savepath={state / 'saves'}", "--no-fullscreen",
                        "-p", str(work), game_id]


def test_t7g_menu(tmp_path):
    _, state = prepare("t7g", tmp_path)
    work = state / "work"
    rl = (work / "INTRO.RL").read_bytes()
    entry = next(e for e in (rl[i:i + 20] for i in range(0, len(rl), 20))
                 if e[:12].rstrip(b"\0").lower() == b"sphinx.vdx")
    start, size = struct.unpack("<II", entry[12:])
    old = (BUNDLES / DATA["t7g"] / "INTRO.GJD.orig").read_bytes()
    new = (work / "INTRO.GJD").read_bytes()
    assert len(new) == len(old)
    assert new[:start] == old[:start] and new[start + size:] == old[start + size:]
    assert new[start:start + size] != old[start:start + size]


def test_ripper_discs(tmp_path):
    """Disc 4 has an entry whose two copies of the extent disagree."""
    folder = BUNDLES / "Ripper.app" / "Contents" / "Resources" / "cd"
    if not folder.is_dir():
        pytest.skip("no Ripper discs here")
    labels = []
    for number in range(1, 7):
        disc = Disc(folder / f"RIPPER{number}.cue")
        files = dict(disc.files())
        labels.append(disc.label)
        assert files
        if number == 1:
            name, size = max(files.items(), key=lambda f: f[1])
            disc.extract(name, tmp_path)
            assert size and (tmp_path / name).stat().st_size == size
        disc.close()
    assert labels == [f"RIPPER{number}" for number in range(1, 7)]


RIPPER = BUNDLES / "Ripper.app" / "Contents" / "Resources"
FROM_PATCHES = {"INSTALL.EXE", "INSTALLV.BAT", "PATCH.TXT", "README.TXT", "RIPPER.EXE", "RIPPERV.BAT", "SETUP.EXE",
                "SETUPV.BAT"}


def hashes(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def test_ripper_from_the_discs(tmp_path, monkeypatch):
    """Without the patch files that 1.05 needs, which are not in game.json yet."""
    if not RIPPER.is_dir():
        pytest.skip("no Ripper here")
    for name in ("HOME", "LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    game_dir, res = tmp_path / "my gáme", ROOT / "games" / "ripper"
    game_dir.mkdir()
    for file in (RIPPER / "cd").iterdir():
        (game_dir / file.name).symlink_to(file)
    game = replace(load_game(res / "game.json"), patches=[])
    p = prepare_game(game, game_dir, res, print)
    launch = dosbox.command(p, res)
    for step in launch.before:
        step()
    bundle, made = hashes(RIPPER / "c"), hashes(p.work / "c")
    assert made.items() <= bundle.items()
    assert set(bundle) - set(made) == {f"RIPPER/{name}" for name in FROM_PATCHES | {"RIPPER.EXE.orig"}}
    for number in range(1, 7):
        assert (p.state / f"RIPPER{number}.cue").read_text(encoding="utf-8").splitlines() == [
            f'FILE "{game_dir}/RIPPER{number}.bin" BINARY', "  TRACK 01 MODE1/2352", "    INDEX 01 00:00:00"]


def test_ripper_mouse_patch(tmp_path):
    if not RIPPER.is_dir():
        pytest.skip("no Ripper here")
    fixes = ROOT / "games" / "ripper"
    assert (fixes / "fixes" / "patch_mouse.py").read_bytes() == (RIPPER / "patch" / "patch_mouse.py").read_bytes()
    [patch] = load_game(fixes / "game.json").patches
    shutil.copyfile(RIPPER / "c" / "RIPPER" / "RIPPER.EXE.orig", tmp_path / "RIPPER.EXE")
    run_patch(fixes / "fixes" / patch["script"], tmp_path, patch["files"])
    bundle = hashes(RIPPER / "c" / "RIPPER")
    assert hashes(tmp_path) == {name: bundle[name] for name in ("RIPPER.EXE", "RIPPER.EXE.orig")}
