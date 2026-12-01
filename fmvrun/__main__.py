import argparse
import contextlib
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

from fmvrun.dialog import alert
from fmvrun.families import scummvm
from fmvrun.game import NoGameFound, WrongEdition, load_game, message_for
from fmvrun.paths import package_dir, resource_dir, translocated
from fmvrun.prepare import CannotPrepare, PatchFailed, prepare

FAMILIES = {"scummvm": scummvm}

TRANSLOCATED = """\
macOS started this app from a temporary copy, so it cannot see the game folder beside it.

Run this in Terminal, with the path of the folder that you unpacked, and start the app again:
xattr -dr com.apple.quarantine <folder>"""


class RuntimeMissing(Exception):
    def __init__(self, program, reason):
        super().__init__(f"The program that runs the game could not be started:\n{program}\n\n{reason}\n\n"
                         "Unpack the package again.")


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse would only print it
        raise ValueError(message)


def _arguments(argv):
    parser = _Parser(prog="fmvrun")
    parser.add_argument("--prepare-only", action="store_true", help="prepare the game, do not start it")
    parser.add_argument("--print-command", action="store_true", help="prepare the game and print its command as JSON")
    parser.add_argument("--self-test", action="store_true", help="check that the launcher is complete")
    return parser.parse_args(argv)


def _restore_library_path():
    """PyInstaller points LD_LIBRARY_PATH at the launcher's libraries; other programs must not load those."""
    if not getattr(sys, "frozen", False):
        return
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    os.environ.pop("LD_LIBRARY_PATH", None)
    if original is not None:
        os.environ["LD_LIBRARY_PATH"] = original


def _self_test():
    import PIL.Image
    import PIL.ImageDraw
    import PIL.ImageFont
    import pycdlib  # noqa: F401
    font = resource_dir() / "fixes" / "font.ttf"
    if font.exists():
        PIL.ImageFont.truetype(str(font), 30)


def _progress(line):
    print(line, file=sys.stderr)


def _launch(p, launch):
    program = Path(launch.argv[0])
    if not program.is_file():
        raise RuntimeMissing(program, "It is missing.")
    for step in launch.before:
        step()
    with (p.state / f"{p.game.state_name}.log").open("wb") as log:
        for argv in [launch.argv, *launch.after]:
            try:
                subprocess.run(argv, cwd=launch.cwd, env={**os.environ, **launch.env}, check=False,
                               stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            except OSError as e:
                raise RuntimeMissing(argv[0], e) from e


def main(argv=None):
    title = "fmvrun"
    game = None
    _restore_library_path()
    try:
        args = _arguments(argv)
        if args.self_test:
            _self_test()
            return 0
        if translocated():
            code, message = 3, TRANSLOCATED
        else:
            game = load_game(resource_dir() / "game.json")
            title = game.name
            with contextlib.redirect_stdout(sys.stderr):  # a patch script may print
                p = prepare(game, package_dir() / "game", resource_dir(), _progress)
            launch = FAMILIES[game.family].command(p, resource_dir())
            if args.print_command:
                print(json.dumps(launch.argv))
            elif not args.prepare_only:
                _launch(p, launch)
            return 0
    except (NoGameFound, WrongEdition) as e:
        code, message = 2, message_for(e, game)
    except RuntimeMissing as e:
        code, message = 4, str(e)
    except (CannotPrepare, PatchFailed) as e:
        code, message = 3, str(e)
    except OSError as e:
        code, message = 3, f"A file could not be read or written.\n\n{e}"
    except Exception as e:
        traceback.print_exc()
        code, message = 3, f"Unexpected error: {type(e).__name__}: {e}"
    alert(title, message)
    return code


if __name__ == "__main__":
    sys.exit(main())
