#!/bin/bash
# Usage: build_scummvm_linux.sh <scummvm source tarball> <out dir> <url of the source, for SOURCES.txt>
# Run it on Ubuntu 22.04 (glibc 2.35), with the packages that --packages prints.
#
# The program uses these libraries of the player's system; every other one goes into <out dir>/lib:
# - glibc, libstdc++ and libgcc_s belong together, and the graphics driver loads the system's libstdc++.
# - SDL2 finds the player's display and sound (X11, Wayland, OpenGL, PulseAudio, PipeWire, ALSA) by itself.
# - zlib, FreeType and libpng (which FreeType needs) are on every desktop. SDL2 can load GTK for its window
#   borders, and an older copy of these in the process could lack functions that the system's GTK needs.
set -euo pipefail

if [ "${1:-}" = --packages ]; then
    echo g++ make pkg-config patchelf xz-utils libsdl2-dev libjpeg-turbo8-dev libpng-dev zlib1g-dev \
        libmad0-dev libvorbis-dev libogg-dev libmpeg2-4-dev libflac-dev libfreetype-dev
    exit
fi
system='ld-linux.*|libc\.so\.6|libm\.so\.6|libstdc\+\+\.so\.6|libgcc_s\.so\.1|libSDL2-2\.0\.so\.0|libz\.so\.1|libpng16\.so\.16|libfreetype\.so\.6'
fail() { echo "build_scummvm_linux: $*" >&2; exit 1; }

tarball=$(realpath "$1")
url=$3
mkdir -p "$2"
out=$(realpath "$2")
[ -z "$(ls -A "$out")" ] || fail "$out is not empty"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
tar -xf "$tarball" -C "$work" --strip-components 1
cd "$work"

# Nothing optional that the build machine happens to have, and no network access.
# DATA_PATH becomes /share/scummvm, which ScummVM looks for below $APPDIR (see the launch script below).
./configure --disable-all-engines --enable-engine=sci,sci32,groovie,groovie2 --enable-release \
    --disable-detection-full --prefix= --datadir=/share/scummvm \
    --disable-alsa --disable-seq-midi --disable-sndio --disable-timidity --disable-fluidsynth --disable-fluidlite \
    --disable-sonivox --disable-mikmod --disable-openmpt --disable-mpcdec --disable-a52 --disable-faad \
    --disable-theoradec --disable-vpx --disable-gif --disable-tremor --disable-fribidi --disable-tts \
    --disable-cloud --disable-libcurl --disable-sdlnet --disable-enet --disable-updates --disable-discord \
    --disable-gtk --disable-libunity --disable-taskbar --disable-readline --disable-imgui --disable-eventrecorder \
    | tee configure.out
for needed in 'Ogg' 'Vorbis' 'FLAC >= 1.1.3' 'MAD' 'libjpeg >= v6b' 'PNG >= 1.2.8' 'zlib' 'libmpeg2 >= 0.4.0' \
    'FreeType2'; do
    grep -qxF "Checking for $needed... yes" configure.out || fail "configure: no $needed"
done
make -j"$(nproc)"
make install-data DESTDIR="$work/installed"

cp scummvm "$out/scummvm.bin"
strip "$out/scummvm.bin"
mkdir -p "$out/lib" "$out/share" "$out/licenses/libraries"
cp -R installed/share/scummvm "$out/share/"
cp -R installed/share/doc/scummvm "$out/licenses/"

# Not all of ldd's list: it also has everything that the system's SDL2 uses.
bundle() {
    local name file package
    for name in $(patchelf --print-needed "$1" | grep -vxE "$system"); do
        [ ! -e "$out/lib/$name" ] || continue
        file=$(ldd "$out/scummvm.bin" | awk -v name="$name" '$1 == name { print $3 }')
        file=$(readlink -f "$file")
        cp "$file" "$out/lib/$name"
        patchelf --set-rpath '$ORIGIN' "$out/lib/$name"
        package=$(dpkg -S "$file" | cut -d: -f1)
        cp "/usr/share/doc/$package/copyright" "$out/licenses/libraries/$package.txt"
        dpkg-query -W -f '${Package}: ${source:Package} ${source:Version} https://launchpad.net/ubuntu/+source/${source:Package}/${source:Version}\n' \
            "$package" >>"$work/sources"
        bundle "$file"
    done
}
bundle "$out/scummvm.bin"
patchelf --set-rpath '$ORIGIN/lib' "$out/scummvm.bin"
{ echo "$(basename "$url") $url"; sort -u sources; } >"$out/licenses/SOURCES.txt"
# The copyright files of Ubuntu refer to these texts.
grep -oh '/usr/share/common-licenses/[A-Za-z0-9.-]*[A-Za-z0-9]' "$out"/licenses/libraries/*.txt | sort -u |
    xargs -I{} cp {} "$out/licenses/libraries/"

# ScummVM has no option to find its data next to the program. SNAP is set in a terminal that a snap started,
# and would replace APPDIR.
cat >"$out/scummvm" <<'END'
#!/bin/sh
here=$(dirname "$(readlink -f "$0")")
unset SNAP
APPDIR=$here exec "$here/scummvm.bin" "$@"
END
chmod 755 "$out/scummvm"
find "$out" -type f ! -perm -u+x -exec chmod 644 {} +
