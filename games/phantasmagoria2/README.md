# Phantasmagoria 2: A Puzzle of Flesh

## Edition

GOG Windows release (English).

Checked with GOG build 53776380720162286 (`buildId` in `goggame-1207658841.info`).

## Your files

Use GOG's offline Windows installer.

- On Windows: install the game, then copy what is in the installed folder into `game/`.
- On any system: unpack the installer with `innoextract --gog`, then copy the folder that holds `RESSCI.000` into `game/`, or only what is in it.

Extra files, such as GOG's own `ScummVM` folder, do no harm.

## Settings, saves and log

They are in one folder. Delete it to reset the game; that deletes the saves too.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Phantasmagoria 2 (fmv-bundles)` |
| Linux | `~/.local/share/Phantasmagoria 2 (fmv-bundles)` (`$XDG_DATA_HOME/Phantasmagoria 2 (fmv-bundles)` if that variable is an absolute path) |
| Windows | `%LOCALAPPDATA%\Phantasmagoria 2 (fmv-bundles)` |

- `saves`: the saves. To keep playing from a previous ScummVM setup, copy its save files here.
- `scummvm.ini`: the settings, created at the first launch. Edit it only while the game is closed.
- `Phantasmagoria 2 (fmv-bundles).log`: the log of the last launch.

## Known limits

- The game's censoring option is off in the settings (`enable_censoring=false`).
- The fixes were made with ScummVM 2.6.0. With ScummVM 2026.4.0, which the package has, the game is not tested yet.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | untested |
