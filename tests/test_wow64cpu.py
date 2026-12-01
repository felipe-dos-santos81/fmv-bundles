import os
import subprocess
from pathlib import Path

BUILD = Path(__file__).resolve().parent.parent / "families/wine/wow64cpu/build.sh"

# Stands in for the compiler: fails when a folder or input it is given does not exist.
GCC = """#!/bin/sh
out=
for a in "$@"; do
  [ "$prev" = -o ] && out=$a
  case $a in
    -print-file-name=include) echo /; exit ;;
    -I*) [ -d "${a#-I}" ] || { echo "no folder ${a#-I}" >&2; exit 1; } ;;
    *.c|*.def) [ -f "$a" ] || { echo "no file $a" >&2; exit 1; } ;;
  esac
  prev=$a
done
head -c 512 /dev/zero > "$out"
"""
DLLTOOL = '#!/bin/sh\n[ -f "$2" ]\n'


def test_build_takes_relative_paths_and_marks_the_dll(tmp_path):
    tools, work, temp = tmp_path / "tools", tmp_path / "with space", tmp_path / "tmp"
    for folder in (tools, temp, work / "wine/include/msvcrt"):
        folder.mkdir(parents=True)
    for name, text in (("gcc", GCC), ("dlltool", DLLTOOL)):
        tool = tools / f"x86_64-w64-mingw32-{name}"
        tool.write_text(text)
        tool.chmod(0o755)
    env = {"PATH": f"{tools}:{os.environ['PATH']}", "TMPDIR": str(temp)}
    subprocess.run(["sh", str(BUILD), "wine", "out.dll"], cwd=work, env=env, check=True)
    dll = (work / "out.dll").read_bytes()
    assert dll == bytes(64) + b"Wine builtin DLL\0" + bytes(512 - 81)
    assert not list(temp.iterdir())
