import os
import shutil
from contextlib import closing
from pathlib import Path

from fmvrun.families import Launch
from fmvrun.game import NoGameFound
from fmvrun.images import Disc
from fmvrun.paths import runtime_program
from fmvrun.prepare import CannotPrepare, Prepared

MAX_NAME = 255  # bytes that DOSBox Staging reads of a FILE name with spaces (GetCueString in cdrom_image.cpp)


def _cue(image):
    """The cue sheet of image, with the track's full path."""
    with closing(Disc(image)) as disc:
        track = disc.sources[-1]
    name = os.fsencode(track)
    if len(name) > MAX_NAME or any(c in name for c in b'"\r\n'):
        raise CannotPrepare(track, "DOSBox cannot open a path that is this long or has a quotation mark or a line "
                                   "break. Move the game to another folder.")
    if image.suffix.lower() == ".cue":
        lines = image.read_bytes().removeprefix(b"\xef\xbb\xbf").splitlines()
    else:
        lines = [b"FILE disc.iso BINARY", b"  TRACK 01 MODE1/2048", b"    INDEX 01 00:00:00"]
    # shortcut: every FILE becomes the data track's; a game with audio tracks in files of their own needs each one
    return b"".join(b'FILE "%b" %b\n' % (name, line.split()[-1]) if line.upper().split()[:1] == [b"FILE"]
                    else line + b"\n" for line in lines)


def command(p: Prepared, res: Path) -> Launch:
    if any(disc.is_dir() for disc in p.discs.values()):  # DOSBox mounts here only images
        raise NoGameFound(p.source)
    conf = p.state / "dosbox.conf"

    def write_settings():
        shutil.copyfile(res / "fixes" / "dosbox.conf", conf)
        # DOSBox converts [autoexec] to a DOS code page and looks for the result on the disk. Cue sheets are not
        # converted, so they carry the player's paths and [autoexec] has only names relative to the state folder.
        for label, image in p.discs.items():
            (p.state / f"{label}.cue").write_bytes(_cue(image))

    return Launch(
        argv=[str(runtime_program(res, "dosbox")), "--noprimaryconf", "--nolocalconf",
              "--working-dir", str(p.state), "--conf", str(conf)],
        env={}, cwd=p.source, before=[write_settings], after=[])
