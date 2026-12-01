import errno
import subprocess
import sys
from types import SimpleNamespace

import pytest
from conftest import put

from fmvrun import lock
from fmvrun.lock import Locked, locked
from fmvrun.prepare import CannotPrepare


def test_a_second_lock_is_refused_until_the_first_ends(tmp_path):
    with locked(tmp_path / "state"):
        with pytest.raises(Locked), locked(tmp_path / "state"):
            pass
    with locked(tmp_path / "state"):
        pass


def test_an_error_ends_the_lock(tmp_path):
    with pytest.raises(ZeroDivisionError), locked(tmp_path):
        1 / 0
    with locked(tmp_path):
        pass


def test_other_folders_are_not_locked(tmp_path):
    with locked(tmp_path / "one"), locked(tmp_path / "two"):
        pass


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_a_linked_state_folder_shares_the_lock(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with locked(tmp_path / "link"), pytest.raises(Locked), locked(tmp_path / "real"):
        pass


def test_a_killed_process_leaves_no_lock(tmp_path):
    code = ("import sys, time\nfrom pathlib import Path\nfrom fmvrun.lock import locked\n"
            "with locked(Path(sys.argv[1])):\n    print('held', flush=True)\n    time.sleep(10)")
    with subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE) as holder:
        assert holder.stdout.readline().strip() == b"held"
        with pytest.raises(Locked), locked(tmp_path):
            pass
        holder.kill()
    with locked(tmp_path):
        pass


def test_a_state_folder_that_cannot_be_made(tmp_path):
    put(tmp_path / "state", b"a file")
    with pytest.raises(CannotPrepare, match="state"), locked(tmp_path / "state"):
        pass


@pytest.mark.parametrize("error, expected", [(errno.EACCES, Locked), (errno.ENOLCK, CannotPrepare)])
def test_on_windows(monkeypatch, tmp_path, error, expected):
    calls = []

    def locking(fd, mode, size):
        calls.append((mode, size))
        if len(calls) > 1:
            raise OSError(error, "no lock")
    monkeypatch.setattr(lock, "system", lambda: "windows")
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(locking=locking, LK_NBLCK=2))
    with locked(tmp_path), pytest.raises(expected), locked(tmp_path):
        pass
    assert calls == [(2, 1)] * 2
