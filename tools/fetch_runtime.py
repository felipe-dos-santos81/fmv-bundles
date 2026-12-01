"""Put a runtime of runtimes.json into a new folder: fetch_runtime.py NAME SYSTEM DEST"""
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

RUNTIMES = Path(__file__).resolve().parents[1] / "runtimes.json"


def download(url, sha256, file):
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, file.open("wb") as out:
        while chunk := response.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        sys.exit(f"{url}: the SHA-256 is {digest.hexdigest()}, not {sha256}")


def unpack_tar(archive, folder, root):
    with tarfile.open(archive) as tar:
        tar.extractall(folder, filter="data")


def unpack_zip(archive, folder, root):
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            path = z.extract(info, folder)
            mode = info.external_attr >> 16 & 0o777  # extract ignores it; 0 if the archive has none
            if mode and os.name == "posix" and not info.is_dir():
                os.chmod(path, mode | 0o600)


def unpack_dmg(archive, folder, root):
    with tempfile.TemporaryDirectory() as mount:
        subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, archive], check=True)
        try:
            subprocess.run(["ditto", Path(mount, root), folder / root], check=True)  # keeps links and signatures
        finally:
            subprocess.run(["hdiutil", "detach", "-force", mount], check=True)


UNPACK = {"tar": unpack_tar, "zip": unpack_zip, "dmg": unpack_dmg}


def fetch(entry, dest):
    """Download, check and unpack; the folder entry["root"] of the archive becomes dest."""
    if os.path.lexists(dest):
        sys.exit(f"{dest} exists")
    if entry["unpack"] == "dmg" and sys.platform != "darwin":
        sys.exit("a .dmg can be unpacked only on macOS")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:  # on the same disk, for the rename
        archive, folder = Path(temp, "archive"), Path(temp, "unpacked")
        download(entry["url"], entry["sha256"], archive)
        folder.mkdir()
        UNPACK[entry["unpack"]](archive, folder, entry["root"])
        root = folder / entry["root"]
        if not root.is_dir():
            sys.exit(f"{entry['url']} has no folder {entry['root']}")
        root.rename(dest)


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    name, system, dest = sys.argv[1:]
    try:
        entry = json.loads(RUNTIMES.read_text(encoding="utf-8"))[name][system]
    except KeyError:
        sys.exit(f"{RUNTIMES.name} has no {name} for {system}")
    fetch(entry, Path(dest).absolute())


if __name__ == "__main__":
    main()
