# ffmpeg-builds

FFmpeg built for servers that transcode and package media, published as versioned,
checksummed releases you can pin. Every release is built by CI from this repository,
for:

| Target | Built | Runs on |
| --- | --- | --- |
| `linux-x86_64` | cross-compiled in a container | glibc 2.28 or newer |
| `linux-arm64` | cross-compiled in a container | glibc 2.28 or newer |
| `windows-x86_64` | cross-compiled with mingw-w64 | Windows 10 or newer |
| `macos-arm64` | natively, for VideoToolbox | macOS 12 or newer on Apple Silicon |

Builds are shared (`bin/` with `lib/` beside it, found through `$ORIGIN` or
`@executable_path`) and GPL-3.0, since they include x264 and x265.

## What's in it

Only what serving video needs, so builds stay small (about 100 MB unpacked on Linux)
and fewer libraries means fewer security updates to chase:

| For | Libraries |
| --- | --- |
| Encoding | x264, x265, SVT-AV1, libvpx (VP9), Opus, LAME |
| Decoding | dav1d, plus FFmpeg's own decoders |
| Scaling, tone-mapping | zimg (`zscale`), libplacebo on Vulkan, lcms2 |
| Text and subtitles | libass, FreeType, HarfBuzz, fontconfig, FriBidi (`drawtext`, `subtitles`) |
| Hardware | NVENC/NVDEC and CUDA filters, VAAPI, Intel QSV (oneVPL), AMD AMF, OpenCL filters (on Linux mapping VAAPI surfaces without a copy), Media Foundation on Windows, VideoToolbox on macOS |
| Network | TLS through OpenSSL (Schannel on Windows, Secure Transport on macOS), HLS, DASH (libxml2), RTMP(S) |

`ffmpeg.toml`'s `[required]` lists, and each target's own, are the contract: CI fails
a build that lacks any encoder, decoder, filter, muxer, demuxer or protocol named
there. Add what you rely on.

**NVENC needs Nvidia driver 530.41 or newer** (Windows 531.61): the build uses the
Video Codec SDK 12.1 headers, the oldest with split-frame encoding. Raising them raises
that floor, so they only move by hand. What the host provides at run time, when it's
there: the Nvidia driver, `libva` and a VAAPI driver, Intel's oneVPL runtime, AMD's
AMF runtime, a Vulkan loader and driver, and an OpenCL driver (such as Intel's compute
runtime). The OpenCL loader is built in and reads drivers from `/etc/OpenCL/vendors`,
or the directory `OCL_ICD_VENDORS` names.

## Using a release

Each release, tagged `<ffmpeg version>-r<n>`, has one archive per target, holding a
single `ffmpeg/` directory, plus `manifest.toml`, `SHA256SUMS` and a provenance
attestation. `manifest.toml` is made to be copied into a project and pinned:

```toml
version = "9.0.3"
revision = 1
tag = "9.0.3-r1"
commit = "76c070aa057b590b75343e848f8b98b03c496572"

[targets.linux-x86_64]
url = "https://github.com/GodTamIt/ffmpeg-builds/releases/download/9.0.3-r1/ffmpeg-9.0.3-r1-linux-x86_64.tar.zst"
sha256 = "…"
```

Fetch an archive by its `url`, check its `sha256`, and unpack it anywhere: the
binaries find their libraries beside them. `gh attestation verify <archive> --repo
GodTamIt/ffmpeg-builds` checks it was built here.

A release's revision counts builds of one FFmpeg version. It goes up whenever a
library moves, and restarts at 1 when FFmpeg's version does. Releases are never
replaced or deleted while anything might pin them.

Each archive's `ffmpeg/SOURCE.txt` names the FFmpeg commit, this repository at the
commit it was built from (the one its release's tag names), and every library's
repository and revision: the corresponding source the GPL asks for.

## How releases happen

- **`release.yml`, on every push to main,** hashes everything that decides a build
  (`scripts/ffb.py inputs`: the build scripts, `pipeline/`, and what `ffmpeg.toml`
  builds). If no release was built from those inputs, it builds every target, tests
  each on its own platform, and publishes. A change to docs or to the `[required]`
  lists publishes nothing.
- **`update.yml`, every six hours,** moves one component that `updates.toml` tracks
  onto its newest release in the same major version. It builds and tests every
  target on an `update/<name>-<version>` branch, then:
  - **`auto`**: main takes the commit and it's published;
  - **`review`**: a pull request waits for approval, and merging it publishes.

  These are the components that meet the host at run time (libva, libdrm, AMF,
  oneVPL, the Vulkan stack, mingw-w64).

  A build that fails keeps its branch, so that version isn't retried, and opens an
  issue.
- **`build.yml`** is the build and test both use, and runs on pull requests that touch
  the build.
- **`publish.yml`** picks the revision and publishes, one at a time across both
  workflows and never cancelled. A newer push to main cancels an older run's build,
  since it would only publish inputs main has moved past.

Pull requests never publish, and nothing is published that wasn't built and tested
from exactly the commit the tag names.

## Changing the build

- **A library's version**: tracked ones update themselves. Run `update.yml` by hand
  to do it now. For a new major version, widen its `tags` pattern in `updates.toml`.
  Anything else: change `SCRIPT_COMMIT` in its `pipeline/scripts.d/` script.
- **FFmpeg itself**: patch releases are tracked. For a new minor or major version, set
  `version` and `commit` in `ffmpeg.toml`, and widen the `ffmpeg` pattern in
  `updates.toml`. CI checks `version` is the release `commit` is on.
- **A library**: add its script to `pipeline/scripts.d/` and its name to
  `zz-final.sh`'s `ffbuild_depends`, and add what you'll use from it to
  `ffmpeg.toml`'s lists. `generate.sh` builds only what `zz-final.sh` reaches.
  `build-macos.sh` compiles the same pins natively, and keeps its list by hand.
- **To track a library**: add it to `updates.toml` with the regex its release tags
  match. Its pin moves to the newest match on the next run, even if that's older
  than a branch commit it was on.

### Building locally

Podman or Docker, an hour or more the first time:

```sh
image=$(./build-images.sh linux64 | tail -1)     # or linuxarm64, win64
./build.sh "$image" "$(python3 scripts/ffb.py field commit)" 12.1 out/
python3 scripts/ffb.py verify linux-x86_64 out/
scripts/smoke.sh out/bin/ffmpeg
```

macOS: `./build-macos.sh <commit> out/` on an Apple Silicon Mac with Homebrew's
`nasm cmake meson ninja pkg-config autoconf automake libtool subversion`. It runs on
Linux too, without VideoToolbox, to test changes to it.

### Caches

CI builds the images with Docker Buildx against a layer cache in
`ghcr.io/godtamit/ffmpeg-builds/cache:<target>`, so a new pin rebuilds that library
and what follows it, not everything. The base images (`base`, `base-<target>`) are
tagged by a hash of `pipeline/images/`. Pruning old tags in the package settings is
safe: anything missing is rebuilt.

## License

The scripts here are MIT licensed (`LICENSE`). `pipeline/` is derived from
[BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds), also MIT
(`pipeline/LICENSE`). The builds themselves are GPL-3.0, with each library under its
own license.
