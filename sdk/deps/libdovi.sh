#!/bin/bash
# SPDX-License-Identifier: MIT
#
# libdovi (dovi_tool's dolby_vision crate, C API), which the SDK's own FFmpeg
# patches link where a decoder can take only Dolby Vision profile 8.1 (MediaCodec
# and VideoToolbox) to rewrite profile 7. Not a server pipeline stage: only
# sdk/build.sh reads it, the same way it reads those. rpu_parser.h beside it is
# the header cargo-c would generate at this revision (cbindgen, with
# dolby_vision/cbindgen.toml, plus the version defines); regenerate it with the
# pin.

SCRIPT_REPO="https://github.com/quietvoid/dovi_tool.git"
SCRIPT_COMMIT="d1abe0e27ff2c7ab3339614d06db9f8a058af6b2"
SCRIPT_VERSION="3.4.0"
