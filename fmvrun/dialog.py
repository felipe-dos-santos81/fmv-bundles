import os
import shutil
import subprocess
import sys
from functools import cache

from .paths import system

_MAC_SCRIPT = "on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv)\nend run"
_MAC_NOTICE = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"

PREPARING = "Preparing the game. The first start can take some minutes."


def _shown(cmd):
    """Whether a dialog program showed its dialog, also when the player closed it or it timed out (1, 5)."""
    try:
        # zenity returns 1 without a display too, and says so in the player's language
        done = subprocess.run(cmd, stderr=subprocess.PIPE, env={**os.environ, "LANGUAGE": "en"}, check=False)
    except OSError:
        return False
    return done.returncode == 0 or done.returncode in (1, 5) and b"display" not in done.stderr.lower()


def _show(title, message):
    s = system()
    if s == "macos":
        subprocess.run(["osascript", "-e", _MAC_SCRIPT, title, message], check=False)
    elif s == "windows":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
    else:
        text = f" {message}" if message.startswith("-") else message  # these two would take it for an option
        for cmd in (["zenity", "--error", "--no-markup", "--title", title, "--text", message],
                    ["kdialog", "--error", message, "--title", title],
                    ["xmessage", text],
                    ["notify-send", "--urgency=critical", title, text]):
            if shutil.which(cmd[0]) and _shown(cmd):
                return


def alert(title, message):
    """Never raises: this runs when something else has already gone wrong."""
    try:
        if sys.stderr is not None:
            print(f"{title}: {message}", file=sys.stderr)
    except Exception:
        pass
    if os.environ.get("FMVRUN_NO_DIALOG") == "1":
        path = os.environ.get("FMVRUN_MESSAGE_FILE")
        if path:
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(message + "\n")
            except Exception:
                pass
        return
    try:
        _show(title, message)
    except Exception:
        pass


@cache  # one notice per launch
def notify_preparing(title):
    """Does not wait and never raises."""
    try:
        if sys.stderr is not None:
            print(f"{title}: {PREPARING}", file=sys.stderr)
        if os.environ.get("FMVRUN_NO_DIALOG") == "1":
            return
        commands = {"macos": [["osascript", "-e", _MAC_NOTICE, title, PREPARING]],
                    "linux": [["notify-send", title, PREPARING],
                              ["zenity", "--notification", "--text", f"{title}\n{PREPARING}"]]}
        for cmd in commands.get(system(), []):  # on Windows a box would stay in front of the game
            if shutil.which(cmd[0]):
                subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
    except Exception:
        pass
