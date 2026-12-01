"""Print an identify list for game.json: make_manifest.py FOLDER... [--hash PATTERN...]"""
import argparse
import hashlib
import json
import os
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path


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
    parser.add_argument("folder", nargs="+", type=Path)
    parser.add_argument("--hash", nargs="+", default=[], metavar="PATTERN", help="also list the SHA-256 of these")
    args = parser.parse_args()

    entries = {}
    for folder in args.folder:
        if not folder.is_dir():
            sys.exit(f"not a folder: {folder}")
        for path, file in scan(folder):
            if path.lower() in entries:
                sys.exit(f"listed twice: {path}")
            entry = entries[path.lower()] = {"path": path, "size": file.stat().st_size}
            if any(fnmatchcase(name.lower(), pattern.lower())
                   for pattern in args.hash for name in (path, path.split("/")[-1])):
                with file.open("rb") as f:
                    entry["sha256"] = hashlib.file_digest(f, hashlib.sha256).hexdigest()
    lines = [json.dumps(e) for e in sorted(entries.values(), key=lambda e: e["path"])]
    print("[\n" + ",\n".join(lines) + "\n]")


if __name__ == "__main__":
    main()
