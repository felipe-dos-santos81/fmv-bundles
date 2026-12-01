"""Print the ids of the games that are packaged for a system, as JSON: list_games.py --system S [--game ID|all]

Without --system: the cells of the workflow's matrix, for every system.
"""
import argparse
import json
from pathlib import Path

from build_package import needed_runtimes, short_name
from fmvrun.game import SYSTEMS, load_game

GAMES = Path(__file__).resolve().parent.parent / "games"
RUNNERS = {"linux": "ubuntu-22.04", "macos": "macos-latest", "windows": "windows-latest"}


def cell(game, system):
    runtimes = needed_runtimes(game, system)
    # The jobs of the workflow whose artifacts the package needs, by the name of the artifact.
    built = [f"{name}-{system}" for name in runtimes
             if (name, system) in (("scummvm", "linux"), ("innoextract", "macos"))]
    if set(game.family_config.get("dlls", {})) - {"ddraw.dll"}:  # that one is cnc-ddraw's
        built.append("shims")
    if system == "macos" and game.family_config.get("wow64cpu"):
        built.append("wow64cpu")
    return {"os": RUNNERS[system], "system": system, "game": game.id, "name": short_name(game),
            "runtimes": runtimes, "built": built}


def main(argv=None):
    games = {file.parent.name: load_game(file) for file in sorted(GAMES.glob("*/game.json"))}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", choices=sorted(SYSTEMS))
    parser.add_argument("--game", default="all", choices=["all", *games])
    args = parser.parse_args(argv)
    chosen = [game for game_id, game in games.items() if args.game in ("all", game_id)]
    if args.system:
        found = [game.id for game in chosen if args.system in game.systems]
    else:
        found = [cell(game, system) for game in chosen for system in game.systems]
    print(json.dumps(found, separators=(",", ":")))


if __name__ == "__main__":
    main()
