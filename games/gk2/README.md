# The Beast Within: A Gabriel Knight Mystery

## Edition

GOG Windows release (English).

Checked with GOG build 51144777300670304 (`buildId` in `goggame-1207658837.info`).

## Your files

Use GOG's offline Windows installer.

- On Windows: install the game, then copy what is in the installed folder into `game/`.
- On any system: unpack the installer with `innoextract --gog`, then copy the folder that holds `RESSCI.000` into `game/`, or only what is in it.

Extra files, such as GOG's own `ScummVM` folder, do no harm.

## Settings, saves and log

They are in one folder. Delete it to reset the game; that deletes the saves too.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Gabriel Knight 2 (fmv-bundles)` |
| Linux | `~/.local/share/Gabriel Knight 2 (fmv-bundles)` (`$XDG_DATA_HOME/Gabriel Knight 2 (fmv-bundles)` if that variable is an absolute path) |
| Windows | `%LOCALAPPDATA%\Gabriel Knight 2 (fmv-bundles)` |

- `saves`: the saves. To keep playing from a previous ScummVM setup, copy its save files here.
- `scummvm.ini`: the settings, created at the first launch. Edit it only while the game is closed.
- `Gabriel Knight 2 (fmv-bundles).log`: the log of the last launch.

## Known limits

- `RESMAP.001` without a `RESSCI.001` is how GOG ships the game. ScummVM ignores it.
- `PATCHES` and the `*.PAT` files are Sierra's fixes and are needed.
- Tested only up to the intro credits. Mouse input, gameplay, sound, saving and loading are not tested.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | untested |
