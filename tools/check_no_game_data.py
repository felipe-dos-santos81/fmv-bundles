"""Fail if a tracked file is over 2 MB or has a game-data extension, unless listed in allowed_binaries.txt."""
import os
import subprocess
import sys
from pathlib import Path

BLOCKED = (".exe", ".dll", ".iso", ".bin", ".cue", ".gjd", ".rl", ".000", ".mpg", ".avi",
           ".pff", ".nmv", ".sav", ".pat", ".map", ".icns", ".vmd", ".rbt", ".smk", ".grv", ".vdx",
           ".ogg", ".mp3", ".wav", ".xmv", ".img")
MAX_BYTES = 2_000_000


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    allowed_file = Path(__file__).with_name("allowed_binaries.txt")
    allowed = set(allowed_file.read_text(encoding="utf-8").splitlines()) if allowed_file.exists() else set()
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    bad = []
    for raw in filter(None, out.split(b"\0")):
        name = raw.decode("utf-8", "surrogateescape")
        if name in allowed:
            continue
        p = root / name
        if not os.path.lexists(p):  # deleted but still tracked
            continue
        if name.lower().endswith(BLOCKED) or p.lstat().st_size > MAX_BYTES:
            bad.append(name)
    for name in bad:
        print(f"game data not allowed: {name}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
