# Mad Dog II: The Lost Gold

## Edition

Digital Leisure's Windows version, 2003 (English). Not the DOS version.

## Your files

Copy the contents of the disc into `game/`: the folder that holds `MD2.exe`, or only what is in it. A copy of the installed game folder is accepted too if it has the same files. An `.iso` is not supported yet: open (mount) it and copy what is in it.

`MD2.exe` must be the original. A copy that was changed is refused as another edition.

The game runs from a working copy, so it needs its size on the disk twice, and three times for a short while when a new version of the package makes that copy again.

## Settings, saves and log

The game saves nothing, and forgets its options when it is closed. One folder holds the rest. Deleting it loses nothing: it is made again.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Mad Dog II (fmv-bundles)` |
| Linux | `~/.local/share/Mad Dog II (fmv-bundles)` (`$XDG_DATA_HOME/Mad Dog II (fmv-bundles)` if that variable is an absolute path) |

- `work/MD2`: the working copy of the game.
- `bottle`: Wine's own files (the prefix).
- `Mad Dog II (fmv-bundles).log`: the log of the last launch.

## Keys

Not tried, and taken from the game's help file: right click, F, Esc, R, P, M, B and T.

- Left click: shoot. Right click: reload.
- Left click: skip the introduction or a clip.
- 1 and 2: Normal and Double Size window. F: full screen. Esc: leave full screen.
- R: toggle "Move Mouse on Reload", which starts off.
- P: pause. M: mute. B: show or hide the bullets. T: "Transparent Bullet Display".

## What our fixes do

- The game plays its clips through DirectShow and times every shot in frames. Wine has no decoder for them of its own, and does not count in frames. `wsjrplay.dll` is our player for these clips (built from `families/wine/wsjrplay` of the fmv-bundles repository). It also sets the size of the window.
- It makes the background of the bullet strip transparent and has the strip drawn, which otherwise stays empty.
- `fixes/patch_reload.py` changes a copy of `MD2.exe`: "Move Mouse on Reload" starts off, so that the game never moves the pointer.
- `MD2.exe` starts `md2a.exe` instead of itself if that file is beside it. If your copy has one, it is left out of the working copy.

The game uses the desktop pointer and never holds it in the window, so the sight follows the pointer.

## Known limits

- Normal Size should be 960x720 and Double Size about 1280x960. On the one Mac where it was seen, with a screen of 1512x982, the picture in Double Size became 1284x897.
- The sound of `Town2/death13.mpg` ends early. That is how the disc is.
- Previews: the copy that was checked has only the Mad Dog II clip. The other entries return to the list.
- Nothing is tested from this package yet. Earlier builds of these fixes were tested on a Mac, in a bundle made by hand: the main menu, difficulty, shooting, a death and the return to the checkpoint, skipping a clip, Previews, New Game and the window sizes. Reloading was not seen, and sound was not listened to. Full screen, Pause and the later scenes were not tried.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | no package |
