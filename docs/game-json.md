# game.json

One file per game, read by `fmvrun/game.py`. Every field is required unless marked optional. Unknown fields in the game, an input form or a file entry are refused. Paths are relative, use `/`, and have no `.` or `..` part.

## Game

| Field | Meaning |
|---|---|
| `id` | Short name, as in `games/<id>` |
| `name` | Name shown to the player |
| `state_name` | Name of the folder that holds the player's settings, saves and working copy: `<Name> (fmv-bundles)`, unique |
| `family` | `scummvm`, `dosbox` or `wine` |
| `systems` | Systems the game is packaged for: `macos`, `linux`, `windows`. May be empty |
| `edition` | The edition that works, shown when another one is refused |
| `manifest_version` | Number. Raise it when the working copy must be rebuilt for another reason than a change of `game.json` or of a file in the game's `fixes` folder: those rebuild it by themselves. A rebuild keeps what `writable` names |
| `inputs` | Input forms the player may supply, tried in order |
| `patches` | Patches applied to the working copy |
| `writable` | Paths or patterns (`c/RIPPER/*.SAV`), relative to the working copy, that the game writes. Compared without case; `*` also matches `/`; a folder covers everything in it. They are copied, never linked, and kept when the working copy is rebuilt (patched files are not) |
| `family_config` | Settings for the family's launcher. `scummvm`: `target` (ScummVM's game id). `dosbox`: nothing. The settings are in `fixes/dosbox.conf`, which mounts each disc as `<volume label>.cue`. DOSBox needs images, so the input forms of a DOSBox game set `images_only` to `true`. `wine`: see below |

## Input form

| Field | Meaning |
|---|---|
| `form` | `folder`, `gog-installer` or `images` |
| `label` | Short description shown to the player |
| `identify` | Files that must all match. At least one. Only game data: no store metadata, manuals, or files that the game writes. `tools/make_manifest.py` prints this list |
| `assemble` | Steps that build the working copy from this form. `[]` for a plain folder |
| `images_only` | Optional, `images` forms. `true`: a disc may not be given as a folder. Default `false` |

## File entry (`identify`)

| Field | Meaning |
|---|---|
| `path` | File, compared without case. The working copy uses this spelling |
| `size` | Size in bytes |
| `sha256` | Optional. Lower-case hash. Without it (or `null`) only name and size are checked |
| `disc` | Optional. Volume label of the disc that holds the file (`images` forms). Without it the file lies beside the images |

## Discs (`images` forms)

A disc is recognized by its volume label and its listed files, never by the name of the image. It may be:

- An `.iso`, or a `.cue` with its `.bin` (`MODE1/2048`, `MODE1/2352` or `MODE2/2352`; the first data track is used).
- A folder that holds the files listed for that label: the game folder itself or a folder directly in it.

Images lie in the game folder or in folders directly in it (`Disc 1/x.cue`). Names are the ISO 9660 ones, without `;1`. Files whose names are unsafe or that Windows cannot write (`CON`, `A?B`) are not seen.

## Assemble steps

`{"from_disc": "<volume label>", "path": "<file or folder>", "to": "<path>", "skip": ["<pattern>"]}` puts a disc, or a file or folder of it, into the working copy.

| Field | Meaning |
|---|---|
| `from_disc` | Volume label, as in `identify` |
| `path` | File or folder on the disc, in any case. `""` for the whole disc |
| `to` | Where it goes in the working copy: the file itself, or the folder that gets the contents. `.` for the working copy itself |
| `skip` | Optional. Patterns, as in `writable` but relative to `path`, of what is left out of a folder |

Files get the spelling of `patches`, else of `identify`, else the disc's; a single file gets that of `to`. A folder adds to what earlier steps wrote and replaces nothing. A single file replaces a file, never a folder. From an image the files are copied; from a disc given as a folder they are linked, and copied if `writable` names them.

`{"from_game": "<file or folder>", "to": "<path>", "skip": ["<pattern>"]}` puts the player's folder that holds the files of `identify`, or a file or folder of it (`from_game`: `""` for all of it), into the working copy, as `from_disc` does with a disc given as a folder. `to` and `skip` are as there. Without such a step, a `folder` form has all of the player's folder at the top of the working copy; with one, only what the steps put there.

`{"innoextract": "<setup program>", "subdir": "<folder>"}` unpacks a GOG installer into the working copy.

| Field | Meaning |
|---|---|
| `innoextract` | The `setup_*.exe`, as in `identify`. Its `.bin` parts lie beside it |
| `subdir` | Optional, `app` by default. The folder of the unpacked installer that becomes the working copy. If it is given, it must be there |

If the game has a `folder` form, the first of `subdir`, `app` and the top that passes its checks is taken, and the files get its spelling; if none passes, the installer is refused. Without one, the first that exists is taken. Other files of the installer are left out. Files that earlier steps wrote stay.

`{"from_fixes": "<file>", "to": "<path>"}` copies a file of the game's `fixes` folder into the working copy. It replaces the file of that name in any case, never a folder. The file gets the spelling of `to`; folders that are there keep theirs.

## Patch

| Field | Meaning |
|---|---|
| `script` | Script in the game's `fixes` folder |
| `dir` | Folder to patch, relative to the working copy. `.` for the working copy itself |
| `files` | Object: file name to the SHA-256 of its original |

## `family_config` of a Wine game

| Field | Meaning |
|---|---|
| `dir` | The game's folder in the working copy, and its name on `C:`. Always copied, never linked |
| `exe` | The program, started in `C:\<dir>` |
| `overrides` | Optional. `WINEDLLOVERRIDES` of the game. Those against Wine's own prompts (`mscoree,mshtml=;winemenubuilder.exe=`) are always added |
| `reg` | Optional. Registry files in the game's `fixes` folder, imported into a new prefix; a change makes the prefix again. They are imported by the 64-bit `regedit`: write 32-bit classes under `HKEY_LOCAL_MACHINE\Software\Classes\Wow6432Node` |
| `dlls` | Optional. Object: file in `shims` to its path in the working copy. Copied at every launch. `ddraw.dll` gets a `ddraw.ini` beside it: `fixes/ddraw.base.ini` (`families/wine`), overridden by the lines of the game's own `fixes/ddraw.ini`, if any (not `windowed`, `fullscreen` and `devmode`). Written at every launch |
| `cd` | Optional. Folder of the working copy that becomes drive `D:` |
| `cd_label` | Optional. Volume label of `D:` |
| `wait_wineserver` | Optional. Wait at the end until Wine has closed |
| `wow64cpu` | Optional. On macOS, put `shims/wow64cpu.dll` into the prefix |

The prefix is `bottle` in the state folder. It is made at the first launch and is disposable: one that was not finished, or that was made from other registry files or another Wine, is deleted and made again. Saves and settings must lie in the working copy, under `writable`; what a game keeps in the prefix itself (`C:\users`, the registry) lasts only as long as the prefix. None of the six Wine games keeps its saves there.

On Windows the program itself runs, in `work\<dir>`, without Wine: `dlls` (with `ddraw.ini`) are placed as above, and `overrides`, `reg`, `cd`, `cd_label`, `wait_wineserver` and `wow64cpu` are ignored. Nothing is written to the registry, and the package has no `.reg` files. `cd` gets no drive letter. See [windows-findings.md](windows-findings.md).

`families/wine/wsjrplay.reg` is the template for the games that use `wsjrplay.dll`: copy it to the game's `fixes` and replace `<dir>`.
