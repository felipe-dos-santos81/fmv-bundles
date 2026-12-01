# The Wine games on Windows

On Windows these games run without Wine: the launcher starts the program in the working copy and places our DLLs and cnc-ddraw beside it. It writes nothing to the registry, installs nothing and leaves drive letters alone; what the games themselves write was not looked at. No game lists `windows` in its `game.json` yet. Nothing here has been run on Windows.

| Game | Starts, reaches the menu | Windowed, pointer free | Our DLLs are loaded (placed beside the program) | Clips play with Windows' own MPEG-1 and DirectShow, without our player | Clicks hit where the pointer is | Sound | Saves stay in the working copy | Drive `D:` | Scaled display (above 100%) | Closes, no process left |
|---|---|---|---|---|---|---|---|---|---|---|
| Crime Patrol (`crimepatrol`) | not tested | not tested | not tested: `dinput8.dll` | not applicable while `dinput8.dll` (our player) is loaded; not tested without it | not tested | not tested | saves nothing | not needed | not tested | not tested |
| Who Shot Johnny Rock? (`johnnyrock`) | not tested | not tested | `wsjrplay.dll` is placed but never loaded | not tested | not tested | not tested | saves nothing | not needed | not tested | not tested |
| Mad Dog McCree (`maddog`) | not tested | not tested | `wsjrplay.dll` is placed but never loaded | not tested; also whether the bullet strip is drawn | not tested | not tested | saves nothing | not needed | not tested | not tested |
| Mad Dog II (`maddog2`) | not tested | not tested | `wsjrplay.dll` is placed but never loaded | not tested; also whether the bullet strip is drawn | not tested | not tested | saves nothing | not needed | not tested | not tested |
| Black Dahlia (`blackdahlia`) | not tested | not tested | not tested: `ddraw.dll`, `dinput.dll` | not tested; how it plays its videos was not looked up | not tested | not tested | not tested | open question | not tested | not tested |
| The X-Files (`xfiles`) | not tested | not tested | not tested: `ddraw.dll` | not applicable; the movies need QuickTime, not tested | not tested | not tested | not tested | open question | not tested | not tested |

## DLLs in the program's folder

Windows looks in the program's folder before the system folder, but only for DLLs that are not on its list of known DLLs, and not for a DLL that is loaded by its full path or already in memory ([search order](https://learn.microsoft.com/en-us/windows/win32/dlls/dynamic-link-library-search-order)). A known DLL's own dependencies count as known too. Microsoft's page has no list: it depends on the Windows version and is in the registry key `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\KnownDLLs`.

| DLL | Known DLL? |
|---|---|
| `ddraw.dll`, `dinput.dll`, `dinput8.dll` | Not found on a list; not checked on Windows. Wine 11.16's `wine.inf` lists `KnownDLLs` and has none of them, and Wine's developers say their additions match Windows 10 ([message](https://list.winehq.org/hyperkitty/list/wine-gitlab@list.winehq.org/message/UVJOABIAOMWJYBD4MB5EHU6QBM3Q2BAN/)). So overrides should not be needed |
| `wsjrplay.dll` | No: it is not a Windows DLL |

To check on a Windows PC; it should print nothing:

```
reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\KnownDLLs" | findstr /i "ddraw dinput wsjrplay"
```

`dinput8.dll` (Crime Patrol) gets the system's DLL from `C:\windows\system32`: it fails if Windows is on another drive.

## `wsjrplay.dll`

It is not registered or loaded on Windows, because `CLSID_FilterGraph` is shared by every 32-bit DirectShow program of the player. Johnny Rock and the Mad Dogs are tried with Windows' own DirectShow first. If our player is needed, how it gets loaded is decided in a short spec.

## Open questions

- **Drive `D:`.** `work\cd` has no drive letter, and a letter must not be made with `subst` or anything else system-wide. Black Dahlia's `BD.INI` points at `d:\`. The X-Files checks for a CD drive with the label `XFILES1` and reads movies from `d:\english`. How can each game find its disc? Both need an answer before they list `windows`.
- **QuickTime (The X-Files).** Its movies need QuickTime, which would have to be installed on the player's system. Ask the owner before doing that.
- **Scaled display.** A 32-bit program that does not know about display scaling gets a stretched window on a display above 100%. Its size, sharpness and pointer position may be wrong. To be recorded, not solved yet.
