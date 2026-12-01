# game.json

One file per game, read by `fmvrun/game.py`. Every field is required unless marked optional. Unknown fields in the game, an input form or a file entry are refused. Paths are relative, use `/`, and have no `.` or `..` part.

## Game

| Field | Meaning |
|---|---|
| `id` | Short name, as in `games/<id>` |
| `name` | Name shown to the player |
| `state_name` | Name of the folder that holds the player's settings, saves and working copy: `<Name> (fmv-bundles)`, unique |
| `family` | `scummvm`, `dosbox`, `wine` or `native` |
| `systems` | Systems the game is packaged for: `macos`, `linux`, `windows`. May be empty |
| `edition` | The edition that works, shown when another one is refused |
| `manifest_version` | Number. Raise it when the working copy must be rebuilt |
| `inputs` | Input forms the player may supply, tried in order |
| `patches` | Patches applied to the working copy |
| `writable` | Paths or patterns (`c/RIPPER/*.SAV`), relative to the working copy, that the game writes. Compared without case; `*` also matches `/`; a folder covers everything in it. They are copied, never linked, and kept when the working copy is rebuilt (patched files are not) |
| `family_config` | Settings for the family's launcher. `scummvm`: `target` (ScummVM's game id) |

## Input form

| Field | Meaning |
|---|---|
| `form` | `folder`, `gog-installer` or `images` |
| `label` | Short description shown to the player |
| `identify` | Files that must all match. At least one. Only game data: no store metadata, manuals, or files that the game writes. `tools/make_manifest.py` prints this list |
| `assemble` | Steps that build the working copy from this form. `[]` for a plain folder |

## File entry (`identify`)

| Field | Meaning |
|---|---|
| `path` | File, compared without case. The working copy uses this spelling |
| `size` | Size in bytes |
| `sha256` | Optional. Lower-case hash. Without it (or `null`) only name and size are checked |
| `disc` | Optional. Volume label of the disc that holds the file (`images` forms) |

## Patch

| Field | Meaning |
|---|---|
| `script` | Script in the game's `fixes` folder |
| `dir` | Folder to patch, relative to the working copy. `.` for the working copy itself |
| `files` | Object: file name to the SHA-256 of its original |
