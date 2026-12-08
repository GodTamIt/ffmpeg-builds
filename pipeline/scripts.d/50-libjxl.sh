#!/bin/bash
# SPDX-License-Identifier: MIT

SCRIPT_REPO="https://github.com/libjxl/libjxl.git"
SCRIPT_COMMIT="5a7da83447212fe4900fc29ce97430b881caa67e"

JXL_SUBMODULES=(third_party/brotli third_party/highway third_party/skcms)

ffbuild_enabled() {
    return 0
}

ffbuild_dockerdl() {
    default_dl .
    echo "git submodule update --init --depth=1 -- ${JXL_SUBMODULES[*]}"
}

build_libjxl() {
    local prefix=$1 destdir=$2 jobs=$3 thread_libs=$4
    shift 4

    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" \
        -DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
        -DBUILD_TESTING=OFF -DJPEGXL_ENABLE_TOOLS=OFF -DJPEGXL_ENABLE_EXAMPLES=OFF \
        -DJPEGXL_ENABLE_DOXYGEN=OFF -DJPEGXL_ENABLE_MANPAGES=OFF -DJPEGXL_ENABLE_JNI=OFF \
        -DJPEGXL_ENABLE_SKCMS=ON -DJPEGXL_ENABLE_SJPEG=OFF -DJPEGXL_ENABLE_OPENEXR=OFF \
        -DJPEGXL_ENABLE_TCMALLOC=OFF -DCMAKE_DISABLE_FIND_PACKAGE_PNG=ON "$@"
    cmake --build build --parallel "$jobs"
    DESTDIR="$destdir" cmake --install build

    # FFmpeg probes the thread runner on its own; its .pc only lists libm.
    local pc="$destdir$prefix/lib/pkgconfig/libjxl_threads.pc"
    sed "s|^Libs.private:.*|Libs.private: -lm $thread_libs|" "$pc" > "$pc.tmp"
    mv "$pc.tmp" "$pc"
}

ffbuild_dockerbuild() {
    local thread_libs="-lstdc++ -pthread"
    if [[ $TARGET == win* ]]; then
        # MinGW's POSIX libstdc++ needs winpthreads without adding a DLL dependency.
        thread_libs="-lstdc++ -Wl,-Bstatic -lwinpthread -Wl,-Bdynamic"
        # GCC can't align Windows stacks for AVX: aligned moves of spilled
        # vectors crash in highway's AVX2 code, on libjxl's worker threads.
        export CFLAGS="$CFLAGS -Wa,-muse-unaligned-vector-move"
        export CXXFLAGS="$CXXFLAGS -Wa,-muse-unaligned-vector-move"
    fi
    build_libjxl "$FFBUILD_PREFIX" "$FFBUILD_DESTDIR" "$(nproc)" "$thread_libs" \
        -DCMAKE_TOOLCHAIN_FILE="$FFBUILD_CMAKE_TOOLCHAIN"
}

ffbuild_configure() {
    echo --enable-libjxl
}

ffbuild_unconfigure() {
    echo --disable-libjxl
}
