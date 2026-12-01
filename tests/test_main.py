import json
import os
import subprocess
import sys
from dataclasses import asdict, replace

import pytest
from conftest import FAKE_PATCH, GAME, put

import fmvrun.__main__ as main_module
from fmvrun import game as game_module
from fmvrun import paths
from fmvrun.__main__ import main
from fmvrun.families import Launch

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake runtime is a shell script")

DEMO = replace(GAME, family="scummvm", family_config={"target": "demo"})


@pytest.fixture
def package(env, monkeypatch, tmp_path):
    """The package of DEMO, without a runtime."""
    monkeypatch.setattr(paths, "system", lambda: "linux")
    env.state = paths.state_dir(DEMO.state_name)
    monkeypatch.setenv("FMVRUN_PACKAGE", str(tmp_path))
    monkeypatch.setenv("FMVRUN_RESOURCES", str(env.res))
    monkeypatch.setenv("FMVRUN_NO_DIALOG", "1")
    monkeypatch.setenv("FMVRUN_MESSAGE_FILE", str(tmp_path / "messages"))
    write_game(env, DEMO)
    put(env.res / "fixes" / "scummvm.ini", b"[scummvm]\nfullscreen=false\n")
    env.messages = lambda: (tmp_path / "messages").read_text() if (tmp_path / "messages").exists() else ""
    return env


def write_game(env, game):
    put(env.res / "game.json", json.dumps(asdict(game)).encode())


def runtime(env, code):
    put(env.res / "runtime" / "scummvm", f"#!/bin/sh\n{code}\n".encode()).chmod(0o755)


def tree(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def command(package):
    return [str(package.res / "runtime" / "scummvm"), f"--config={package.state}/scummvm.ini",
            f"--savepath={package.state}/saves", "--no-fullscreen", "-p", str(package.state / "work"), "demo"]


def test_print_command(package, capsys):
    assert main(["--prepare-only", "--print-command"]) == 0
    assert json.loads(capsys.readouterr().out) == command(package)
    assert (package.state / "work" / "A.EXE").read_bytes() == b"NEW!"
    assert not (package.state / "scummvm.ini").exists()


def test_only_the_command_is_printed(package, capsys):
    package.script(FAKE_PATCH + "print('patched')\n")
    assert main(["--print-command"]) == 0
    assert json.loads(capsys.readouterr().out) == command(package)


@pytest.mark.parametrize("option", ["--prepare-only", "--print-command"])
def test_options_do_not_launch(package, option):
    runtime(package, f"touch '{package.state}/started'")
    assert main([option]) == 0
    assert (package.state / "work").is_dir()
    assert not (package.state / "started").exists()


def test_launch(package, tmp_path):
    runtime(package, 'echo "out $PWD"; echo err >&2; for a; do echo "$a"; done')
    before = tree(package.res), tree(package.game_dir)
    assert main([]) == 0
    assert (tree(package.res), tree(package.game_dir)) == before  # no __pycache__ either
    assert sorted(p.name for p in tmp_path.iterdir()) == ["game", "home", "res"]
    assert (package.state / "Demo-Game.log").read_text().splitlines() == [
        f"out {package.state}", "err", *command(package)[1:]]
    assert (package.state / "saves").is_dir() and (package.state / "scummvm.ini").is_file()
    assert package.messages() == ""


def test_as_a_module_writes_nothing_into_the_package(package, tmp_path):
    runtime(package, "exit 0")
    before = tree(package.res), tree(package.game_dir)
    done = subprocess.run([sys.executable, "-m", "fmvrun"], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert (tree(package.res), tree(package.game_dir)) == before


def test_failure_of_the_game_itself_is_not_an_error(package):
    runtime(package, "exit 9")
    assert main([]) == 0
    assert package.messages() == ""


def test_launch_steps(package, monkeypatch):
    done = []
    runtime(package, 'echo "$EXTRA"')
    launch = Launch([str(package.res / "runtime" / "scummvm")], {"EXTRA": "value"}, package.state.parent,
                    [lambda: done.append("before")], [["/bin/sh", "-c", "echo after $EXTRA"]])
    monkeypatch.setitem(main_module.FAMILIES, "scummvm", type("F", (), {"command": lambda p, res: launch}))
    assert main([]) == 0
    assert done == ["before"]
    assert (package.state / "Demo-Game.log").read_text() == "value\nafter value\n"


def test_no_game(package):
    for name in ("A.EXE", "DATA/MOVIE.AVI"):
        (package.game_dir / name).unlink()
    assert main([]) == 2
    assert "No files of Demo Game" in package.messages()


def test_no_game_folder(package, tmp_path):
    package.game_dir.rename(tmp_path / "gone")
    assert main([]) == 2
    assert "No files of Demo Game" in package.messages()


def test_wrong_edition(package):
    put(package.game_dir / "A.EXE", b"BAD!")
    assert main(["--prepare-only"]) == 2
    assert "Edition that works: 1.0" in package.messages() and "A.EXE" in package.messages()


def test_failing_patch(package):
    package.script("raise ValueError('bad luck')")
    assert main(["--prepare-only"]) == 3
    assert "bad luck" in package.messages()


def test_cannot_prepare(package):
    put(package.state, b"a file")
    assert main(["--prepare-only"]) == 3
    assert str(package.state) in package.messages()


def test_read_error(package, monkeypatch):
    def fail(*args):
        raise OSError(5, "Input/output error", "A.EXE")
    monkeypatch.setattr(game_module, "_hash_differs", fail)
    assert main(["--prepare-only"]) == 3
    assert "Input/output error: 'A.EXE'" in package.messages()


@pytest.mark.parametrize("text", [None, b"{", b"{}"])
def test_bad_game_json(package, text):
    (package.res / "game.json").unlink()
    if text:
        put(package.res / "game.json", text)
    assert main(["--prepare-only"]) == 3
    assert "game.json" in package.messages()


def test_unknown_option(package):
    assert main(["--no-such-option"]) == 3
    assert "--no-such-option" in package.messages()


def test_unexpected_error(package, monkeypatch):
    monkeypatch.setattr(main_module, "prepare", lambda *a: 1 / 0)
    assert main(["--prepare-only"]) == 3
    assert "division by zero" in package.messages()


def test_missing_runtime(package):
    assert main([]) == 4
    assert str(package.res / "runtime" / "scummvm") in package.messages()
    assert not (package.state / "scummvm.ini").exists()


def test_runtime_that_does_not_start(package):
    put(package.res / "runtime" / "scummvm", b"").chmod(0o644)
    assert main([]) == 4
    assert "Permission denied" in package.messages()


def test_unwritable_log(package):
    runtime(package, "exit 0")
    (package.state / "Demo-Game.log").mkdir(parents=True)
    assert main([]) == 3
    assert "Demo-Game.log" in package.messages()


def test_failing_before_step(package):
    runtime(package, "exit 0")
    (package.res / "fixes" / "scummvm.ini").unlink()
    assert main([]) == 3
    assert "scummvm.ini" in package.messages()


def test_translocated(package, monkeypatch):
    monkeypatch.setattr(main_module, "translocated", lambda: True)
    assert main([]) == 3
    assert "xattr -dr com.apple.quarantine" in package.messages()
    assert not package.state.exists()


def test_self_test(package):
    assert main(["--self-test"]) == 0
    put(package.res / "fixes" / "font.ttf", b"not a font")
    assert main(["--self-test"]) == 3
    assert "unknown file format" in package.messages()


@pytest.mark.parametrize("before, after", [("/orig", "/orig"), (None, None)])
def test_runtime_does_not_get_the_libraries_of_the_frozen_launcher(package, monkeypatch, before, after):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/launcher")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    if before:
        monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", before)
    main(["--prepare-only"])
    assert os.environ.get("LD_LIBRARY_PATH") == after
