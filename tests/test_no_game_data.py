import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parent.parent / "tools" / "check_no_game_data.py"


@pytest.fixture
def tmp_repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def git_add(repo):
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)


def run_check(repo):
    return subprocess.run([sys.executable, str(CHECK)], cwd=repo, capture_output=True, text=True)


@pytest.mark.parametrize("name", ["x.GJD", "x.vmd", "x.rbt", "x.smk", "x.grv", "x.vdx", "x.ogg", "x.mp3", "x.wav",
                                  "x.XMV", "x.img"])
def test_blocks_game_extension(tmp_repo, name):
    (tmp_repo / name).write_bytes(b"1"); git_add(tmp_repo)
    assert run_check(tmp_repo).returncode == 1


def test_blocks_big_file(tmp_repo):
    (tmp_repo / "a.txt").write_bytes(b"0" * 2_000_001); git_add(tmp_repo)
    assert run_check(tmp_repo).returncode == 1


def test_passes_source(tmp_repo):
    (tmp_repo / "a.py").write_text("x = 1"); git_add(tmp_repo)
    assert run_check(tmp_repo).returncode == 0


def test_deleted_and_non_ascii_names_pass(tmp_repo):
    (tmp_repo / "gone.txt").write_text("x")
    (tmp_repo / "café ñ.txt").write_text("x")
    git_add(tmp_repo)
    (tmp_repo / "gone.txt").unlink()
    assert run_check(tmp_repo).returncode == 0
