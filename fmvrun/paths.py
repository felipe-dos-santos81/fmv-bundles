import os
import sys
from pathlib import Path


def system():
    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")


def state_dir(state_name):
    s = system()
    if s == "macos":
        return Path.home() / "Library" / "Application Support" / state_name
    if s == "windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / state_name
    base = os.environ.get("XDG_DATA_HOME", "")
    if not os.path.isabs(base):  # to be ignored, says the XDG specification
        base = Path.home() / ".local" / "share"
    return Path(base) / state_name


def _frozen_macos():
    return system() == "macos" and getattr(sys, "frozen", False)


def package_dir():
    if "FMVRUN_PACKAGE" in os.environ:
        return Path(os.environ["FMVRUN_PACKAGE"])
    exe = Path(sys.executable)
    return exe.parents[3] if _frozen_macos() else exe.parent


def resource_dir():
    if "FMVRUN_RESOURCES" in os.environ:
        return Path(os.environ["FMVRUN_RESOURCES"])
    exe = Path(sys.executable)
    return exe.parents[1] / "Resources" if _frozen_macos() else exe.parent / "res"


def translocated():
    return system() == "macos" and "/AppTranslocation/" in sys.executable


def runtime_program(res, name, target=None):
    target = target or system()
    if target == "macos":
        return res / "runtime" / "Contents" / "MacOS" / name
    return res / "runtime" / (f"{name}.exe" if target == "windows" else name)
