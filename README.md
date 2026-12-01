# fmv-bundles

Packages that start old FMV adventure games in a window on a modern computer. Each package holds a game engine (ScummVM, DOSBox or Wine), a small launcher, and fixes that were worked out for one game.

## What this is not

- It has no game data. You need your own copy of each game.
- It downloads no game. It only reads the copy you give it, and never changes it.
- It is not a store or a patcher for other games.

## Games

| Game | Id | Engine | Release |
|---|---|---|---|
| Phantasmagoria | `phantasmagoria` | ScummVM | released (v0.1.0) |
| Phantasmagoria 2: A Puzzle of Flesh | `phantasmagoria2` | ScummVM | released (v0.1.0) |
| The 7th Guest | `t7g` | ScummVM | released (v0.1.0) |
| The 11th Hour | `11h` | ScummVM | released (v0.1.0) |
| The Beast Within: A Gabriel Knight Mystery (Gabriel Knight 2) | `gk2` | ScummVM | released (v0.1.0) |
| Ripper | `ripper` | DOSBox | not released yet: the patch files are not added |
| Crime Patrol | `crimepatrol` | Wine (macOS, Linux) | released (v0.2.0), not tested yet |
| Who Shot Johnny Rock? | `johnnyrock` | Wine (macOS, Linux) | released (v0.2.0), not tested yet |
| Mad Dog McCree | `maddog` | Wine (macOS, Linux) | released (v0.2.0), not tested yet |
| Mad Dog II: The Lost Gold | `maddog2` | Wine (macOS, Linux) | released (v0.2.0), not tested yet |
| The X-Files, Black Dahlia | | Wine | not released yet; planned, with no date |

Each game has a `games/<id>/README.md` with the edition that works, how to supply your files, and its known limits.

## Use a package

1. Unpack the package for your system: `<id>-macos.zip`, `<id>-windows.zip` or `<id>-linux.tar.xz`. It makes a folder with the same name.
2. Do the steps for your system below.
3. Put your own copy of the game into the folder `game`. The file `PUT YOUR GAME HERE.txt` in it says what is accepted. If the copy is a wrong edition, the launcher says which edition works and which file differs.
4. Start the game.

To update, put your game into the new package's folder `game`, or keep the old package. While the new folder is empty, the game in the old one is still used if the new package has the same fixes; if not, it asks for the game again.

### macOS

- Apple Silicon only. Intel Macs are not supported.
- The Wine games also need Rosetta. To install it, run `softwareupdate --install-rosetta` in Terminal.
- The app is not notarized, so macOS blocks it. In Terminal, run this with the path of the unpacked folder:

  `xattr -dr com.apple.quarantine "<the folder>"`

- Keep the `.app` beside the folder `game`.

### Windows

- SmartScreen warns about the program, because it is not signed. Choose "More info", then "Run anyway".

### Linux

- x86_64 only, with glibc 2.35 or newer (Ubuntu 22.04 or newer, or the same age).
- For the ScummVM games the system must provide SDL2, plus libstdc++, libgcc, zlib, FreeType and libpng. The last four are on every desktop. SDL2 is not always there:

  | System | Package |
  |---|---|
  | Debian, Ubuntu | `libsdl2-2.0-0` |
  | Fedora | `SDL2` (or `sdl2-compat`) |

- For the Wine games the system must provide these 64-bit libraries (no 32-bit ones). Most desktops have them:

  | For | Libraries |
  |---|---|
  | Wine's core | `libgcc_s.so.1` |
  | Fonts | `libfreetype.so.6`, `libfontconfig.so.1` |
  | Window, X11 | `libX11.so.6`, `libXext.so.6`; for all functions also `libXcomposite.so.1`, `libXcursor.so.1`, `libXfixes.so.3`, `libXi.so.6`, `libXinerama.so.1`, `libXrandr.so.2`, `libXrender.so.1`, `libXxf86vm.so.1`, `libxkbregistry.so.0` |
  | Window, Wayland without X11 | `libwayland-client.so.0`, `libwayland-egl.so.1`, `libxkbcommon.so.0`, `libxkbregistry.so.0` |
  | Graphics | `libEGL.so.1`, `libGL.so.1`, `libvulkan.so.1` |
  | Sound | `libpulse.so.0` or `libasound.so.2` |

  The log of the last launch says that FreeType is missing, or EGL, OpenGL or Vulkan if they are used. Without the X11 and the Wayland libraries it says that no driver could be loaded. It does not name the other libraries, nor those for sound.
- With ScummVM on Linux, the music of The 7th Guest and The 11th Hour is the built-in AdLib sound only.

## Windowed, no mouse capture

No game starts in fullscreen, and the mouse is never captured: it can always leave the window. If you switch to fullscreen yourself, the engine may capture it.

## Settings, saves and log

Each game keeps them in one folder, named `<Game name> (fmv-bundles)`:

| System | Where |
|---|---|
| macOS | `~/Library/Application Support/` |
| Linux | `~/.local/share/` (`$XDG_DATA_HOME` if it is an absolute path) |
| Windows | `%LOCALAPPDATA%\` |

The `saves` folder, `scummvm.ini` (or `dosbox.conf`) and the log of the last launch are in it; for a Wine game, the working copy of the game, Wine's own files and the log. Close the game before you edit `scummvm.ini`. Do not edit `dosbox.conf`: it is written again at every launch. Deleting the folder resets the game and deletes the saves. The game's README has the details.

## Status

Nobody has played a game with these packages yet. `untested` means exactly that. Only the Linux ScummVM build was started with the five games, under a virtual display on an arm64 machine, up to their first screens. The released Linux packages are x86_64.

| Game | macOS | Linux | Windows |
|---|---|---|---|
| Phantasmagoria | untested | untested | untested |
| Phantasmagoria 2 | untested | untested | untested |
| The 7th Guest | untested | untested | untested |
| The 11th Hour | untested | untested | untested |
| Gabriel Knight 2 | untested | untested | untested |
| Crime Patrol | untested | untested | no package |
| Who Shot Johnny Rock? | untested | untested | no package |
| Mad Dog McCree | untested | untested | no package |
| Mad Dog II | untested | untested | no package |

Ripper, The X-Files and Black Dahlia are not released. Their packages are not built.

## Report a result

Open an issue. Say the game, your system and its version, what you did, and what you saw. Attach the log of the last launch (see above). Do not attach any game file.

## Build

You need Python 3.12 or newer.

```
pip install -e '.[dev]'
pytest -q
```

`tools/build_package.py` puts one package together from the frozen launcher, the engines and tools pinned in `runtimes.json` (each with its SHA-256), and `games/<id>`. A macOS package can only be built on macOS. `docs/game-json.md` describes `games/<id>/game.json`. `docs/owner-checks.md` lists what to check on a real machine.

## Licence

Our code is MIT (`LICENSE`). These parts of the repository have other licences:

- `families/wine/wow64cpu/`: LGPL-2.1.
- `families/wine/wsjrplay/pl_mpeg.h`, by Dominic Szablewski: MIT.
- `games/t7g/fixes/font.ttf`, Liberation Serif Bold: SIL Open Font License 1.1 (`games/t7g/fixes/font-LICENSE.txt`).

Each package has a `licenses` folder with the texts of what it contains, and `SOURCES.txt` with where to get the source of the programs we did not write.
