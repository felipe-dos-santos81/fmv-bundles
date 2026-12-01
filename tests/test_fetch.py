import http.client
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest
from conftest import put, sha

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "fetch_runtime.py"
TOOLS = runpy.run_path(str(TOOL))
fetch = TOOLS["fetch"]


def entry(archive, unpack, root=".", sha256=None):
    return {"url": archive.as_uri(), "sha256": sha256 or sha(archive.read_bytes()), "unpack": unpack, "root": root}


def make_tar(path, *members):
    with tarfile.open(path, "w:xz") as tar:
        for name, kind, value in members:
            info = tarfile.TarInfo(name)
            info.mode = 0o755 if kind == "program" else 0o644
            if kind == "link":
                info.type, info.linkname = tarfile.SYMTYPE, value
                tar.addfile(info)
            else:
                info.size = len(value)
                tar.addfile(info, io.BytesIO(value))
    return path


def make_zip(path, **modes):
    with zipfile.ZipFile(path, "w") as z:
        for name, mode in modes.items():
            info = zipfile.ZipInfo(f"top/{name}")
            info.external_attr = mode << 16
            z.writestr(info, name)
    return path


@pytest.fixture
def out(tmp_path):
    """The folder of the destination; nothing but the destination may be left in it."""
    (tmp_path / "out").mkdir()
    return tmp_path / "out"


def test_other_hash_is_refused_before_unpacking(tmp_path, out):
    archive = put(tmp_path / "a.tar.xz", b"not even an archive")
    with pytest.raises(SystemExit, match=sha(b"not even an archive")):
        fetch(entry(archive, "tar", sha256=sha(b"else")), out / "runtime")
    assert os.listdir(out) == []


@pytest.fixture(autouse=True)
def pauses(monkeypatch):
    """The pauses between the tries of a download, which take no time here."""
    pauses = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    return pauses


GOOD = b"the archive"


class Answer(io.BytesIO):
    """length: what the server announces."""
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {} if length is None else {"Content-Length": str(length)}


class Broken(Answer):
    """Ends in the middle."""
    def read(self, size):
        data = super().read(4)
        if not data:
            raise http.client.IncompleteRead(b"")
        return data


@pytest.fixture
def download(monkeypatch, tmp_path):
    """download(answers) downloads GOOD from a server with these answers; returns the file and the answers left."""
    def run(*answers):
        answers = list(answers)

        def urlopen(url, timeout):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, Answer) else Answer(answer, len(answer))
        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        TOOLS["download"]("https://example.org/a", sha(GOOD), tmp_path / "a")
        return (tmp_path / "a").read_bytes(), answers
    return run


def test_download_is_tried_again(download, pauses):
    assert download(OSError("no route"), Broken(GOOD + b"longer"), TimeoutError(), GOOD, b"unused") == (
        GOOD, [b"unused"])
    assert len(pauses) == 3 and 0 < pauses[0] < pauses[1] < pauses[2]


def test_retries_last_about_three_minutes(download, pauses):
    with pytest.raises(OSError, match="6"):
        download(*(OSError(str(n)) for n in range(1, 8)))
    assert len(pauses) == 5 and pauses == sorted(set(pauses)) and 170 <= sum(pauses) <= 200


def test_download_that_ends_short_is_tried_again(download, pauses):
    assert download(*(Answer(GOOD[:4], len(GOOD)) for _ in range(3)), GOOD) == (GOOD, [])
    assert len(pauses) == 3


def test_download_that_always_ends_short_is_not_called_a_mismatch(download):
    with pytest.raises(OSError, match="only 4 of 11 bytes"):
        download(*(Answer(GOOD[:4], len(GOOD)) for _ in range(6)))


def status(code):
    return urllib.error.HTTPError("https://example.org/a", code, "no", {}, io.BytesIO())


@pytest.mark.parametrize("code", [408, 429, 500, 503])
def test_status_that_may_pass_is_tried_again(download, pauses, code):
    assert download(status(code), GOOD) == (GOOD, [])
    assert len(pauses) == 1


@pytest.mark.parametrize("code", [400, 401, 403, 404, 410])
def test_other_client_error_is_final(download, pauses, capsys, code):
    with pytest.raises(urllib.error.HTTPError):
        download(status(code), GOOD)
    assert pauses == [] and f"https://example.org/a: HTTPError: HTTP Error {code}" in capsys.readouterr().err


@pytest.mark.parametrize("answers", [[b"x", GOOD], [OSError(), b"x", GOOD], [Answer(b"x"), GOOD]])
def test_other_hash_is_never_tried_again(download, pauses, answers):
    with pytest.raises(SystemExit, match=sha(b"x")):
        download(*answers)
    assert len(pauses) == len(answers) - 2


def test_failed_download_leaves_nothing(tmp_path, out):
    with pytest.raises(OSError):
        fetch({"url": (tmp_path / "gone.zip").as_uri(), "sha256": sha(b""), "unpack": "zip", "root": "."}, out / "x")
    assert os.listdir(out) == []


@pytest.mark.skipif(os.name == "nt", reason="symbolic links and modes")
def test_tar_keeps_links_and_executables(tmp_path, out):
    archive = make_tar(tmp_path / "a.tar.xz", ("Wine Staging.app/wine/bin/wine", "program", b"run"),
                       ("Wine Staging.app/wine/lib/a.1", "file", b"lib"),
                       ("Wine Staging.app/wine/lib/a", "link", "a.1"), ("Wine Staging.app/other", "file", b""))
    fetch(entry(archive, "tar", "Wine Staging.app/wine"), out / "runtime")
    assert os.listdir(out) == ["runtime"] and sorted(os.listdir(out / "runtime")) == ["bin", "lib"]
    assert os.access(out / "runtime" / "bin" / "wine", os.X_OK)
    assert os.readlink(out / "runtime" / "lib" / "a") == "a.1"
    assert not os.access(out / "runtime" / "lib" / "a.1", os.X_OK)


@pytest.mark.parametrize("name, kind, value", [("../../evil", "file", b"x"), ("link", "link", "../../../evil")])
def test_tar_that_leaves_its_folder_is_refused(tmp_path, out, name, kind, value):
    with pytest.raises(tarfile.FilterError):
        fetch(entry(make_tar(tmp_path / "a.tar.xz", (name, kind, value)), "tar"), out / "runtime")
    assert os.listdir(out) == [] and not (tmp_path / "evil").exists()


def test_zip(tmp_path, out):
    fetch(entry(make_zip(tmp_path / "a.zip", tool=0o100755, text=0o100644, plain=0), "zip", "top"), out / "runtime")
    assert os.listdir(out) == ["runtime"] and (out / "runtime" / "plain").read_bytes() == b"plain"
    if os.name == "posix":
        assert {n: os.access(out / "runtime" / n, os.X_OK) for n in os.listdir(out / "runtime")} == {
            "tool": True, "text": False, "plain": False}
        assert (out / "runtime" / "plain").stat().st_mode & 0o600 == 0o600


def test_zip_never_leaves_its_folder(tmp_path, out):
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr("../../evil", "x")
    fetch(entry(tmp_path / "a.zip", "zip"), out / "runtime")
    assert os.listdir(out) == ["runtime"] and not (tmp_path / "evil").exists()


def test_zip_with_a_symbolic_link_is_refused(tmp_path, out):
    with pytest.raises(SystemExit, match="top/link.*symbolic link"):
        fetch(entry(make_zip(tmp_path / "a.zip", file=0o100644, link=0o120777), "zip", "top"), out / "runtime")
    assert os.listdir(out) == []


def test_whole_archive(tmp_path, out):
    fetch(entry(make_zip(tmp_path / "a.zip", a=0), "zip"), out / "new" / "runtime")
    assert (out / "new" / "runtime" / "top" / "a").is_file() and os.listdir(out / "new") == ["runtime"]


def test_root_that_is_not_there(tmp_path, out):
    with pytest.raises(SystemExit, match="other"):
        fetch(entry(make_zip(tmp_path / "a.zip", a=0), "zip", "other"), out / "runtime")
    assert os.listdir(out) == []


def test_existing_destination_is_kept(tmp_path, out):
    put(out / "runtime" / "mine", b"")
    with pytest.raises(SystemExit, match="exists"):
        fetch(entry(make_zip(tmp_path / "a.zip", a=0), "zip"), out / "runtime")
    assert os.listdir(out / "runtime") == ["mine"]


@pytest.fixture
def macos(monkeypatch):
    """A macOS with a fake hdiutil and ditto; the list of the programs that ran."""
    ran = []

    def run(argv, check):
        argv = [str(a) for a in argv]
        ran.append(argv[:2] if argv[0] == "hdiutil" else argv[:1])
        if argv[:2] == ["hdiutil", "attach"]:
            assert argv[2:5] == ["-nobrowse", "-readonly", "-mountpoint"] and Path(argv[5]).is_dir()
            assert Path(argv[6]).read_bytes() == b"dmg"
            put(Path(argv[5]) / "Demo.app" / "Contents" / "x", b"x")
        elif argv[0] == "ditto":
            if not Path(argv[1]).is_dir():
                raise subprocess.CalledProcessError(1, argv)
            put(Path(argv[2]) / "Contents" / "x", b"x")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "platform", "darwin")
    return ran


ATTACH, DITTO, DETACH = ["hdiutil", "attach"], ["ditto"], ["hdiutil", "detach"]


def test_dmg(tmp_path, out, macos):
    fetch(entry(put(tmp_path / "a.dmg", b"dmg"), "dmg", "Demo.app"), out / "runtime")
    assert macos == [ATTACH, DITTO, DETACH]
    assert os.listdir(out) == ["runtime"] and (out / "runtime" / "Contents" / "x").is_file()


def test_dmg_is_always_detached(tmp_path, out, macos):
    with pytest.raises(subprocess.CalledProcessError):
        fetch(entry(put(tmp_path / "a.dmg", b"dmg"), "dmg", "Other.app"), out / "runtime")
    assert macos == [ATTACH, DITTO, DETACH] and os.listdir(out) == []


def test_dmg_only_on_macos(tmp_path, out, macos, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(SystemExit, match="macOS"):
        fetch(entry(put(tmp_path / "a.dmg", b"dmg"), "dmg", "Demo.app"), out / "runtime")
    assert macos == [] and os.listdir(out) == []


@pytest.mark.parametrize("name, system", [("none", "linux"), ("wine", "windows")])
def test_unknown_runtime(tmp_path, name, system):
    done = subprocess.run([sys.executable, str(TOOL), name, system, str(tmp_path / "x")], capture_output=True, text=True)
    assert done.returncode == 1 and f"no {name} for {system}" in done.stderr


def test_runtimes_json():
    runtimes = json.loads((ROOT / "runtimes.json").read_text(encoding="utf-8"))
    assert {name: sorted(systems) for name, systems in runtimes.items()} == {
        "scummvm": ["macos", "source", "windows"], "dosbox": ["linux", "macos", "windows"],
        "wine": ["linux", "macos"], "wine-source": ["source"], "innoextract": ["linux", "source", "windows"],
        "cncddraw": ["linux", "macos", "windows"]}
    for systems in runtimes.values():
        for e in systems.values():
            assert e.keys() == {"url", "sha256", "unpack", "root"}
            assert e["url"].startswith("https://") and re.fullmatch("[0-9a-f]{64}", e["sha256"])
            assert e["url"].endswith({"zip": ".zip", "dmg": ".dmg", "tar": (".tar.xz", ".tar.gz")}[e["unpack"]])
