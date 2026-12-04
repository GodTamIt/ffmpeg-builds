# pipeline

Based on [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds) at
`c63bb308a1de656b425c132a8102f8fd5389afc5`, under its MIT license (`LICENSE`).
Run it through `../build-images.sh`; see `../README.md`.

## Differences from upstream

- `scripts.d/zz-final.sh` builds in only what's listed in `../README.md`, and the
  scripts nothing reaches are deleted. libva is built without X11, and with rav1e and
  librsvg gone the images carry no Rust.
- `scripts.d/50-ffnvcodec.sh` uses NVENC SDK 12.1 for every FFmpeg version, which is
  what sets the oldest Nvidia driver that encodes.
- Libraries `../updates.toml` tracks are pinned to release tags, not branch heads.
- `images/` pins crosstool-NG, which upstream takes from `HEAD`.
- `../build-images.sh` replaces `makeimage.sh`: a plain `build` under Podman or Docker
  locally, tagged by a hash of this directory, and Buildx with a registry layer cache
  in CI.
- `../build.sh` replaces `build.sh`, and fails if the image's NVENC SDK isn't the
  pinned one.
- `util/vars.sh` names images by `FFBUILD_REPO`, not `GITHUB_REPOSITORY`.
- `download.sh` and `generate.sh` find bash through `env`. `download.sh` runs the
  engine `FFBUILD_ENGINE` names, else Podman, else Docker, and handles rootless ones.
- Only `linux64`, `linuxarm64` and `win64` are kept, in the `gpl-shared` variant.

## Still floating

Rebuilding from scratch takes the current `ubuntu:26.04` image and its packages, and
`Implib.so`.
