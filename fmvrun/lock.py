from contextlib import contextmanager

from fmvrun.paths import system
from fmvrun.prepare import CannotPrepare, _writing


class Locked(Exception):
    pass


def _lock(file):
    if system() == "windows":
        import msvcrt
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def locked(state):
    """Hold the state folder. The system ends the lock of a launcher that crashed; programs do not inherit it."""
    with _writing(state):
        state.mkdir(parents=True, exist_ok=True)
        file = (state / "lock").open("ab")  # it stays: a lock on a deleted file would keep nobody out
    with file:
        try:
            _lock(file)
        except (BlockingIOError, PermissionError) as e:
            raise Locked from e
        except OSError as e:
            raise CannotPrepare(state, e) from e
        yield
