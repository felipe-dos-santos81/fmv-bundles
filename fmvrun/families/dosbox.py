import os
import shutil
from pathlib import Path

from fmvrun.families import Launch
from fmvrun.images import MODES, _track
from fmvrun.paths import runtime_program
from fmvrun.prepare import CannotPrepare, Prepared

MAX_NAME = 255  # bytes that DOSBox Staging reads of a FILE name with spaces (GetCueString in cdrom_image.cpp)


def _cue(image):
    """A cue sheet for the data track of image, with the track's full path."""
    track, start, *sector = _track(image) if image.suffix.lower() == ".cue" else (image, 0, 2048, 0)
    name, mode = os.fsencode(track), next(mode for mode, value in MODES.items() if value == tuple(sector))
    if len(name) > MAX_NAME or any(c in name for c in b'"\r\n'):
        raise CannotPrepare(track, "DOSBox cannot open a path that is this long or has a quotation mark or a line "
                                   "break. Move the game to another folder.")
    if start:
        raise CannotPrepare(image, "DOSBox cannot read a data track that does not start where its file starts.")
    return b'FILE "%b" BINARY\n  TRACK 01 %b\n    INDEX 01 00:00:00\n' % (name, mode.encode())


def command(p: Prepared, res: Path) -> Launch:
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
