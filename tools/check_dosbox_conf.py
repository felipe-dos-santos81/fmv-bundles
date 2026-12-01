"""Fail if a setting of tests/data/dosbox-staging-default.conf is missing in the default config that a DOSBox wrote.

check_dosbox_conf.py CONF
"""
import configparser
import sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "data" / "dosbox-staging-default.conf"


def settings(path):
    conf = configparser.ConfigParser(interpolation=None, allow_no_value=True, delimiters="=")
    with path.open(encoding="utf-8") as f:
        conf.read_file(f)
    return {(section, key) for section in conf.sections() if section != "autoexec" for key in conf[section]}


def main() -> int:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    missing = sorted(settings(FIXTURE) - settings(Path(sys.argv[1])))
    for section, key in missing:
        print(f"[{section}] {key}", file=sys.stderr)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
