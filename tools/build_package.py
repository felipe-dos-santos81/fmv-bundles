"""Put a game's package together from the frozen launcher, its runtimes, its DLLs and games/<id>."""
import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import make_icon
from fmvrun.game import SYSTEMS, load_game
from fmvrun.paths import runtime_program

ROOT = Path(__file__).resolve().parent.parent
GAMES, FAMILIES = ROOT / "games", ROOT / "families"
LICENSES, RUNTIMES = ROOT / "licenses", ROOT / "runtimes.json"

# Where the source of each runtime is; the GPL and the LGPL ask for it.
SOURCES = {
    "scummvm": ["https://downloads.scummvm.org/frs/scummvm/2026.4.0/scummvm-2026.4.0.tar.xz"],
    "dosbox": ["https://github.com/dosbox-staging/dosbox-staging/archive/refs/tags/v0.83.1.tar.gz"],
    "wine": ["https://dl.winehq.org/wine/source/11.x/wine-11.16.tar.xz",
             "https://github.com/wine-staging/wine-staging/archive/refs/tags/v11.16.tar.gz"],
    "innoextract": ["https://github.com/dscharrer/innoextract/releases/download/1.9/innoextract-1.9.tar.gz"],
    "unshield": ["https://github.com/twogood/unshield/archive/refs/tags/1.6.2.tar.gz"],
    "cncddraw": ["https://github.com/FunkyFr3sh/cnc-ddraw/archive/refs/tags/v7.1.0.0.tar.gz"],
}
WINE_RECIPES = {  # of who built it
    "macos": "https://github.com/Gcenx/macports-wine/tree/2850cf52657df9e66da354582006838e796e3d39/emulators/wine-devel"
             " (with the one patch that it adds)",
    "linux": "https://github.com/Kron4ek/Wine-Builds/blob/11.16/build_wine.sh",
}
# fmvrun always switches off mscoree and mshtml, the only ones that read mono and gecko; compilers read include
WINE_UNUSED = ["share/wine/mono", "share/wine/gecko", "include"]
FOLDERS = {"scummvm": "runtime", "dosbox": "runtime", "wine": "runtime",
           "innoextract": "tools", "unshield": "tools", "cncddraw": "shims"}

START = {
    "macos": """\
1. Keep {name}.app beside the folder "game".
2. macOS blocks this app, because it is not notarized. Allow it in Terminal, with the path of this folder:

   xattr -dr com.apple.quarantine "<this folder>"

3. Put your copy of the game into the folder "game"; see "Your files" below.
4. Open {name}.app.

Needs a Mac with Apple Silicon.{more}
""",
    "linux": """\
1. Put your copy of the game into the folder "game"; see "Your files" below.
2. Start ./{id}

Needs an x86_64 system with glibc 2.35 or newer.{more}
""",
    "windows": """\
1. Put your copy of the game into the folder "game"; see "Your files" below.
2. Start {name}.exe. SmartScreen warns about it, because the program is not signed: choose "More info", then
   "Run anyway".
{more}""",
}
UPDATE = """
To update, put your game into the new package's folder "game", or keep the old package. While the new folder is empty,
the game in the old one is still used if the new package has the same fixes; if not, it asks for the game again.
"""
MORE = {
    ("macos", "wine"): " Wine is an Intel program, so this game also needs Rosetta there. To install it,\n"
                       "run this in Terminal:\n\n"
                       "   softwareupdate --install-rosetta",
    ("linux", "scummvm"): " Also needs SDL2 (Ubuntu and Debian: libsdl2-2.0-0).",
    ("linux", "wine"): """ Wine also needs these 64-bit libraries of the system. Most
desktops have them:

- Fonts: libfreetype.so.6 and libfontconfig.so.1.
- Window, X11: libX11.so.6 and libXext.so.6, and for all functions libXcomposite.so.1, libXcursor.so.1, libXfixes.so.3,
  libXi.so.6, libXinerama.so.1, libXrandr.so.2, libXrender.so.1, libXxf86vm.so.1 and libxkbregistry.so.0.
- Window, Wayland without X11: libwayland-client.so.0, libwayland-egl.so.1, libxkbcommon.so.0 and libxkbregistry.so.0.
- Graphics: libEGL.so.1, libGL.so.1 and libvulkan.so.1.
- Sound: libpulse.so.0 or libasound.so.2.
- Wine's core: libgcc_s.so.1.

The log of the last launch says that FreeType is missing, or EGL, OpenGL or Vulkan if they are used. Without the X11 and
the Wayland libraries it says that no driver could be loaded. It does not name the other libraries, nor those for sound.""",
}


def on_macos():
    return sys.platform == "darwin"


def short_name(game):
    """Allowed as a file name on every system, unlike the full name."""
    return game.state_name.removesuffix(" (fmv-bundles)")


def uses_cncddraw(game):
    config = game.family_config
    targets = [Path(path).name.lower() for path in config.get("dlls", {}).values()]
    return "ddraw.dll" in targets or "ddraw" in config.get("overrides", "")


def needed_runtimes(game, system):
    needed = [] if (game.family, system) == ("wine", "windows") else [game.family]
    if any(form.form == "gog-installer" for form in game.inputs):
        needed.append("innoextract")
    if any("unshield" in step for form in game.inputs for step in form.assemble):
        needed.append("unshield")
    if uses_cncddraw(game):
        needed.append("cncddraw")
    return needed


def copy_tree(src, dst):
    shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)


def copy_launcher(game, system, launcher, package):
    """Returns the folder for the resources."""
    if system == "macos":
        contents = package / f"{short_name(game)}.app" / "Contents"
        copy_tree(launcher, contents.parent)
        [program] = (contents / "MacOS").iterdir()
        program.rename(program.with_name(game.id))
        res = contents / "Resources"
        make_icon.draw(short_name(game)).save(res / "icon.icns")
        version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleDevelopmentRegion": "en",
            "CFBundleExecutable": game.id,
            "CFBundleIconFile": "icon.icns",
            "CFBundleIdentifier": f"io.github.fmv-bundles.{game.id}",
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleName": short_name(game),
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "NSHighResolutionCapable": True,
        }))
        return res
    copy_tree(launcher, package)
    if system == "windows":
        (package / "fmvrun.exe").rename(package / f"{short_name(game)}.exe")
    else:
        (package / "fmvrun").rename(package / game.id)
    return package / "res"


def check_programs(runtimes, system, res):
    """Stop if a program is not where fmvrun starts it."""
    programs = []
    for name in runtimes:
        if FOLDERS[name] == "tools":
            programs.append((name, res / "tools" / (f"{name}.exe" if system == "windows" else name)))
        elif name == "wine":
            programs += [(name, res / "runtime" / "bin" / program) for program in ("wine", "wineserver")]
        elif FOLDERS[name] == "runtime":
            programs.append((name, runtime_program(res, name, system)))
    for name, program in programs:
        if not program.is_file() or system != "windows" and not os.access(program, os.X_OK):
            sys.exit(f"--runtime {name}: no program, or it is not executable: {program.relative_to(res)}")


def copy_shared_fixes(game, system, res):
    """Add the Wine family's files that the game names and does not have itself."""
    names = [*(game.family_config.get("reg", []) if system != "windows" else []),
             *(["ddraw.base.ini"] if uses_cncddraw(game) else [])]
    for name in names:
        if (res / "fixes" / name).is_file():
            continue
        if not (FAMILIES / "wine" / name).is_file():
            sys.exit(f"{game.id} needs {name}, which neither its fixes nor families/wine has")
        data = (FAMILIES / "wine" / name).read_bytes()
        (res / "fixes" / name).write_bytes(data.replace(b"<dir>", game.family_config["dir"].encode()))


def replace_wow64cpu(shims, res):
    built = shims / "wow64cpu" / "wow64cpu.dll" if shims else None
    wine = res / "runtime" / "lib" / "wine" / "x86_64-windows" / "wow64cpu.dll"
    for file in (built, wine):
        if file is None or not file.is_file():
            sys.exit(f"wow64cpu.dll is missing: {file or '--shims is not given'}")
    wine.rename(wine.with_name("wow64cpu.dll.orig"))
    (res / "shims").mkdir(exist_ok=True)
    for target in (wine, res / "shims" / "wow64cpu.dll"):
        shutil.copy(built, target)


def copy_shims(game, shims, res):
    built = sorted((shims / game.id).glob("*.dll")) if shims else []
    for dll in built:
        (res / "shims").mkdir(exist_ok=True)
        shutil.copy(dll, res / "shims")
    for name in game.family_config.get("dlls", {}):
        if not (res / "shims" / name).is_file():
            sys.exit(f"{game.id} needs {name}, which neither --shims nor a runtime has")
    return [dll.name for dll in built]


def write_licenses(game, system, runtimes, built, wow64cpu, folder):
    folder.mkdir()
    shutil.copy(ROOT / "LICENSE", folder / "fmv-bundles.txt")
    for text in (GAMES / game.id / "fixes").rglob("*LICENSE*"):
        shutil.copy(text, folder)
    names = ["python", "pillow", "pyinstaller", *runtimes]
    if system == "linux":
        names.append("gcc-runtime")
    if "wine" in runtimes:
        names.append(f"wine-{system}")  # of the files in that build
    if built:
        names.append("mingw-w64-runtime")
    if {"wsjrplay.dll", "dinput8.dll"} & set(built):
        names.append("pl_mpeg")
    for name in names:
        if not (LICENSES / f"{name}.txt").is_file():
            sys.exit(f"no licence text: licenses/{name}.txt")
        shutil.copy(LICENSES / f"{name}.txt", folder)
    pinned = json.loads(RUNTIMES.read_text(encoding="utf-8")) if runtimes else {}
    lines = ["The programs in this package that fmv-bundles did not write, and their source code."]
    for name in runtimes:
        url = pinned.get(name, {}).get(system, {}).get("url", "built by fmv-bundles from the source")
        lines += ["", f"{name} ({FOLDERS[name]})", f"  taken from: {url}",
                  *(f"  source: {source}" for source in SOURCES[name])]
        if name == "wine":
            lines += [f"  build recipe: {WINE_RECIPES[system]}",
                      f"  the files in it, their licences and their sources: wine-{system}.txt"]
            unused = [path for path in WINE_UNUSED if (runtimes[name] / path).is_dir()]
            if unused:
                lines.append(f"  left out by fmv-bundles: {', '.join(unused)}")
    if wow64cpu:
        shutil.copytree(FAMILIES / "wine" / "wow64cpu", folder / "wow64cpu")
        lines += ["", "wow64cpu.dll (Wine's, changed by fmv-bundles; wow64cpu.dll.orig is the unchanged one)",
                  "  source: the folder wow64cpu here, built with the Wine source above"]
    lines += ["", "Licence texts are here and, for some programs, in their own folders."]
    (folder / "SOURCES.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_wine_notices(system, runtime):
    """Stop if a library that is not Wine's own has no line in its licence file."""
    notices = (LICENSES / f"wine-{system}.txt").read_text(encoding="utf-8").splitlines()
    covered = {line.partition(" | ")[0] for line in notices}
    for path in sorted(runtime.rglob("*")):
        rel = path.relative_to(runtime).as_posix()
        library = path.suffix == ".dylib" or ".so" in path.suffixes
        wines = re.fullmatch(r"lib/wine/[^/]+-unix/(?!lib)[^/.]+\.so", rel)
        if library and not wines and path.is_file() and not path.is_symlink() and rel not in covered:
            sys.exit(f"licenses/wine-{system}.txt does not name {rel}")


def write_texts(game, system, package):
    name = short_name(game)
    (package / "game").mkdir()
    (package / "game" / "PUT YOUR GAME HERE.txt").write_text(
        f"Put your own copy of {game.name} into this folder.\n\nEdition that works: {game.edition}\n\nAccepted:\n"
        + "".join(f"- {form.label}\n" for form in game.inputs), encoding="utf-8")
    title, _, rest = (GAMES / game.id / "README.md").read_text(encoding="utf-8").partition("\n")
    start = START[system].format(id=game.id, name=name, more=MORE.get((system, game.family), ""))
    (package / "README.txt").write_text(f"{title}\n\n## How to start\n\n{start}{UPDATE}{rest}", encoding="utf-8")


def sign(app):
    """Apple Silicon runs no unsigned code."""
    subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(app)], check=True)


def ditto(package, archive):
    """Unlike zip, it keeps links and permissions."""
    subprocess.run(["ditto", "-c", "-k", "--keepParent", str(package), str(archive)], check=True)


def make_tar(package, archive):
    def without_user(member):
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        return member

    with tarfile.open(archive, "w:xz") as tar:
        tar.add(package, package.name, filter=without_user)


def make_zip(package, archive):
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(package.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(package.parent))


def build(game, system, runtimes, shims, launcher, out):
    if system == "macos" and not on_macos():
        sys.exit("a macOS package can only be made on macOS, which signs and archives it")
    if game.family == "wine" and not game.family_config.get("dir"):
        sys.exit(f"{game.id}: family_config has no dir")
    for name in needed_runtimes(game, system):
        if name not in runtimes or not runtimes[name].is_dir():
            sys.exit(f"{game.id} needs --runtime {name}=DIR")
    runtimes = {name: runtimes[name] for name in needed_runtimes(game, system)}
    wow64cpu = system == "macos" and game.family_config.get("wow64cpu", False)
    package = out / f"{game.id}-{system}"
    if package.exists():
        shutil.rmtree(package)
    package.mkdir(parents=True)
    res = copy_launcher(game, system, launcher, package)
    res.mkdir(exist_ok=True)
    shutil.copy(GAMES / game.id / "game.json", res)
    left_out = ["__pycache__", "*.orig"]
    if system == "windows":  # opened by a player, a .reg file would change other programs
        left_out.append("*.[Rr][Ee][Gg]")
    shutil.copytree(GAMES / game.id / "fixes", res / "fixes", ignore=shutil.ignore_patterns(*left_out))
    copy_shared_fixes(game, system, res)
    for name, folder in runtimes.items():
        if FOLDERS[name] == "shims":  # cnc-ddraw's shaders and settings program are not used
            (res / "shims").mkdir(exist_ok=True)
            for dll in folder.glob("*.dll"):
                shutil.copy(dll, res / "shims")
        else:
            copy_tree(folder, res / FOLDERS[name])
    if "wine" in runtimes:
        for unused in WINE_UNUSED:
            if (res / "runtime" / unused).is_dir():
                shutil.rmtree(res / "runtime" / unused)
    check_programs(runtimes, system, res)
    built = copy_shims(game, shims, res)
    if wow64cpu:
        replace_wow64cpu(shims, res)
    write_licenses(game, system, runtimes, built, wow64cpu, package / "licenses")
    if "wine" in runtimes:
        check_wine_notices(system, res / "runtime")
    write_texts(game, system, package)
    if system == "windows":
        make_zip(package, out / f"{package.name}.zip")
    elif system == "linux":
        make_tar(package, out / f"{package.name}.tar.xz")
    else:
        sign(res.parents[1])
        ditto(package, out / f"{package.name}.zip")


def _runtime(text):
    name, sep, folder = text.partition("=")
    if not sep or name not in FOLDERS:
        raise argparse.ArgumentTypeError(f"not NAME=DIR with a name of {', '.join(FOLDERS)}: {text}")
    return name, Path(folder)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", required=True, choices=sorted(f.parent.name for f in GAMES.glob("*/game.json")))
    parser.add_argument("--system", required=True, choices=sorted(SYSTEMS))
    parser.add_argument("--runtime", action="append", default=[], type=_runtime, metavar="NAME=DIR")
    parser.add_argument("--shims", type=Path, metavar="DIR", help="holds <id>/*.dll and wow64cpu/wow64cpu.dll")
    parser.add_argument("--launcher", required=True, type=Path, help="what fmvrun.spec made: a folder or .app")
    parser.add_argument("--out", required=True, type=Path, metavar="DIR")
    args = parser.parse_args(argv)
    game = load_game(GAMES / args.game / "game.json")
    if args.system in game.systems:
        build(game, args.system, dict(args.runtime), args.shims, args.launcher, args.out)
    else:
        print(f"{game.id} is not packaged for {args.system}")


if __name__ == "__main__":
    main()
