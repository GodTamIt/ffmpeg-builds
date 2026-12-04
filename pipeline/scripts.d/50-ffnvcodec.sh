#!/bin/bash

# SDK 12.1 (n12.1.14.1), on purpose. These headers alone set the oldest Nvidia driver
# the build encodes on: 530.41 on Linux, 531.61 on Windows. 12.1 is the oldest with
# split-frame encoding (-split_encode_mode); see README.md before moving them.
SCRIPT_REPO="https://github.com/FFmpeg/nv-codec-headers.git"
SCRIPT_COMMIT="7c8e7fc751f803c672b42c37d9199c8a4f98b327"
SCRIPT_BRANCH="sdk/12.1"

ffbuild_enabled() {
    [[ $TARGET == winarm64 ]] && (( $(ffbuild_ffver) <= 801 )) && return -1
    (( $(ffbuild_ffver) >= 404 )) || return -1
    return 0
}

ffbuild_dockerbuild() {
    make PREFIX="$FFBUILD_PREFIX" DESTDIR="$FFBUILD_DESTDIR" install
}

ffbuild_configure() {
    echo --enable-ffnvcodec --enable-cuda-llvm
}

ffbuild_unconfigure() {
    echo --disable-ffnvcodec --disable-cuda-llvm
}

ffbuild_cflags() {
    return 0
}

ffbuild_ldflags() {
    return 0
}
