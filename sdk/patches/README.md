# SDK patches

The SDK's FFmpeg is the release `ffmpeg.toml` pins with these patches, for
players: `series.common` on every slice, then `series.apple` on iOS and macOS
slices or `series.android` on Android ones, in the order each lists. The server
builds don't take them.

They come from [edde746/mpv-build](https://github.com/edde746/mpv-build)'s
`patches/ffmpeg` (at `9de3e20`), written for FFmpeg 8.0.1 and rebased onto this
release. A patch that needed more than its context moved says so at the end of
its message ("Ported to FFmpeg …"). Three of mpv-build's are gone because
FFmpeg 9.0 has their change already:

- `0015-hevc-downlevel-skipped-nal-log`: the message is verbose already.
- `0020-avfilter-audio-frame-pool-exact-size`: `ff_frame_pool_audio_reinit()`
  sizes the pool to each request.
- `0023-http-chunked-end-is-not-a-premature-eof`: a clean close of a reply of
  unknown length is EOF, and the rest of it travelled with `0080`, which
  FFmpeg 9.1 has.

Four more are gone because FFmpeg 9.1 has their change:

- `0007-mediacodec-read-output-crop-on-mediatek`: the format MediaCodec reports
  at configure no longer sets the crop (379f568b5c), and the crop of a later
  format change is read on every decoder, MediaTek's included (5ac09008c8).
- `0039-spdifenc-preserve-truehd-mat-padding-across-branches`: upstream as is
  (2db563fac2).
- `0042-lavu-tx-aarch64-neon-inverse-mdct`: a backport of a122b3c3b6 and
  31d17a6cac.
- `0080-http-persistent-range-requests`: release/9.1's `http.c`, which 9.1 is.
  `0081` keeps what 9.1 still gets wrong when it reuses a connection.

`0021` links libdovi (`sdk/deps/libdovi.sh`) on Android and Apple slices, where
its callers (MediaCodec, VideoToolbox) are.

## Moving the FFmpeg pin

`sdk/build.sh` refuses a patch that doesn't apply. Rebase rather than edit hunks:
apply the series on the old release as one commit each, `git rebase --onto` the
new one, and resolve each conflict by what the patch is for. Drop a patch the new
release has upstream and say why here. mpv-build's `scripts/test_*.sh` harnesses
take a patched tree (`test_http_persistent.sh`, `test_tcp_family_lookup.sh`,
`test_pgs_palette.sh`, `test_spdif_truehd_branch.sh`, `test_mediacodec_*.sh`);
run them against it.
