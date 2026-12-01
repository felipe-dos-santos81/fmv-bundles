"""Put a game's package together from the frozen launcher, its runtimes, its DLLs and games/<id>."""
import argparse
import json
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

ROOT = Path(__file__).resolve().parent.parent
GAMES, LICENSES, RUNTIMES = ROOT / "games", ROOT / "licenses", ROOT / "runtimes.json"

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
MORE = {
    ("macos", "wine"): " This game also needs Rosetta. To install it, run this in Terminal:\n\n"
                       "   softwareupdate --install-rosetta",
    ("linux", "scummvm"): " Also needs SDL2 (Ubuntu and Debian: libsdl2-2.0-0).",
}


def on_macos():
    return sys.platform == "darwin"


def short_name(game):
    """Allowed as a file name on every system, unlike the full name."""
    return game.state_name.removesuffix(" (fmv-bundles)")


def needed_runtimes(game):
    needed = [] if game.family == "native" else [game.family]
    if any(form.form == "gog-installer" for form in game.inputs):
        needed.append("innoextract")
    if any("unshield" in step for form in game.inputs for step in form.assemble):
        needed.append("unshield")
    if "cncddraw" in game.family_config or "ddraw" in game.family_config.get("overrides", ""):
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


def copy_shims(game, shims, res):
    built = sorted((shims / game.id).glob("*.dll")) if shims else []
    for dll in built:
        (res / "shims").mkdir(exist_ok=True)
        shutil.copy(dll, res / "shims")
    for name in game.family_config.get("dlls", {}):
        if not (res / "shims" / name).is_file():
            sys.exit(f"{game.id} needs {name}, which neither --shims nor a runtime has")
    return [dll.name for dll in built]


def write_licenses(game, system, runtimes, built, folder):
    folder.mkdir()
    shutil.copy(ROOT / "LICENSE", folder / "fmv-bundles.txt")
    for text in (GAMES / game.id / "fixes").rglob("*LICENSE*"):
        shutil.copy(text, folder)
    names = ["python", "pillow", "pyinstaller"]
    if system == "linux":
        names.append("gcc-runtime")
    if built:
        names.append("mingw-w64-runtime")
    if {"wsjrplay.dll", "dinput8.dll"} & set(built):
        names.append("pl_mpeg")
    for name in names:
        shutil.copy(LICENSES / f"{name}.txt", folder)
    for name, runtime in runtimes.items():
        if (LICENSES / f"{name}.txt").exists():
            shutil.copy(LICENSES / f"{name}.txt", folder)
        elif not any(re.match("copying|licen[cs]e", p.name, re.I) for p in runtime.rglob("*")):
            sys.exit(f"no licence text of {name}")
    pinned = json.loads(RUNTIMES.read_text(encoding="utf-8")) if runtimes else {}
    lines = ["The programs in this package that fmv-bundles did not write, and their source code."]
    for name in runtimes:
        url = pinned.get(name, {}).get(system, {}).get("url", "built by fmv-bundles from the source")
        lines += ["", f"{name} ({FOLDERS[name]})", f"  taken from: {url}",
                  *(f"  source: {source}" for source in SOURCES[name])]
    lines += ["", "Licence texts are here and, for some programs, in their own folders."]
    (folder / "SOURCES.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_texts(game, system, package):
    name = short_name(game)
    (package / "game").mkdir()
    (package / "game" / "PUT YOUR GAME HERE.txt").write_text(
        f"Put your own copy of {game.name} into this folder.\n\nEdition that works: {game.edition}\n\nAccepted:\n"
        + "".join(f"- {form.label}\n" for form in game.inputs), encoding="utf-8")
    title, _, rest = (GAMES / game.id / "README.md").read_text(encoding="utf-8").partition("\n")
    start = START[system].format(id=game.id, name=name, more=MORE.get((system, game.family), ""))
    (package / "README.txt").write_text(f"{title}\n\n## How to start\n\n{start}{rest}", encoding="utf-8")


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
    for name in needed_runtimes(game):
        if name not in runtimes or not runtimes[name].is_dir():
            sys.exit(f"{game.id} needs --runtime {name}=DIR")
    runtimes = {name: runtimes[name] for name in needed_runtimes(game)}
    package = out / f"{short_name(game)}-{system}"
    if package.exists():
        shutil.rmtree(package)
    package.mkdir(parents=True)
    res = copy_launcher(game, system, launcher, package)
    res.mkdir(exist_ok=True)
    shutil.copy(GAMES / game.id / "game.json", res)
    shutil.copytree(GAMES / game.id / "fixes", res / "fixes", ignore=shutil.ignore_patterns("__pycache__", "*.orig"))
    for name, folder in runtimes.items():
        copy_tree(folder, res / FOLDERS[name])
    built = copy_shims(game, shims, res)
    write_licenses(game, system, runtimes, built, package / "licenses")
    write_texts(game, system, package)
    if system == "windows":
        make_zip(package, out / f"{package.name}.zip")
    elif system == "linux":
        make_tar(package, out / f"{package.name}.tar.xz")
    elif on_macos():
        sign(res.parents[1])
        ditto(package, out / f"{package.name}.zip")
    else:
        print("not on macOS: the app is not signed and there is no archive", file=sys.stderr)


def _runtime(text):
    name, sep, folder = text.partition("=")
    if not sep or name not in FOLDERS:
        raise argparse.ArgumentTypeError(f"not NAME=DIR with a name of {', '.join(FOLDERS)}: {text}")
    return name, Path(folder)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", required=True, metavar="ID")
    parser.add_argument("--system", required=True, choices=sorted(SYSTEMS))
    parser.add_argument("--runtime", action="append", default=[], type=_runtime, metavar="NAME=DIR")
    parser.add_argument("--shims", type=Path, metavar="DIR", help="holds <id>/*.dll")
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
