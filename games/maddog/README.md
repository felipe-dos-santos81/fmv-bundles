# Mad Dog McCree

## Edition

Digital Leisure's Windows version, 2002 (English). Not the DOS version.

## Your files

Copy the contents of the disc into `game/`: the folder that holds `MDM.exe`, or only what is in it. A copy of the installed game folder is accepted too if it has the same files. An `.iso` is not supported yet: open (mount) it and copy what is in it. The disc's `E3` folder (press material) is not needed and is left out of the working copy.

`MDM.exe` must be the original. A copy that was changed is refused as another edition.

The game runs from a working copy, so it needs its size on the disk twice, and three times for a short while when a new version of the package makes that copy again.

## Settings, saves and log

The game saves nothing, and forgets its options when it is closed. One folder holds the rest. Deleting it loses nothing: it is made again.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Mad Dog McCree (fmv-bundles)` |
| Linux | `~/.local/share/Mad Dog McCree (fmv-bundles)` (`$XDG_DATA_HOME/Mad Dog McCree (fmv-bundles)` if that variable is an absolute path) |

- `work/MDM`: the working copy of the game.
- `bottle`: Wine's own files (the prefix).
- `Mad Dog McCree (fmv-bundles).log`: the log of the last launch.

## Keys

Not tried, and taken from the game's help file: F, Esc, R, P, M, B and T.

- Left click: shoot. Right click: reload.
- Left click: skip the introduction.
- 1 and 2: Normal and Double Size window. F: full screen. Esc: leave full screen.
- R: toggle "Move Mouse on Reload", which starts off.
- P: pause. M: mute. B: show or hide the bullets. T: "Transparent Bullet Display".

## What our fixes do

- The game plays its clips through DirectShow and times every shot in frames. Wine has no decoder for them of its own, and does not count in frames. `wsjrplay.dll` is our player for these clips (built from `families/wine/wsjrplay` of the fmv-bundles repository). It also sets the size of the window.
- It makes the background of the bullet strip transparent and has the strip drawn, which otherwise stays empty.
- `fixes/patch_reload.py` changes a copy of `MDM.exe`: "Move Mouse on Reload" starts off, so that the game never moves the pointer.
- `MENUS/difficulty.mpg` is a bare video stream without sound. The player takes it as it is; that was decoded by a test, but not seen on screen yet.

The game uses the desktop pointer and never holds it in the window, so the sight follows the pointer.

## Known limits

- Normal Size should be 960x720 and Double Size about 1280x960. On the one Mac where it was seen, with a screen of 1512x982, the picture in Double Size became 1284x897.
- File > New Game from the town menu can leave that menu active, so that a click in the opening scene jumps to the saloon (seen once). Starting the game again avoids it.
- Nothing is tested from this package yet. Earlier builds of these fixes were tested on a Mac, in a bundle made by hand: the introduction, the difficulty screen, shooting and reloading, killing the first gunman, dying, the town menu and the window sizes. Sound was not listened to. Full screen, Pause and the later scenes were not tried.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | no package |
