import hashlib
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from fmvrun import paths
from fmvrun.game import FileCheck, Game, InputForm


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def sha(data):
    return hashlib.sha256(data).hexdigest()


FAKE_PATCH = '''\
import pathlib, sys
folder = pathlib.Path(sys.argv[1])
assert (folder / "A.EXE.orig").read_bytes() == b"OLD!"
(folder / "A.EXE").write_bytes(b"NEW!")
'''

FOLDER = InputForm("folder", "installed folder", [
    FileCheck("A.EXE", 4, sha(b"OLD!")), FileCheck("DATA/MOVIE.AVI", 5)], [])

GAME = Game(id="demo", name="Demo Game", state_name="Demo-Game", family="dosbox", systems=[], edition="1.0",
            manifest_version=1, inputs=[FOLDER],
            patches=[{"script": "patch.py", "dir": ".", "files": {"A.EXE": sha(b"OLD!")}}],
            writable=["*.SAV"], family_config={})
PLAIN = replace(GAME, patches=[], writable=[])


@dataclass
class Env:
    game_dir: Path
    res: Path
    state: Path

    def script(self, text):
        return put(self.res / "fixes" / "patch.py", text.encode())


@pytest.fixture
def env(monkeypatch, tmp_path):
    """The fake game GAME in game/, its patch in res/fixes and an empty home."""
    for name in ("HOME", "LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    e = Env(tmp_path / "game", tmp_path / "res", paths.state_dir(GAME.state_name))
    put(e.game_dir / "A.EXE", b"OLD!")
    put(e.game_dir / "DATA" / "MOVIE.AVI", b"movie")
    e.script(FAKE_PATCH)
    return e
