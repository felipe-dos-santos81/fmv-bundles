# Ripper

## Edition

DOS, English, six CDs, version 1.05. The discs have an earlier version: Take 2's patches 1.03 and 1.05 are needed too.

This package is not complete yet: it does not install the patches. See `docs/ripper-assembly.md`.

## Your files

Put images of the six CDs into `game/`: `.cue` with its `.bin`, or `.iso`. Their names do not matter. Folders with the files of a CD are not accepted.

## Settings, saves and log

They are in one folder. Delete it to reset the game; that deletes the saves too.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Ripper (fmv-bundles)` |
| Linux | `~/.local/share/Ripper (fmv-bundles)` (`$XDG_DATA_HOME/Ripper (fmv-bundles)` if that variable is an absolute path) |
| Windows | `%LOCALAPPDATA%\Ripper (fmv-bundles)` |

- `work/c/RIPPER`: the saves (`RIPPER*.SAV`), the game's own settings (`SETTINGS.DEF`) and screenshots (`SHOT*.PCX`).
- `dosbox.conf` and `RIPPER1.cue` to `RIPPER6.cue` are written again at every launch.
- `capture`: DOSBox's own screenshots and recordings.
- `Ripper (fmv-bundles).log`: the log of the last launch.

DOSBox also makes a few empty folders in its own settings folder. Your own DOSBox settings are not used, except the key bindings.

## Known limits

- All six discs are mounted at once and `TAKE2.INI` tells the game to read each from its own drive, so there is no swapping.
- `TAKE2.INI` is ours. Do not run SETUP: it may remove `game on hd`, which makes that work.
- `fixes/patch_mouse.py` halves the mouse speed in a copy of `RIPPER.EXE`. The game's cursor is relative, so it can be offset from the pointer: sweep the pointer across to the opposite edge.
- The mouse is never captured, unless you press DOSBox's capture key (Ctrl+F10; Cmd+F10 on macOS) or go to fullscreen (Alt+Enter; Option+Enter on macOS), which also captures it, except with more than one display.
- The game folder may not have a quotation mark in its path, and the path of an image may have at most 255 bytes.

## Status

| macOS | Linux | Windows |
|---|---|---|
| not released | not released | not released |
