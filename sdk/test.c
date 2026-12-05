// SPDX-License-Identifier: MIT
//
// Links every library of an SDK slice statically, as a consumer would, and when
// run, checks the build is LGPL and finds what playback needs at run time.

#include <stdio.h>
#include <string.h>

#include <libavcodec/avcodec.h>
#include <libavfilter/avfilter.h>
#include <libavformat/avformat.h>
#include <libavutil/avutil.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>

static int parser_for(enum AVCodecID id) {
    void *it = NULL;
    const AVCodecParser *parser;
    while ((parser = av_parser_iterate(&it)))
        for (int i = 0; i < 7; i++)
            if (parser->codec_ids[i] == id)
                return 1;
    return 0;
}

static int protocol(const char *name) {
    void *it = NULL;
    const char *found;
    while ((found = avio_enum_protocols(&it, 0)))
        if (!strcmp(found, name))
            return 1;
    return 0;
}

int main(void) {
    int failed = 0;
    printf("%s, %s\n", av_version_info(), avutil_license());
    if (strncmp(avutil_license(), "LGPL", 4)) {
        printf("not LGPL\n");
        failed = 1;
    }
    const char *decoders[] = {"h264", "hevc", "libdav1d", "opus", "aac"};
    for (size_t i = 0; i < sizeof(decoders) / sizeof(*decoders); i++)
        if (!avcodec_find_decoder_by_name(decoders[i])) {
            printf("no %s decoder\n", decoders[i]);
            failed = 1;
        }
    if (!parser_for(AV_CODEC_ID_OPUS)) {
        printf("no opus parser\n");
        failed = 1;
    }
    if (!av_find_input_format("hls") || !av_find_input_format("matroska")) {
        printf("no hls or matroska demuxer\n");
        failed = 1;
    }
    if (!protocol("https")) {
        printf("no https\n");
        failed = 1;
    }
    if (!avfilter_get_by_name("scale")) {
        printf("no scale filter\n");
        failed = 1;
    }
    SwrContext *swr = swr_alloc();
    struct SwsContext *sws = sws_alloc_context();
    if (!swr || !sws) {
        printf("can't allocate swresample or swscale\n");
        failed = 1;
    }
    swr_free(&swr);
    sws_freeContext(sws);
    printf("%s\n", failed ? "FAILED" : "ok");
    return failed;
}
