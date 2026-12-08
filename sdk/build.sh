#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Builds one slice of the FFmpeg SDK: FFmpeg's static libraries and headers, LGPL,
# configured for playback, with the static libraries they link beside them.
#
# Linux and Windows x86_64 slices build in their server image (sdk/in-image.sh
# runs it there), with its cross-toolchain and libc floor; Windows takes the
# libraries the image already built, and Linux builds its own (see below). The
# rest build natively. Libraries are built from the commits pipeline/scripts.d
# pins, with the toolchain sdk.toml names:
#
#   android-*   ANDROID_NDK_ROOT: the NDK sdk.toml names; on a Linux x86_64 host
#   ios-*, macos-*   Xcode, on macOS
#   windows-arm64    an MSYS2 CLANGARM64 shell
#
# Needs git, python3 (3.11+), make, pkg-config, meson, ninja and cmake, plus nasm
# for x86 and perl for OpenSSL. Usage: build.sh TARGET OUT

set -euo pipefail

target=$1
out=$(mkdir -p "$2" && cd "$2" && pwd)
here=$(cd "$(dirname "$0")/.." && pwd)
ffb() { python3 "$here/scripts/ffb.py" "$@"; }
scripts=$here/pipeline/scripts.d
work=${FFBUILD_WORK:-$(mktemp -d)}
mkdir -p "$work"
work=$(cd "$work" && pwd)
jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null || sysctl -n hw.logicalcpu)
stage=$work/sdk-stage-prefix
rm -rf "$stage"

toolchain() { ffb sdk-field "toolchain.$1"; }
die() {
  echo "sdk/build.sh: $*" >&2
  exit 1
}

# --- toolchains -----------------------------------------------------------------

cflags=() ldflags=() configure=() cross_cpu='' cross_system='' rust_target='' rust_env=()

case $target in
linux-* | windows-x86_64)
  [ -n "${FFBUILD_PREFIX:-}" ] || die "$target builds in its server image: sdk/in-image.sh"
  # The image's flags: its libc floor, PIC, and hardening. FFmpeg doesn't read
  # CFLAGS from the environment.
  # shellcheck disable=SC2153 # the image sets CFLAGS and LDFLAGS
  read -ra cflags <<<"$CFLAGS"
  # shellcheck disable=SC2153
  read -ra ldflags <<<"$LDFLAGS"
  read -ra configure <<<"$FFBUILD_TARGET_FLAGS"
  configure+=(--cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --nm="$NM")
  if [[ $target == linux-* ]]; then
    # Linux slices take only the image's compiler and glibc 2.28 sysroot, and
    # build every library they link (build_deps), with a flag the image's own
    # libraries lack. The image's binutils lets x86_64 code relax a GOT load in
    # a push, which an older linker (Ubuntu 24.04's 2.42) takes for a call: the
    # program it links calls the function whose address it meant to pass.
    # Without relaxable relocations, any linker links what the compiler wrote.
    image_flags=("${cflags[@]}") && cflags=()
    for flag in "${image_flags[@]}"; do [ "$flag" = "-I$FFBUILD_PREFIX/include" ] || cflags+=("$flag"); done
    image_flags=("${ldflags[@]}") && ldflags=()
    for flag in "${image_flags[@]}"; do [ "$flag" = "-L$FFBUILD_PREFIX/lib" ] || ldflags+=("$flag"); done
    cross_system=linux
    case $target in
    linux-x86_64) cross_cpu=x86_64 openssl=linux-x86_64 cflags+=("-Wa,-mrelax-relocations=no") ;;
    linux-arm64) cross_cpu=aarch64 openssl=linux-aarch64 ;;
    esac
    STRIP=${FFBUILD_CROSS_PREFIX}strip
    cmake_toolchain=(-DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR="$cross_cpu")
    # FFmpeg's configure, CMake and OpenSSL read these too.
    export CFLAGS="${cflags[*]}" CXXFLAGS="${cflags[*]}" LDFLAGS="${ldflags[*]}"
  fi
  ;;

android-*)
  [ "$(uname -s)/$(uname -m)" = Linux/x86_64 ] || die "$target builds on Linux x86_64"
  ndk=${ANDROID_NDK_ROOT:-${ANDROID_NDK_HOME:-}}
  [ -f "$ndk/source.properties" ] || die "set ANDROID_NDK_ROOT to NDK $(toolchain android_ndk)"
  got=$(sed -n 's/^Pkg\.Revision *= *//p' "$ndk/source.properties")
  [ "$got" = "$(toolchain android_ndk)" ] || die "NDK $got, sdk.toml says $(toolchain android_ndk)"
  api=$(toolchain android_api)
  case $target in
  android-arm64-v8a) triple=aarch64-linux-android arch=aarch64 abi=arm64-v8a openssl=android-arm64 ;;
  android-armeabi-v7a) triple=armv7a-linux-androideabi arch=arm abi=armeabi-v7a openssl=android-arm ;;
  android-x86) triple=i686-linux-android arch=x86 abi=x86 openssl=android-x86 ;;
  android-x86_64) triple=x86_64-linux-android arch=x86_64 abi=x86_64 openssl=android-x86_64 ;;
  *) die "unknown target $target" ;;
  esac
  bin=$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin
  CC=$bin/$triple$api-clang CXX=$bin/$triple$api-clang++
  AR=$bin/llvm-ar RANLIB=$bin/llvm-ranlib NM=$bin/llvm-nm STRIP=$bin/llvm-strip
  cflags=(-fPIC)
  cross_system=android cross_cpu=$arch
  cmake_toolchain=(-DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake"
    -DANDROID_ABI="$abi" -DANDROID_PLATFORM="android-$api" -DANDROID_STL=none)
  case $abi in
  arm64-v8a) rust_target=aarch64-linux-android ;;
  armeabi-v7a) rust_target=armv7-linux-androideabi ;;
  x86) rust_target=i686-linux-android ;;
  x86_64) rust_target=x86_64-linux-android ;;
  esac
  configure=(--target-os=android --arch="$arch" --enable-cross-compile
    --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --nm="$NM -g" --strip="$STRIP")
  ;;

ios-* | macos-*)
  [ "$(uname -s)" = Darwin ] || die "$target builds on macOS"
  case $target in
  ios-arm64) sdk=iphoneos arch=arm64 min=$(toolchain ios_min) os=ios ;;
  ios-simulator-arm64) sdk=iphonesimulator arch=arm64 min=$(toolchain ios_min) os=ios suffix=-simulator ;;
  ios-simulator-x86_64) sdk=iphonesimulator arch=x86_64 min=$(toolchain ios_min) os=ios suffix=-simulator ;;
  macos-arm64) sdk=macosx arch=arm64 min=$(toolchain macos_min) os=macos ;;
  macos-x86_64) sdk=macosx arch=x86_64 min=$(toolchain macos_min) os=macos ;;
  *) die "unknown target $target" ;;
  esac
  xcode=$(xcodebuild -version | sed -n 's/^Xcode //p')
  [ "$xcode" = "$(toolchain xcode)" ] || die "Xcode $xcode, sdk.toml says $(toolchain xcode)"
  sysroot=$(xcrun --sdk "$sdk" --show-sdk-path)
  CC=$(xcrun --sdk "$sdk" --find clang) CXX=$(xcrun --sdk "$sdk" --find clang++)
  AR=$(xcrun --sdk "$sdk" --find ar) RANLIB=$(xcrun --sdk "$sdk" --find ranlib)
  NM=$(xcrun --sdk "$sdk" --find nm) STRIP=$(xcrun --sdk "$sdk" --find strip)
  apple_target=$arch-apple-$os$min${suffix:-}
  cflags=(-target "$apple_target" -isysroot "$sysroot")
  ldflags=("${cflags[@]}")
  ffarch=$arch
  [ "$arch" != arm64 ] || ffarch=aarch64
  case $target in
  ios-arm64) rust_target=aarch64-apple-ios ;;
  ios-simulator-arm64) rust_target=aarch64-apple-ios-sim ;;
  ios-simulator-x86_64) rust_target=x86_64-apple-ios ;;
  macos-*) rust_target=$ffarch-apple-darwin ;;
  esac
  # What libdovi is built for. Only cargo gets it: with IPHONEOS_DEPLOYMENT_TARGET
  # in its environment, clang without a -target builds for iOS, and FFmpeg's
  # build-time generators wouldn't run on the Mac.
  rust_env=(MACOSX_DEPLOYMENT_TARGET="$min")
  [ "$os" != ios ] || rust_env=(IPHONEOS_DEPLOYMENT_TARGET="$min")
  cross_system=darwin cross_cpu=$ffarch
  cmake_toolchain=(-DCMAKE_OSX_SYSROOT="$sysroot" -DCMAKE_OSX_ARCHITECTURES="$arch"
    -DCMAKE_OSX_DEPLOYMENT_TARGET="$min")
  [ "$os" != ios ] || cmake_toolchain+=(-DCMAKE_SYSTEM_NAME=iOS)
  configure=(--target-os=darwin --arch="$ffarch" --enable-cross-compile --sysroot="$sysroot"
    --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --nm="$NM" --strip="$STRIP")
  ;;

windows-arm64)
  [ "${MSYSTEM:-}" = CLANGARM64 ] || die "$target builds in an MSYS2 CLANGARM64 shell"
  CC=clang CXX=clang++ AR=llvm-ar RANLIB=llvm-ranlib NM=llvm-nm STRIP=llvm-strip
  # libxml2 is static: its headers mustn't ask for a DLL's imports.
  cflags=(-DLIBXML_STATIC)
  cmake_toolchain=()
  configure=(--target-os=mingw32 --arch=aarch64 --toolchain=llvm
    --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --nm="$NM" --strip="$STRIP")
  ;;

*) die "unknown target $target" ;;
esac

# --- dependencies, when not in an image -------------------------------------------

# A pipeline stage's pin, or one of sdk/deps/ for what only the SDK builds.
pinned() {
  local file=$scripts/$1.sh
  [ -f "$file" ] || file=$here/sdk/deps/$1.sh
  sed -n "s/^$2=\"\(.*\)\"$/\1/p" "$file" | head -1
}

# Fetches a pinned revision into $work/src/<name> and enters it.
enter() {
  local name=$1 script=$2 repo rev
  repo=$(pinned "$script" SCRIPT_REPO)
  rev=$(pinned "$script" SCRIPT_COMMIT)
  mkdir -p "$work/src"
  cd "$work/src"
  if [ ! -d "$name/.git" ]; then
    git init --quiet "$name"
    git -C "$name" fetch --quiet --depth=1 "$repo" "$rev"
    git -C "$name" checkout --quiet FETCH_HEAD
  fi
  cd "$name"
  echo "==> $name $rev"
}

meson_array() {
  local item sep=''
  printf '['
  for item in "$@"; do printf "%s'%s'" "$sep" "$item" && sep=', '; done
  printf ']'
}

cross_file() {
  local file=$work/cross.ini
  cat >"$file" <<INI
[binaries]
c = $(meson_array "$CC")
cpp = $(meson_array "$CXX")
ar = $(meson_array "$AR")
strip = $(meson_array "$STRIP")
pkg-config = 'pkg-config'

[host_machine]
system = '$cross_system'
cpu_family = '$cross_cpu'
cpu = '$cross_cpu'
endian = 'little'

[properties]
needs_exe_wrapper = true

[built-in options]
c_args = $(meson_array "${cflags[@]}")
c_link_args = $(meson_array "${ldflags[@]}")
cpp_args = $(meson_array "${cflags[@]}")
cpp_link_args = $(meson_array "${ldflags[@]}")
INI
  echo "$file"
}

# CMake takes a bare tool name as a path in the source tree, and MSYS2's native CMake
# wants a Windows one.
tool_path() {
  local path
  path=$(command -v "$1")
  if [ -n "${MSYSTEM:-}" ]; then path=$(cygpath -m "$path"); fi
  echo "$path"
}

build_deps() {
  local prefix=$1 meson_cross=()
  [ -z "$cross_system" ] || meson_cross=(--cross-file "$(cross_file)")

  enter dav1d 50-dav1d
  rm -rf build
  meson setup build --prefix="$prefix" --libdir=lib --buildtype=release --default-library=static \
    -Db_staticpic=true -Denable_tools=false -Denable_tests=false ${meson_cross[@]+"${meson_cross[@]}"}
  ninja -C build -j"$jobs" install

  # Without iconv, lzma or zlib: DASH manifests are UTF-8, and nothing more is
  # parsed with it.
  enter libxml2 25-libxml2
  rm -rf build
  cmake -G Ninja -S . -B build -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
    -DCMAKE_C_COMPILER="$CC" -DCMAKE_AR="$(tool_path "$AR")" -DCMAKE_RANLIB="$(tool_path "$RANLIB")" \
    -DLIBXML2_WITH_PYTHON=OFF -DLIBXML2_WITH_ICONV=OFF -DLIBXML2_WITH_ICU=OFF -DLIBXML2_WITH_LZMA=OFF \
    -DLIBXML2_WITH_ZLIB=OFF -DLIBXML2_WITH_TESTS=OFF -DLIBXML2_WITH_PROGRAMS=OFF -DLIBXML2_WITH_DOCS=OFF \
    ${cmake_toolchain[@]+"${cmake_toolchain[@]}"}
  ninja -C build -j"$jobs" install

  # zlib comes with the system on Android and Apple platforms.
  case $target in
  windows-* | linux-*)
    enter zlib 20-zlib
    CC=$CC AR=$AR RANLIB=$RANLIB ./configure --prefix="$prefix" --static
    make -j"$jobs" install
    ;;
  esac

  case $target in
  android-*)
    enter openssl 25-openssl
    (
      export PATH="$bin:$PATH" ANDROID_NDK_ROOT="$ndk"
      ./Configure "$openssl" -D__ANDROID_API__="$api" --prefix="$prefix" --libdir=lib \
        --openssldir=/system/etc/security no-shared no-module no-tests no-apps no-legacy no-docs
      make -j"$jobs" build_libs
      make install_dev
    )
    ;;
  linux-*)
    # Where Debian, Ubuntu and their kin keep certificates.
    enter openssl 25-openssl
    CC=$CC AR=$AR RANLIB=$RANLIB ./Configure "$openssl" --prefix="$prefix" --libdir=lib \
      --openssldir=/etc/ssl no-shared no-module no-tests no-apps no-legacy no-docs
    make -j"$jobs" build_libs
    make install_dev
    ;;
  esac

  if [ "$target" = linux-x86_64 ]; then
    enter ffnvcodec 50-ffnvcodec
    make PREFIX="$prefix" install
  fi

  build_libjxl "$prefix"
  [ -z "$rust_target" ] || build_libdovi "$prefix"
}

# The C++ runtime a C linker needs for a C++ library, as the consumer's toolchain
# names it: static wherever a player's library mustn't load one beside it. On
# Windows x86_64 that's winpthreads too, which the image's libjxl links
# statically: with libstdc++'s DLL, a program would have two, and crash.
cxx_runtime() {
  case $target in
  linux-*) echo "-lstdc++ -lpthread" ;;
  android-*) echo "-lc++_static -lc++abi" ;;
  ios-* | macos-*) echo "-lc++" ;;
  windows-x86_64) echo "-l:libstdc++.a -l:libwinpthread.a" ;;
  windows-arm64) echo "-l:libc++.a -l:libc++abi.a -l:libunwind.a" ;;
  esac
}

# libjxl's pkg-config files from FROM, written to TO naming cxx_runtime's C++
# runtime. libjxl names the one its compiler links by default (libc++'s shared
# one, on Android; libstdc++'s DLL on Windows), and none on Apple platforms; the
# thread runner names none. FFmpeg's configure links them with a C compiler, and
# so does a player.
jxl_runtime() {
  local from=$1 to=$2 runtime pc
  runtime=$(cxx_runtime)
  mkdir -p "$to"
  for pc in libjxl libjxl_cms libjxl_threads; do
    sed -E -e '/^Libs/s/ -l(stdc\+\+|c\+\+)( |$)/\2/g' \
      -e '/^Libs/s/ -Wl,-Bstatic -lwinpthread -Wl,-Bdynamic//' \
      -e "s|^Libs.private:.*|& $runtime|" "$from/$pc.pc" >"$to/$pc.pc.new"
    grep -q '^Libs.private:' "$to/$pc.pc.new" || echo "Libs.private: $runtime" >>"$to/$pc.pc.new"
    mv "$to/$pc.pc.new" "$to/$pc.pc"
  done
}

# libjxl (C++), with the brotli, highway and skcms its pin carries as submodules,
# for JPEG XL images. Only its decoder is linked: FFmpeg builds no JPEG XL encoder
# here, so the encoder's objects stay in the archive.
build_libjxl() {
  local prefix=$1 stl=()
  enter libjxl 50-libjxl
  git submodule --quiet update --init --depth=1 -- third_party/brotli third_party/highway third_party/skcms
  # After the toolchain's ANDROID_STL=none, which the C libraries build with.
  [[ $target != android-* ]] || stl=(-DANDROID_STL=c++_static)
  rm -rf build
  cmake -G Ninja -S . -B build -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
    -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" \
    -DCMAKE_AR="$(tool_path "$AR")" -DCMAKE_RANLIB="$(tool_path "$RANLIB")" \
    -DBUILD_TESTING=OFF -DJPEGXL_ENABLE_TOOLS=OFF -DJPEGXL_ENABLE_EXAMPLES=OFF \
    -DJPEGXL_ENABLE_DOXYGEN=OFF -DJPEGXL_ENABLE_MANPAGES=OFF -DJPEGXL_ENABLE_JNI=OFF \
    -DJPEGXL_ENABLE_BENCHMARK=OFF -DJPEGXL_ENABLE_FUZZERS=OFF -DJPEGXL_ENABLE_DEVTOOLS=OFF \
    -DJPEGXL_ENABLE_JPEGLI=OFF -DJPEGXL_ENABLE_PLUGINS=OFF -DJPEGXL_ENABLE_VIEWERS=OFF \
    -DJPEGXL_ENABLE_SKCMS=ON -DJPEGXL_ENABLE_SJPEG=OFF -DJPEGXL_ENABLE_OPENEXR=OFF \
    -DJPEGXL_ENABLE_TCMALLOC=OFF -DJPEGXL_BUNDLE_LIBPNG=OFF -DCMAKE_DISABLE_FIND_PACKAGE_PNG=ON \
    -DCMAKE_DISABLE_FIND_PACKAGE_GIF=ON -DCMAKE_DISABLE_FIND_PACKAGE_JPEG=ON \
    -DCMAKE_DISABLE_FIND_PACKAGE_ZLIB=ON -DCMAKE_DISABLE_FIND_PACKAGE_OpenEXR=ON \
    ${cmake_toolchain[@]+"${cmake_toolchain[@]}"} ${stl[@]+"${stl[@]}"} >"$work/libjxl.log" 2>&1 ||
    {
      tail -40 "$work/libjxl.log" >&2
      die "libjxl's setup failed"
    }
  ninja -C build -j"$jobs" install >>"$work/libjxl.log" 2>&1 ||
    {
      tail -40 "$work/libjxl.log" >&2
      die "libjxl failed to build"
    }
  jxl_runtime "$prefix/lib/pkgconfig" "$prefix/lib/pkgconfig"
}

# libdovi is Rust: a static library with the parts of Rust's standard library it
# uses, built by the rustup toolchain sdk.toml names.
build_libdovi() {
  local prefix=$1 rust lib natives
  rust=$(toolchain rust)
  command -v rustup >/dev/null || die "libdovi needs rustup, for Rust $rust and $rust_target"
  rustup toolchain install "$rust" --profile minimal --no-self-update --target "$rust_target" >/dev/null
  enter libdovi libdovi
  env ${rust_env[@]+"${rust_env[@]}"} cargo "+$rust" rustc --locked --release --manifest-path dolby_vision/Cargo.toml \
    --features capi --target "$rust_target" --target-dir target --crate-type staticlib \
    -- -C panic=abort -C relocation-model=pic --print native-static-libs >"$work/libdovi.log" 2>&1 ||
    {
      tail -40 "$work/libdovi.log" >&2
      die "libdovi failed to build"
    }
  # What a program linking it needs besides.
  natives=$(sed -n 's/.*native-static-libs: //p' "$work/libdovi.log" | tail -1)
  lib=target/$rust_target/release/libdolby_vision.a
  mkdir -p "$prefix/lib/pkgconfig" "$prefix/include/libdovi"
  cp "$lib" "$prefix/lib/libdovi.a"
  if [[ $target == android-* ]]; then
    # The archive carries Rust's compiler_builtins, which defines the C runtime's
    # own intrinsics: on armeabi-v7a, __aeabi_memcpy and the like as a
    # word-at-a-time loop. Linked ahead of the NDK's compiler-rt and libc, FFmpeg
    # would take memcpy, memmove and memset from it instead of bionic's. Whatever
    # compiler-rt or libc also defines stays local to the archive, so FFmpeg's
    # references and libdovi's own bind to the toolchain's. (Not libm's: libdovi
    # defines floor, fmod and the like too, and keeping those would need -lm in
    # FFmpeg's configure check for -ldovi.)
    {
      "$NM" --defined-only --extern-only --format=just-symbols "$("$CC" -rtlib=compiler-rt -print-libgcc-file-name)"
      "$NM" --dynamic --defined-only --format=just-symbols "$("$CC" -print-file-name=libc.so)"
    } | sed 's/@.*//; /:$/d; /^$/d' | LC_ALL=C sort -u >"$work/toolchain-symbols.txt"
    "$NM" --defined-only --extern-only --format=just-symbols "$prefix/lib/libdovi.a" |
      sed '/:$/d; /^$/d' | LC_ALL=C sort -u |
      LC_ALL=C comm -12 - "$work/toolchain-symbols.txt" >"$work/localize-symbols.txt"
    "$bin/llvm-objcopy" --localize-symbols="$work/localize-symbols.txt" "$prefix/lib/libdovi.a"
  fi
  cp "$here/sdk/deps/libdovi/rpu_parser.h" "$prefix/include/libdovi/"
  cat >"$prefix/lib/pkgconfig/dovi.pc" <<PC
prefix=$prefix
libdir=\${prefix}/lib
includedir=\${prefix}/include

Name: dovi
Description: Dolby Vision metadata parsing and writing
Version: $(pinned libdovi SCRIPT_VERSION)
Libs: -L\${libdir} -ldovi
Libs.private: $natives
Cflags: -I\${includedir}
PC
}

if [ "$target" = windows-x86_64 ]; then
  deps=$FFBUILD_PREFIX
  # The image's libjxl, ahead of its own pkg-config files.
  jxl_runtime "$deps/lib/pkgconfig" "$work/sdk-jxl-pc"
  export PKG_CONFIG_PATH=$work/sdk-jxl-pc${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}
else
  deps=$work/sdk-deps-prefix
  build_deps "$deps"
  export PKG_CONFIG_LIBDIR=$deps/lib/pkgconfig
fi

# VA-API comes from the host, and FFmpeg calls whatever its headers offer: built
# against the image's newer libva, it would need that libva everywhere it runs. So
# Linux slices compile against the oldest libva sdk.toml supports, whose headers
# come first.
if [[ $target == linux-* ]]; then
  libva=$(toolchain linux_libva)
  echo "==> libva $libva (headers)"
  rm -rf "$work/src/libva" "$work/libva-build"
  git -c advice.detachedHead=false clone --quiet --depth=1 --branch "$libva" https://github.com/intel/libva.git "$work/src/libva"
  # Its DRM backend builds against the image's libdrm.
  PKG_CONFIG_LIBDIR=$FFBUILD_PREFIX/lib/pkgconfig meson setup "$work/libva-build" "$work/src/libva" \
    --prefix="$work/sdk-va-prefix" --libdir=lib --cross-file=/cross.meson \
    -Dwith_x11=no -Dwith_glx=no -Dwith_wayland=no -Denable_docs=false >"$work/libva-setup.log" ||
    {
      tail -30 "$work/libva-setup.log" >&2
      die "libva's setup failed"
    }
  ninja -C "$work/libva-build" install >/dev/null
  # libdrm, which the host has too, for its headers and name alone: the image's
  # library directory mustn't be searched for the others (see above).
  mkdir -p "$work/sdk-drm-pc"
  sed '/^Libs:/s/-L[^ ]*//' "$FFBUILD_PREFIX/lib/pkgconfig/libdrm.pc" >"$work/sdk-drm-pc/libdrm.pc"
  # Ahead of the image's own, in the environment too, which configure also reads;
  # the image's libva is a stub that loads the real one, not what to link with.
  cflags=("-I$work/sdk-va-prefix/include" "${cflags[@]}")
  ldflags=("-L$work/sdk-va-prefix/lib" "${ldflags[@]}")
  export CFLAGS="-I$work/sdk-va-prefix/include $CFLAGS" LDFLAGS="-L$work/sdk-va-prefix/lib $LDFLAGS"
  export PKG_CONFIG_LIBDIR=$work/sdk-va-prefix/lib/pkgconfig:$work/sdk-drm-pc:$PKG_CONFIG_LIBDIR
fi

# --- FFmpeg -----------------------------------------------------------------------

features=(--enable-network --enable-zlib --enable-libdav1d --enable-libxml2 --enable-libjxl)
case $target in
linux-*)
  features+=(--enable-openssl --enable-version3 --enable-vaapi)
  [ "$target" != linux-x86_64 ] || features+=(--enable-ffnvcodec --enable-nvdec)
  ;;
windows-*)
  features+=(--enable-schannel --enable-d3d11va --enable-dxva2)
  [ "$target" != windows-x86_64 ] || features+=(--enable-ffnvcodec --enable-nvdec)
  # Screen capture, in C++: on a case-insensitive disk libc++'s <version> finds
  # the VERSION file this script gives FFmpeg instead, and a player doesn't need it.
  features+=(--disable-filter=gfxcapture)
  ;;
android-*)
  features+=(--enable-openssl --enable-version3 --enable-jni --enable-mediacodec)
  # i386 assembly leaves text relocations in a shared library.
  [ "$target" != android-x86 ] || features+=(--disable-asm)
  ;;
ios-* | macos-*) features+=(--enable-securetransport --enable-videotoolbox) ;;
esac
[ -z "$rust_target" ] || features+=(--enable-libdovi)

# The SDK's patches (sdk/patches/README.md): series.common on every slice, then
# its platform's series.
case $target in
android-*) series=android ;;
ios-* | macos-*) series=apple ;;
*) series='' ;;
esac

commit=$(ffb field commit)
echo "==> ffmpeg $commit"
mkdir -p "$work/src"
cd "$work/src"
if [ ! -d ffmpeg/.git ]; then
  git init --quiet ffmpeg
  git -C ffmpeg fetch --quiet --depth=1 https://github.com/FFmpeg/FFmpeg.git "$commit"
  git -C ffmpeg checkout --quiet FETCH_HEAD
fi
cd ffmpeg
git checkout --quiet --force "$commit"
git clean --quiet -fdx
for list in common ${series:+"$series"}; do
  while read -r patch; do
    [[ -z $patch || $patch == \#* ]] && continue
    git apply --whitespace=nowarn "$here/sdk/patches/pool/$patch" || die "sdk/patches/pool/$patch doesn't apply"
  done <"$here/sdk/patches/series.$list"
done
ffb field version >VERSION
rm -rf "$work/ffbuild" && mkdir "$work/ffbuild" && cd "$work/ffbuild"

# Only what's asked for: --disable-autodetect keeps a library the host happens to
# have out of the build. A player encodes only screenshots, and muxes only
# recordings and the S/PDIF frames of audio passthrough; every other encoder and
# muxer would be a fifth of a player's library for nothing.
"$work/src/ffmpeg/configure" --prefix="$stage" --libdir="$stage/lib" --pkg-config-flags=--static \
  --enable-static --disable-shared --enable-pic --disable-gpl --disable-nonfree \
  --disable-autodetect --disable-programs --disable-avdevice --disable-doc --disable-debug \
  --disable-encoders --enable-encoder=mjpeg,png --disable-muxers --enable-muxer=matroska,mpegts,spdif \
  --extra-cflags="${cflags[*]}" --extra-cxxflags="${cflags[*]}" --extra-objcflags="${cflags[*]}" \
  --extra-ldflags="${ldflags[*]}" "${configure[@]}" "${features[@]}" >/dev/null ||
  {
    tail -40 ffbuild/config.log >&2
    die "FFmpeg's configure failed"
  }
make -j"$jobs" >/dev/null
make install >/dev/null
if [ -n "$rust_target" ]; then
  grep -q -- '-ldovi' "$stage/lib/pkgconfig/libavcodec.pc" || die "libavcodec.pc doesn't link libdovi"
fi

# What consumers can ask of the build, and what sdk-verify reads.
mkdir -p "$stage/share/ffmpeg-sdk/licenses"
cp config.h config_components.h "$stage/share/ffmpeg-sdk/"
license=$(sed -n 's/^#define FFMPEG_LICENSE "\(.*\)"$/\1/p' config.h)
case $license in
LGPL*) ;;
*) die "FFmpeg's license is $license" ;;
esac
case $license in
*3*) cp "$work/src/ffmpeg/COPYING.LGPLv3" "$stage/share/ffmpeg-sdk/licenses/FFmpeg" ;;
*) cp "$work/src/ffmpeg/COPYING.LGPLv2.1" "$stage/share/ffmpeg-sdk/licenses/FFmpeg" ;;
esac

{
  echo "target = \"$target\""
  echo "license = \"$license\""
  echo "cc = \"$("$CC" --version 2>/dev/null | head -1 | sed 's/"/\\"/g')\""
  case $target in
  android-*) echo "android_ndk = \"$got\"" && echo "android_api = $api" ;;
  ios-* | macos-*) echo "xcode = \"$xcode\"" && echo "min_os = \"$min\"" && echo "apple_target = \"$apple_target\"" ;;
  linux-*) echo "glibc = \"2.28\"" ;;
  esac
  case $target in windows-*) echo 'crt = "ucrt"' ;; esac
  echo "configure = \"$(sed -n 's/^#define FFMPEG_CONFIGURATION "\(.*\)"$/\1/p' config.h | sed 's/"/\\"/g')\""
} >"$stage/share/ffmpeg-sdk/buildinfo.toml"

ffb sdk-stage "$target" "$stage" "$deps" "$out"
ffb sdk-verify "$target" "$out"
