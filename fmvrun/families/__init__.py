from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Launch:
    argv: list[str]
    env: dict[str, str]  # added to the launcher's own
    cwd: Path
    before: list[Callable[[], None]]
    after: list[list[str]]


class GameNotStarted(Exception):
    pass
