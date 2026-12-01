from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from fmvrun.game import load_game

FILES = sorted((Path(__file__).resolve().parent.parent / "games").glob("*/game.json"))
GAMES = {f.parent.name: load_game(f) for f in FILES}

# Another build or a folder that was played would be refused because of these.
NOT_GAME_DATA = ["goggame*", "gog.ico", "*.hashdb", "*.log", "*.sav", "*readme*", "*manual*", "*eula*",
                 "customer_support*"]
# What ScummVM does not read, or the original program writes. Subtitles are .txt files in folders.
NOT_READ_BY_SCUMMVM = [
    "*.exe", "*.dll", "*.bat", "*.zip", "*.ico", "*.bmp", "*.pdf", "*.htm", "*.wri", "*.hlp", "*.err", "install.*",
    "miditest.mid", "*.dig", "*.mdi", "*.lst", "*.raw", "disk.1", "tbyte11h",
    "*.cfg", "*.ini", "*.dat", "tempmidi.xmi", "t7g.0*"]
NAMED_BY_SCUMMVM = {"adl.drv", "mt32.drv"}


def unwanted(path, family):
    folder, _, name = path.lower().rpartition("/")
    patterns = NOT_GAME_DATA + (NOT_READ_BY_SCUMMVM if family == "scummvm" else [])
    return (any(fnmatchcase(name, p) for p in patterns)
            or family == "scummvm" and (name.endswith(".drv") and name not in NAMED_BY_SCUMMVM
                                        or name.endswith(".txt") and not folder))


@pytest.mark.parametrize("game", GAMES.values(), ids=GAMES)
def test_identify_holds_only_game_data(game):
    assert [c.path for form in game.inputs for c in form.identify if unwanted(c.path, game.family)] == []


@pytest.mark.parametrize("path", ["GOGGAME-1.info", "gog.ico", "README", "Readme.txt", "RESOURCE.CFG", "groovie2.ini",
                                  "tmpscrn.dat", "t7g.009", "Manual.pdf", "VESA.DRV", "SIERRA.EXE"])
def test_unwanted(path):
    assert unwanted(path, "scummvm")


@pytest.mark.parametrize("path", ["VERSION", "ADL.DRV", "RESMAP.000", "RESSCI.PAT", "En_sub/AT-at2_.txt", "ICONS.PH",
                                  "FAT.AD", "SCRATCH1.ROL", "0.SCR", "MOVIES/1.VMD"])
def test_wanted(path):
    assert not unwanted(path, "scummvm")


def test_state_names():
    names = [game.state_name for game in GAMES.values()]
    assert names and all(name.endswith(" (fmv-bundles)") for name in names)  # never a hand-made bundle's folder
    assert len({name.lower() for name in names}) == len(names)
    assert not set("".join(names)) & set('<>:"/\\|?*')  # not allowed on Windows


# Digital Leisure's discs have them, but the programs do not name them, and they can differ between discs.
LEFTOVERS = ["GunShot.bmp", "beep1.wav", "beep2.wav", "beep3.wav", "bitmap3.bmp", "bulletcasemask.bmp",
             "bullettipmask.bmp"]
PREVIEWS = [f"Trailers/{name}intro.mpg" for name in ("DL2", "DL", "DW", "MD", "SA", "bh", "fd", "ot")]
NOT_NEEDED = {
    "crimepatrol": [*LEFTOVERS, *PREVIEWS, "Trailers/WSJRintro.mpg"],
    "johnnyrock": [*LEFTOVERS, *PREVIEWS, "Trailers/CPintro.mpg", "Trailers/MD2intro.mpg", "Trailers/SPintro.mpg",
                   "Ammo/ammosell.mpg", *(f"Clue/clue{n}.mpg" for n in range(1, 13)), "Map/map1x.mpg",
                   *(f"MENUS/{name}Selection.mpg" for name in ("Delta", "Rookie", "Swat", "Under")),
                   "Pool/poolballstable.mpg", "Warehouse/warehouseend.mpeg"],
    "maddog": [*LEFTOVERS, "MENUS/Bullet.tif", "MSVCRTD.DLL", "Saloon/girlkeys.mpg"],
    "maddog2": LEFTOVERS,
}
# The programs play these at the start, not only in Previews.
INTROS = {"crimepatrol": "Trailers/CPintro.mpg", "johnnyrock": "Trailers/WSJRintro.mpg",
          "maddog": "MDMIntro.mpg", "maddog2": "Trailer/trailer.mpg"}


@pytest.mark.parametrize("game_id", NOT_NEEDED)
def test_identify_has_only_what_the_program_needs(game_id):
    [form] = GAMES[game_id].inputs
    listed = {check.path for check in form.identify}
    assert not listed & set(NOT_NEEDED[game_id])
    assert INTROS[game_id] in listed


@pytest.mark.parametrize("game_id", ["johnnyrock", "maddog", "maddog2"])
def test_registry_file_is_the_template(game_id):
    def lines(text):
        return [line for line in text.splitlines() if not line.startswith(";")]

    template = (FILES[0].parent.parent.parent / "families/wine/wsjrplay.reg").read_text(encoding="ascii")
    own = (FILES[0].parent.parent / game_id / "fixes/wsjrplay.reg").read_text(encoding="ascii")
    assert lines(own) == lines(template.replace("<dir>", GAMES[game_id].family_config["dir"]))
    assert "<dir>" not in own


@pytest.mark.parametrize("game_id", GAMES)
def test_readme_has_sections_and_untested_status(game_id):
    text = (FILES[0].parent.parent / game_id / "README.md").read_text(encoding="utf-8")
    assert text.startswith("# ")  # build_package puts "How to start" after this title line
    assert "\n## Your files\n" in text and "\n## Known limits\n" in text
    systems = GAMES[game_id].systems
    none = "no package" if systems else "not released"
    cells = " | ".join("untested" if name in systems else none for name in ("macos", "linux", "windows"))
    assert f"| macOS | Linux | Windows |\n|---|---|---|\n| {cells} |" in text


@pytest.mark.parametrize("game_id", [game.id for game in GAMES.values() if game.family == "wine"])
def test_wine_games_wait_for_wine(game_id):  # else a winedevice.exe can stay behind
    assert GAMES[game_id].family_config.get("wait_wineserver")
