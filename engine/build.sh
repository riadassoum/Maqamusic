#!/bin/sh
# Builds the Windows engines and puts them into the add-on.
# Usage: engine/build.sh [--no-host | --committed]
#   --no-host     leaves out VST3, CLAP and VST2
#   --committed   builds what git has committed, whatever is being edited
set -e
cd "$(dirname "$0")"
if [ "$1" = "--committed" ]; then
    here="$PWD"
    copy="$here/build-committed"
    mkdir -p "$copy"
    # keep the old build folders, so that only what changed is compiled again
    rm -rf "$copy/engine/src" "$copy/engine/third_party" "$copy/engine/cmake" "$copy/tools"
    (cd .. && git archive HEAD engine tools) | tar -x -C "$copy"
    sh "$copy/engine/build.sh"
    cp "$copy"/globalPlugins/maqamKeyboard/engine/*.exe ../globalPlugins/maqamKeyboard/engine/
    exit
fi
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
