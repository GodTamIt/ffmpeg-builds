#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Archives an SDK slice as one ffmpeg-sdk/ directory, after writing its SOURCE.txt
# for commit REF. Publishing names it after its release. Usage: package.sh TARGET
# DIR REF OUT

set -euo pipefail

target=$1 dir=$2 ref=$3 out=$4
here=$(cd "$(dirname "$0")/.." && pwd)
python3 "$here/scripts/ffb.py" sdk-source "$dir" "$ref"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp -R "$dir" "$stage/ffmpeg-sdk"
mkdir -p "$out"
tar -C "$stage" -cf - ffmpeg-sdk | zstd -q -19 -T0 -o "$out/ffmpeg-sdk-$target.tar.zst"
echo "$out/ffmpeg-sdk-$target.tar.zst"
