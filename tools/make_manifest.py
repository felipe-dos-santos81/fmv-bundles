"""Print an identify list for game.json: make_manifest.py FOLDER|IMAGE... [--hash PATTERN...]"""
import argparse
import hashlib
import json
import os
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

from fmvrun.images import Disc


def fail(error):
    raise error


def scan(folder):
    """Listed path -> file. X.orig is listed as X, in place of the patched X."""
    files = []
    for base, dirs, names in os.walk(folder, onerror=fail):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        files += [Path(base, n) for n in names if not n.startswith(".")]
    listed = {}
    for file in files:
        rel = file.relative_to(folder).as_posix()
        listed.setdefault(re.sub(r"\.orig(?=/|$)", "", rel, flags=re.I), []).append((rel, file))
    originals = {path.lower() for path, found in listed.items() for rel, _ in found if rel != path}
    return [(path, file) for path, found in listed.items() for rel, file in found
            if rel != path or path.lower() not in originals]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="+", type=Path, metavar="FOLDER|IMAGE")
    parser.add_argument("--hash", nargs="+", default=[], metavar="PATTERN", help="also list the SHA-256 of these")
    args = parser.parse_args()

    entries = {}

    def add(path, size, opener, disc=None):
        key = (disc or "", path.lower())
        if key in entries:
            sys.exit(f"listed twice: {path}")
        entry = entries[key] = {"path": path, "size": size}
        if any(fnmatchcase(name.lower(), pattern.lower())
               for pattern in args.hash for name in (path, path.split("/")[-1])):
            with opener() as f:
                entry["sha256"] = hashlib.file_digest(f, hashlib.sha256).hexdigest()
        if disc is not None:
            entry["disc"] = disc

    for source in args.input:
        if source.suffix.lower() in (".iso", ".cue") and not source.is_dir():
            try:
                disc = Disc(source)
            except OSError as e:
                sys.exit(str(e))
            for path, size in disc.files():
                if not disc.complete(path):
                    sys.exit(f"{source}: the image is incomplete, it does not have all of {path}")
                add(path, size, lambda: disc.open(path), disc.label)
            disc.close()
        elif source.is_dir():
            for path, file in scan(source):
                add(path, file.stat().st_size, lambda: file.open("rb"))
        else:
            sys.exit(f"not a folder or disc image: {source}")
    lines = [json.dumps(e) for e in sorted(entries.values(), key=lambda e: (e.get("disc", ""), e["path"]))]
    print("[\n" + ",\n".join(lines) + "\n]")


if __name__ == "__main__":
    main()
