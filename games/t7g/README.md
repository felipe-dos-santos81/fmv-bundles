# The 7th Guest

## Edition

The 7th Guest: 25th Anniversary Edition, GOG Windows release. ScummVM does not fully support this edition; see the known limits.

## Your files

Use GOG's offline Windows installer.

- On Windows: install the game, then copy what is in the installed folder into `game/`.
- On any system: unpack the installer with `innoextract --gog`, then copy the folder that holds `INTRO.GJD` into `game/`, or only what is in it.

Extra files, such as GOG's own `ScummVM` folder, do no harm.

## Settings, saves and log

They are in one folder. Delete it to reset the game; that deletes the saves too.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/The 7th Guest (fmv-bundles)` |
| Linux | `~/.local/share/The 7th Guest (fmv-bundles)` (`$XDG_DATA_HOME/The 7th Guest (fmv-bundles)` if that variable is an absolute path) |
| Windows | `%LOCALAPPDATA%\The 7th Guest (fmv-bundles)` |

- `saves`: the saves. To keep playing from a previous ScummVM setup, copy its save files here.
- `scummvm.ini`: the settings, created at the first launch. Edit it only while the game is closed.
- `The 7th Guest (fmv-bundles).log`: the log of the last launch.

## Known limits

- A warning can appear at launch. Click Start.
- This edition's start menu, mansion map, save board and confirmation prompts are solid black in ScummVM, because the edition's own engine draws them. `fixes/patch_menu.py` draws a text start menu into a copy of `INTRO.GJD`. Your own file does not change, and no other file is patched.
- The map has no replacement. Save with F10 (or fn+F10), which opens ScummVM's menu.
- Quit on the start menu needs two clicks on the same spot. The first opens a confirmation that is not drawn.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | untested |
