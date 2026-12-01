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
        self.shims, self.families, self.licenses = tmp / "shims", tmp / "families", tmp / "licenses"
        put(self.families / "wine" / "ddraw.base.ini", b"[ddraw]\n")
        put(self.families / "wine" / "player.reg", b'@="C:\\\\<dir>\\\\player.dll"\r\n')
        put(self.families / "wine" / "wow64cpu" / "LICENSE", b"lgpl")
        shutil.copytree(ROOT / "licenses", self.licenses)
        for system in ("macos", "linux"):  # so that these tests do not depend on the real ones
            put(self.licenses / f"wine-{system}.txt", system.encode())
        self.commands = []

    def run(self, argv, check):
        assert check
        self.commands.append((argv, listing(self.out)))

    def runtime(self, name):
        """Holds the program for every system."""
        folder = self.tmp / "runtimes" / name
        programs = [f"Contents/MacOS/{name}", name, f"{name}.exe", f"bin/{name}"]
        for program in programs + ["bin/wineserver"] * (name == "wine"):
            put(folder / program, b"program").chmod(0o755)
        put(folder / f"{name}.dll", name.encode())
        (folder / f"{name}-link").symlink_to(f"Contents/MacOS/{name}")
        return folder

    def launcher(self, system):
        folder = self.tmp / f"launcher-{system}"
        shutil.rmtree(folder, ignore_errors=True)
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
        return self.out / f"{game.id}-{system}"


@pytest.fixture
def builder(monkeypatch, tmp_path):
    b = Builder(tmp_path)
    monkeypatch.setattr(build_package, "GAMES", b.games)
    monkeypatch.setattr(build_package, "FAMILIES", b.families)
    monkeypatch.setattr(list_games, "GAMES", b.games)
    monkeypatch.setattr(build_package, "on_macos", lambda: True)
    monkeypatch.setattr(build_package.subprocess, "run", b.run)
    runtimes = {name: {"linux": {"url": f"https://example.org/{name}.tar.xz"}} for name in b.runtimes}
    monkeypatch.setattr(build_package, "RUNTIMES", put(tmp_path / "runtimes.json", json.dumps(runtimes).encode()))
    return b


@pytest.fixture
def wine(builder, monkeypatch):
    """A game with both kinds of DLL; its package has every licence text."""
    monkeypatch.setattr(build_package, "LICENSES", builder.licenses)
    return replace(DEMO, family="wine", family_config={"dir": "D"})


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


def test_ids_fit_a_bundle_identifier_and_a_file_name():
    for game_file in (ROOT / "games").glob("*/game.json"):
        assert re.fullmatch("[A-Za-z0-9.-]+", game_file.parent.name)


def test_macos_signs_last_and_archives(builder):
    package = builder.build("macos")
    (sign, at_signing), (archive, _) = builder.commands
    app = str(package / "Demo Game.app")
    assert sign == ["codesign", "--force", "--deep", "-s", "-", app]
    assert archive == ["ditto", "-c", "-k", "--keepParent", str(package), str(builder.out / "demo-macos.zip")]
    assert at_signing == listing(builder.out)


def test_macos_packages_are_made_on_macos(builder, monkeypatch):
    monkeypatch.setattr(build_package, "on_macos", lambda: False)
    with pytest.raises(SystemExit, match="macOS"):
        builder.build("macos")
    assert not builder.out.exists()


def test_linux_archive(builder):
    builder.build("linux")
    with tarfile.open(builder.out / "demo-linux.tar.xz", "r:xz") as tar:
        members = tar.getmembers()
    by_name = {m.name: m for m in members}
    assert {(m.uid, m.gid, m.uname, m.gname) for m in members} == {(0, 0, "", "")}
    assert by_name["demo-linux/demo"].mode & 0o111
    assert by_name["demo-linux/res/runtime/dosbox-link"].issym()
    files = listing(builder.out / "demo-linux")
    assert set(by_name) == {"demo-linux"} | {f"demo-linux/{path}" for path in files}
    assert [m.name.split("/") for m in members] == sorted(m.name.split("/") for m in members)


def test_windows_archive(builder):
    game = replace(DEMO, state_name="Démo (fmv-bundles)")
    builder.game(game)
    builder.build("windows", game)
    with zipfile.ZipFile(builder.out / "demo-windows.zip") as archive:
        names = archive.namelist()
        assert archive.testzip() is None
    assert "demo-windows/Démo.exe" in names and "demo-windows/game/PUT YOUR GAME HERE.txt" in names
    assert names == sorted(names)


def test_rebuild_replaces(builder):
    package = builder.build("linux")
    put(package / "game" / "old.txt", b"")
    assert listing(builder.build("linux") / "game") == {"PUT YOUR GAME HERE.txt"}


def test_system_not_listed_builds_nothing(builder):
    for systems in ([], ["macos", "windows"]):
        builder.build("linux", replace(DEMO, systems=systems))
    assert not builder.out.exists()


UNSHIELD = replace(FOLDER, assemble=[{"unshield": "a.cab", "to": "."}])
OVERRIDE = {"dir": "D", "overrides": "ddraw=n,b"}


@pytest.mark.parametrize("system, family, changes, names", [
    ("linux", "scummvm", {}, {"scummvm": "runtime"}),
    ("windows", "scummvm", {}, {"scummvm": "runtime"}),
    ("linux", "wine", {}, {"wine": "runtime"}),
    ("macos", "wine", {}, {"wine": "runtime"}),
    ("windows", "wine", {}, {}),
    ("linux", "dosbox", {"inputs": [FOLDER, GOG]}, {"dosbox": "runtime", "innoextract": "tools"}),
    ("windows", "dosbox", {"inputs": [FOLDER, GOG]}, {"dosbox": "runtime", "innoextract": "tools"}),
    ("linux", "dosbox", {"inputs": [UNSHIELD]}, {"dosbox": "runtime", "unshield": "tools"}),
    ("linux", "wine", {"family_config": OVERRIDE}, {"wine": "runtime", "cncddraw": "shims"}),
    ("windows", "wine", {"family_config": OVERRIDE}, {"cncddraw": "shims"}),
    ("linux", "wine", {"family_config": {"dir": "D", "dlls": {"cncddraw.dll": "D/DDRAW.dll"}}},
     {"wine": "runtime", "cncddraw": "shims"}),
])
def test_needed_runtimes(builder, wine, system, family, changes, names):
    game = replace(wine, family=family, **changes)
    package = builder.build(system, game, builder.runtimes)  # more than it needs
    res = resources(package, system)
    assert {p.relative_to(res).as_posix() for p in res.rglob("*.dll")} == {f"{d}/{n}.dll" for n, d in names.items()}
    for missing in names:
        with pytest.raises(SystemExit, match=missing):
            builder.build(system, game, [n for n in builder.runtimes if n != missing])


@pytest.mark.parametrize("system, family, program", [
    ("macos", "dosbox", "runtimes/dosbox/Contents/MacOS/dosbox"),
    ("linux", "dosbox", "runtimes/dosbox/dosbox"),
    ("windows", "dosbox", "runtimes/dosbox/dosbox.exe"),
    ("macos", "wine", "runtimes/wine/bin/wine"),
    ("linux", "wine", "runtimes/wine/bin/wine"),
    ("macos", "wine", "runtimes/wine/bin/wineserver"),
    ("linux", "wine", "runtimes/wine/bin/wineserver"),
    ("linux", "dosbox", "runtimes/innoextract/innoextract"),
    ("windows", "dosbox", "runtimes/innoextract/innoextract.exe"),
    ("macos", "dosbox", "runtimes/innoextract/innoextract"),
])
def test_a_program_that_fmvrun_starts_must_be_there(builder, wine, system, family, program):
    game = replace(wine, family=family, inputs=[FOLDER, GOG])
    names = [family, "innoextract"]
    builder.build(system, game, names)
    if system != "windows":
        (builder.tmp / program).chmod(0o644)  # GitHub's artifacts lose the mode
        with pytest.raises(SystemExit, match=Path(program).name):
            builder.build(system, game, names)
    (builder.tmp / program).unlink()
    with pytest.raises(SystemExit, match=Path(program).name):
        builder.build(system, game, names)


def test_runtime_folder_must_exist(builder):
    shutil.rmtree(builder.runtimes["dosbox"])
    with pytest.raises(SystemExit, match="dosbox"):
        builder.build("linux")


def test_bad_runtime_argument(builder):
    with pytest.raises(SystemExit):
        builder.build("linux", runtime="dosbox")


def test_shims(builder, wine):
    put(builder.shims / "demo" / "player.dll", b"player")
    put(builder.shims / "demo" / "player.map", b"")
    put(builder.shims / "other" / "other.dll", b"")
    game = replace(wine, family_config={"dir": "D", "dlls": {"player.dll": "D/player.dll"}})
    package = builder.build("linux", game, ["wine"], shims=builder.shims)
    assert listing(package / "res" / "shims") == {"player.dll"}
    assert "mingw-w64-runtime.txt" in listing(package / "licenses")
    with pytest.raises(SystemExit, match="player.dll"):
        builder.build("linux", game, ["wine"])


def test_a_wine_game_on_windows(builder, wine):
    for name in ("dinput.dll", "wsjrplay.dll"):
        put(builder.shims / "demo" / name, name.encode())
    put(builder.shims / "wow64cpu" / "wow64cpu.dll", b"ours")
    game = replace(wine, family_config={"dir": "D", "reg": ["player.reg", "own.reg"], "wow64cpu": True, "dlls": {
        "dinput.dll": "D/dinput.dll", "wsjrplay.dll": "D/wsjrplay.dll", "cncddraw.dll": "D/ddraw.dll"}})
    builder.game(game)
    put(builder.games / "demo" / "fixes" / "own.reg", b"")
    put(builder.games / "demo" / "fixes" / "More.REG", b"")
    (builder.families / "wine" / "player.reg").unlink()  # not needed there
    package = builder.build("windows", game, ["cncddraw"], shims=builder.shims)
    res = package / "res"
    assert {p.name for p in (res / "shims").glob("*.dll")} == {"dinput.dll", "wsjrplay.dll", "cncddraw.dll"}
    assert not (res / "runtime").exists()
    # a player who opens one would redirect other programs to a DLL that is not there
    assert listing(res / "fixes") == {"settings.ini", "font-LICENSE.txt", "ddraw.base.ini"}
    assert listing(package / "licenses") >= {"cncddraw.txt", "mingw-w64-runtime.txt", "pl_mpeg.txt"}
    assert (builder.out / "demo-windows.zip").is_file()


def test_pl_mpeg_licence_goes_with_the_players(builder, wine):
    put(builder.shims / "demo" / "wsjrplay.dll", b"")
    package = builder.build("linux", wine, ["wine"], shims=builder.shims)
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


def test_a_runtime_without_licence_text_is_refused(builder, monkeypatch):
    monkeypatch.setitem(build_package.FOLDERS, "newtool", "tools")
    monkeypatch.setattr(build_package, "needed_runtimes", lambda game, system: ["newtool"])
    builder.runtimes["newtool"] = builder.runtime("newtool")
    with pytest.raises(SystemExit, match="licence text.*newtool"):
        builder.build("linux", names=["newtool"])


@pytest.mark.parametrize("system", ["macos", "linux"])
def test_wine_needs_the_texts_of_its_libraries(builder, wine, system):
    licenses = builder.build(system, wine, ["wine"]) / "licenses"
    assert (licenses / f"wine-{system}.txt").read_text() == system
    assert listing(licenses) >= {"wine.txt", "SOURCES.txt"}
    (builder.licenses / f"wine-{system}.txt").unlink()
    with pytest.raises(SystemExit, match=f"licence text.*wine-{system}"):
        builder.build(system, wine, ["wine"])


@pytest.mark.parametrize("system, recipe, unused", [
    ("macos", "https://github.com/Gcenx/macports-wine/tree/", ["share/wine/mono", "share/wine/gecko"]),
    ("linux", "https://github.com/Kron4ek/Wine-Builds/", ["include"])])
def test_sources_of_wine(builder, wine, system, recipe, unused):
    for path in unused:
        put(builder.runtimes["wine"] / path / "a", b"")
    sources = (builder.build(system, wine, ["wine"]) / "licenses" / "SOURCES.txt").read_text(encoding="utf-8")
    assert "https://dl.winehq.org/wine/source/11.x/wine-11.16.tar.xz" in sources
    assert "https://github.com/wine-staging/wine-staging/archive/refs/tags/v11.16.tar.gz" in sources
    assert recipe in sources and f"wine-{system}.txt" in sources
    assert f"  left out by fmv-bundles: {', '.join(unused)}\n" in sources


def test_every_library_of_wine_has_a_notice(builder, wine):
    put(builder.licenses / "wine-linux.txt", b"lib/libz.1.dylib | zlib\n")
    lib = builder.runtimes["wine"] / "lib"
    put(lib / "libz.1.dylib", b"")
    (lib / "libz.dylib").symlink_to("libz.1.dylib")
    put(lib / "wine" / "x86_64-unix" / "ntdll.so", b"")
    builder.build("linux", wine, ["wine"])
    for path in ("lib/more/libnew.so.1.2", "lib/more/libnew.dylib", "bin/libnew.dylib", "share/new.so",
                 "lib/wine/x86_64-unix/libnew.so", "lib/wine/x86_64-unix/libnew.so.1",
                 "lib/wine/x86_64-unix/new.dylib"):
        library = put(lib.parent / path, b"")
        with pytest.raises(SystemExit, match=f"wine-linux.txt.*{path}$"):
            builder.build("linux", wine, ["wine"])
        library.unlink()


@pytest.mark.parametrize("system", ["macos", "linux"])
def test_the_texts_of_wine_are_for_the_pinned_archive(system):
    pinned = json.loads((ROOT / "runtimes.json").read_text(encoding="utf-8"))["wine"][system]["sha256"]
    assert pinned in (ROOT / "licenses" / f"wine-{system}.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("system", ["macos", "linux"])
def test_the_notices_that_wine_files_name_are_there(system):
    text = (ROOT / "licenses" / f"wine-{system}.txt").read_text(encoding="utf-8")
    sections = re.findall(r"^={78}\n(.+)\nSource: .+\n={78}\n\n(?=[^=])", text, re.M)
    [files] = re.findall(r"^FILES AND THEIR NOTICES.*\n-+\n((?:.+\n)+)", text, re.M)
    named = [name for line in files.splitlines() for name in line.split(" | ")[1].split("; ")]
    assert sorted(set(named)) == sorted(sections)


def test_no_wine_texts_on_windows(builder, wine):
    assert not [n for n in listing(builder.build("windows", wine) / "licenses") if n.startswith("wine")]


def test_innoextract_licence_names_its_libraries():
    """The Linux program has them built in, and its folder in the archive has no texts."""
    text = (ROOT / "licenses" / "innoextract.txt").read_text(encoding="utf-8")
    for word in ("Daniel Scharrer", "Boost Software License", "Julian R Seward", "Jean-loup Gailly", "liblzma"):
        assert word in text


def test_ddraw_base_goes_with_cncddraw(builder, wine):
    game = replace(wine, family_config=OVERRIDE)
    res = builder.build("linux", game, ["wine", "cncddraw"]) / "res"
    assert (res / "fixes" / "ddraw.base.ini").read_bytes() == b"[ddraw]\n"
    assert not (builder.build("linux", wine, ["wine"]) / "res" / "fixes" / "ddraw.base.ini").exists()


def test_only_the_dll_of_cncddraw(builder, wine):
    put(builder.runtimes["cncddraw"] / "cnc-ddraw config.exe", b"")
    put(builder.runtimes["cncddraw"] / "Shaders" / "xbr" / "xbr.glsl", b"")
    game = replace(wine, family_config=OVERRIDE)
    assert listing(builder.build("linux", game, ["wine", "cncddraw"]) / "res" / "shims") == {"cncddraw.dll"}


@pytest.mark.parametrize("system", ["macos", "linux"])
def test_no_mono_gecko_and_include(builder, wine, system):
    share = builder.runtimes["wine"] / "share" / "wine"
    for path in ("mono/wine-mono-1/a.dll", "gecko/wine-gecko-1-x86/b.dll", "fonts/arial.ttf"):
        put(share / path, b"")
    put(builder.runtimes["wine"] / "include" / "wine" / "windows" / "windows.h", b"")
    runtime = resources(builder.build(system, wine, ["wine"]), system) / "runtime"
    assert listing(runtime / "share" / "wine") == {"fonts", "fonts/arial.ttf"}
    assert not (runtime / "include").exists()
    assert (share / "mono" / "wine-mono-1" / "a.dll").is_file()


@pytest.mark.parametrize("system", SYSTEMS)
def test_a_wine_game_needs_its_folder(builder, wine, system):
    put(builder.families / "wine" / "player.reg", b"<dir>")
    with pytest.raises(SystemExit, match="demo.*dir"):
        builder.build(system, replace(wine, family_config={"reg": ["player.reg"]}), ["wine"])


def test_registry_fragments(builder, wine):
    game = replace(wine, family_config={"dir": "MDM", "reg": ["player.reg", "own.reg"]})
    builder.game(game)
    put(builder.games / "demo" / "fixes" / "own.reg", b"own <dir>")
    fixes = builder.build("linux", game, ["wine"]) / "res" / "fixes"
    assert (fixes / "player.reg").read_bytes() == b'@="C:\\\\MDM\\\\player.dll"\r\n'
    assert (fixes / "own.reg").read_bytes() == b"own <dir>"
    put(builder.games / "demo" / "fixes" / "player.reg", b"the game's")
    assert (builder.build("linux", game, ["wine"]) / "res" / "fixes" / "player.reg").read_bytes() == b"the game's"
    with pytest.raises(SystemExit, match="gone.reg"):
        builder.build("linux", replace(game, family_config={"dir": "MDM", "reg": ["gone.reg"]}), ["wine"])


def test_wow64cpu_on_macos(builder, wine):
    game = replace(wine, family_config={"dir": "D", "wow64cpu": True})
    lib = put(builder.runtimes["wine"] / "lib/wine/x86_64-windows/wow64cpu.dll", b"wine's")
    with pytest.raises(SystemExit, match="wow64cpu.dll"):
        builder.build("macos", game, ["wine"], shims=builder.shims)
    with pytest.raises(SystemExit, match="wow64cpu.dll"):
        builder.build("macos", game, ["wine"])
    put(builder.shims / "wow64cpu" / "wow64cpu.dll", b"ours")
    put(builder.families / "wine" / "wow64cpu" / "cpu.c", b"source")
    builder.commands.clear()
    package = builder.build("macos", game, ["wine"], shims=builder.shims)
    res = resources(package, "macos")
    folder = res / "runtime" / "lib" / "wine" / "x86_64-windows"
    assert (folder / "wow64cpu.dll").read_bytes() == b"ours"
    assert (folder / "wow64cpu.dll.orig").read_bytes() == b"wine's"
    assert (res / "shims" / "wow64cpu.dll").read_bytes() == b"ours"
    assert listing(package / "licenses" / "wow64cpu") == {"LICENSE", "cpu.c"}
    sources = (package / "licenses" / "SOURCES.txt").read_text(encoding="utf-8")
    assert "folder wow64cpu" in sources.split("wow64cpu.dll", 1)[1]
    assert builder.commands[0][1] == listing(builder.out)  # before signing
    assert lib.read_bytes() == b"wine's"
    lib.unlink()
    with pytest.raises(SystemExit, match="wow64cpu.dll"):
        builder.build("macos", game, ["wine"], shims=builder.shims)


@pytest.mark.parametrize("system, on", [("linux", True), ("windows", True), ("macos", False)])
def test_no_wow64cpu_elsewhere(builder, wine, system, on):
    put(builder.runtimes["wine"] / "lib/wine/x86_64-windows/wow64cpu.dll", b"wine's")
    put(builder.shims / "wow64cpu" / "wow64cpu.dll", b"ours")
    game = replace(wine, family_config={"dir": "D", "wow64cpu": on})
    package = builder.build(system, game, ["wine"], shims=builder.shims)
    assert not [p for p in package.rglob("*") if p.is_file() and p.read_bytes() in (b"ours", b"lgpl")]


def test_unknown_game(builder, capsys):
    with pytest.raises(SystemExit) as e:
        build_package.main(["--game", "nope", "--system", "linux", "--launcher", "x", "--out", "y"])
    assert e.value.code == 2 and "nope" in capsys.readouterr().err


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
    assert said in text and "To update" in text and "The first one." in text
    assert (system == "macos") == ("xattr" in text)


def test_rosetta_is_named_for_wine_games(builder, wine):
    package = builder.build("macos", wine, ["wine"])
    text = (package / "README.txt").read_text(encoding="utf-8")
    assert "softwareupdate --install-rosetta" in text
    assert "Wine is an Intel program" in text and "Apple Silicon" in text


@pytest.mark.parametrize("system, family", [("linux", "wine"), ("macos", "dosbox")])
def test_rosetta_is_not_named_elsewhere(builder, wine, system, family):
    package = builder.build(system, replace(wine, family=family), [family])
    assert "osetta" not in (package / "README.txt").read_text(encoding="utf-8")


def test_libraries_are_named_for_wine_games_on_linux(builder, wine):
    text = (builder.build("linux", wine, ["wine"]) / "README.txt").read_text(encoding="utf-8")
    for name in ("libfreetype.so.6", "libX11.so.6", "libwayland-client.so.0", "libpulse.so.0", "libasound.so.2"):
        assert name in text
    assert "log" in text and "SDL2" not in text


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
