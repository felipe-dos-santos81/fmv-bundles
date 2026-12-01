# The 11th Hour

## Edition

GOG release (English). The files were checked with the ones inside GOG's Mac version of 2016. Whether the Windows release has exactly the same files is not known.

## Your files

Copy the folder `The 11th Hour`, which holds the folders `GROOVIE` and `MEDIA`, into `game/`, or only what is in it. In GOG's Mac version it is:

`The 11th Hour.app/Contents/Resources/game/11th Hour.app/Contents/Resources/drive_c/Program Files/The 11th Hour`

## Settings, saves and log

They are in one folder. Delete it to reset the game; that deletes the saves too.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/The 11th Hour (fmv-bundles)` |
| Linux | `~/.local/share/The 11th Hour (fmv-bundles)` (`$XDG_DATA_HOME/The 11th Hour (fmv-bundles)` if that variable is an absolute path) |
| Windows | `%LOCALAPPDATA%\The 11th Hour (fmv-bundles)` |

- `saves`: the saves. To keep playing from a previous ScummVM setup, copy its save files here.
- `scummvm.ini`: the settings, created at the first launch. Edit it only while the game is closed.
- `The 11th Hour (fmv-bundles).log`: the log of the last launch.

## Known limits

- F10 (or fn+F10) opens ScummVM's menu.
- The data also has The Making of The 11th Hour and a Clandestiny trailer. The launcher does not start them.
- Tested only up to the skull brightness screen. Gameplay, F10, saving, loading and quitting are not tested.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | untested |
