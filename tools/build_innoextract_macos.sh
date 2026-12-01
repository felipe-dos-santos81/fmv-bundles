#!/bin/bash
# Usage: build_innoextract_macos.sh <innoextract 1.9 source tarball> <out dir>
# Run it on macOS after: brew install boost xz cmake
set -euo pipefail

fail() { echo "build_innoextract_macos: $*" >&2; exit 1; }

tarball=$1
mkdir -p "$2"
out=$(cd "$2" && pwd)
[ -z "$(ls -A "$out")" ] || fail "$out is not empty"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/source"
tar -xf "$tarball" -C "$work/source" --strip-components 1
boost=$(brew --prefix boost)
xz=$(brew --prefix xz)

# replace <file> <whole line> <new text>: 1.9 is older than CMake 4, Boost 1.85 and Boost 1.89, and each needs one line.
replace() {
    awk -v old="$2" -v new="$3" '$0 == old { print new; n++; next } { print } END { exit n != 1 }' \
        "$work/source/$1" >"$work/changed" || fail "$1 does not have the line: $2"
    cp "$work/changed" "$work/source/$1"
}
replace cmake/VersionScript.cmake 'cmake_minimum_required(VERSION 2.8)' 'cmake_minimum_required(VERSION 2.8...3.19)'
replace src/stream/slice.cpp '#include <boost/filesystem/operations.hpp>' \
    '#include <boost/filesystem/operations.hpp>\n#include <boost/filesystem/directory.hpp>'
replace CMakeLists.txt "$(printf '\tsystem')" ''

# Boost's own CMake files name targets, in which innoextract does not see that Boost is static and so needs zlib
# and bzip2; Boost_NO_BOOST_CMAKE makes CMake look for the library files. zlib, bzip2 and iconv must be the system's,
# so CMake ignores Homebrew's shared folder.
cmake -S "$work/source" -B "$work/build" -DCMAKE_BUILD_TYPE=Release -DSTRICT_USE=ON \
    -DCMAKE_OSX_SYSROOT="$(xcrun --show-sdk-path)" -DCMAKE_IGNORE_PREFIX_PATH="$(brew --prefix)" \
    -DBoost_USE_STATIC_LIBS=ON -DBoost_NO_BOOST_CMAKE=ON -DBOOST_ROOT="$boost" \
    -DLZMA_USE_STATIC_LIBS=ON -DLZMA_INCLUDE_DIR="$xz/include" -DLZMA_LIBRARY="$xz/lib/liblzma.a"
cmake --build "$work/build" --parallel
cp "$work/build/innoextract" "$out/innoextract"

libraries=$(otool -L "$out/innoextract" | sed 1d)
echo "$libraries"
if grep -vE '^[[:space:]]*/(usr/lib|System)/' <<<"$libraries"; then fail "not only system libraries"; fi
version=$("$out/innoextract" --version)
echo "$version"
grep -q '^innoextract 1\.9$' <<<"$version" || fail "not innoextract 1.9"

mkdir -p "$out/licenses"
cp "$work/source/LICENSE" "$out/licenses/innoextract.txt"
# Boost's licence does not ask for its text with compiled code, and Homebrew's boost does not contain it.
cat "$xz/COPYING" "$xz/COPYING.0BSD" >"$out/licenses/xz.txt"
echo "innoextract 1.9, changed: three lines that let it build with current CMake and Boost" >"$out/licenses/SOURCES.txt"
