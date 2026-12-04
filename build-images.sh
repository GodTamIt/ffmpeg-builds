#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Builds the image FFmpeg compiles in for TARGET (linux64, linuxarm64 or win64): the
# base tools, a cross-toolchain for the target's oldest supported libc, then every
# dependency. Prints the image's name last.
#
# Locally, Podman or Docker (FFBUILD_ENGINE picks) builds it in an hour or more,
# tagged with a hash of pipeline/ and reused until something there changes.
#
# With FFBUILD_REGISTRY set, as CI sets it to ghcr.io/<owner>/ffmpeg-builds, Docker
# Buildx builds it instead, taking every unchanged layer from the registry's cache:
# a new pin rebuilds that dependency and what follows it, not the rest. FFBUILD_PUSH=1
# pushes the base images and writes the cache back, which needs write access.
#
# Usage: build-images.sh TARGET

set -euo pipefail

target=$1
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/pipeline"
ffver=$(python3 "$here/scripts/ffb.py" field version | cut -d. -f1-2)

hash_of() {
  find "$@" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16
}
hash=$(hash_of addins images scripts.d util variants download.sh generate.sh)

if [ -z "${FFBUILD_REGISTRY:-}" ]; then
  engine=${FFBUILD_ENGINE:-$(command -v podman || command -v docker)}
  export FFBUILD_ENGINE=$engine
  # shellcheck source=pipeline/util/vars.sh disable=SC1091
  source util/vars.sh "$target" gpl-shared "$ffver"
  # shellcheck disable=SC2153 # vars.sh sets IMAGE
  tagged="${IMAGE%:latest}:$hash"
  if "$engine" image inspect "$tagged" >/dev/null 2>&1; then
    echo "$tagged"
    exit 0
  fi
  "$engine" build -t "$BASE_IMAGE" images/base >&2
  "$engine" build --build-arg "GH_REPO=$REGISTRY/$REPO" -t "$TARGET_IMAGE" "images/base-$target" >&2
  ./download.sh >&2
  ./generate.sh "$target" gpl-shared "$ffver" >&2
  "$engine" build --jobs="$(nproc)" -t "$tagged" . >&2
  echo "$tagged"
  exit 0
fi

export FFBUILD_ENGINE=docker
export REGISTRY_OVERRIDE=${FFBUILD_REGISTRY%%/*} FFBUILD_REPO=${FFBUILD_REGISTRY#*/}
# Base images are named by what makes them, so branches building different ones
# never trade them; generate.sh's FROM lines take this suffix.
DOCKER_TAG_SUFFIX="-$(hash_of images)"
export DOCKER_TAG_SUFFIX
# shellcheck source=pipeline/util/vars.sh disable=SC1091
source util/vars.sh "$target" gpl-shared "$ffver"

cache() {
  local ref="$FFBUILD_REGISTRY/cache:$1"
  echo "--cache-from=type=registry,ref=$ref"
  if [ "${FFBUILD_PUSH:-}" = 1 ]; then
    echo "--cache-to=type=registry,ref=$ref,mode=max"
  fi
}
base() {
  local image=$1 context=$2
  shift 2
  if docker buildx imagetools inspect "$image" >/dev/null 2>&1; then
    return
  fi
  if [ "${FFBUILD_PUSH:-}" != 1 ]; then
    echo "$image isn't in the registry, and this run can't push it" >&2
    exit 1
  fi
  # The toolchain build downloads its sources from mirrors that sometimes serve a
  # bad file, which its digests then refuse; once more usually gets a good one.
  # shellcheck disable=SC2046
  docker buildx build --push $(cache "$(basename "$context")") -t "$image" "$@" "$context" >&2 ||
    docker buildx build --push $(cache "$(basename "$context")") -t "$image" "$@" "$context" >&2
}

base "$BASE_IMAGE$DOCKER_TAG_SUFFIX" images/base
base "$TARGET_IMAGE$DOCKER_TAG_SUFFIX" "images/base-$target" \
  --build-arg "GH_REPO=$REGISTRY/$REPO" --build-arg "BASE_TAG_SUFFIX=$DOCKER_TAG_SUFFIX"
docker pull --quiet "$BASE_IMAGE$DOCKER_TAG_SUFFIX" >&2
./download.sh >&2
./generate.sh "$target" gpl-shared "$ffver" >&2
tagged="$FFBUILD_REGISTRY/$target:$hash"
# shellcheck disable=SC2046
docker buildx build --load $(cache "$target") -t "$tagged" . >&2
echo "$tagged"
