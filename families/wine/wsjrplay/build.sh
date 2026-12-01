#!/bin/sh
# Usage: build.sh <absolute path of output.dll> -DGAME_WSJR|-DGAME_MDM|-DGAME_MD2 [-DPROBE]   (PROBE logs to C:\wsjrplay.log)
out=$1; shift; cd "$(dirname "$0")" || exit 1
exec i686-w64-mingw32-gcc -O2 -s -shared -static-libgcc -Wall -Wno-unused-function "$@" -o "$out" wsjrplay.c wsjrplay.def \
  -lwinmm -lgdi32 -luuid -lstrmiids -Wl,--enable-stdcall-fixup
