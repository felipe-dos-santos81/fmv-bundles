# Where Ripper's files come from

`c/RIPPER` and `c/TAKE2.INI` of the bundle, compared by SHA-256 with every file of the six discs (volume labels `RIPPER1` to `RIPPER6`). `tests/test_real_data.py` repeats it.

| Files | Source | Step in `game.json` |
|---|---|---|
| `BOOT.TXT`, `BOOTDISK.EXE`, `CD_CHANG.PL`, `HMIDET.386`, `HMIDRV.386`, `HMIMDRV.386`, `INTERFAC.PL`, `PLAYER.EXE`, `RIPER.BAT`, `RIPPER.INI`, `SCENES.AVI`, `SCRIPT.PL`, `SETUP.PL`, `SETUPTXT.TF`, `SOUND.PL`, `T2SETUP.INI` | `INSTALL` on disc 1, identical | `from_disc` |
| `RIPPER.EXE.orig`, the unpatched `RIPPER.EXE` 1.05 (780285 bytes, SHA-256 `99583019...`) | On no disc; `INSTALL/RIPPER.EXE` has 761441 bytes. From a patch, not checked | none yet |
| `SETUP.EXE` (497985 bytes), `INSTALL.EXE` (339213), `README.TXT` (9644) | On no disc; disc 1 has other versions (490665, 331619 and 5319 bytes). From a patch, not checked | none yet |
| `PATCH.TXT`, `INSTALLV.BAT`, `RIPPERV.BAT`, `SETUPV.BAT` | On no disc, under any name. From a patch, not checked | none yet |
| `RIPPER.EXE` | Made by `fixes/patch_mouse.py` from `RIPPER.EXE.orig` | `patches` |
| `TAKE2.INI` | Ours (`fixes/TAKE2.INI`). SETUP would write another one, which may lack `game on hd` | `from_fixes` |

`INSTALL/README.TXT` of disc 1 is not in `identify` and not installed: the bundle has the later one.

To do when the patch files for 1.03 and 1.05 are there: find the eight files of the two patches in them, add the steps and the patch files to `game.json`, and set `systems`. Until then `fmvrun` stops with "RIPPER.EXE is missing".
