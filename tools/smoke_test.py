"""Unpack a package and start its programs, without a game: smoke_test.py GAME SYSTEM OUT (build_package's --out)"""
import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from build_package import GAMES, short_name
from fmvrun.game import load_game
from fmvrun.paths import runtime_program

CHECK_SCUMMVM = Path(__file__).resolve().parent / "check_scummvm_linux.sh"


def unpack(system, archive, folder):
    """As players do it."""
    if system == "macos":
        subprocess.run(["ditto", "-x", "-k", archive, folder], check=True)
    elif system == "linux":
        subprocess.run(["tar", "-xf", archive, "-C", folder], check=True)
    else:
        with zipfile.ZipFile(archive) as z:
            z.extractall(folder)


def tree(folder):
    found = {}
    for path in sorted(folder.rglob("*")):
        info = path.lstat()
        data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes() if path.is_file() else b""
        found[path.relative_to(folder).as_posix()] = info.st_mode, info.st_mtime_ns, hashlib.sha256(data).digest()
    return found


def smoke(game, system, out):
    with tempfile.TemporaryDirectory() as temp:
        unpacked, home, message = Path(temp, "unpacked"), Path(temp, "home"), Path(temp, "message.txt")
        unpacked.mkdir()
        home.mkdir()
        name = f"{game.id}-{system}"
        unpack(system, out / (f"{name}.tar.xz" if system == "linux" else f"{name}.zip"), unpacked)
        package = unpacked / name
        app = package / f"{short_name(game)}.app"
        res = app / "Contents" / "Resources" if system == "macos" else package / "res"
        launcher = {"macos": app / "Contents" / "MacOS" / game.id, "linux": package / game.id,
                    "windows": package / f"{short_name(game)}.exe"}[system]
        env = {**os.environ, "HOME": str(home), "LOCALAPPDATA": str(home), "FMVRUN_NO_DIALOG": "1",
               "FMVRUN_MESSAGE_FILE": str(message)}
        # setup-python's library path would hide a library that the package lacks.
        for variable in ("LD_LIBRARY_PATH", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            env.pop(variable, None)
        if system == "linux":  # the runner has no display, and ScummVM starts SDL before it reads --version
            env.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")

        def run(*argv, expected=0):
            print("+", *argv, flush=True)
            # It waits for a windowed program too, on every system.
            code = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, timeout=300, check=False).returncode
            if code != expected:
                sys.exit(f"{' '.join(map(str, argv))}: exit code {code}, not {expected}")

        before = tree(package)
        run(launcher, expected=2)
        text = message.read_text(encoding="utf-8") if message.exists() else ""
        if game.edition not in text:
            sys.exit(f"the message does not name the edition {game.edition}: {text}")
        run(launcher, "--self-test")
        if system == "macos":
            run("codesign", "--verify", "--deep", "--strict", app)
        if system != "windows":
            programs = [res / "tools" / "innoextract", res / "runtime" / "bin" / "wine",
                        res / "runtime" / "bin" / "wineserver", runtime_program(res, game.family, system)]
            for program in filter(Path.is_file, programs):
                if system == "macos":
                    run("codesign", "--verify", program)
                run(program, "--version")
            if system == "linux" and game.family == "scummvm":
                run(CHECK_SCUMMVM, res / "runtime")
        after = tree(package)
        changed = [path for path in {**before, **after} if before.get(path) != after.get(path)]
        if changed:
            sys.exit(f"changed: {', '.join(changed)}")


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    game_id, system, out = sys.argv[1:]
    smoke(load_game(GAMES / game_id / "game.json"), system, Path(out).absolute())
    print("smoke_test: ok")


if __name__ == "__main__":
    main()
