# wow64cpu.dll for Rosetta 2

`cpu.c` is `dlls/wow64cpu/cpu.c` of Wine 11.16 (the file is the same in 11.18, which its header names) with one change:
under Rosetta 2, 32-bit code enters 64-bit code with a far call and returns with a far return (`lretq`),
because Rosetta's far jumps between the two can land in the wrong mode and crash the program.
On any other processor it runs Wine's own code path. The changes are marked "Rosetta".
Compared with the source of the bundles, only the notice of change in the header comment is new.

The `.def` files list the same exports as Wine's `wow64cpu.spec`, and the imports.

Build, with the mingw-w64 x86_64 compiler and an unpacked Wine 11.16 source archive
(<https://dl.winehq.org/wine/source/11.x/wine-11.16.tar.xz>), from a folder that can be written to:

    sh build.sh <Wine source folder> <output.dll>

Licence: LGPL 2.1 or later, as Wine (`LICENSE`), not the MIT licence of the rest of this repository.
Copyright 2021 Alexandre Julliard and the authors of the change; `cpu.c` names the project that it comes from.
