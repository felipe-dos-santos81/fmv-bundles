import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fmvrun.game import (FileCheck, Found, NoGameFound, WrongEdition, find_input, load_game,
                         message_for, resolve)

MAKE_MANIFEST = Path(__file__).resolve().parent.parent / "tools" / "make_manifest.py"
DATA = b"resource map"
OTHER = b"movie"
SETUP = b"installer"


def sha(data):
    return hashlib.sha256(data).hexdigest()


SPEC = {
    "id": "demo", "name": "Demo Game", "state_name": "Demo-Game", "family": "scummvm",
    "systems": ["macos", "linux", "windows"], "edition": "GOG 1.0 (English)", "manifest_version": 1,
    "inputs": [
        {"form": "folder", "label": "installed folder", "assemble": [], "identify": [
            {"path": "RESMAP.000", "size": len(DATA), "sha256": sha(DATA)},
            {"path": "Movies/INTRO.AVI", "size": len(OTHER)},
        ]},
        {"form": "gog-installer", "label": "GOG installer", "assemble": [{"innoextract": "setup.exe"}],
         "identify": [{"path": "setup.exe", "size": len(SETUP), "sha256": sha(SETUP)}]},
        {"form": "images", "label": "disc image", "assemble": [],
         "identify": [{"path": "A.DAT", "size": 1, "sha256": None, "disc": "DEMO1"}]},
    ],
    "patches": [{"script": "patch.py", "dir": ".", "files": {"RESMAP.000": sha(DATA)}}],
    "writable": ["c/DEMO/*.SAV"], "family_config": {"target": "demo"},
}


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def put_game(folder, resmap=DATA, movie=OTHER):
    put(folder / "RESMAP.000", resmap)
    put(folder / "Movies" / "INTRO.AVI", movie)


def load(tmp_path, change=lambda spec: None):
    spec = copy.deepcopy(SPEC)
    change(spec)
    return load_game(put(tmp_path / "spec" / "game.json", json.dumps(spec).encode()))


@pytest.fixture
def game(tmp_path):
    return load(tmp_path)


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "game"
    d.mkdir()
    return d


def case_sensitive(folder):
    put(folder / "probe", b"")
    sensitive = not (folder / "PROBE").exists()
    (folder / "probe").unlink()
    return sensitive


# load_game

def test_load_keeps_every_field(game):
    assert (game.id, game.name, game.state_name, game.family) == ("demo", "Demo Game", "Demo-Game", "scummvm")
    assert (game.edition, game.manifest_version) == ("GOG 1.0 (English)", 1)
    assert game.systems == ["macos", "linux", "windows"]
    assert game.patches == SPEC["patches"] and game.writable == ["c/DEMO/*.SAV"]
    assert game.family_config == {"target": "demo"}
    assert [f.form for f in game.inputs] == ["folder", "gog-installer", "images"]
    assert game.inputs[0].identify[1] == FileCheck("Movies/INTRO.AVI", len(OTHER), None)
    assert game.inputs[1].assemble == [{"innoextract": "setup.exe"}]
    assert game.inputs[2].identify == [FileCheck("A.DAT", 1, None, "DEMO1")]


@pytest.mark.parametrize("family", ["amiga", "native"])  # native.py runs the Wine games of Windows
def test_load_rejects_unknown_family(tmp_path, family):
    with pytest.raises(ValueError, match=f"game.json.*family.*{family}"):
        load(tmp_path, lambda s: s.update(family=family))


def test_load_rejects_unknown_system(tmp_path):
    with pytest.raises(ValueError, match="beos"):
        load(tmp_path, lambda s: s.update(systems=["macos", "beos"]))


def test_load_rejects_unknown_form(tmp_path):
    with pytest.raises(ValueError, match="floppy"):
        load(tmp_path, lambda s: s["inputs"][0].update(form="floppy"))


def test_load_accepts_no_systems(tmp_path):
    assert load(tmp_path, lambda s: s.update(systems=[])).systems == []


@pytest.mark.parametrize("field", list(SPEC))
def test_load_rejects_missing_field(tmp_path, field):
    with pytest.raises(ValueError, match=field):
        load(tmp_path, lambda s: s.pop(field))


@pytest.mark.parametrize("field", ["form", "label", "identify", "assemble"])
def test_load_rejects_missing_input_field(tmp_path, field):
    with pytest.raises(ValueError, match=field):
        load(tmp_path, lambda s: s["inputs"][0].pop(field))


@pytest.mark.parametrize("field", ["path", "size"])
def test_load_rejects_missing_file_field(tmp_path, field):
    with pytest.raises(ValueError, match=field):
        load(tmp_path, lambda s: s["inputs"][0]["identify"][0].pop(field))


@pytest.mark.parametrize("field", ["script", "dir", "files"])
def test_load_rejects_missing_patch_field(tmp_path, field):
    with pytest.raises(ValueError, match=field):
        load(tmp_path, lambda s: s["patches"][0].pop(field))


def test_load_rejects_misspelled_hash_field(tmp_path):  # it would leave the file unverified
    with pytest.raises(ValueError, match="sha265"):
        load(tmp_path, lambda s: s["inputs"][0]["identify"][0].update(sha265="x"))


@pytest.mark.parametrize("value", ["abc", "G" * 64, sha(DATA).upper()])
def test_load_rejects_bad_hash(tmp_path, value):
    with pytest.raises(ValueError, match="SHA-256"):
        load(tmp_path, lambda s: s["inputs"][0]["identify"][0].update(sha256=value))
    with pytest.raises(ValueError, match="SHA-256"):
        load(tmp_path, lambda s: s["patches"][0]["files"].update({"RESMAP.000": value}))


def test_load_rejects_empty_identify(tmp_path):  # it would match any folder
    with pytest.raises(ValueError, match="identify"):
        load(tmp_path, lambda s: s["inputs"][0].update(identify=[]))


@pytest.mark.parametrize("change", [
    lambda s: s.update(systems="macos"),
    lambda s: s.update(manifest_version="1"),
    lambda s: s.update(family=["scummvm"]),
    lambda s: s.update(inputs=["folder"]),
    lambda s: s.update(patches=["patch.py"]),
    lambda s: s.update(writable=[1]),
    lambda s: s["inputs"][0]["identify"][0].update(size="12"),
])
def test_load_rejects_wrong_type(tmp_path, change):
    with pytest.raises(ValueError):
        load(tmp_path, change)


@pytest.mark.parametrize("text", ["[]", "{", "null"])
def test_load_rejects_other_json(tmp_path, text):
    with pytest.raises(ValueError, match="game.json"):
        load_game(put(tmp_path / "game.json", text.encode()))


@pytest.mark.parametrize("path", ["/etc/x", "../x", "a/../x", "C:/x", "C:x", "a\\x", "..\\x", "a//x", "./x", ""])
def test_load_rejects_unsafe_path(tmp_path, path):
    changes = [
        lambda s: s["inputs"][0]["identify"][0].update(path=path),
        lambda s: s.update(writable=[path]),
        lambda s: s.update(state_name=path),
        lambda s: s["patches"][0].update(script=path),
        lambda s: s["patches"][0].update(dir=path),
        lambda s: s["patches"][0].update(files={path: sha(DATA)}),
    ]
    for change in changes:
        with pytest.raises(ValueError):
            load(tmp_path, change)


# find_input

def test_finds_folder(game, folder):
    put_game(folder)
    assert find_input(game, folder) == Found(game.inputs[0], folder, {})


def test_finds_second_form(game, folder):
    put(folder / "setup.exe", SETUP)
    found = find_input(game, folder)
    assert found.form is game.inputs[1] and found.root == folder


def test_first_matching_form_wins(game, folder):
    put_game(folder)
    put(folder / "setup.exe", SETUP)
    assert find_input(game, folder).form is game.inputs[0]


def test_later_form_wins_when_earlier_one_differs(game, folder):
    put_game(folder, resmap=b"X" * len(DATA))
    put(folder / "setup.exe", SETUP)
    assert find_input(game, folder).form is game.inputs[1]


def test_finds_one_level_deeper_and_other_case(game, folder):
    put(folder / "Phantasmagoria" / "resmap.000", DATA)
    put(folder / "Phantasmagoria" / "MOVIES" / "intro.avi", OTHER)
    assert find_input(game, folder).root == folder / "Phantasmagoria"


def test_placeholder_dotfiles_and_unrelated_files_do_not_hide_the_folder(game, folder):
    put(folder / "PUT YOUR GAME HERE.txt", b"")
    put(folder / ".DS_Store", b"")
    put(folder / "._Demo", b"")
    put(folder / "notes.txt", b"")
    put(folder / ".Trashes" / "x", b"")
    put_game(folder / "Demo")
    assert find_input(game, folder).root == folder / "Demo"


def test_two_folders_are_not_searched(game, folder):
    put_game(folder / "A")
    put(folder / "B" / "x", b"")
    with pytest.raises(NoGameFound):
        find_input(game, folder)


def test_two_levels_are_not_searched(game, folder):
    put_game(folder / "A" / "B")
    with pytest.raises(NoGameFound):
        find_input(game, folder)


def test_stray_file_at_the_top_does_not_hide_the_folder(game, folder):
    put(folder / "RESMAP.000", DATA)
    put_game(folder / "Demo")
    assert find_input(game, folder).root == folder / "Demo"


@pytest.mark.parametrize("top, root", [(DATA, "."), (b"X" * len(DATA), "Demo")])
def test_the_folder_is_used_only_when_the_top_differs(tmp_path, folder, top, root):
    game = load(tmp_path, lambda s: s["inputs"][0]["identify"].pop())  # only RESMAP.000
    put(folder / "RESMAP.000", top)
    put(folder / "Demo" / "RESMAP.000", DATA)
    assert find_input(game, folder).root == folder / root


def test_error_comes_from_the_level_that_matched_more(game, folder):
    put(folder / "RESMAP.000", DATA)                         # top: one of two matches
    put_game(folder / "Demo", resmap=b"X" * len(DATA))       # below: both sizes match, one hash differs
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("RESMAP.000", "hash")


def test_stray_file_beside_two_folders_is_the_error(game, folder):
    put(folder / "RESMAP.000", DATA)
    put_game(folder / "A")
    put(folder / "B" / "x", b"")
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("Movies/INTRO.AVI", "missing")


def test_listed_folder_counts_as_a_match(game, folder):  # Movies/ is the game's own folder, not a wrapper
    put(folder / "Movies" / "INTRO.AVI", OTHER)
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("RESMAP.000", "missing")


def test_empty_folder_raises_no_game(game, folder):
    with pytest.raises(NoGameFound) as e:
        find_input(game, folder)
    text = message_for(e.value, game)
    assert game.edition in text and str(folder) in text and "GOG installer" in text


def test_absent_folder_raises_no_game(game, tmp_path):
    with pytest.raises(NoGameFound):
        find_input(game, tmp_path / "gone")


def test_wrong_hash_names_file(game, folder):
    put_game(folder, resmap=b"X" * len(DATA))
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.game, e.value.path, e.value.reason) == (game, "RESMAP.000", "hash")
    text = message_for(e.value, game)
    assert game.edition in text and "RESMAP.000" in text


def test_wrong_size_names_file(game, folder):
    put_game(folder, resmap=b"X", movie=b"Y")
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("RESMAP.000", "size")


def test_folder_in_place_of_a_file_is_missing(game, folder):
    put_game(folder)
    (folder / "RESMAP.000").unlink()
    (folder / "RESMAP.000").mkdir()
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("RESMAP.000", "missing")


def test_error_comes_from_the_form_that_matched_most(game, folder):
    put(folder / "setup.exe", b"other size")  # second form: present, none matches
    put(folder / "RESMAP.000", DATA)          # first form: one of two matches
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("Movies/INTRO.AVI", "missing")


def test_error_comes_from_a_form_with_files_present(game, folder):
    put(folder / "setup.exe", b"other size")
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert (e.value.path, e.value.reason) == ("setup.exe", "size")


def test_finds_a_disc_given_as_a_folder(game, folder):
    put(folder / "A.DAT", b"1")
    assert find_input(game, folder) == Found(game.inputs[2], folder, {"DEMO1": folder})


def test_hashes_off_checks_names_and_sizes_only(game, folder, monkeypatch):
    put_game(folder, resmap=b"X" * len(DATA))
    monkeypatch.setattr(hashlib, "sha256", lambda *a: pytest.fail("hashed"))
    assert find_input(game, folder, hashes=False).form is game.inputs[0]
    put(folder / "RESMAP.000", b"short")
    with pytest.raises(WrongEdition):
        find_input(game, folder, hashes=False)


def test_nothing_is_hashed_when_a_size_differs(game, folder, monkeypatch):
    put_game(folder, movie=b"other size")
    monkeypatch.setattr(hashlib, "sha256", lambda *a: pytest.fail("hashed"))
    with pytest.raises(WrongEdition) as e:
        find_input(game, folder)
    assert e.value.reason == "size"


def test_progress_gets_one_line_per_hashed_file(game, folder):
    put_game(folder)
    lines = []
    find_input(game, folder, progress=lines.append)
    assert len(lines) == 1 and "RESMAP.000" in lines[0] and "\n" not in lines[0]


def test_each_directory_is_listed_once(tmp_path, folder, monkeypatch):
    names = [f"D/F{i}" for i in range(50)]
    game = load(tmp_path, lambda s: s["inputs"][0].update(
        identify=[{"path": n, "size": 1} for n in names]))
    for n in names:
        put(folder / n, b"x")
    listed, real = [], os.listdir
    monkeypatch.setattr(os, "listdir", lambda p: listed.append(str(p)) or real(p))
    find_input(game, folder)
    assert sorted(listed) == [str(folder), str(folder / "D")]


# resolve

def test_resolve_ignores_case(folder):
    p = put(folder / "data" / "Intro.Avi", b"")
    assert resolve(folder, "DATA/INTRO.AVI") == p
    assert resolve(folder, "DATA/NONE") is None
    assert resolve(folder, "DATA/INTRO.AVI/X") is None


def test_resolve_prefers_the_exact_spelling(folder):
    if not case_sensitive(folder):
        pytest.skip("case-insensitive file system")
    for name in ("A.DAT", "a.dat", "A.dat"):
        put(folder / name, b"")
    for name in ("A.DAT", "a.dat", "A.dat"):
        assert resolve(folder, name) == folder / name


def test_resolve_looks_in_both_spellings_of_a_folder(folder):
    if not case_sensitive(folder):
        pytest.skip("case-insensitive file system")
    put(folder / "DATA" / "x", b"")
    p = put(folder / "data" / "y", b"")
    assert resolve(folder, "DATA/Y") == p


# what cannot be read

@pytest.fixture
def lock():
    """lock(path, mode) takes permissions away for the test."""
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("everything can be read")
    locked = []
    yield lambda path, mode=0: locked.append(path) or path.chmod(mode)
    for path in reversed(locked):
        path.chmod(0o700)


def refusal(game, folder, error):
    with pytest.raises(error) as e:
        find_input(game, folder)
    return message_for(e.value, game)


@pytest.mark.parametrize("mode", [0, 0o400, 0o100])
def test_unreadable_listed_folder_does_not_hide_a_later_form(game, folder, lock, mode):
    put_game(folder)
    put(folder / "DEMO1" / "A.DAT", b"x")
    put(folder / "other.txt", b"")
    lock(folder / "Movies", mode)
    assert find_input(game, folder).form == game.inputs[2]


def test_unreadable_listed_folder_is_named(game, folder, lock):
    put_game(folder)
    lock(folder / "Movies")
    text = refusal(game, folder, WrongEdition)
    assert "Movies/INTRO.AVI" in text and text.count(f"{folder / 'Movies'}: Permission denied") == 1


def test_unreadable_listed_folder_does_not_hide_the_other_files(tmp_path, folder, lock):
    game = load(tmp_path, lambda spec: spec["inputs"][0]["identify"].reverse())  # the unreadable one comes first
    put_game(folder)
    lock(folder / "Movies")
    assert "Movies/INTRO.AVI" in refusal(game, folder, WrongEdition)


def test_folder_that_cannot_be_searched_does_not_give_a_line_per_file(tmp_path, folder, lock):
    def more(spec):
        spec["inputs"][0]["identify"] += [{"path": f"Movies/{n}.AVI", "size": 1} for n in range(50)]
    game = load(tmp_path, more)
    put_game(folder)
    for n in range(50):
        put(folder / "Movies" / f"{n}.AVI", b"x")
    lock(folder / "Movies", 0o400)
    assert 1 <= refusal(game, folder, WrongEdition).count("Permission denied") < 5


@pytest.mark.parametrize("mode", [0, 0o400, 0o100])
@pytest.mark.parametrize("below", [".", "only"])
def test_unreadable_only_folder_is_named(game, folder, lock, mode, below):
    put_game(folder / below / "x" / "y")
    put(folder / below / "setup.exe", b"else")
    lock(folder / below, mode)
    text = refusal(game, folder, NoGameFound)
    assert str(folder / below) in text and "Permission denied" in text


def test_file_that_cannot_be_read_is_named(game, folder, lock):
    put_game(folder)
    lock(folder / "RESMAP.000")
    text = refusal(game, folder, WrongEdition)
    assert "RESMAP.000 (could not be read)" in text and "Permission denied" in text


def test_read_error_does_not_hide_a_later_form(game, folder, lock):
    put_game(folder)
    put(folder / "setup.exe", SETUP)
    lock(folder / "RESMAP.000")
    assert find_input(game, folder).form == game.inputs[1]


# message_for

@pytest.mark.parametrize("reason", ["missing", "size", "hash", "unreadable"])
def test_messages_differ_by_reason(game, reason):
    others = {message_for(WrongEdition(game, "X.DAT", r), game) for r in ("missing", "size", "hash", "unreadable")}
    assert message_for(WrongEdition(game, "X.DAT", reason), game) in others and len(others) == 4


def test_message_for_other_errors(game):
    assert "disk full" in message_for(OSError("disk full"), game)


# make_manifest

def manifest(*args):
    out = subprocess.run([sys.executable, str(MAKE_MANIFEST), *map(str, args)], capture_output=True, text=True)
    return out.returncode, out.stdout, out.stderr


def entries(*args):
    code, out, err = manifest(*args)
    assert code == 0, err
    return json.loads(out)


def test_manifest_lists_sorted_sizes_and_hashes(folder):
    put_game(folder)
    put(folder / "a.txt", b"")
    listed = entries(folder, "--hash", "resmap.*", "movies/*")
    assert listed == [
        {"path": "Movies/INTRO.AVI", "size": len(OTHER), "sha256": sha(OTHER)},
        {"path": "RESMAP.000", "size": len(DATA), "sha256": sha(DATA)},
        {"path": "a.txt", "size": 0},
    ]
    assert manifest(folder)[1] == manifest(folder)[1]


def test_manifest_lists_the_original_of_a_patched_file(folder):
    put(folder / "sub" / "INTRO.GJD", b"patched")
    put(folder / "sub" / "INTRO.GJD.orig", b"original")
    put(folder / "alone.DAT.ORIG", b"x")
    assert entries(folder, "--hash", "intro.gjd") == [
        {"path": "alone.DAT", "size": 1},
        {"path": "sub/INTRO.GJD", "size": 8, "sha256": sha(b"original")},
    ]


def test_manifest_original_in_another_case_replaces_the_patched_file(folder):
    put(folder / "intro.gjd", b"patched")
    put(folder / "INTRO.GJD.orig", b"original")
    assert entries(folder) == [{"path": "INTRO.GJD", "size": 8}]


def test_manifest_has_no_orig_folder_name(folder):
    put(folder / "data" / "a", b"new")
    put(folder / "data.orig" / "a", b"o")
    assert entries(folder) == [{"path": "data/a", "size": 1}]


def test_manifest_skips_dotfiles(folder):
    put(folder / ".DS_Store", b"")
    put(folder / "._a", b"")
    put(folder / ".hidden" / "x", b"")
    put(folder / "a", b"")
    assert [e["path"] for e in entries(folder)] == ["a"]


def test_manifest_of_two_folders(folder, tmp_path):
    put(folder / "b", b"")
    put(tmp_path / "other" / "a", b"")
    assert [e["path"] for e in entries(folder, tmp_path / "other")] == ["a", "b"]


def test_manifest_refuses_a_path_listed_twice(folder, tmp_path):
    put(folder / "a", b"")
    put(tmp_path / "other" / "A", b"")
    code, out, err = manifest(folder, tmp_path / "other")
    assert code != 0 and out == "" and "A" in err


def test_manifest_refuses_what_is_not_a_folder(folder):
    code, out, err = manifest(put(folder / "x.iso", b""))
    assert code != 0 and out == "" and "x.iso" in err


def test_manifest_is_accepted_by_find_input(tmp_path, folder):
    put_game(folder)
    listed = entries(folder, "--hash", "*")
    game = load(tmp_path, lambda s: s["inputs"][0].update(identify=listed))
    assert find_input(game, folder).form is game.inputs[0]
