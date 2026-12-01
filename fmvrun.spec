"""PyInstaller: the launcher, one folder in dist/ (on macOS also an .app).

FMVRUN_ICON may name the .ico of the Windows program. build_package.py gives the macOS app its icon.
The archive of the program is inside it, so the program may be renamed.
"""
import ast
import os
import sys
from pathlib import Path

root = Path(SPECPATH)


def imported_by(script):
    for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module


# The games' scripts are loaded as data, so PyInstaller cannot see what they import.
scripts = {name for script in sorted(root.glob("games/*/fixes/**/*.py")) for name in imported_by(script)}

a = Analysis(
    [str(root / "fmvrun" / "__main__.py")],
    pathex=[str(root)],
    hiddenimports=sorted({"PIL.Image", "PIL.ImageDraw", "PIL.ImageFont", "PIL._imagingft", *scripts}),
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="fmvrun", console=False, upx=False,
          append_pkg=True, icon=os.environ.get("FMVRUN_ICON"))
folder = COLLECT(exe, a.binaries, a.datas, name="fmvrun", upx=False)
if sys.platform == "darwin":
    BUNDLE(folder, name="fmvrun.app")
