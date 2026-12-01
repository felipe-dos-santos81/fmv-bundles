#!/bin/sh
# Usage: build_shims.sh <out>   Writes <out>/<game id>/<name>.dll. Needs i686-w64-mingw32-gcc.
# The image bases are those of the DLLs in the source bundles; without them the linker picks one from the output path.
set -eu
[ $# -eq 1 ] || { sed -n 2p "$0"; exit 2; }
root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$1/johnnyrock" "$1/maddog" "$1/maddog2" "$1/crimepatrol" "$1/blackdahlia"
out=$(cd "$1" && pwd)

wsjrplay=$root/families/wine/wsjrplay
sh "$wsjrplay/build.sh" "$out/johnnyrock/wsjrplay.dll" -DGAME_WSJR -Wl,--image-base,0x6b280000
sh "$wsjrplay/build.sh" "$out/maddog/wsjrplay.dll" -DGAME_MDM -Wl,--image-base,0x6c080000
sh "$wsjrplay/build.sh" "$out/maddog2/wsjrplay.dll" -DGAME_MD2 -Wl,--image-base,0x70ac0000

cd "$root/games/crimepatrol/fixes/shim"
i686-w64-mingw32-gcc -O2 -s -shared -static-libgcc -Wall -Wno-unused-function -I "$wsjrplay" -o "$out/crimepatrol/dinput8.dll" \
  dinput8.c dinput8.def -lole32 -lwinmm -lgdi32 -Wl,--enable-stdcall-fixup -Wl,--image-base,0x64a00000

cd "$root/games/blackdahlia/fixes/shim"
i686-w64-mingw32-gcc -Os -s -shared -static-libgcc -o "$out/blackdahlia/dinput.dll" \
  dinput.c dinput.def -Wl,--enable-stdcall-fixup -Wl,--image-base,0x6b100000
