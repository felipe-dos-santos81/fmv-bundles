# Checks on a real machine

Run each package for the owner's Mac and for one other system, with your own copy of the game. Write the result in the table at the end and in the game's Status table.

## Every package

1. The game starts and shows a window, not fullscreen.
2. The pointer leaves the window freely and is never held in it.
3. You reach the main menu. Video and sound play.
4. Where the game has saves: save, quit, start again, load.
5. Quit. No process of the engine is left (`ps`, Activity Monitor or Task Manager).
6. A wrong edition (for example an empty or changed `game` folder) gives a dialog that names the working edition.

## Special items

- Phantasmagoria and Phantasmagoria 2: the package has ScummVM 2026.4.0, the fixes were made with 2.6.0. Check the video options and, for Phantasmagoria 2, that the censoring is off. The log line `Skipping blacklisted patch file 65535.MAP` (Phantasmagoria) is normal.
- The 7th Guest:
  - A warning dialog can appear at launch. Click Start.
  - The start menu is our text menu (patched copy of `INTRO.GJD`). Check that it is readable and that New Game, Load and Quit work.
  - The map is black. Save with F10 (or fn+F10).
  - Quit on the start menu needs two clicks on the same spot.
- The 11th Hour: F10 opens ScummVM's menu; save and load from it. Gameplay is not tested beyond the skull brightness screen.
- Gabriel Knight 2: only the intro credits were seen. Check mouse input, sound, saving and loading.
- Ripper: not released, so there is no package yet. When there is one: it reaches the main menu with sound, and the cursor moves at the pointer's speed. If not, change only `mouse_sensitivity` in the package's `fixes/dosbox.conf` (not in the state folder's `dosbox.conf`, which is written again at every launch) and record the value. Reading discs 2 to 6 and restoring a save are not tested.
- Linux, all games: the ScummVM build was started under a virtual display on an arm64 machine, up to the games' first screens. Gameplay, sound and saving were not tested there, and the x86_64 build was not run at all. On a system without SDL2: a dialog says that the game did not start and names the log, and the log says that SDL2 is missing.
- ScummVM, all systems: it runs from the package (on macOS from `Contents/Resources/runtime`) and finds its themes there: its own menu (Ctrl+F5, or F10 where the game's README says so) has ScummVM's modern look and the log names no missing theme.
- macOS: the Dock icon of the launcher while the game runs. Write down whether it stays, bounces or says "not responding" beside the engine's own icon.
- macOS: the `xattr` step; the app opens after it. Windows: SmartScreen, then "Run anyway".

## Packages

| Package | macOS | Linux | Windows |
|---|---|---|---|
| Phantasmagoria | | | |
| Phantasmagoria 2 | | | |
| The 7th Guest | | | |
| The 11th Hour | | | |
| Gabriel Knight 2 | | | |
| Ripper | not released | not released | not released |
