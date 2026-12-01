import errno
import hashlib
import json
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import GAME, PLAIN, put, sha

from fmvrun import prepare as prepare_module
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
        "manifest_version": 1, "source": str(env.game_dir), "input": ["folder", "installed folder"],
        "discs": {}, "image_sizes": {}}


def test_second_launch_does_nothing(env, monkeypatch):
    first = run(env)
    before = (first.work / "A.EXE").stat().st_mtime_ns
    monkeypatch.setattr(hashlib, "sha256", lambda *a: pytest.fail("hashed"))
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
        {"manifest_version": 1, "source": str(env.game_dir), "input": ["images", "disc image"],
         "discs": {"DEMO1": str(disc)}, "image_sizes": {str(disc): 4}}).encode())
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
