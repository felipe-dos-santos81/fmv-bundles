import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parent.parent / "tools" / "check_no_game_data.py"


@pytest.fixture
def tmp_repo(tmp_path):
    """A repository that has the check in tools, as this one."""
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    shutil.copy(CHECK, repo / "tools")
    return repo


def git_add(repo):
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)


def run_check(repo, cwd="."):
    return subprocess.run([sys.executable, str(repo / "tools" / CHECK.name)], cwd=repo / cwd, capture_output=True,
                          text=True)


@pytest.mark.parametrize("name", ["x.GJD", "x.vmd", "x.rbt", "x.smk", "x.grv", "x.vdx", "x.ogg", "x.mp3", "x.wav",
                                  "x.XMV", "x.img", ".exe", "data/.ISO"])
def test_blocks_game_extension(tmp_repo, name):
    (tmp_repo / "data").mkdir()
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


@pytest.mark.skipif(os.name == "nt", reason="symbolic links")
def test_blocks_a_dangling_link(tmp_repo):
    (tmp_repo / "x.iso").symlink_to("/nowhere/x.iso"); git_add(tmp_repo)
    assert run_check(tmp_repo).returncode == 1


@pytest.mark.parametrize("cwd", ["tools", ".."])
def test_checks_its_own_repository(tmp_repo, cwd):
    (tmp_repo / "x.iso").write_bytes(b"1"); git_add(tmp_repo)
    done = run_check(tmp_repo, cwd)
    assert done.returncode == 1 and "not allowed: x.iso" in done.stderr


def test_allowed_names(tmp_repo):
    for name in ("Two words.icns", "words.icns", "a.icns"):
        (tmp_repo / name).write_bytes(b"1")
    (tmp_repo / "tools" / "allowed_binaries.txt").write_text("Two words.icns\n\na.icns\r\n"); git_add(tmp_repo)
    assert run_check(tmp_repo).stderr.splitlines() == ["game data not allowed: words.icns"]
