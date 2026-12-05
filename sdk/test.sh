#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Links sdk/test.c against an SDK slice with the toolchain a consumer would use,
# through its pkg-config files alone, and runs it unless --link-only. Usage:
# test.sh TARGET DIR [--link-only]
#
#   linux-*, windows-*   the host's cc (an MSYS2 UCRT64 or CLANGARM64 shell)
#   android-*            ANDROID_NDK_ROOT's clang, at sdk.toml's API level
#   ios-*, macos-*       Xcode's clang, for the slice's own target

set -euo pipefail

target=$1 dir=$(cd "$2" && pwd) run=${3:-}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cc=("${CC:-cc}")

case $target in
android-*)
  api=$(python3 "$here/scripts/ffb.py" sdk-field toolchain.android_api)
  case $target in
  android-arm64-v8a) triple=aarch64-linux-android ;;
  android-armeabi-v7a) triple=armv7a-linux-androideabi ;;
  android-x86) triple=i686-linux-android ;;
  android-x86_64) triple=x86_64-linux-android ;;
  esac
  cc=("${ANDROID_NDK_ROOT:?}/toolchains/llvm/prebuilt/linux-x86_64/bin/$triple$api-clang")
  run=--link-only
  ;;
ios-* | macos-*)
  apple_target=$(sed -n 's/^apple_target = "\(.*\)"$/\1/p' "$dir/share/ffmpeg-sdk/buildinfo.toml")
  case $target in
  ios-arm64) sdk=iphoneos ;;
  ios-simulator-*) sdk=iphonesimulator ;;
  macos-*) sdk=macosx ;;
  esac
  cc=(xcrun --sdk "$sdk" clang -target "$apple_target")
  [[ $target == macos-* ]] || run=--link-only
  ;;
esac

# shellcheck disable=SC2046 # pkg-config's output is flags, one word each
PKG_CONFIG_LIBDIR=$dir/lib/pkgconfig PKG_CONFIG_PATH='' \
  "${cc[@]}" -o "$work/test" "$here/sdk/test.c" \
  $(PKG_CONFIG_LIBDIR=$dir/lib/pkgconfig pkg-config --static --cflags --libs \
    libavfilter libavformat libavcodec libswscale libswresample libavutil)
echo "==> linked sdk/test.c against $target"
if [ "$run" != --link-only ]; then
  "$work/test"
fi
