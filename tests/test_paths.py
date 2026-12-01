import os
import sys
from pathlib import Path

import pytest

from fmvrun import dialog, paths


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    return tmp_path


def test_state_dir_per_system(monkeypatch, home):
    expect = {
        "macos": home / "Library/Application Support/The 7th Guest",
        "windows": home / "local/The 7th Guest",
        "linux": home / "xdg/The 7th Guest",
    }
    for name, path in expect.items():
        monkeypatch.setattr(paths, "system", lambda n=name: n)
        assert paths.state_dir("The 7th Guest") == path


def test_state_dir_linux_default(monkeypatch, home):
    monkeypatch.delenv("XDG_DATA_HOME")
    monkeypatch.setattr(paths, "system", lambda: "linux")
    assert paths.state_dir("G") == home / ".local/share/G"


@pytest.mark.parametrize("value", [None, ""])
def test_state_dir_windows_default(monkeypatch, home, value):
    monkeypatch.delenv("LOCALAPPDATA") if value is None else monkeypatch.setenv("LOCALAPPDATA", value)
    monkeypatch.setattr(paths, "system", lambda: "windows")
    monkeypatch.setattr(paths.Path, "home", lambda: home)
    assert paths.state_dir("G") == home / "AppData/Local/G"


@pytest.mark.parametrize("value", ["", ".", "data", "~/data"])
def test_relative_xdg_data_home_is_ignored(monkeypatch, home, value):
    monkeypatch.setenv("XDG_DATA_HOME", value)
    monkeypatch.setattr(paths, "system", lambda: "linux")
    assert paths.state_dir("G") == home / ".local/share/G"


def test_translocated(monkeypatch):
    monkeypatch.setattr(paths, "system", lambda: "macos")
    monkeypatch.setattr(sys, "executable", "/private/var/folders/x/AppTranslocation/y/d/X.app/Contents/MacOS/x")
    assert paths.translocated()
    monkeypatch.setattr(sys, "executable", "/Users/p/Games/X.app/Contents/MacOS/x")
    assert not paths.translocated()


def test_translocated_other_systems(monkeypatch):
    monkeypatch.setattr(paths, "system", lambda: "linux")
    monkeypatch.setattr(sys, "executable", "/AppTranslocation/x")
    assert not paths.translocated()


def test_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("FMVRUN_PACKAGE", str(tmp_path / "p"))
    monkeypatch.setenv("FMVRUN_RESOURCES", str(tmp_path / "r"))
    assert paths.package_dir() == tmp_path / "p"
    assert paths.resource_dir() == tmp_path / "r"


def test_frozen_dirs(monkeypatch):
    monkeypatch.delenv("FMVRUN_PACKAGE", raising=False)
    monkeypatch.delenv("FMVRUN_RESOURCES", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/g/X.app/Contents/MacOS/x")
    monkeypatch.setattr(paths, "system", lambda: "macos")
    assert paths.package_dir() == Path("/g")
    assert paths.resource_dir() == Path("/g/X.app/Contents/Resources")
    monkeypatch.setattr(sys, "executable", "/g/x")
    monkeypatch.setattr(paths, "system", lambda: "linux")
    assert paths.package_dir() == Path("/g")
    assert paths.resource_dir() == Path("/g/res")


def test_unfrozen_dirs_follow_executable(monkeypatch):
    monkeypatch.delenv("FMVRUN_PACKAGE", raising=False)
    monkeypatch.delenv("FMVRUN_RESOURCES", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "/g/bin/python")
    monkeypatch.setattr(paths, "system", lambda: "linux")
    assert paths.package_dir() == Path("/g/bin")
    assert paths.resource_dir() == Path("/g/bin/res")


def test_alert_without_dialog_program(monkeypatch, capsys):
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    monkeypatch.setattr(dialog, "system", lambda: "linux")
    monkeypatch.setenv("PATH", "/nonexistent")
    dialog.alert("T", "wrong edition")
    assert "wrong edition" in capsys.readouterr().err


def test_alert_no_dialog_writes_file(monkeypatch, tmp_path, capsys):
    f = tmp_path / "m.txt"
    monkeypatch.setenv("FMVRUN_NO_DIALOG", "1")
    monkeypatch.setenv("FMVRUN_MESSAGE_FILE", str(f))
    dialog.alert("T", "café one")
    dialog.alert("T", "two")
    assert f.read_text(encoding="utf-8") == "café one\ntwo\n"


def test_alert_never_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("FMVRUN_NO_DIALOG", "1")
    monkeypatch.setenv("FMVRUN_MESSAGE_FILE", str(tmp_path / "no/such/dir/f"))
    monkeypatch.setattr(sys, "stderr", None)
    dialog.alert("T", "m")


def test_alert_dialog_failure_swallowed(monkeypatch):
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    monkeypatch.setattr(dialog, "system", lambda: "macos")
    def boom(*a, **k):
        raise OSError("no osascript")
    monkeypatch.setattr(dialog.subprocess, "run", boom)
    dialog.alert("T", "m")


def test_osascript_gets_text_as_arguments(monkeypatch):
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    monkeypatch.setattr(dialog, "system", lambda: "macos")
    calls = []
    monkeypatch.setattr(dialog.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    dialog.alert('T', 'evil" & quit "x')
    cmd = calls[0]
    assert cmd[0] == "osascript" and cmd[-2:] == ["T", 'evil" & quit "x']
    assert 'evil' not in " ".join(cmd[:-2])


@pytest.fixture
def dialog_programs(monkeypatch, tmp_path):
    """make(name, shell code) puts a fake dialog program on the PATH; calls() lists what was started."""
    if os.name == "nt":
        pytest.skip("the fake programs are shell scripts")
    log = tmp_path / "calls"
    monkeypatch.delenv("FMVRUN_NO_DIALOG", raising=False)
    monkeypatch.setattr(dialog, "system", lambda: "linux")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    (tmp_path / "bin").mkdir()

    def make(name, code):
        program = tmp_path / "bin" / name
        program.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n{code}\n')
        program.chmod(0o755)

    return make, lambda: log.read_text().splitlines()


def test_zenity_does_not_read_the_text_as_markup(dialog_programs):
    make, calls = dialog_programs
    make("zenity", "exit 0")
    dialog.alert("T", "Tom & <Jerry>")
    assert calls() == ["zenity --error --no-markup --title T --text Tom & <Jerry>"]


@pytest.mark.parametrize("code", [0, 1, 5])  # pressed OK, closed, timed out
def test_dialog_that_was_shown_is_the_only_one(dialog_programs, code):
    make, calls = dialog_programs
    make("zenity", f"echo 'Gtk-WARNING: No known accent' >&2; exit {code}")
    make("kdialog", "exit 0")
    dialog.alert("T", "m")
    assert [c.split()[0] for c in calls()] == ["zenity"]


@pytest.mark.parametrize("code", [
    "echo 'Gtk-WARNING **: Failed to open display' >&2; exit 1",  # zenity 4.0.1
    "echo 'error while loading shared libraries' >&2; exit 127",
    "kill -6 $$"])
def test_next_dialog_program_when_one_cannot_show(dialog_programs, code):
    make, calls = dialog_programs
    make("zenity", code)
    make("kdialog", "exit 0")
    make("xmessage", "exit 0")
    dialog.alert("T", "m")
    assert [c.split()[0] for c in calls()] == ["zenity", "kdialog"]


def test_next_dialog_program_when_one_does_not_start(dialog_programs, tmp_path):
    make, calls = dialog_programs
    make("zenity", "")
    (tmp_path / "bin" / "zenity").write_text("#!/no/such/shell\n")
    make("xmessage", "exit 0")
    dialog.alert("T", "m")
    assert calls() == ["xmessage m"]


@pytest.mark.parametrize("program, options", [("xmessage", ""), ("notify-send", "--urgency=critical T ")])
def test_text_that_looks_like_an_option(dialog_programs, program, options):
    make, calls = dialog_programs
    make(program, "exit 0")
    dialog.alert("T", "-x: no such file")
    assert calls() == [f"{program} {options} -x: no such file"]  # with a space in front


@pytest.mark.parametrize("others", [[], ["zenity", "kdialog", "xmessage"]])
def test_notification_when_no_dialog_can_be_shown(dialog_programs, others):
    make, calls = dialog_programs
    for name in others:
        make(name, "echo 'cannot open display' >&2; exit 1")
    make("notify-send", "exit 0")
    dialog.alert("T", "m")
    assert calls()[len(others):] == ["notify-send --urgency=critical T m"]


def test_dialog_programs_complain_in_english(dialog_programs, monkeypatch):
    make, calls = dialog_programs
    monkeypatch.setenv("LANGUAGE", "pt_BR")
    make("zenity", '[ "$LANGUAGE" = en ] && echo "cannot open display" >&2; exit 1')
    make("kdialog", "exit 0")
    dialog.alert("T", "m")
    assert len(calls()) == 2
