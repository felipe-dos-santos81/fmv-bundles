# Who Shot Johnny Rock?

## Edition

Digital Leisure's Windows version, 2003 (English). Not the DOS version.

## Your files

Copy the contents of the disc into `game/`: the folder that holds `WSJR.exe`, or only what is in it. A copy of the installed game folder is accepted too if it has the same files. An `.iso` is not supported yet: open (mount) it and copy what is in it.

`WSJR.exe` must be the original. A copy that was changed is refused as another edition.

The game runs from a working copy, so it needs its size on the disk twice, and three times for a short while when a new version of the package makes that copy again.

## Settings, saves and log

The game saves nothing, and forgets its options when it is closed. One folder holds the rest. Deleting it loses nothing: it is made again.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Who Shot Johnny Rock (fmv-bundles)` |
| Linux | `~/.local/share/Who Shot Johnny Rock (fmv-bundles)` (`$XDG_DATA_HOME/Who Shot Johnny Rock (fmv-bundles)` if that variable is an absolute path) |

- `work/WSJR`: the working copy of the game.
- `bottle`: Wine's own files (the prefix).
- `Who Shot Johnny Rock (fmv-bundles).log`: the log of the last launch.

## Keys

Not tried, and taken from the game's help file: right click, Enter, 1, 2, F, Esc in full screen, R, P, M, B and T.

- Left click: shoot. Right click: reload.
- Enter: skip the introduction.
- 1 and 2: Normal and Double Size window. F: full screen. Esc: leave full screen. In a window, Esc quits the game.
- R: toggle "Move Mouse on Reload". It starts on: right-click also moves the pointer to the bottom of the window. R turns that off until the game is closed.
- P: pause. M: mute. B: show or hide the bullets. T: "Transparent Bullet Display".

## What our fixes do

- The game plays its clips through DirectShow and times every shot in frames. Wine has no decoder for them of its own, and does not count in frames. `wsjrplay.dll` is our player for these clips (built from `families/wine/wsjrplay` of the fmv-bundles repository). It also sets the size of the window.
- It makes the background of the bullet strip transparent.
- `WSJR.exe` is not changed.

The game uses the desktop pointer and never holds it in the window, so the sight follows the pointer.

## Known limits

- Normal Size should be 960x720. Double Size was not seen.
- The program asks for `Warehouse/warehouseend.MPG`, but the copy that was checked has only `warehouseend.mpeg`. This was found by searching the program for names. That scene was not played.
- The bullet strip is blank while the window is in the background. It is right once the window is active.
- Nothing is tested from this package yet. Earlier builds of these fixes were tested on a Mac, in a bundle made by hand: menus, shots, dying, the doctor scene and continuing. Reloading, full screen, Double Size, the timing of the sound and the later scenes were not tried.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | no package |
