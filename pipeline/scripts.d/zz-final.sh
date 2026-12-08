#!/bin/bash

SCRIPT_SKIP="1"

ffbuild_depends() {
    echo libiconv
    echo zlib
    echo fribidi
    echo libxml2
    echo openssl
    echo xz
    echo fonts
    echo lcms2
    echo opencl
    echo vulkan
    echo amf
    echo dav1d
    echo ffnvcodec
    echo libass
    echo libjxl
    echo libmp3lame
    echo libopus
    echo libplacebo
    echo libvpx
    echo onevpl
    echo schannel
    echo svtav1
    echo vaapi
    echo x264
    echo x265
    echo zimg
}

ffbuild_enabled() {
    return 0
}

ffbuild_dockerfinal() {
    return 0
}

ffbuild_dockerdl() {
    return 0
}

ffbuild_dockerlayer() {
    return 0
}

ffbuild_dockerstage() {
    return 0
}

ffbuild_dockerbuild() {
    return 0
}

ffbuild_ldexeflags() {
    return 0
}
