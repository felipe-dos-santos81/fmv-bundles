#!/bin/sh
# Builds wow64cpu.dll. Usage: build.sh <Wine 11.16 source tree> <output.dll>
set -e
[ $# -eq 2 ] || { echo "usage: build.sh <Wine 11.16 source tree> <output.dll>" >&2; exit 2; }
D=$(dirname "$0"); P=x86_64-w64-mingw32
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
$P-dlltool -d "$D/ntdll.def" -l "$T/libntdll.a"; $P-dlltool -d "$D/wow64.def" -l "$T/libwow64.a"
$P-gcc -c -O2 -Wall -fno-builtin -fno-strict-aliasing -D__WINESRC__ -D__WINE_PE_BUILD -D_MSVCR_VER=0 -D_WIN32_WINNT=0x0a00 \
  -nostdinc -isystem "$($P-gcc -print-file-name=include)" -I"$1/include/msvcrt" -I"$1/include" -o "$T/cpu.o" "$D/cpu.c"
$P-gcc -shared -nostdlib -s -o "$2" "$T/cpu.o" "$D/wow64cpu.def" -L"$T" -lwow64 -lntdll \
  -Wl,--image-base,0x7a400000 -Wl,--entry,DllMain
# The mark winebuild --builtin writes, so Wine accepts it as its own.
printf 'Wine builtin DLL\0' | dd of="$2" bs=1 seek=64 conv=notrunc 2>/dev/null
