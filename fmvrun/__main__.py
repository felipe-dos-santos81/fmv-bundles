"""Exit codes: 0 done, 2 no game or wrong edition, 3 cannot prepare or already running, 4 the game did not start."""
import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from fmvrun.dialog import alert, notify_preparing
from fmvrun.families import GameNotStarted, scummvm, wine
from fmvrun.game import NoGameFound, WrongEdition, load_game, message_for
from fmvrun.lock import Locked, locked
from fmvrun.paths import package_dir, resource_dir, state_dir, system, translocated
from fmvrun.prepare import CannotPrepare, PatchFailed, prepare

FAMILIES = {"scummvm": scummvm, "wine": wine}

EARLY_EXIT_SECONDS = 10  # a game that fails later was running

TRANSLOCATED = """\
macOS started this app from a temporary copy, so it cannot see the game folder beside it.

Run this in Terminal, with the path of the folder that you unpacked, and start the app again:
xattr -dr com.apple.quarantine <folder>"""


class _LenientStream(io.TextIOBase):
    """Drops what the stream cannot take: a broken stderr must not stop the game or hide an alert."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        with contextlib.suppress(OSError, ValueError, AttributeError):  # AttributeError: there is no stream
            self._stream.write(text)
        return len(text)

    def flush(self):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            self._stream.flush()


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
    font = resource_dir() / "fixes" / "font.ttf"
    if font.exists():
        PIL.ImageFont.truetype(str(font), 30)


def _progress(line):
    print(line, file=sys.stderr)


def _reset_dll_directory():
    """PyInstaller points it at the launcher's libraries, and programs that the launcher starts inherit it."""
    if system() == "windows" and getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)


def _launch(p, launch):
    program = Path(launch.argv[0])
    if not program.is_file():
        raise GameNotStarted(f"The program that runs the game is missing:\n{program}\n\nUnpack the package again.")
    log_path = p.state / f"{p.game.state_name}.log"
    log_path.write_bytes(b"")  # the steps may append to it
    for step in launch.before:
        step()
    _reset_dll_directory()
    with log_path.open("ab", buffering=0) as log:
        def run(argv):
            return subprocess.run(argv, cwd=launch.cwd, env={**os.environ, **launch.env}, check=False,
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT).returncode

        started = time.monotonic()
        try:
            status = run(launch.argv)
        except OSError as e:
            raise GameNotStarted(f"The program that runs the game could not be started:\n{program}\n\n{e}") from e
        early = time.monotonic() - started < EARLY_EXIT_SECONDS
        for argv in launch.after:
            try:
                run(argv)
            except OSError as e:
                with contextlib.suppress(OSError):
                    log.write(f"{argv[0]}: {e}\n".encode(errors="backslashreplace"))
    if status and early:
        raise GameNotStarted(f"The game did not start: {program.name} ended with status {status}.\n\nLog:\n{log_path}")


def _prepare_and_launch(game, args):
    launching = not (args.prepare_only or args.print_command)
    res = resource_dir()
    with contextlib.redirect_stdout(sys.stderr):  # a patch script may print
        p = prepare(game, package_dir() / "game", res, _progress,
                    (lambda: notify_preparing(game.name)) if launching else None)
    launch = FAMILIES[game.family].command(p, res)
    if args.print_command:
        print(json.dumps(launch.argv))
    elif launching:
        _launch(p, launch)


def main(argv=None):
    with contextlib.redirect_stderr(_LenientStream(sys.stderr)):
        return _run(argv)


def _run(argv):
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
            with locked(state_dir(game.state_name)):
                _prepare_and_launch(game, args)
            return 0
    except (NoGameFound, WrongEdition) as e:
        code, message = 2, message_for(e, game)
    except Locked:
        code, message = 3, f"{title} is already starting or running."
    except GameNotStarted as e:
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
    code = main()
    sys.stderr = _LenientStream(sys.stderr)  # Python flushes it at exit; a failure would change the exit code
    sys.exit(code)
