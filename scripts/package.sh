#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Archives a build as its release asset: one ffmpeg/ directory, in a zstd tarball
# that keeps file modes and symlinks, or a zip for Windows.
# Usage: package.sh TARGET TAG DIR OUT, where DIR holds bin/ and lib/.

set -euo pipefail

target=$1 tag=$2 dir=$3 out=$4
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp -RP "$dir" "$stage/ffmpeg"
mkdir -p "$out"
out=$(cd "$out" && pwd)
case $target in
windows-*)
  name=ffmpeg-$tag-$target.zip
  (cd "$stage" && zip -qry "$out/$name" ffmpeg)
  ;;
*)
  name=ffmpeg-$tag-$target.tar.zst
  tar -C "$stage" -cf - ffmpeg | zstd -q -19 -T0 -o "$out/$name"
  ;;
esac
echo "$out/$name"
