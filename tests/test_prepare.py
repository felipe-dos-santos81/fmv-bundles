import ctypes
import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import FOLDER, GAME, PLAIN, put, sha

from fmvrun import prepare as prepare_module
from fmvrun import programs
from fmvrun.game import FileCheck, InputForm, NoGameFound, WrongEdition, message_for
from fmvrun.prepare import CannotPrepare, PatchFailed, inside, link_tree, prepare, run_patch


def run(env, game=GAME):
    return prepare(game, env.game_dir, env.res, lambda line: None)


def contents(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def case_sensitive(folder):
    put(folder / "probe", b"")
    sensitive = not (folder / "PROBE").exists()
    (folder / "probe").unlink()
    return sensitive


def no_links(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no links here")
    monkeypatch.setattr(os, "symlink", refuse)
    monkeypatch.setattr(os, "link", refuse)


# prepare

def test_patch_applied_and_source_untouched(env):
    before = contents(env.game_dir)
    p = run(env)
    assert (p.game, p.state, p.work, p.source, p.discs) == (GAME, env.state, env.state / "work", env.game_dir, {})
    assert contents(p.work) == {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie"}
    assert contents(env.game_dir) == before
    assert not (env.state / "work.tmp").exists()


def test_marker_contents(env):
    run(env)
    assert json.loads((env.state / "prepared.json").read_text()) == {
        "manifest_version": 1, "fixes": prepare_module._fixes_digest(env.res), "source": str(env.game_dir),
        "input": ["folder", "installed folder"], "discs": {}, "image_sizes": {}}


def test_second_launch_does_nothing(env, monkeypatch):
    first = run(env)
    before = (first.work / "A.EXE").stat().st_mtime_ns
    monkeypatch.setattr(prepare_module, "find_input", lambda *a, **k: pytest.fail("looked for the game again"))
    monkeypatch.setattr(prepare_module, "link_tree", lambda *a: pytest.fail("rebuilt"))
    assert run(env) == first
    assert (first.work / "A.EXE").stat().st_mtime_ns == before


def test_relative_game_dir(env, monkeypatch):
    monkeypatch.chdir(env.game_dir.parent)
    p = prepare(GAME, Path("game"), env.res, print)
    assert p.source == env.game_dir and (p.work / "DATA/MOVIE.AVI").read_bytes() == b"movie"


def test_source_moved_means_redo(env):
    run(env)
    moved = env.game_dir.rename(env.game_dir.with_name("other"))
    p = prepare(GAME, moved, env.res, print)
    assert p.source == moved and (p.work / "DATA/MOVIE.AVI").read_bytes() == b"movie"


@pytest.mark.parametrize("lose", [lambda d: d.rename(d.with_name("gone")), lambda d: (d / "A.EXE").unlink(),
                                  lambda d: (d / "A.EXE").write_bytes(b"longer")])
def test_lost_source_leaves_the_saves(env, lose):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    lose(env.game_dir)
    with pytest.raises((NoGameFound, WrongEdition)):
        run(env)
    assert (work / "SAVE.SAV").read_bytes() == b"mine" and (work / "A.EXE").read_bytes() == b"NEW!"


def test_plain_folder_game_has_no_copy(env):
    p = run(env, PLAIN)
    assert p.work == p.source == env.game_dir
    assert os.listdir(env.state) == ["prepared.json"]
    assert run(env, PLAIN) == p


@pytest.mark.parametrize("change", [{"patches": GAME.patches}, {"writable": ["*.SAV"]}])
def test_patches_or_writable_need_a_copy(env, change):
    assert run(env, replace(PLAIN, **change)).work == env.state / "work"


def test_interrupted_prepare_is_redone(env):
    put(env.state / "work.tmp" / "junk", b"x")
    p = run(env)
    assert not (env.state / "work.tmp").exists()
    assert (p.work / "A.EXE").exists() and not (p.work / "junk").exists()


def test_no_marker_means_redo(env):
    p = run(env)
    put(p.work / "A.EXE", b"half")
    (env.state / "prepared.json").unlink()
    assert (run(env).work / "A.EXE").read_bytes() == b"NEW!"


def test_no_work_means_redo(env):
    shutil.rmtree(run(env).work)
    assert (run(env).work / "A.EXE").read_bytes() == b"NEW!"


@pytest.mark.parametrize("text", [b"", b"\xff", b"{", b"[]", b"null", b"{}", b'{"manifest_version": 1}',
                                  b'{"manifest_version": 1, "source": 1, "input": [], "discs": {}}',
                                  b'{"manifest_version": 1, "source": "/", "input": ["folder", "x"], "discs": []}',
                                  b'{"manifest_version": 1, "source": "/", "input": ["folder", "installed folder"], '
                                  b'"discs": {}, "image_sizes": []}'])
def test_malformed_marker_means_redo(env, text):
    put(run(env).work / "SAVE.SAV", b"mine")
    put(env.state / "prepared.json", text)
    p = run(env)
    assert (p.work / "SAVE.SAV").read_bytes() == b"mine"
    assert json.loads((env.state / "prepared.json").read_text())["source"] == str(env.game_dir)


def test_other_input_form_means_redo(env):
    run(env)
    form = replace(GAME.inputs[0], label="another label")
    p = run(env, replace(GAME, inputs=[form]))
    assert json.loads((env.state / "prepared.json").read_text())["input"] == ["folder", "another label"]
    assert p.work.is_dir()


def test_recorded_discs_are_not_opened_again(env, monkeypatch):
    disc = put(env.game_dir / "demo.iso", b"disc")
    form = InputForm("images", "disc image", [FileCheck("A.DAT", 1, None, "DEMO1")], [])
    game = replace(PLAIN, inputs=[form])
    put(env.state / "work" / "x", b"")
    put(env.state / "prepared.json", json.dumps(
        {"manifest_version": 1, "fixes": prepare_module._fixes_digest(env.res), "source": str(env.game_dir),
         "input": ["images", "disc image"], "discs": {"DEMO1": str(disc)}, "image_sizes": {str(disc): 4}}).encode())
    monkeypatch.setattr(prepare_module, "find_input", lambda *a, **k: pytest.fail("opened again"))
    assert run(env, game).discs == {"DEMO1": disc}
    disc.unlink()
    with pytest.raises(pytest.fail.Exception, match="opened again"):
        run(env, game)


def test_newer_manifest_rebuilds_and_keeps_writable(env):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    put(work / "temp.txt", b"not writable")
    env.script("import sys; open(sys.argv[1] + '/A.EXE', 'wb').write(b'NEW2')")
    p = run(env, replace(GAME, manifest_version=2))
    assert contents(p.work) == {"A.EXE": b"NEW2", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie", "SAVE.SAV": b"mine"}
    assert not (env.state / "work.old").exists()


def change_patch(res):
    put(res / "fixes" / "patch.py", b"import sys; open(sys.argv[1] + '/A.EXE', 'wb').write(b'NEW2')")


@pytest.mark.parametrize("change", [
    change_patch,
    lambda res: put(res / "game.json", b"{ }"),
    lambda res: put(res / "fixes" / "sub" / "new.ini", b""),
    lambda res: (res / "fixes" / "data.ini").unlink(),
    lambda res: (res / "fixes" / "data.ini").rename(res / "fixes" / "other.ini"),
])
def test_changed_fixes_rebuild_and_keep_writable(env, change):
    put(env.res / "game.json", b"{}")
    put(env.res / "fixes" / "data.ini", b"1")
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    put(work / "temp.txt", b"not writable")
    change(env.res)
    p = run(env)
    assert (p.work / "SAVE.SAV").read_bytes() == b"mine" and not (p.work / "temp.txt").exists()
    assert (p.work / "A.EXE").read_bytes() == (b"NEW2" if change is change_patch else b"NEW!")
    put(p.work / "temp.txt", b"")
    assert (run(env).work / "temp.txt").exists()


def test_a_marker_without_the_fixes_means_redo(env):  # of an older launcher
    put(run(env).work / "SAVE.SAV", b"mine")
    marker = env.state / "prepared.json"
    data = json.loads(marker.read_text())
    del data["fixes"]
    put(marker, json.dumps(data).encode())
    put(env.state / "work" / "temp.txt", b"")
    assert contents(run(env).work).keys() == {"A.EXE", "A.EXE.orig", "DATA/MOVIE.AVI", "SAVE.SAV"}
    assert "fixes" in json.loads(marker.read_text())


def test_files_that_a_launch_may_create_are_not_fixes(env, monkeypatch):
    run(env)
    for name in ("__pycache__/patch.cpython-312.pyc", "sub/__pycache__/x.pyc", ".DS_Store"):
        put(env.res / "fixes" / name, b"x")
    for name in ("runtime/x", "shims/x.dll", "tools/x"):
        put(env.res / name, b"x")
    monkeypatch.setattr(prepare_module, "link_tree", lambda *a: pytest.fail("rebuilt"))
    run(env)


def test_failed_rebuild_for_new_fixes_is_tried_again(env):
    put(run(env).work / "SAVE.SAV", b"mine")
    env.script("raise SystemExit('broken')")
    with pytest.raises(PatchFailed):
        run(env)
    change_patch(env.res)
    p = run(env)
    assert (p.work / "A.EXE").read_bytes() == b"NEW2" and (p.work / "SAVE.SAV").read_bytes() == b"mine"


def test_kept_files_replace_the_players_in_any_case(env):
    put(env.game_dir / "data" / "game.ini", b"shipped")
    put(env.game_dir / "SAVES" / "sub" / "one.dat", b"shipped")
    game = replace(GAME, writable=["DATA/GAME.INI", "saves"])
    p = run(env, game)
    old = next(f for f in p.work.rglob("game.ini"))
    old.write_bytes(b"mine")
    old.rename(old.with_name("Game.ini"))
    put(p.work / "SAVES" / "sub" / "two.dat", b"mine")
    put(p.work / "SAVES" / "sub" / "one.dat", b"mine")
    p = run(env, replace(game, manifest_version=2))
    found = {k.lower(): v for k, v in contents(p.work).items()}
    assert found["data/game.ini"] == found["saves/sub/one.dat"] == found["saves/sub/two.dat"] == b"mine"
    assert [n for n in os.listdir(p.work / "DATA") if n.lower() == "game.ini"] == ["Game.ini"]
    assert contents(env.game_dir)["SAVES/sub/one.dat"] == b"shipped"


def test_saves_that_differ_only_in_case_are_all_kept(env, tmp_path):
    if not case_sensitive(tmp_path):
        pytest.skip("case-insensitive file system")
    work = run(env).work
    put(work / "ONE.SAV", b"1")
    put(work / "one.sav", b"2")
    p = run(env, replace(GAME, manifest_version=2))
    assert (p.work / "ONE.SAV").read_bytes() == b"1" and (p.work / "one.sav").read_bytes() == b"2"


def test_old_patched_file_is_not_kept(env):  # the whole folder is writable, so the patterns cover it
    game = replace(GAME, writable=["*"])
    put(run(env, game).work / "SAVE.SAV", b"mine")
    env.script("import sys; open(sys.argv[1] + '/A.EXE', 'wb').write(b'NEW2')")
    p = run(env, replace(game, manifest_version=2))
    assert (p.work / "A.EXE").read_bytes() == b"NEW2" and (p.work / "SAVE.SAV").read_bytes() == b"mine"


def test_newly_writable_dangling_link_is_not_kept(env):
    old = run(env).source
    moved = old.rename(old.with_name("other"))  # the links in work now dangle
    game = replace(GAME, manifest_version=2, writable=["DATA"])
    p = prepare(game, moved, env.res, print)
    assert (p.work / "DATA/MOVIE.AVI").read_bytes() == b"movie"


def test_writable_files_are_real(env):
    put(env.game_dir / "START.SAV", b"shipped")
    p = run(env)
    (p.work / "START.SAV").write_bytes(b"mine")
    assert (env.game_dir / "START.SAV").read_bytes() == b"shipped"


@pytest.mark.parametrize("link", [os.symlink, os.link])
def test_writable_files_that_a_step_linked_become_real(env, monkeypatch, link):
    monkeypatch.setitem(prepare_module.STEPS, "fake", lambda step, found, work, res, progress:
                        link(found.root / "DATA" / "MOVIE.AVI", work / "B.SAV"))
    form = replace(GAME.inputs[0], assemble=[{"fake": 1}])
    p = run(env, replace(GAME, inputs=[form]))
    (p.work / "B.SAV").write_bytes(b"mine")
    assert (env.game_dir / "DATA" / "MOVIE.AVI").read_bytes() == b"movie"
    assert "work.tmp" not in os.listdir(env.state)


def test_steps_build_the_copy_of_other_forms(env, monkeypatch):
    put(env.game_dir / "setup.exe", b"installer")
    seen = []

    def step(step, found, work, res, progress):
        seen.append((step, found.root, work, res))
        put(work / "A.EXE", b"OLD!")

    monkeypatch.setitem(prepare_module.STEPS, "fake", step)
    form = InputForm("gog-installer", "installer", [FileCheck("setup.exe", 9)], [{"fake": "setup.exe"}])
    p = run(env, replace(GAME, inputs=[form]))
    assert seen == [({"fake": "setup.exe"}, env.game_dir, env.state / "work.tmp", env.res)]
    assert contents(p.work) == {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!"}


def from_game(env, *steps, **changes):
    form = replace(FOLDER, assemble=[{"to": "MDM", **step} for step in steps])
    patches = [{**GAME.patches[0], "dir": "MDM"}]
    return run(env, replace(GAME, **{"inputs": [form], "patches": patches, **changes}))


def paths_of(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir())


@pytest.mark.parametrize("above", [".", "my disc"])
def test_from_game(env, above):
    put(env.game_dir / "E3" / "CLIP.MPG", b"press")
    put(env.game_dir / "put your game here.txt", b"")
    if above != ".":
        env.game_dir.rename(env.game_dir.with_name("aside"))
        env.game_dir.mkdir()
        env.game_dir.with_name("aside").rename(env.game_dir / above)
    work = from_game(env, {"from_game": "", "skip": ["e3"]}).work
    assert paths_of(work) == ["MDM/A.EXE", "MDM/A.EXE.orig", "MDM/DATA/MOVIE.AVI"]  # nothing at the top
    assert (work / "MDM/A.EXE").read_bytes() == b"NEW!"
    assert (env.game_dir / above / "A.EXE").read_bytes() == b"OLD!"
    assert (work / "MDM/DATA/MOVIE.AVI").is_symlink()


def test_from_game_copies_the_folder_of_a_wine_game(env):
    work = from_game(env, {"from_game": ""}, family="wine", family_config={"dir": "MDM"}).work
    assert not [p for p in work.rglob("*") if p.is_symlink()]


def test_from_game_spelling(env):
    """Of the patches, else of the manifest, else the player's."""
    (env.game_dir / "A.EXE").rename(env.game_dir / "a.exe")
    (env.game_dir / "DATA").rename(env.game_dir / "Data")
    (env.game_dir / "Data/MOVIE.AVI").rename(env.game_dir / "Data/movie.avi")
    put(env.game_dir / "other.txt", b"")
    assert paths_of(from_game(env, {"from_game": ""}).work) == [
        "MDM/A.EXE", "MDM/A.EXE.orig", "MDM/DATA/MOVIE.AVI", "MDM/other.txt"]


def test_from_game_of_a_path(env):
    work = from_game(env, {"from_game": "data", "to": "c"}, {"from_game": "DATA/movie.avi", "to": "INTRO.AVI"},
                     patches=[]).work
    assert paths_of(work) == ["INTRO.AVI", "c/MOVIE.AVI"]


@pytest.mark.parametrize("step, reason", [
    ({"from_game": "NONE"}, "NONE"), ({"from_game": "../x"}, r"\.\./x"), ({"from_game": "/etc"}, "/etc"),
    ({"from_game": "", "to": "../x"}, r"\.\./x"), ({"from_game": "", "to": "/x"}, "/x"),
    ({"from_game": "A.EXE", "to": "."}, "folder")])
def test_bad_from_game(env, step, reason):
    with pytest.raises(CannotPrepare, match=reason):
        from_game(env, step)
    assert not (env.state / "work").exists() and not (env.state / "x").exists()


def test_unknown_step_raises_cannot_prepare(env):
    form = replace(GAME.inputs[0], assemble=[{"brew": "x"}])
    with pytest.raises(CannotPrepare, match="brew"):
        run(env, replace(GAME, inputs=[form]))
    assert not (env.state / "work").exists()


@pytest.mark.parametrize("rel", ["/etc/x", "../x", "a/../../x", "C:/x", "a\\x", "", "./x", 1, None])
def test_inside_rejects_unsafe_paths(tmp_path, rel):
    with pytest.raises(CannotPrepare):
        inside(tmp_path, rel)


def test_inside_accepts_relative_paths(tmp_path):
    assert inside(tmp_path, "c/RIPPER") == tmp_path / "c" / "RIPPER" and inside(tmp_path, ".") == tmp_path


def test_unwritable_state_raises_cannot_prepare(env):
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("folder modes do not stop this user")
    env.state.mkdir(parents=True)
    env.state.chmod(0o500)
    try:
        with pytest.raises(CannotPrepare) as e:
            run(env)
    finally:
        env.state.chmod(0o700)
    assert e.value.path == env.state and str(env.state) in message_for(e.value, GAME)


def test_state_path_that_is_a_file_raises_cannot_prepare(env):
    put(env.state, b"")
    for game in (GAME, PLAIN):
        with pytest.raises(CannotPrepare):
            run(env, game)


def test_full_disk_raises_cannot_prepare_and_leaves_the_saves(env, monkeypatch):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")

    def full(*args):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    monkeypatch.setattr(shutil, "copyfile", full)
    with pytest.raises(CannotPrepare) as e:
        run(env, replace(GAME, manifest_version=2))
    assert os.strerror(errno.ENOSPC) in str(e.value) and str(env.state) in str(e.value)
    assert (work / "SAVE.SAV").read_bytes() == b"mine" and (work / "A.EXE").read_bytes() == b"NEW!"


def test_paths_with_spaces_and_accents(env):
    put(env.game_dir / "SAVE ção.SAV", b"s")
    moved = env.game_dir.parent / "Jogos Antigos (FMV) ção [1]" / "game"
    moved.parent.mkdir()
    env.game_dir.rename(moved)
    p = prepare(GAME, moved, env.res, print)
    assert (p.work / "A.EXE").read_bytes() == b"NEW!" and (p.work / "DATA/MOVIE.AVI").read_bytes() == b"movie"
    assert (p.work / "SAVE ção.SAV").read_bytes() == b"s"
    assert prepare(GAME, moved, env.res, print) == p


# a kill at any moment of a rebuild

class Killed(BaseException):
    pass


def run_killed_at(line, env, game):
    """Run prepare and raise before the given executed line of prepare.py or shutil; True if it was reached."""
    files = {prepare_module.__file__, shutil.__file__}
    count = 0

    def trace(frame, event, arg):
        nonlocal count
        if frame.f_code.co_filename not in files:
            return None
        if event == "line":
            count += 1
            if count == line:
                raise Killed
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        run(env, game)
    except BaseException:  # a finally of shutil.rmtree can turn Killed into an OSError
        if count < line:
            raise
        return True
    finally:
        sys.settrace(previous)
    return False


def test_killed_rebuild_never_loses_saves(env):
    newer = replace(GAME, manifest_version=2)
    line = 0
    while True:
        line += 1
        shutil.rmtree(env.state, ignore_errors=True)
        put(run(env).work / "SAVE.SAV", b"mine")
        killed = run_killed_at(line, env, newer)
        kept = [d for d in ("work", "work.old") if (env.state / d / "SAVE.SAV").is_file()]
        assert kept, f"no save after a kill at line {line}"
        assert (env.state / kept[0] / "SAVE.SAV").read_bytes() == b"mine"
        p = run(env, newer)
        assert contents(p.work) == {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie",
                                    "SAVE.SAV": b"mine"}
        assert sorted(os.listdir(env.state)) == ["prepared.json", "work"]
        if not killed:
            break
    assert line > 100


def test_work_set_aside_comes_back_when_the_game_is_gone(env):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    work.rename(env.state / "work.old")  # killed between the two renames
    shutil.rmtree(env.game_dir)
    with pytest.raises(NoGameFound):
        run(env)
    assert (work / "SAVE.SAV").read_bytes() == b"mine"


def test_killed_rebuild_never_leaves_a_marker_of_another_source(env):
    other = Path(shutil.copytree(env.game_dir, env.game_dir.with_name("other")))
    hidden = env.game_dir.with_name("hidden")
    line, killed = 0, True
    while killed:
        line += 1
        shutil.rmtree(env.state, ignore_errors=True)
        run(env)
        env.game_dir.rename(hidden)
        killed = run_killed_at(line, replace(env, game_dir=other), GAME)
        hidden.rename(env.game_dir)
        marker, movie = env.state / "prepared.json", env.state / "work" / "DATA" / "MOVIE.AVI"
        if marker.exists() and movie.parent.exists():
            assert movie.resolve().parents[1] == Path(json.loads(marker.read_text())["source"])
    assert line > 100


# folders and files that resist deletion

NEWER = replace(GAME, manifest_version=2)


@pytest.fixture
def modes(tmp_path):
    """Makes folders read-only and gives the permission back at the end, so that pytest can delete them."""
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("folder modes do not stop this user")
    yield lambda path, mode=0o555: path.chmod(mode)
    for folder, names, _ in os.walk(tmp_path):
        for name in names:
            path = Path(folder) / name
            if not path.is_symlink():
                path.chmod(0o755)


def test_read_only_folder_in_the_old_work(env, modes):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    modes(put(work / "locked" / "sub" / "x", b"x").parent)
    modes(work / "locked")
    p = run(env, NEWER)
    assert (p.work / "SAVE.SAV").read_bytes() == b"mine"
    assert sorted(os.listdir(env.state)) == ["prepared.json", "work"]
    assert run(env, NEWER) == p


@pytest.mark.parametrize("mode", [0o555, 0o000])
def test_read_only_folder_in_a_left_over_copy(env, modes, mode):
    modes(put(env.state / "work.tmp" / "locked" / "sub" / "x", b"x").parent, 0o555)
    modes(env.state / "work.tmp" / "locked", mode)
    modes(env.state / "work.tmp")
    p = run(env)
    assert sorted(os.listdir(env.state)) == ["prepared.json", "work"] and (p.work / "A.EXE").exists()


def test_deleting_never_changes_the_players_modes(env, modes, tmp_path):
    read_only = put(tmp_path / "elsewhere" / "x", b"x")
    read_only.chmod(0o444)
    modes(read_only.parent)
    (env.game_dir / "A.EXE").chmod(0o444)
    tmp = put(env.state / "work.tmp" / "locked" / "own", b"x").parent
    (tmp / "folder").symlink_to(read_only.parent)
    (tmp / "file").symlink_to(read_only)
    os.link(env.game_dir / "A.EXE", tmp / "hard")
    (tmp / "own").chmod(0o444)
    modes(tmp)
    run(env)
    assert not (env.state / "work.tmp").exists()
    paths = (read_only, read_only.parent, env.game_dir / "A.EXE")
    assert [p.stat().st_mode & 0o777 for p in paths] == [0o444, 0o555, 0o444]


def undeletable(monkeypatch, name):
    real = shutil.rmtree

    def refuse(path, *args, **kwargs):
        if Path(path).name == name:
            raise PermissionError(errno.EACCES, "in use", str(path))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(shutil, "rmtree", refuse)


def test_old_work_that_cannot_be_deleted_does_not_stop_the_launch(env, monkeypatch):
    put(run(env).work / "SAVE.SAV", b"mine")
    with monkeypatch.context() as m:
        undeletable(m, "work.old")
        p = run(env, NEWER)
        assert (p.work / "SAVE.SAV").read_bytes() == b"mine" and (env.state / "work.old").exists()
        assert run(env, NEWER) == p
        with pytest.raises(CannotPrepare, match="in use"):  # a rebuild needs the name; nothing is lost
            run(env, replace(GAME, manifest_version=3))
        assert (p.work / "SAVE.SAV").read_bytes() == b"mine" and run(env, NEWER) == p
    run(env, NEWER)
    assert not (env.state / "work.old").exists()


def test_left_over_copy_that_cannot_be_deleted_does_not_stop_a_prepared_game(env, monkeypatch):
    p = run(env)
    put(env.state / "work.tmp" / "x", b"")
    undeletable(monkeypatch, "work.tmp")
    assert run(env) == p


def test_half_deleted_old_work_is_not_taken_for_a_complete_one(env):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    work.rename(env.state / "work.old")
    (env.state / "work.old" / "A.EXE").unlink()
    p = run(env)
    assert (p.work / "A.EXE").read_bytes() == b"NEW!" and (p.work / "SAVE.SAV").read_bytes() == b"mine"


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_failed_build_leaves_no_copy(env, monkeypatch, cleanup_fails):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    real = prepare_module.link_tree

    def full(*args):
        real(*args)
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    monkeypatch.setattr(prepare_module, "link_tree", full)
    if cleanup_fails:
        undeletable(monkeypatch, "work.tmp")
    with pytest.raises(CannotPrepare, match=os.strerror(errno.ENOSPC)):
        run(env, NEWER)
    assert (env.state / "work.tmp").exists() == cleanup_fails
    assert (work / "SAVE.SAV").read_bytes() == b"mine" and (work / "A.EXE").read_bytes() == b"NEW!"


def test_failed_patch_leaves_no_copy(env):
    env.script("assert False, 'bad'")
    with pytest.raises(PatchFailed, match="bad"):
        run(env)
    assert os.listdir(env.state) == []


def test_failed_swap_keeps_the_saves(env, monkeypatch):
    put(run(env).work / "SAVE.SAV", b"mine")
    real = Path.rename

    def refuse(self, target):
        if self.name == "work.tmp":
            raise PermissionError(errno.EACCES, "in use")
        return real(self, target)
    with monkeypatch.context() as m:
        m.setattr(Path, "rename", refuse)
        with pytest.raises(CannotPrepare, match="in use"):
            run(env, NEWER)
    assert (run(env, NEWER).work / "SAVE.SAV").read_bytes() == b"mine"


def test_kept_saves_are_on_the_disk_before_the_old_ones_go(env, monkeypatch):
    work = run(env).work
    put(work / "SAVE.SAV", b"mine")
    put(work / "SLOT" / "1" / "B.SAV", b"mine")
    synced, checked, fsync, remove = set(), [], os.fsync, prepare_module._remove

    def spy(fd):
        fsync(fd)
        synced.add(os.fstat(fd).st_ino)

    def check(path):
        if path.name == "work.old" and path.exists():
            kept = [work / "SAVE.SAV", work / "SLOT" / "1" / "B.SAV"]
            if os.name != "nt":
                kept += [work / "SLOT" / "1", work / "SLOT", work, env.state]
            checked.append([p for p in kept if p.stat().st_ino not in synced])
        remove(path)
    monkeypatch.setattr(os, "fsync", spy)
    monkeypatch.setattr(prepare_module, "_remove", check)
    run(env, NEWER)
    assert checked == [[]] and not (env.state / "work.old").exists()


@pytest.mark.skipif(os.name == "nt", reason="folders are not synced")
@pytest.mark.parametrize("code, folder, fails", [
    (errno.EIO, False, True), (errno.EIO, True, True), (errno.EINVAL, True, False), (errno.ENOTSUP, True, False),
    (errno.EBADF, True, False), (errno.EBADF, False, True)])
def test_saves_that_cannot_be_written_to_the_disk(env, monkeypatch, code, folder, fails):
    put(run(env).work / "SAVE.SAV", b"mine")

    def fail(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) == folder:
            raise OSError(code, os.strerror(code))
    with monkeypatch.context() as m:
        m.setattr(os, "fsync", fail)
        if fails:
            with pytest.raises(CannotPrepare, match=os.strerror(code)):
                run(env, NEWER)
            assert any((env.state / d / "SAVE.SAV").is_file() for d in ("work", "work.old"))
        else:  # the file system cannot do it for folders
            run(env, NEWER)
    assert (run(env, NEWER).work / "SAVE.SAV").read_bytes() == b"mine"


@pytest.fixture
def unsynced(env, monkeypatch):
    """fsync fails: unsynced(folder) for that folder, unsynced() for everything."""
    def start(folder=None):
        def fail(fd):
            if folder is None or os.fstat(fd).st_ino == folder.stat().st_ino:
                raise OSError(errno.EIO, os.strerror(errno.EIO))
        monkeypatch.setattr(os, "fsync", fail)
    if os.name == "nt":
        pytest.skip("folders are not synced")
    return start


def test_first_launch_syncs_nothing(env, unsynced):
    unsynced()
    assert run(env).work == env.state / "work"


def test_old_work_is_kept_until_the_swap_is_on_the_disk(env, unsynced, monkeypatch):
    put(run(env).work / "SAVE.SAV", b"mine")
    with monkeypatch.context() as m:
        real = os.fsync
        unsynced(env.state)
        p = run(env, NEWER)
        put(p.work / "SAVE.SAV", b"later")
        for _ in range(3):  # no launch is refused, and the old copy never replaces the newer one
            assert run(env, NEWER) == p and (p.work / "SAVE.SAV").read_bytes() == b"later"
            assert (env.state / "work.old" / "SAVE.SAV").read_bytes() == b"mine"
        with pytest.raises(CannotPrepare) as e:  # a rebuild needs the name
            run(env, replace(GAME, manifest_version=3))
        assert str(env.state / "work.old") in str(e.value) and os.strerror(errno.EIO) in str(e.value)
        assert run(env, NEWER) == p and (p.work / "SAVE.SAV").read_bytes() == b"later"
        m.setattr(os, "fsync", real)
        work = run(env, replace(GAME, manifest_version=3)).work
    assert (work / "SAVE.SAV").read_bytes() == b"later" and not (env.state / "work.old").exists()


def test_killed_before_the_old_work_is_deleted(env, unsynced, monkeypatch):
    work = run(env).work
    put(env.state / "work.old" / "SAVE.SAV", b"mine")
    with monkeypatch.context() as m:
        real = os.fsync
        unsynced(env.state)
        assert run(env).work == work and (env.state / "work.old" / "SAVE.SAV").exists()
        synced = []
        m.setattr(os, "fsync", lambda fd: (real(fd), synced.append(os.fstat(fd).st_ino)))
        run(env)
    assert synced == [env.state.stat().st_ino] and not (env.state / "work.old").exists()


# the innoextract step

@pytest.fixture
def installer(env, monkeypatch, tmp_path):
    """The installer of GAME in game/; tool() sets what innoextract does in the folder that it unpacks to."""
    if os.name == "nt":
        pytest.skip("the fake innoextract is a shell script")
    monkeypatch.setattr(programs, "system", lambda: "linux")
    shutil.rmtree(env.game_dir)
    put(env.game_dir / "setup_demo.exe", b"installer")
    put(env.game_dir / "setup_demo-1.bin", b"part")
    env.game = replace(GAME, inputs=[
        FOLDER, InputForm("gog-installer", "GOG installer", [FileCheck("setup_demo.exe", 9, sha(b"installer")),
                                                             FileCheck("setup_demo-1.bin", 4)],
                          [{"innoextract": "setup_demo.exe"}])])
    env.log = tmp_path / "innoextract.log"

    def tool(code):
        text = f'#!/bin/sh\nprintf "%s\\n" "$@" > "{env.log}"\ncd "$4" || exit 9\n{code}\n'
        put(env.res / "tools" / "innoextract", text.encode()).chmod(0o755)
    env.tool = tool
    return env


def unpack(folder, exe="A.EXE", movie="DATA/MOVIE.AVI", text="OLD!"):
    return f'mkdir -p "{folder}/$(dirname {movie})"; cd "{folder}"; printf {text} > {exe}; printf movie > {movie}; cd "$4"\n'


PATCHED = {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie"}


def test_innoextract_command(installer):
    before = contents(installer.game_dir)
    installer.tool(unpack("app"))
    p = run(installer, installer.game)
    argv = installer.log.read_text().splitlines()
    assert argv[:3] + argv[4:] == ["--gog", "-s", "-d", str(installer.game_dir / "setup_demo.exe")]
    assert Path(argv[3]).parent == installer.state / "work.tmp"
    assert contents(p.work) == PATCHED and not any(f.is_symlink() for f in p.work.rglob("*"))
    assert contents(installer.game_dir) == before
    installer.tool("exit 1")
    assert run(installer, installer.game) == p


@pytest.mark.parametrize("step", [{}, {"subdir": "app"}])
@pytest.mark.parametrize("folder", ["app", "."])
def test_innoextract_finds_the_folder_of_the_game(installer, folder, step):
    installer.tool(unpack(folder) + "mkdir -p app tmp; echo x > app/readme.txt; echo x > tmp/x")
    form = replace(installer.game.inputs[1], assemble=[{"innoextract": "SETUP_demo.exe", **step}])
    found = contents(run(installer, replace(installer.game, inputs=[FOLDER, form])).work)
    assert PATCHED.items() <= found.items() and ("readme.txt" in found) == (folder == "app")


def test_innoextract_skips_a_folder_with_other_contents(installer):
    installer.tool(unpack("app", text="ELSE") + unpack("."))
    assert PATCHED.items() <= contents(run(installer, installer.game).work).items()


def test_innoextract_subdir_goes_first(installer):
    installer.tool(unpack("app/inner") + "echo x > app/inner/EXTRA;" + unpack("app"))
    form = replace(installer.game.inputs[1], assemble=[{"innoextract": "setup_demo.exe", "subdir": "app/inner"}])
    assert "EXTRA" in contents(run(installer, replace(installer.game, inputs=[FOLDER, form])).work)


def test_innoextract_subdir_that_is_missing_is_refused(installer):
    installer.tool(unpack("app"))
    form = replace(installer.game.inputs[1], assemble=[{"innoextract": "setup_demo.exe", "subdir": "nowhere"}])
    with pytest.raises(CannotPrepare, match="setup_demo.exe.*nowhere"):
        run(installer, replace(installer.game, inputs=[FOLDER, form]))
    assert os.listdir(installer.state) == []


def test_innoextract_warnings_are_logged(installer):
    installer.tool(unpack("app") + "echo 'Warning: odd header' >&2; echo second")
    lines = []
    prepare(installer.game, installer.game_dir, installer.res, lines.append)
    assert "innoextract: Warning: odd header" in lines and "innoextract: second" in lines


def test_innoextract_uses_manifest_spelling(installer):
    installer.tool(unpack("app", "a.exe", "data/Movie.avi"))
    assert contents(run(installer, installer.game).work) == PATCHED


@pytest.mark.parametrize("folder, text", [("app", "ELSE"), ("app", "LONGER"), ("elsewhere", "x")])
def test_innoextract_result_must_be_the_game(installer, folder, text):
    installer.tool(unpack(folder, text=text))
    with pytest.raises(CannotPrepare, match="setup_demo.exe"):
        run(installer, installer.game)
    assert os.listdir(installer.state) == []


def test_innoextract_names_the_file_that_differs(installer):
    installer.tool(unpack("app", text="ELSE"))
    with pytest.raises(CannotPrepare, match="A.EXE: hash"):
        run(installer, installer.game)


@pytest.mark.parametrize("folder", ["app", "."])
def test_innoextract_without_a_folder_form(installer, folder):
    installer.tool(unpack(folder))
    game = replace(installer.game, inputs=installer.game.inputs[1:])
    assert contents(run(installer, game).work) == PATCHED


def test_innoextract_failure_shows_its_last_lines(installer):
    installer.tool("seq 1 500; echo disk full >&2; exit 2")
    with pytest.raises(CannotPrepare, match="(?s)status 2.*\n500\ndisk full") as e:
        run(installer, installer.game)
    assert "\n100\n" not in str(e.value) and os.listdir(installer.state) == []


def test_innoextract_failure_keeps_the_saves(installer):
    installer.tool(unpack("app"))
    work = run(installer, installer.game).work
    put(work / "SAVE.SAV", b"mine")
    installer.tool(unpack("app") + "exit 2")
    with pytest.raises(CannotPrepare):
        run(installer, replace(installer.game, manifest_version=2))
    assert (work / "SAVE.SAV").read_bytes() == b"mine" and (work / "A.EXE").read_bytes() == b"NEW!"
    installer.tool(unpack("app"))
    work = run(installer, replace(installer.game, manifest_version=2)).work
    assert contents(work) == {**PATCHED, "SAVE.SAV": b"mine"}


def test_innoextract_missing(installer):
    with pytest.raises(CannotPrepare, match="innoextract"):
        run(installer, installer.game)
    assert os.listdir(installer.state) == []


def test_innoextract_of_a_file_that_is_not_there(installer):
    installer.tool(unpack("app"))
    form = replace(installer.game.inputs[1], assemble=[{"innoextract": "other.exe"}])
    with pytest.raises(CannotPrepare, match="other.exe"):
        run(installer, replace(installer.game, inputs=[FOLDER, form]))


def test_innoextract_progress(installer, monkeypatch):
    monkeypatch.setattr(programs, "PROGRESS_SECONDS", 0.05)
    installer.tool("sleep 0.5\n" + unpack("app"))
    lines = []
    prepare(installer.game, installer.game_dir, installer.res, lines.append)
    assert len([line for line in lines if "Unpacking setup_demo.exe" in line]) > 2


def test_innoextract_on_windows(installer, monkeypatch):
    calls, flags, real = [], [], programs.subprocess.Popen
    kernel32 = type("K", (), {"SetDllDirectoryW": staticmethod(calls.append)})
    monkeypatch.setattr(ctypes, "windll", type("W", (), {"kernel32": kernel32}), raising=False)
    monkeypatch.setattr(programs, "system", lambda: "windows")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", "/launcher", raising=False)
    monkeypatch.setattr(programs.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)

    def start(argv, creationflags, **options):
        flags.append(creationflags)
        assert calls == [None]
        return real(argv, **options)
    monkeypatch.setattr(programs.subprocess, "Popen", start)
    installer.tool(unpack("app"))
    (installer.res / "tools" / "innoextract").rename(installer.res / "tools" / "innoextract.exe")
    assert contents(run(installer, installer.game).work) == PATCHED
    assert flags == [0x08000000] and calls == [None, "/launcher"]  # the patch scripts need the launcher's libraries


def test_interrupted_innoextract_is_stopped(installer, monkeypatch):
    monkeypatch.setattr(programs, "PROGRESS_SECONDS", 0.2)
    installer.tool("exec sleep 60")

    def progress(line):
        if "seconds" in line:
            raise KeyboardInterrupt
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        prepare(installer.game, installer.game_dir, installer.res, progress)
    assert time.monotonic() - started < 30


# link_tree

def test_patched_file_outside_the_manifest_gets_the_patch_spelling(env):
    put(env.game_dir / "data" / "b.exe", b"OLD!")
    env.script("import sys; open(sys.argv[1] + '/B.EXE', 'wb').write(b'NEW!')")
    game = replace(GAME, patches=[{"script": "patch.py", "dir": "Data", "files": {"B.EXE": sha(b"OLD!")}}])
    found = contents(run(env, game).work)  # the manifest has DATA/MOVIE.AVI
    assert found == {"A.EXE": b"OLD!", "Data/B.EXE": b"NEW!", "Data/B.EXE.orig": b"OLD!", "Data/MOVIE.AVI": b"movie"}


def test_patch_spelling_wins_over_the_manifest(env):
    env.script("import sys; open(sys.argv[1] + '/a.Exe', 'wb').write(b'NEW!')")
    game = replace(GAME, patches=[{"script": "patch.py", "dir": ".", "files": {"a.Exe": sha(b"OLD!")}}])
    assert contents(run(env, game).work) == {"a.Exe": b"NEW!", "a.Exe.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie"}


def test_link_tree_uses_manifest_spelling(env):
    put(env.game_dir / "resmap.000", b"map")
    put(env.game_dir / "video" / "intro.vmd", b"v")
    put(env.game_dir / "video" / "Extra.txt", b"x")
    link_tree(env.game_dir, env.state, names={"resmap.000": "RESMAP.000", "video/intro.vmd": "Video/INTRO.vmd"})
    assert {"RESMAP.000", "Video/INTRO.vmd", "Video/Extra.txt", "A.EXE"} <= contents(env.state).keys()
    assert "resmap.000" not in os.listdir(env.state)


def test_prepare_uses_manifest_spelling(env):
    (env.game_dir / "A.EXE").rename(env.game_dir / "x")
    (env.game_dir / "x").rename(env.game_dir / "a.exe")
    (env.game_dir / "DATA").rename(env.game_dir / "y")
    (env.game_dir / "y").rename(env.game_dir / "data")
    assert contents(run(env).work) == {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie"}


def test_link_tree_takes_the_file_that_was_verified(env, tmp_path):  # the same choice as game.resolve
    if not case_sensitive(tmp_path):
        pytest.skip("case-insensitive file system")
    put(env.game_dir / "a.exe", b"else")
    put(env.game_dir / "A.exe", b"else")
    put(env.game_dir / "data" / "movie.avi", b"other")
    put(env.game_dir / "Data" / "MOVIE.AVI", b"other")
    assert contents(run(env).work) == {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie"}


def test_link_tree_prefers_the_manifest_spelling(env, tmp_path):
    if not case_sensitive(tmp_path):
        pytest.skip("case-insensitive file system")
    for name in ("X.DAT", "x.dat", "x.DAT"):
        put(env.game_dir / name, name.encode())
    link_tree(env.game_dir, env.state, names={"x.dat": "x.dat"})
    assert contents(env.state)["x.dat"] == b"x.dat" and len(os.listdir(env.state)) == 3  # A.EXE, DATA, x.dat


def test_link_tree_file_and_folder_of_one_name(env, tmp_path):
    if not case_sensitive(tmp_path):
        pytest.skip("case-insensitive file system")
    put(env.game_dir / "a.exe" / "x", b"x")
    put(env.game_dir / "data", b"x")
    assert contents(run(env).work) == {"A.EXE": b"NEW!", "A.EXE.orig": b"OLD!", "DATA/MOVIE.AVI": b"movie"}


def test_link_tree_links_by_default_and_copies_patterns(env):
    put(env.game_dir / "c" / "Ripper" / "ONE.SAV", b"1")
    put(env.game_dir / "c" / "Ripper" / "x.dat", b"2")
    put(env.game_dir / "Saves" / "sub" / "x", b"3")
    link_tree(env.game_dir, env.state, copy=["c/RIPPER/*.sav", "saves"])
    links = {p.relative_to(env.state).as_posix() for p in env.state.rglob("*") if p.is_symlink()}
    assert links == {"A.EXE", "DATA/MOVIE.AVI", "c/Ripper/x.dat"}
    assert contents(env.state) == contents(env.game_dir)


def test_link_tree_falls_back_to_hard_link(env, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no symbolic links")
    monkeypatch.setattr(os, "symlink", refuse)
    link_tree(env.game_dir, env.state)
    assert os.path.samefile(env.state / "A.EXE", env.game_dir / "A.EXE") and not (env.state / "A.EXE").is_symlink()


def test_patch_never_writes_through_a_hard_link(env, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no symbolic links")
    monkeypatch.setattr(os, "symlink", refuse)
    put(env.game_dir / "A.EXE.orig", b"own")
    before = contents(env.game_dir)
    assert (run(env).work / "A.EXE").read_bytes() == b"NEW!"
    assert contents(env.game_dir) == before


def test_link_tree_falls_back_to_copy(env, monkeypatch):
    no_links(monkeypatch)
    link_tree(env.game_dir, env.state)
    assert contents(env.state) == contents(env.game_dir)
    assert not os.path.samefile(env.state / "A.EXE", env.game_dir / "A.EXE")


def test_read_only_file_is_copied_writable_and_never_hard_linked(env, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no symbolic links")
    monkeypatch.setattr(os, "symlink", refuse)
    (env.game_dir / "A.EXE").chmod(0o555)
    link_tree(env.game_dir, env.state)
    (env.state / "A.EXE").write_bytes(b"x")
    if os.name == "posix":
        assert (env.state / "A.EXE").stat().st_mode & 0o777 == 0o755
    assert (env.game_dir / "A.EXE").read_bytes() == b"OLD!"


def test_link_tree_skips_placeholder_and_dotfiles(env):
    for name in ("PUT YOUR GAME HERE.txt", ".DS_Store", "._A.EXE", ".Trashes/x"):
        put(env.game_dir / name, b"")
    link_tree(env.game_dir, env.state)
    assert contents(env.state).keys() == {"A.EXE", "DATA/MOVIE.AVI"}


def test_link_tree_follows_folder_links_but_not_cycles(env, tmp_path):
    put(tmp_path / "elsewhere" / "disc" / "x", b"x")
    (tmp_path / "elsewhere" / "disc" / "again").symlink_to(tmp_path / "elsewhere" / "disc")
    (env.game_dir / "CD").symlink_to(tmp_path / "elsewhere")
    (env.game_dir / "CD2").symlink_to(tmp_path / "elsewhere")
    (env.game_dir / "DATA" / "up").symlink_to(env.game_dir)
    (env.game_dir / "top").symlink_to(tmp_path)        # holds both the game and the state folder
    (env.game_dir / "gone").symlink_to(tmp_path / "nothing")
    put(env.state / "old", b"")
    (env.game_dir / "state").symlink_to(env.state.parent)
    work = env.state / "work.tmp"
    link_tree(env.game_dir, work)
    assert contents(work).keys() == {"A.EXE", "DATA/MOVIE.AVI", "CD/disc/x", "CD2/disc/x"}
    assert not any(p.is_symlink() and p.is_dir() for p in work.rglob("*"))


def test_linked_file_of_the_player_is_not_written_through(env, tmp_path):
    real = put(tmp_path / "elsewhere.exe", b"OLD!")
    (env.game_dir / "A.EXE").unlink()
    (env.game_dir / "A.EXE").symlink_to("../elsewhere.exe")
    assert (run(env).work / "A.EXE").read_bytes() == b"NEW!"
    assert real.read_bytes() == b"OLD!" and (env.game_dir / "A.EXE").is_symlink()


# run_patch

@pytest.fixture
def work(env):
    return put(env.state / "w" / "A.EXE", b"OLD!").parent


def test_wrong_bytes_patch_fails(env):
    put(env.game_dir / "A.EXE", b"ELSE")
    ran = env.res / "ran"
    env.script(f"open({str(ran)!r}, 'w')")
    form = replace(GAME.inputs[0], identify=[FileCheck("A.EXE", 4)])  # name and size only
    with pytest.raises(PatchFailed) as e:
        run(env, replace(GAME, inputs=[form]))
    assert not ran.exists() and not (env.state / "work").exists()
    assert "A.EXE" in message_for(e.value, GAME)


def test_missing_file_patch_fails(env, work):
    with pytest.raises(PatchFailed, match="B.EXE"):
        run_patch(env.script(""), work, {"B.EXE": sha(b"OLD!")})


def test_missing_script_patch_fails(env, work):
    with pytest.raises(PatchFailed):
        run_patch(env.res / "fixes" / "none.py", work, {"A.EXE": sha(b"OLD!")})


@pytest.mark.parametrize("text", ["assert False, 'bad'", "raise FileNotFoundError('bad')", "import sys; sys.exit('bad')",
                                  "raise SystemExit(3)", "1 +"])
def test_script_failure_is_patch_failed(env, text):
    env.script(text)
    argv, main, cwd = list(sys.argv), sys.modules["__main__"], os.getcwd()
    with pytest.raises(PatchFailed) as e:
        run(env)
    assert "patch.py" in message_for(e.value, GAME)
    assert (sys.argv, sys.modules["__main__"], os.getcwd()) == (argv, main, cwd)
    assert not (env.state / "work").exists() and not (env.state / "prepared.json").exists()
    env.script("import sys; sys.exit(0)")
    assert (run(env).work / "A.EXE").read_bytes() == b"OLD!"


def test_patch_failure_names_the_reason(env):
    env.script("import sys; sys.exit('not RIPPER.EXE 1.05')")
    with pytest.raises(PatchFailed, match="not RIPPER.EXE 1.05"):
        run(env)


@pytest.mark.parametrize("text", ["", "import sys; sys.exit()", "import sys; sys.exit(0)"])
def test_script_that_exits_normally(env, work, text):
    argv = list(sys.argv)
    run_patch(env.script(text), work, {"A.EXE": sha(b"OLD!")})
    assert sys.argv == argv


def test_keyboard_interrupt_is_not_hidden(env, work):
    with pytest.raises(KeyboardInterrupt):
        run_patch(env.script("raise KeyboardInterrupt"), work, {"A.EXE": sha(b"OLD!")})


def test_script_runs_as_main_with_the_folder(env, work):
    script = env.script("import sys; open(sys.argv[1] + '/args', 'w').write('|'.join(sys.argv))"
                        "\nassert __name__ == '__main__'")
    run_patch(script, work, {})
    assert (work / "args").read_text() == f"{script}|{work}"


def test_players_own_orig_is_not_the_original(env):
    own = put(env.game_dir / "A.EXE.orig", b"own")
    p = run(env)
    assert (p.work / "A.EXE.orig").read_bytes() == b"OLD!" and own.read_bytes() == b"own"


def test_patch_in_a_folder(env):
    game = replace(GAME, patches=[{"script": "patch.py", "dir": "DATA", "files": {"A.EXE": sha(b"OLD!")}}],
                   inputs=[replace(GAME.inputs[0], identify=[FileCheck("DATA/A.EXE", 4)])])
    put(env.game_dir / "data" / "a.exe", b"OLD!")
    p = run(env, game)
    found = {k: v for k, v in contents(p.work).items() if k.lower().startswith("data/a.exe")}
    assert found == {"DATA/A.EXE": b"NEW!", "DATA/A.EXE.orig": b"OLD!"}
