#!/bin/sh
# Build OrchardRDMAUnlock.kext into ./build (needs Xcode). Building changes nothing on the
# Mac: the extension is only a folder until someone installs it.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
kext="$here/build/OrchardRDMAUnlock.kext"
obj="$here/build/obj"
sdk=$(xcrun --sdk macosx --show-sdk-path)
kernel="$sdk/System/Library/Frameworks/Kernel.framework"
[ -f "$kernel/Headers/IOKit/IOService.h" ] || { echo "The kernel headers are missing: install Xcode." >&2; exit 1; }

rm -rf "$kext" "$obj"
mkdir -p "$kext/Contents/MacOS" "$obj"

common="-arch arm64e -mkernel -nostdinc -isystem $kernel/Headers -DKERNEL -DAPPLE -DNeXT \
  -Os -fno-builtin -fno-common -fstack-protector-strong -Wall -Wextra -Werror -Wno-unused-parameter"
# shellcheck disable=SC2086
xcrun clang++ $common -std=gnu++17 -fapple-kext -fno-exceptions -fno-rtti \
  -c "$here/kext/OrchardRDMAUnlock.cpp" -o "$obj/OrchardRDMAUnlock.o"
# shellcheck disable=SC2086
xcrun clang $common -c "$here/kext/kmod_info.c" -o "$obj/kmod_info.o"
xcrun clang++ -arch arm64e -nostdlib -Xlinker -kext -L"$sdk/usr/lib" \
  "$obj/OrchardRDMAUnlock.o" "$obj/kmod_info.o" -lkmodc++ -lkmod -lcc_kext \
  -o "$kext/Contents/MacOS/OrchardRDMAUnlock"

cp "$here/kext/Info.plist" "$kext/Contents/Info.plist"
codesign --force --sign - "$kext" >/dev/null
echo "Built: $kext"
