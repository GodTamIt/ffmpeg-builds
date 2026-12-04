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
pipeline/          BtbN-derived scripts, one per dependency (MIT, keeps its own LICENSE)
scripts/ffb.py     inputs hash, verify, SOURCE.txt, manifest, release planning, the updater
scripts/smoke.sh   real encodes against a build
.github/workflows  build (reusable), release (main), update (scheduled), publish (reusable)
```

## Rules

- **A release is exactly what was tested.** `publish.yml` only ships artifacts built in the same run, from the commit the tag names. Never upload to an existing release, and never move or delete a tag something may pin.
- **`scripts/ffb.py inputs` decides whether a push releases.** Anything that changes what's built must be in `INPUTS` (`ffb.py`) and in `build-images.sh`'s image hash. The `[required]` and per-target feature lists are deliberately left out.
- **Revisions are picked in `publish.yml`, never earlier.** Both callers run it in the `release-publish` concurrency group, never cancelled, so two runs can't take the same revision and a release is never left half uploaded. Builds don't know their tag: `SOURCE.txt` names the commit, and archives get their tagged names when published.
- **Release notes end with `inputs: <hash>`.** `plan` finds existing releases by that line; don't edit it.
- **Tracked pins sit on releases.** `updates.toml` patterns fix the major version, and that's what makes an `auto` update compatible. Widening one is a reviewed change. Anything loaded from the host at run time (libva, libdrm, AMF, oneVPL, Vulkan, mingw) is `review`. The OpenCL headers and loader aren't tracked: the updater moves one `SCRIPT_COMMIT` per script, and they're two.
- **The NVENC headers are never tracked.** They alone set the oldest Nvidia driver that encodes (SDK 12.1: 530.41, Windows 531.61). Moving them is a decision for everyone pinning these builds.
- **`ffmpeg.toml`'s `version` must be the newest `n<version>` tag at or before `commit`.** `ffb.py check-version` enforces it.
- **Keep `build-macos.sh` in step** with `zz-final.sh`'s list, using the same pins through `pinned`/`enter`.
- **Add to `[required]` whatever a consumer relies on,** so a later build can't drop it unnoticed.
- **Shell:** `shfmt -i 2` and `shellcheck` for `scripts/` and `build-images.sh`. Python is standard library only, 3.11+.
- **Never commit build output** (`out/`, `dist/`, `pipeline/.cache/`, generated `pipeline/Dockerfile*`).
