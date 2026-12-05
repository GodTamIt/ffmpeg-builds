# ffmpeg-builds

FFmpeg builds published as pinned releases. `README.md` is the user's and maintainer's
guide; this file is the rules that keep releases trustworthy.

## Layout

```
ffmpeg.toml        FFmpeg's version and commit, the NVENC SDK, targets, and the features every build must have
updates.toml       components kept on their newest release, with their tag patterns and modes
build-images.sh    the dependency image for a pipeline target (Podman/Docker locally, Buildx + registry cache in CI)
build.sh           FFmpeg itself, in that image
build-macos.sh     the same pins, natively on macOS
sdk.toml, sdk/     the SDK: static LGPL slices for players, built in the server images or natively (build.sh, in-image.sh, test.sh, package.sh)
pipeline/          BtbN-derived scripts, one per dependency (MIT, keeps its own LICENSE)
scripts/ffb.py     inputs hash, verify, SOURCE.txt, manifest, release planning, the updater
scripts/smoke.sh   real encodes against a build
.github/workflows  build (reusable), release (main), update (scheduled), publish (reusable); build-sdk and publish-sdk for the SDK
```

## Rules

- **A release is exactly what was tested.** `publish.yml` only ships artifacts built in the same run, from the commit the tag names. Never upload to an existing release, and never move or delete a tag something may pin.
- **`scripts/ffb.py inputs` decides whether a push releases.** Anything that changes what's built must be in `INPUTS` (`ffb.py`) and in `build-images.sh`'s image hash. The `[required]` and per-target feature lists are deliberately left out.
- **Revisions are picked in `publish.yml`, never earlier.** Both callers run it in the `release-publish` concurrency group, never cancelled, so two runs can't take the same revision and a release is never left half uploaded. Builds don't know their tag: `SOURCE.txt` names the commit, and archives get their tagged names when published.
- **Release notes end with `inputs: <hash>`.** `plan` finds existing releases by that line; don't edit it.
- **The SDK is a second product with the same rules.** Its inputs are `sdk-inputs` (`SDK_INPUTS`), its notes end with `sdk-inputs: <hash>`, its tags are `sdk-<version>-r<n>`, and `publish-sdk.yml` picks its revisions in the `release-publish-sdk` group. Keep the two apart: `INPUTS` never names `sdk/` or `sdk.toml` (an SDK change mustn't release the server builds), SDK artifacts are `sdk-<target>` (the server's publish takes `ffmpeg-*`), and SDK releases are never marked latest.
- **The SDK is LGPL, always.** Never `--enable-gpl`, `--enable-nonfree` or a GPL library in `sdk/build.sh`; `sdk-verify` fails a slice whose `config.h` says otherwise. One FFmpeg configuration can't be both, so a GPL flavour would be a separate archive with its own checks.
- **Every library an SDK slice ships is accounted for.** `sdk-stage` refuses a static library it can't name in `SDK_LIBRARIES`, which also gives its pin (for `SOURCE.txt`, the manifest and `SDK_INPUTS`) and its license file. Libraries the host provides at run time stay out of the archive (`SDK_SYSTEM`).
- **SDK slices link with older linkers than built them.** A slice is linked by its consumer's toolchain, not the image's, so Linux slices build their own libraries with `-Wa,-mrelax-relocations=no` rather than taking the image's: binutils 2.42 (Ubuntu 24.04) links a relaxable GOT load in a `push` as a call, and FFmpeg crashed on its first network open. `sdk/test.c` reads through FFmpeg's I/O, and `sdk-verify` refuses an x86_64 Linux slice with a `GOTPCRELX` relocation.
- **SDK toolchains move by hand.** The NDK, Xcode, deployment targets and Rust in `sdk.toml` are what consumers must link with; changing one is a decision for everyone pinning the SDK.
- **The SDK's patches move with FFmpeg.** `sdk/build.sh` refuses a patch that doesn't apply; an FFmpeg update that breaks one fails the SDK build, not the server's. Rebase them as `sdk/patches/README.md` says, and drop what upstream has.
- **Tracked pins sit on releases.** `updates.toml` patterns fix the major version, and that's what makes an `auto` update compatible. Widening one is a reviewed change. Anything loaded from the host at run time (libva, libdrm, AMF, oneVPL, Vulkan, mingw) is `review`. The OpenCL headers and loader aren't tracked: the updater moves one `SCRIPT_COMMIT` per script, and they're two.
- **The NVENC headers are never tracked.** They alone set the oldest Nvidia driver that encodes (SDK 12.1: 530.41, Windows 531.61). Moving them is a decision for everyone pinning these builds.
- **`ffmpeg.toml`'s `version` must be the newest `n<version>` tag at or before `commit`.** `ffb.py check-version` enforces it.
- **Keep `build-macos.sh` in step** with `zz-final.sh`'s list, using the same pins through `pinned`/`enter`.
- **Add to `[required]` whatever a consumer relies on,** so a later build can't drop it unnoticed.
- **Shell:** `shfmt -i 2` and `shellcheck` for `scripts/` and `build-images.sh`. Python is standard library only, 3.11+.
- **Never commit build output** (`out/`, `dist/`, `pipeline/.cache/`, generated `pipeline/Dockerfile*`).
