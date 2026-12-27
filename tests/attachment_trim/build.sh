#!/bin/sh
set -eu
cd "$(dirname "$0")"
output=../../runtime/attachment-trim
mkdir -p "$output"
"${CXX:-x86_64-w64-mingw32-g++}" -std=c++17 -Wall -Wextra -Werror -O2 -static \
    -Wl,--file-alignment=4096 -o "$output/trim-probe.next.exe" trim-probe.cpp -ld3d11 -ld3dcompiler
"${CXX:-x86_64-w64-mingw32-g++}" -std=c++17 -Wall -Wextra -Werror -O2 -static \
    -Wl,--file-alignment=4096 -o "$output/worker-release.next.exe" worker-release.cpp -ld3d11
mv "$output/worker-release.next.exe" "$output/worker-release.exe"
mv "$output/trim-probe.next.exe" "$output/trim-probe.exe"
