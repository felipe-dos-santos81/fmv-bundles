"""Starting programs that are not part of the launcher."""
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from fmvrun.paths import system

PROGRESS_SECONDS = 10


def tool_program(res: Path, name: str) -> Path:
    return res / "tools" / (f"{name}.exe" if system() == "windows" else name)


def restore_library_path():
    """PyInstaller points LD_LIBRARY_PATH at the launcher's libraries; other programs must not load those."""
    if not getattr(sys, "frozen", False):
        return
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    os.environ.pop("LD_LIBRARY_PATH", None)
    if original is not None:
        os.environ["LD_LIBRARY_PATH"] = original


@contextmanager
def default_dll_directory():
    """Undo, for a while, what PyInstaller does on Windows: the programs started here would inherit its DLL folder."""
    if system() != "windows" or not getattr(sys, "frozen", False):
        yield
        return
    import ctypes
    kernel32 = ctypes.windll.kernel32
    kernel32.SetDllDirectoryW(None)
    try:
        yield
    finally:
        kernel32.SetDllDirectoryW(sys._MEIPASS)


def run_tool(argv: list[str], waiting: Callable[[], None]) -> tuple[int, str]:
    """The exit status and the output of a program without a window. Calls waiting from time to time."""
    with default_dll_directory(), subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:  # only Windows has it
        try:
            while True:
                try:
                    output = process.communicate(timeout=PROGRESS_SECONDS)[0]
                    return process.returncode, output.decode(errors="replace")
                except subprocess.TimeoutExpired:
                    waiting()
        except BaseException:
            process.kill()
            raise
