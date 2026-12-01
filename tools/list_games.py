"""Print the ids of the games that are packaged for a system, as JSON: list_games.py --system S [--game ID|all]"""
import argparse
import json
from pathlib import Path

from fmvrun.game import SYSTEMS, load_game

GAMES = Path(__file__).resolve().parent.parent / "games"


def main(argv=None):
    games = {file.parent.name: load_game(file) for file in sorted(GAMES.glob("*/game.json"))}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", required=True, choices=sorted(SYSTEMS))
    parser.add_argument("--game", default="all", choices=["all", *games])
    args = parser.parse_args(argv)
    ids = [game_id for game_id, game in games.items()
           if args.system in game.systems and args.game in ("all", game_id)]
    print(json.dumps(ids, separators=(",", ":")))


if __name__ == "__main__":
    main()
