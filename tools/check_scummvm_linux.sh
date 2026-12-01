#!/bin/bash
# Usage: check_scummvm_linux.sh <out dir of build_scummvm_linux.sh>
# Run it in a clean ubuntu:22.04 with only the packages that --packages prints: the libraries that players must have.
set -euo pipefail

if [ "${1:-}" = --packages ]; then
    echo libsdl2-2.0-0 libfreetype6 libpng16-16 zlib1g
    exit
fi
out=$(cd "$1" && pwd)
HOME=$(mktemp -d)
export HOME SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy
trap 'rm -rf "$HOME"' EXIT
fail() { echo "check_scummvm_linux: $*" >&2; exit 1; }

# The launcher starts the program by its full path from another folder.
cd /
version=$("$out/scummvm" --version)
echo "$version"
grep -q '^ScummVM 2026\.4\.0$' <<<"$version" || fail "not ScummVM 2026.4.0"
features=$(sed -n 's/^Features compiled in: //p' <<<"$version")
for feature in SDL2 JPEG PNG zLib MP3 Vorbis MPEG2 FLAC FreeType2; do
    grep -qw -- "$feature" <<<"$features" || fail "no $feature"
done

engines=$("$out/scummvm" --list-engines)
echo "$engines"
for engine in sci groovie; do
    grep -q "^$engine " <<<"$engines" || fail "no engine $engine"
done

games=$("$out/scummvm" --list-games)
for game in sci:phantasmagoria sci:phantasmagoria2 sci:gk2 groovie:t7g groovie:11h; do
    grep -q "^$game " <<<"$games" || fail "no game $game"
done

grep -q scummremastered <<<"$("$out/scummvm" --list-themes)" || fail "the data files are not found"

libraries=$(ldd "$out/scummvm.bin" "$out"/lib/*)
if grep 'not found' <<<"$libraries"; then fail "missing libraries"; fi
for library in "$out"/lib/*; do
    grep -qF "=> $library " <<<"$libraries" || fail "$(basename "$library") is not the one that is loaded"
done
sources=$(cat "$out/licenses/SOURCES.txt")
grep -qx 'scummvm-2026\.4\.0\.tar\.xz https://[^ ]*/scummvm-2026\.4\.0\.tar\.xz' <<<"$sources" ||
    fail "SOURCES.txt does not name the source of ScummVM"
for library in "$out"/licenses/libraries/lib*.txt; do
    package=$(basename "$library" .txt)
    grep -qE "^$package: ([^ ]+) ([^ ]+) https://launchpad\.net/ubuntu/\+source/\1/\2$" <<<"$sources" ||
        fail "SOURCES.txt does not name the source of $package"
done
echo "check_scummvm_linux: ok"
