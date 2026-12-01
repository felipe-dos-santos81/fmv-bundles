import importlib
import json
import os
import plistlib
import re
import shutil
import sys
import tarfile
import zipfile
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from conftest import FOLDER, GAME, put
from PIL import Image, IcnsImagePlugin

from fmvrun.game import InputForm

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "tools"))
build_package = importlib.import_module("build_package")
list_games = importlib.import_module("list_games")
make_icon = importlib.import_module("make_icon")

SYSTEMS = ["macos", "linux", "windows"]
GOG = InputForm("gog-installer", "the installer", FOLDER.identify, [])
DEMO = replace(GAME, name="Demo: The Game", state_name="Demo Game (fmv-bundles)", systems=SYSTEMS, patches=[])


def listing(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*")}


class Builder:
    def __init__(self, tmp):
        self.tmp, self.out, self.games = tmp, tmp / "out", tmp / "games"
        self.runtimes = {n: self.runtime(n) for n in ("scummvm", "dosbox", "wine", "innoextract", "unshield",
                                                      "cncddraw")}
        self.shims = tmp / "shims"

    def runtime(self, name):
        folder = self.tmp / "runtimes" / name
        program = put(folder / "Contents" / "MacOS" / name, b"program")
        program.chmod(0o755)
        put(folder / f"{name}.dll", name.encode())
        put(folder / "COPYING", b"licence")
        (folder / f"{name}-link").symlink_to(f"Contents/MacOS/{name}")
        return folder

    def launcher(self, system):
        folder = self.tmp / f"launcher-{system}"
        if system == "macos":
            put(folder / "Contents" / "MacOS" / "fmvrun", b"exe").chmod(0o755)
            put(folder / "Contents" / "Info.plist", plistlib.dumps({"CFBundleExecutable": "fmvrun", "LSUIElement": 1}))
            put(folder / "Contents" / "Resources" / "base_library.zip", b"zip")
            put(folder / "Contents" / "Frameworks" / "Python", b"lib")
            (folder / "Contents" / "Frameworks" / "base_library.zip").symlink_to("../Resources/base_library.zip")
        else:
            put(folder / ("fmvrun.exe" if system == "windows" else "fmvrun"), b"exe").chmod(0o755)
            put(folder / "_internal" / "base_library.zip", b"zip")
        return folder

    def game(self, game):
        folder = self.games / game.id
        put(folder / "game.json", json.dumps(asdict(game)).encode())
        put(folder / "README.md", b"# Demo\n\n## Edition\n\nThe first one.\n")
        put(folder / "fixes" / "settings.ini", b"ini")
        put(folder / "fixes" / "font-LICENSE.txt", b"font licence")
        put(folder / "fixes" / "patch.py.orig", b"")
        put(folder / "fixes" / "__pycache__" / "patch.pyc", b"")
        return game

    def build(self, system, game=DEMO, names=(), **options):
        """The package's folder."""
        self.game(game)
        argv = ["--game", game.id, "--system", system, "--launcher", str(self.launcher(system)),
                "--out", str(self.out)]
        for name in names or ["dosbox"]:
            argv += ["--runtime", f"{name}={self.runtimes[name]}"]
        for option, value in options.items():
            argv += [f"--{option}", str(value)]
        build_package.main(argv)
        return self.out / f"Demo Game-{system}"


@pytest.fixture
def builder(monkeypatch, tmp_path):
    b = Builder(tmp_path)
    monkeypatch.setattr(build_package, "GAMES", b.games)
    monkeypatch.setattr(list_games, "GAMES", b.games)
    runtimes = {name: {"linux": {"url": f"https://example.org/{name}.tar.xz"}} for name in b.runtimes}
    monkeypatch.setattr(build_package, "RUNTIMES", put(tmp_path / "runtimes.json", json.dumps(runtimes).encode()))
    return b


def resources(package, system):
    return package / "Demo Game.app" / "Contents" / "Resources" if system == "macos" else package / "res"


@pytest.mark.parametrize("system, program", [
    ("macos", "Demo Game.app/Contents/MacOS/demo"), ("linux", "demo"), ("windows", "Demo Game.exe")])
def test_layout(builder, system, program):
    package = builder.build(system)
    res = resources(package, system)
    assert (package / program).read_bytes() == b"exe" and os.access(package / program, os.X_OK)
    assert listing(package / "game") == {"PUT YOUR GAME HERE.txt"}
    assert (res / "game.json").read_bytes() == (builder.games / "demo" / "game.json").read_bytes()
    assert listing(res / "fixes") == {"settings.ini", "font-LICENSE.txt"}
    assert (res / "runtime" / "Contents" / "MacOS" / "dosbox").stat().st_mode & 0o777 == 0o755
    assert os.readlink(res / "runtime" / "dosbox-link") == "Contents/MacOS/dosbox"
    assert not (res / "tools").exists() and not (res / "shims").exists()
    expected = {"Demo Game.app"} if system == "macos" else {program, "_internal", "res"}
    assert {p.name for p in package.iterdir()} == expected | {"game", "licenses", "README.txt"}


@pytest.mark.parametrize("system", SYSTEMS)
def test_nothing_of_the_repo_tools(builder, system):
    names = {path.rsplit("/", 1)[-1] for path in listing(builder.build(system))}
    assert not names & {p.name for folder in ("tests", "tools") for p in (ROOT / folder).iterdir()}


def test_macos_app(builder):
    package = builder.build("macos")
    contents = package / "Demo Game.app" / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert [p.name for p in (contents / "MacOS").iterdir()] == [info["CFBundleExecutable"]] == ["demo"]
    assert info["CFBundleIdentifier"] == "io.github.fmv-bundles.demo"
    assert info["CFBundleName"] == "Demo Game" and info["NSHighResolutionCapable"] is True
    assert re.fullmatch(r"\d+\.\d+\.\d+", info["CFBundleShortVersionString"])
    assert (contents / "Resources" / info["CFBundleIconFile"]).read_bytes()[:4] == b"icns"
    assert "LSUIElement" not in info
    assert os.readlink(contents / "Frameworks" / "base_library.zip") == "../Resources/base_library.zip"


def test_ids_fit_a_bundle_identifier():
    for game_file in (ROOT / "games").glob("*/game.json"):
        assert re.fullmatch("[A-Za-z0-9.-]+", game_file.parent.name)


def test_macos_signs_last_and_archives(builder, monkeypatch):
    calls = []

    def run(argv, check):
        assert check
        calls.append((argv, listing(builder.out)))

    monkeypatch.setattr(build_package, "on_macos", lambda: True)
    monkeypatch.setattr(build_package.subprocess, "run", run)
    package = builder.build("macos")
    (sign, at_signing), (archive, _) = calls
    app = str(package / "Demo Game.app")
    assert sign == ["codesign", "--force", "--deep", "-s", "-", app]
    assert archive == ["ditto", "-c", "-k", "--keepParent", str(package), str(builder.out / "Demo Game-macos.zip")]
    assert at_signing == listing(builder.out)


def test_elsewhere_the_macos_package_is_not_signed(builder, monkeypatch, capsys):
    monkeypatch.setattr(build_package, "on_macos", lambda: False)
    monkeypatch.setattr(build_package.subprocess, "run", None)
    builder.build("macos")
    assert "not signed" in capsys.readouterr().err
    assert not (builder.out / "Demo Game-macos.zip").exists()


def test_linux_archive(builder):
    builder.build("linux")
    with tarfile.open(builder.out / "Demo Game-linux.tar.xz", "r:xz") as tar:
        members = tar.getmembers()
    by_name = {m.name: m for m in members}
    assert {(m.uid, m.gid, m.uname, m.gname) for m in members} == {(0, 0, "", "")}
    assert by_name["Demo Game-linux/demo"].mode & 0o111
    assert by_name["Demo Game-linux/res/runtime/dosbox-link"].issym()
    assert set(by_name) == {"Demo Game-linux"} | {f"Demo Game-linux/{p}" for p in listing(builder.out / "Demo Game-linux")}
    assert [m.name.split("/") for m in members] == sorted(m.name.split("/") for m in members)


def test_windows_archive(builder):
    game = replace(DEMO, state_name="Démo (fmv-bundles)")
    builder.game(game)
    builder.build("windows", game)
    with zipfile.ZipFile(builder.out / "Démo-windows.zip") as archive:
        names = archive.namelist()
        assert archive.testzip() is None
    assert "Démo-windows/Démo.exe" in names and "Démo-windows/game/PUT YOUR GAME HERE.txt" in names
    assert names == sorted(names)


def test_rebuild_replaces(builder):
    package = builder.build("linux")
    put(package / "game" / "old.txt", b"")
    assert listing(builder.build("linux") / "game") == {"PUT YOUR GAME HERE.txt"}


def test_system_not_listed_builds_nothing(builder):
    for systems in ([], ["macos", "windows"]):
        builder.build("linux", replace(DEMO, systems=systems))
    assert not builder.out.exists()


@pytest.mark.parametrize("family, changes, names, where", [
    ("scummvm", {}, ["scummvm"], "runtime/scummvm.dll"),
    ("wine", {}, ["wine"], "runtime/wine.dll"),
    ("dosbox", {"inputs": [FOLDER, GOG]}, ["dosbox", "innoextract"], "tools/innoextract.dll"),
    ("dosbox", {"inputs": [replace(FOLDER, assemble=[{"unshield": "a.cab", "to": "."}])]}, ["dosbox", "unshield"],
     "tools/unshield.dll"),
    ("wine", {"family_config": {"overrides": "ddraw=n,b"}}, ["wine", "cncddraw"], "shims/cncddraw.dll"),
    ("wine", {"family_config": {"cncddraw": {}}}, ["wine", "cncddraw"], "shims/cncddraw.dll"),
])
def test_needed_runtimes(builder, family, changes, names, where):
    game = replace(DEMO, family=family, **changes)
    package = builder.build("linux", game, builder.runtimes)  # more than it needs
    assert (package / "res" / where).is_file()
    kept = {p.name for p in (package / "res").rglob("*.dll")}
    assert kept == {f"{name}.dll" for name in names}
    for missing in names:
        with pytest.raises(SystemExit, match=missing):
            builder.build("linux", game, [n for n in builder.runtimes if n != missing])


def test_runtime_folder_must_exist(builder):
    shutil.rmtree(builder.runtimes["dosbox"])
    with pytest.raises(SystemExit, match="dosbox"):
        builder.build("linux")


def test_bad_runtime_argument(builder):
    with pytest.raises(SystemExit):
        builder.build("linux", runtime="dosbox")


def test_shims(builder):
    put(builder.shims / "demo" / "player.dll", b"player")
    put(builder.shims / "demo" / "player.map", b"")
    put(builder.shims / "other" / "other.dll", b"")
    game = replace(DEMO, family="wine", family_config={"dlls": {"player.dll": "D/player.dll"}})
    package = builder.build("linux", game, ["wine"], shims=builder.shims)
    assert listing(package / "res" / "shims") == {"player.dll"}
    assert "mingw-w64-runtime.txt" in listing(package / "licenses")
    with pytest.raises(SystemExit, match="player.dll"):
        builder.build("linux", game, ["wine"])


def test_pl_mpeg_licence_goes_with_the_players(builder):
    put(builder.shims / "demo" / "wsjrplay.dll", b"")
    package = builder.build("linux", replace(DEMO, family="wine"), ["wine"], shims=builder.shims)
    assert "pl_mpeg.txt" in listing(package / "licenses")


@pytest.mark.parametrize("system", SYSTEMS)
def test_licences(builder, system):
    licenses = builder.build(system) / "licenses"
    names = listing(licenses)
    assert names >= {"fmv-bundles.txt", "font-LICENSE.txt", "python.txt", "pillow.txt", "pyinstaller.txt",
                     "dosbox.txt", "SOURCES.txt"}
    assert ("gcc-runtime.txt" in names) == (system == "linux")
    assert "wine.txt" not in names and "mingw-w64-runtime.txt" not in names
    assert (licenses / "fmv-bundles.txt").read_bytes() == (ROOT / "LICENSE").read_bytes()
    sources = (licenses / "SOURCES.txt").read_text(encoding="utf-8")
    assert ("https://example.org/dosbox.tar.xz" in sources) == (system == "linux")
    assert build_package.SOURCES["dosbox"][0] in sources
    assert "wine" not in sources


def test_a_runtime_without_licence_is_refused(builder, monkeypatch):
    monkeypatch.setattr(build_package, "LICENSES", put(builder.tmp / "texts" / "x.txt", b"").parent)
    for name in ("python", "pillow", "pyinstaller", "gcc-runtime"):
        put(builder.tmp / "texts" / f"{name}.txt", b"")
    builder.build("linux")  # its own COPYING is enough
    (builder.runtimes["dosbox"] / "COPYING").unlink()
    with pytest.raises(SystemExit, match="licence"):
        builder.build("linux")


def test_every_runtime_has_a_source():
    assert set(build_package.SOURCES) == {"scummvm", "dosbox", "wine", "innoextract", "unshield", "cncddraw"}


def test_sources_are_of_the_pinned_versions():
    if not build_package.RUNTIMES.exists():
        pytest.skip("no runtimes.json")
    pinned = json.loads(build_package.RUNTIMES.read_text(encoding="utf-8"))
    for name in set(pinned) & set(build_package.SOURCES):
        urls = " ".join(entry["url"] for entry in pinned[name].values())
        for source in build_package.SOURCES[name]:
            version = re.search(r"\d+(\.\d+)+", source).group()
            assert version in urls, f"{name}: {source}"


@pytest.mark.parametrize("system, said", [
    ("macos", "xattr -dr com.apple.quarantine"), ("linux", "glibc 2.35"), ("windows", "SmartScreen")])
def test_readme(builder, system, said):
    text = (builder.build(system) / "README.txt").read_text(encoding="utf-8")
    assert said in text and "The first one." in text
    assert (system == "macos") == ("xattr" in text)


def test_rosetta_is_named_for_wine_games(builder):
    package = builder.build("macos", replace(DEMO, family="wine"), ["wine"])
    assert "softwareupdate --install-rosetta" in (package / "README.txt").read_text(encoding="utf-8")


def test_put_your_game_here(builder):
    text = (builder.build("linux") / "game" / "PUT YOUR GAME HERE.txt").read_text(encoding="utf-8")
    assert DEMO.name in text and DEMO.edition in text and FOLDER.label in text


def games_for(capsys, *argv):
    list_games.main(list(argv))
    out = capsys.readouterr().out
    assert out == json.dumps(json.loads(out), separators=(",", ":")) + "\n"
    return json.loads(out)


def test_list_games(builder, capsys):
    builder.game(replace(DEMO, id="b", systems=["macos", "windows"]))
    builder.game(replace(DEMO, id="a", systems=["macos"]))
    builder.game(replace(DEMO, id="c", systems=[]))
    assert games_for(capsys, "--system", "macos") == ["a", "b"]
    assert games_for(capsys, "--system", "windows", "--game", "all") == ["b"]
    assert games_for(capsys, "--system", "windows", "--game", "a") == []
    assert games_for(capsys, "--system", "macos", "--game", "a") == ["a"]
    with pytest.raises(SystemExit):
        list_games.main(["--system", "macos", "--game", "typo"])


@pytest.mark.parametrize("name", ["Ripper", "Who Shot Johnny Rock?", "Mad Dog II: The Lost Gold", "Phantasmagoria"])
def test_icon_lines_fit(name):
    font, lines = make_icon.fit(name)
    assert " ".join(lines) == name
    assert all(font.getlength(line) <= make_icon.WIDTH for line in lines)
    assert len(lines) * make_icon.line_height(font) <= make_icon.WIDTH
    assert font.size >= 120  # of 1024: still readable at 64 pixels


def test_icon_files(tmp_path):
    for suffix in ("icns", "ico", "png"):
        make_icon.main(["The 7th Guest", str(tmp_path / f"i.{suffix}")])
    with Image.open(tmp_path / "i.png") as png:
        assert png.size == (1024, 1024) and len(png.convert("RGB").getcolors(1 << 20)) > 2
    with Image.open(tmp_path / "i.ico") as ico:
        assert {(16, 16), (32, 32), (256, 256)} <= ico.ico.sizes()
    with (tmp_path / "i.icns").open("rb") as f:
        assert {(128, 128, 1), (512, 512, 2)} <= set(IcnsImagePlugin.IcnsFile(f).itersizes())
