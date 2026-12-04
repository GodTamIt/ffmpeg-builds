#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# Real encodes, since listing an encoder doesn't prove it runs. Hardware encoders
# given after the binary are reported rather than required: they need a GPU a CI
# runner may not have. Usage: smoke.sh FFMPEG [HARDWARE_ENCODER...]

set -euo pipefail

ffmpeg=$1
shift
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
run() {
  "$ffmpeg" -hide_banner -loglevel error -nostdin "$@"
}
encode() {
  run -f lavfi -i testsrc2=s=1280x720:r=30 -frames:v 30 -c:v "$@" -f null -
}

run -version | head -1
for encoder in libx264 libx265 libsvtav1; do
  encode "$encoder"
  echo "ok: $encoder"
done
encode libvpx-vp9 -deadline realtime -cpu-used 8
echo "ok: libvpx-vp9"
run -f lavfi -i sine=d=1 -c:a libopus -f null -
echo "ok: libopus"

# HDR to SDR on the CPU, on input tagged the way real HDR is.
run -f lavfi \
  -i 'testsrc2=s=640x360:r=30,format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc' \
  -frames:v 5 \
  -vf 'zscale=w=640:h=360:t=linear:npl=100:p=bt709,format=gbrpf32le,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv' \
  -f null -
echo "ok: CPU tone-mapping"

# fMP4 HLS, and decoding AV1 back through dav1d.
run -f lavfi -i testsrc2=s=320x240:r=30 -frames:v 60 -c:v libsvtav1 -preset 12 \
  -f hls -hls_segment_type fmp4 -hls_time 1 "$work/index.m3u8"
run -c:v libdav1d -i "$work/index.m3u8" -f null -
echo "ok: HLS and dav1d"

for encoder in "$@"; do
  if encode "$encoder"; then echo "ok: $encoder"; else echo "UNAVAILABLE: $encoder"; fi
done
