# Crime Patrol

## Edition

Digital Leisure's Windows version, 2003 (English). Not the DOS version.

## Your files

Copy the contents of the disc into `game/`: the folder that holds `CP.exe`, or only what is in it. A copy of the installed game folder is accepted too if it has the same files. An `.iso` is not supported yet: open (mount) it and copy what is in it.

`CP.exe` must be the original. A copy that was changed is refused as another edition.

The game runs from a working copy, so it needs its size on the disk twice, and three times for a short while when a new version of the package makes that copy again.

## Settings, saves and log

The game saves nothing, and forgets its options when it is closed. One folder holds the rest. Deleting it loses nothing: it is made again.

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Crime Patrol (fmv-bundles)` |
| Linux | `~/.local/share/Crime Patrol (fmv-bundles)` (`$XDG_DATA_HOME/Crime Patrol (fmv-bundles)` if that variable is an absolute path) |

- `work/CrimePatrol`: the working copy of the game.
- `bottle`: Wine's own files (the prefix).
- `Crime Patrol (fmv-bundles).log`: the log of the last launch.

## Keys

Not tried, and taken from the game's help file: Enter, 1, 2, F, Esc, R, P, M, B and T.

- Left click: shoot. Right click: reload.
- Enter: skip the introduction.
- 1 and 2: Normal and Double Size window. F: full screen. Esc: leave full screen.
- R: toggle "Move Mouse on Reload", which starts off.
- P: pause. M: mute. B: show or hide the bullets. T: "Transparent Bullet Display".

## What our fixes do

- The game plays its clips through DirectShow and times every shot in frames. Wine has no decoder for them of its own, and does not count in frames. `dinput8.dll` is our player for these clips (built from `games/crimepatrol/fixes/shim` of the fmv-bundles repository). It also sets the size of the window.
- It starts the game with "Move Mouse on Reload" off, so that the game never moves the pointer, and with "Transparent Bullet Display" off, because the display is white when transparent. It changes only the running program, not `CP.exe`.
- The DLL is made for this `CP.exe` only. If the program differs, it stops with a message.

The game uses the desktop pointer and never holds it in the window, so the sight follows the pointer.

## Known limits

- The game starts in Double Size, which should be about 1280x960. On the one Mac where it was seen, with a screen of 1512x982, the picture became 1280x897. Normal size should be 960x720.
- ScummVM's engine for these games only runs the DOS version, not this one.
- Nothing is tested from this package yet. Earlier builds of these fixes were tested on a Mac, in a bundle made by hand: menus, a difficulty, one mission with a hit, a death and a reload. Sound was not listened to. Full screen, Previews, Pause and the later ranks were not tried.

## Status

| macOS | Linux | Windows |
|---|---|---|
| untested | untested | no package |
