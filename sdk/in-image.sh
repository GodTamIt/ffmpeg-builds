#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Builds an SDK slice in the server image build-images.sh made for its pipeline
# target, which already holds every library it links. Usage: in-image.sh IMAGE
# TARGET OUT

set -euo pipefail

image=$1 target=$2 out=$3
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$out"
engine=${FFBUILD_ENGINE:-$(command -v podman || command -v docker)}

"$engine" run --rm -i -v "$here":/repo:ro -v "$(realpath "$out")":/out "$image" bash -s "$target" <<'BUILD'
set -euo pipefail
status=0
# Output belongs to whoever owns the mount, however the engine maps users. Read it
# first: copying a directory's contents with -a gives the mount its owner too.
owner=$(stat -c %u:%g /out)
FFBUILD_WORK=/tmp/sdk /repo/sdk/build.sh "$1" /tmp/sdk-out || status=$?
# Even a slice that fails its checks, to see why.
[ ! -d /tmp/sdk-out ] || cp -a /tmp/sdk-out/. /out/
chown -R "$owner" /out
exit "$status"
BUILD
