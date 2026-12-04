#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Archives a build: one ffmpeg/ directory, in a zstd tarball that keeps file modes
# and symlinks, or a zip for Windows. Publishing names it after its release.
# Usage: package.sh TARGET DIR OUT, where DIR holds bin/ and lib/.

set -euo pipefail

target=$1 dir=$2 out=$3
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp -RP "$dir" "$stage/ffmpeg"
mkdir -p "$out"
out=$(cd "$out" && pwd)
case $target in
windows-*)
  name=ffmpeg-$target.zip
  (cd "$stage" && zip -qry "$out/$name" ffmpeg)
  ;;
*)
  name=ffmpeg-$target.tar.zst
  tar -C "$stage" -cf - ffmpeg | zstd -q -19 -T0 -o "$out/$name"
  ;;
esac
echo "$out/$name"
