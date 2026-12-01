import configparser
import hashlib
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import PLAIN, put
from test_images import iso_bytes, put_cue, put_iso

from fmvrun import __main__ as main_module
from fmvrun import paths
from fmvrun.families import dosbox
from fmvrun.game import FileCheck, InputForm, NoGameFound, WrongEdition, load_game
from fmvrun.prepare import CannotPrepare, PatchFailed, Prepared, prepare, run_patch

ROOT = Path(__file__).resolve().parent.parent
RIPPER = ROOT / "games" / "ripper"
DEFAULT = ROOT / "tests" / "data" / "dosbox-staging-default.conf"
CHECK = ROOT / "tools" / "check_dosbox_conf.py"
DEMO = replace(PLAIN, family="dosbox")
LABELS = [f"RIPPER{n}" for n in range(1, 7)]


def read_conf(path):
    conf = configparser.ConfigParser(interpolation=None, allow_no_value=True, delimiters="=", strict=False)
    conf.optionxform = str
    conf.read(path, encoding="utf-8")
    return conf


def prepared(tmp_path, discs):
    return Prepared(DEMO, tmp_path / "my státe", tmp_path / "my státe" / "work", tmp_path / "my game", discs)


def launch(p, res=RIPPER):
    p.state.mkdir(parents=True, exist_ok=True)
    launch = dosbox.command(p, res)
    for step in launch.before:
        step()
    return launch


def test_is_registered():
    assert main_module.FAMILIES["dosbox"] is dosbox


def test_command(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "system", lambda: "linux")
    p, res = prepared(tmp_path, {}), tmp_path / "my res"
    result = dosbox.command(p, res)
    assert result.argv == [str(res / "runtime" / "dosbox"), "--noprimaryconf", "--nolocalconf",
                           "--working-dir", str(p.state), "--conf", str(p.state / "dosbox.conf")]
    assert (result.env, result.cwd, result.after) == ({}, p.source, [])
    assert not p.state.exists()


def test_conf_is_written_on_every_launch(tmp_path):
    p = prepared(tmp_path, {})
    launch(p)
    put(p.state / "dosbox.conf", b"changed")
    launch(p)
    assert (p.state / "dosbox.conf").read_bytes() == (RIPPER / "fixes" / "dosbox.conf").read_bytes()


def sheet(track, mode="MODE1/2352"):
    return f'FILE "{track}" BINARY\n  TRACK 01 {mode}\n    INDEX 01 00:00:00\n'.encode()


@pytest.mark.parametrize("folder", ["discs", "my discs", "Ünï 100% ~ [x] & 東京"])
@pytest.mark.parametrize("mode", ["MODE1/2048", "MODE1/2352", "MODE2/2352"])
def test_disc_paths(tmp_path, folder, mode):
    cue = put_cue(tmp_path / folder / "Disc é 1.cue", mode=mode)
    p = prepared(tmp_path, {"TESTCD": cue})
    before = cue.read_bytes()
    launch(p)
    assert (p.state / "TESTCD.cue").read_bytes() == sheet(cue.with_suffix(".bin"), mode)
    assert cue.read_bytes() == before


@pytest.mark.parametrize("text", [
    '\ufeffFILE disc.bin BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n',
    'REM file\nFILE "disc.bin" BINARY\nTRACK 01 MODE1/2352\nINDEX 01 00:00:00\n'
    'FILE "audio.wav" WAVE\nTRACK 02 AUDIO\nINDEX 01 00:00:00'])
def test_sheet_has_the_data_track_only(tmp_path, text):
    cue = put_cue(tmp_path / "disc.cue", text=text)
    p = prepared(tmp_path, {"TESTCD": cue})
    launch(p)
    assert (p.state / "TESTCD.cue").read_bytes() == sheet(tmp_path / "disc.bin")


def test_data_track_that_starts_later(tmp_path):
    data = b"\0" * 2048 * 150 + iso_bytes()
    cue = put_cue(tmp_path / "disc.cue", data=data, text="""FILE "disc.bin" BINARY
  TRACK 01 MODE1/2352
    INDEX 01 00:02:00""")
    with pytest.raises(CannotPrepare, match="start"):
        launch(prepared(tmp_path, {"TESTCD": cue}))


def test_iso(tmp_path):
    iso = put_iso(tmp_path / "my discs" / "disc.iso")
    p = prepared(tmp_path, {"TESTCD": iso})
    launch(p)
    assert (p.state / "TESTCD.cue").read_bytes() == sheet(iso, "MODE1/2048")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such names")
@pytest.mark.parametrize("folder", ['a"b', "a\nb", "long" * 60])
def test_paths_that_dosbox_cannot_open(tmp_path, folder):
    iso = put_iso(tmp_path / folder / "disc.iso")
    with pytest.raises(CannotPrepare, match="another folder"):
        launch(prepared(tmp_path, {"TESTCD": iso}))


def images_only(*more):
    checks = [FileCheck("README.TXT", 5, None, "TESTCD"), *more]
    return replace(DEMO, inputs=[InputForm("images", "images", checks, [], images_only=True)])


def test_disc_folder_is_not_found(env):
    game = images_only()
    put(env.game_dir / "disc" / "README.TXT", b"hello")
    for _ in range(2):
        with pytest.raises(NoGameFound):
            prepare(game, env.game_dir, env.res, print)
    assert not env.state.exists()
    iso = put_iso(env.game_dir / "disc.iso")
    for _ in range(2):
        assert prepare(game, env.game_dir, env.res, print).discs == {"TESTCD": iso}


def test_disc_folder_in_place_of_one_image(env):
    """The other images are there: the message names the missing disc."""
    game = images_only(FileCheck("README.TXT", 5, None, "OTHER"))
    put_iso(env.game_dir / "disc.iso")
    put(env.game_dir / "other" / "README.TXT", b"hello")
    with pytest.raises(WrongEdition) as e:
        prepare(game, env.game_dir, env.res, print)
    assert (e.value.path, e.value.reason) == ("OTHER: README.TXT", "missing")


def test_images_only_form_may_have_files_beside_the_images(env):
    game = images_only(FileCheck("PATCH.ZIP", 5))
    iso = put_iso(env.game_dir / "disc.iso")
    put(env.game_dir / "PATCH.ZIP", b"patch")
    assert prepare(game, env.game_dir, env.res, print).discs == {"TESTCD": iso}


def test_from_fixes(env):
    put(env.res / "fixes" / "TAKE2.INI", b"ours")
    form = InputForm("folder", "folder", [FileCheck("A.EXE", 4)], [{"from_fixes": "TAKE2.INI", "to": "c/d/TAKE2.INI"}])
    game = replace(PLAIN, inputs=[form])
    players = put(env.game_dir / "C" / "take2.ini", b"the player's")
    other = put(env.game_dir / "C" / "D" / "Take2.Ini", b"the player's")
    work = prepare(game, env.game_dir, env.res, print).work
    made = [p.relative_to(work).as_posix() for p in (work / "C").rglob("*") if p.name.lower() == "take2.ini"]
    assert sorted(made) == ["C/D/TAKE2.INI", "C/take2.ini"]  # not beside the old one, nor in a second folder
    assert sorted(p.name.lower() for p in work.iterdir()).count("c") == 1
    assert (work / "C" / "D" / "TAKE2.INI").read_bytes() == b"ours"
    assert not (work / "C" / "D" / "TAKE2.INI").is_symlink()
    assert players.read_bytes() == other.read_bytes() == b"the player's"


@pytest.mark.parametrize("step", [{"from_fixes": "../game.json", "to": "x"}, {"from_fixes": "x", "to": "../x"},
                                  {"from_fixes": "x", "to": "."}, {"from_fixes": "x", "to": "data"}])
def test_bad_from_fixes(env, step):
    put(env.res / "fixes" / "x", b"ours")
    with pytest.raises(CannotPrepare):
        prepare(replace(PLAIN, inputs=[InputForm("folder", "folder", [FileCheck("A.EXE", 4)], [step])]),
                env.game_dir, env.res, print)


def test_conf_uses_only_known_settings():
    conf, default = read_conf(RIPPER / "fixes" / "dosbox.conf"), read_conf(DEFAULT)
    assert {"sdl", "mouse", "render", "sblaster"} <= set(conf.sections())
    for section in conf.sections():
        assert default.has_section(section)
        if section != "autoexec":
            assert set(conf[section]) <= set(default[section])


def test_conf_is_windowed_and_never_captures_the_mouse():
    conf = read_conf(RIPPER / "fixes" / "dosbox.conf")
    assert dict(conf["sdl"]) == {"output": "opengl", "fullscreen": "false", "window_size": "1280x960"}
    assert dict(conf["mouse"]) == {"mouse_capture": "seamless", "mouse_middle_release": "false",
                                   "mouse_sensitivity": "100"}


def test_conf_matches_take2_ini():
    sound, ini = read_conf(RIPPER / "fixes" / "dosbox.conf")["sblaster"], read_conf(RIPPER / "fixes" / "TAKE2.INI")
    assert sound["sbtype"] == "sb16"
    assert int(ini["SOUND"]["Port"], 16) == int(sound["sbbase"], 16) == 0x220
    assert [ini["SOUND"][key] for key in ("Irq", "Dma", "Dma16")] == [sound[key] for key in ("irq", "dma", "hdma")]
    assert ini["RIPPER"]["game on hd"] == "1"
    assert [ini["RIPPER"][f"Drive{n}"] for n in range(1, 7)] == [f"{d}:\\" for d in "DEFGHI"]


def test_conf_mounts():
    """Relative to the working folder of DOSBox, which keeps the player's folders out of its code pages."""
    lines = (RIPPER / "fixes" / "dosbox.conf").read_text(encoding="ascii").split("[autoexec]")[1].split("\n")
    assert [line for line in lines if line] == [
        "@echo off", 'mount c "work/c"', *(f'mount {d} "{label}.cue" -t iso' for d, label in zip("defghi", LABELS)),
        "c:", "cd \\RIPPER", "ripper", "exit"]


def test_conf_writes_only_to_the_state_folder():
    conf = read_conf(RIPPER / "fixes" / "dosbox.conf")
    assert conf["capture"]["capture_dir"] == "capture"  # relative to the conf, which is in the state folder
    assert conf["dosbox"]["automount"] == "false"


def test_game():
    game = load_game(RIPPER / "game.json")
    assert (game.id, game.family, game.systems) == ("ripper", "dosbox", [])  # no systems until it is complete
    [form] = game.inputs
    assert form.form == "images" and form.images_only
    assert [*dict.fromkeys(c.disc for c in form.identify)] == LABELS
    hashed = {c.path for c in form.identify if c.sha256}
    assert {s["path"] for s in form.assemble if "from_disc" in s} <= hashed
    assert {"from_fixes": "TAKE2.INI", "to": "c/TAKE2.INI"} in form.assemble
    assert (RIPPER / "README.md").is_file()


def test_patch_refuses_another_file(tmp_path):
    [patch] = load_game(RIPPER / "game.json").patches
    script = RIPPER / "fixes" / patch["script"]
    put(tmp_path / "RIPPER.EXE", b"another")
    with pytest.raises(PatchFailed):
        run_patch(script, tmp_path, patch["files"])
    assert (tmp_path / "RIPPER.EXE").read_bytes() == b"another"
    with pytest.raises(PatchFailed):  # the script checks it too
        run_patch(script, tmp_path, {"RIPPER.EXE": hashlib.sha256(b"another").hexdigest()})
    assert (tmp_path / "RIPPER.EXE").read_bytes() == b"another"


def check(conf):
    return subprocess.run([sys.executable, str(CHECK), str(conf)], capture_output=True, text=True)


def test_check_dosbox_conf(tmp_path):
    assert check(DEFAULT).returncode == 0
    text = DEFAULT.read_text(encoding="utf-8")
    more = put(tmp_path / "more.conf", ("# a comment = 1\n" + text + "\n[new]\nkey = 1\n").encode())
    assert check(more).returncode == 0
    for missing, changed in [("[mouse] mouse_capture", text.replace("mouse_capture", "# mouse_capture")),
                             ("[gus] gus", text.replace("[gus]", "[other]"))]:
        done = check(put(tmp_path / "less.conf", changed.encode()))
        assert done.returncode == 1 and missing in done.stderr.splitlines()
    assert check(put(tmp_path / "empty.conf", b"")).returncode == 1
    assert check(tmp_path / "none.conf").returncode != 0
