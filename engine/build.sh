#!/bin/sh
# Builds the Windows engines and puts them into the add-on.
# Usage: engine/build.sh [--no-host]    (--no-host leaves out VST3, CLAP and VST2)
set -e
cd "$(dirname "$0")"
opt="-DMQ_NO_HOST=OFF"
[ "$1" = "--no-host" ] && opt="-DMQ_NO_HOST=ON"
dest=../globalPlugins/maqamKeyboard/engine
mkdir -p "$dest"
gen=""
command -v ninja >/dev/null && gen="-GNinja"
for bits in 64 32; do
    cmake $gen -B build-ship$bits -DCMAKE_BUILD_TYPE=Release -DMQ_TESTS=OFF $opt \
        -DCMAKE_TOOLCHAIN_FILE="$PWD/cmake/mingw$bits.cmake" . >/dev/null
    cmake --build build-ship$bits --target maqamengine -j "${JOBS:-2}"
done
x86_64-w64-mingw32-strip -s build-ship64/maqamengine.exe -o "$dest/maqamengine.exe"
i686-w64-mingw32-strip -s build-ship32/maqamengine32.exe -o "$dest/maqamengine32.exe"
ls -l "$dest"
