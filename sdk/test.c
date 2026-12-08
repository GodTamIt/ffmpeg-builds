// SPDX-License-Identifier: MIT
//
// Links every library of an SDK slice statically, as a consumer would, and when
// run, checks the build is LGPL, finds what playback needs, reads through
// FFmpeg's I/O, and decodes a JPEG XL image.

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

// An 8x8 lossless JPEG XL of mid grey, decoded by libjxl: a C++ library, whose
// runtime and threads a slice must link right.
static int decodes_jpegxl(void) {
    AVFormatContext *fmt = NULL;
    AVCodecContext *dec = NULL;
    AVPacket *pkt = av_packet_alloc();
    AVFrame *frame = av_frame_alloc();
    int ok = 0;
    if (!pkt || !frame ||
        avformat_open_input(&fmt, "data:image/jxl;base64,/wpBQEBxIQgAAQA8AEsYixWAXdb/AChSnpoAAA==", NULL, NULL) < 0 ||
        avformat_find_stream_info(fmt, NULL) < 0 || fmt->nb_streams != 1)
        goto done;
    const AVCodec *codec = avcodec_find_decoder(fmt->streams[0]->codecpar->codec_id);
    if (!codec || !(dec = avcodec_alloc_context3(codec)) ||
        avcodec_parameters_to_context(dec, fmt->streams[0]->codecpar) < 0 || avcodec_open2(dec, codec, NULL) < 0)
        goto done;
    while (!ok && av_read_frame(fmt, pkt) >= 0) {
        if (avcodec_send_packet(dec, pkt) >= 0 && avcodec_receive_frame(dec, frame) >= 0)
            ok = frame->width == 8 && frame->height == 8 && frame->data[0][0] == 128;
        av_packet_unref(pkt);
    }
    if (!ok && avcodec_send_packet(dec, NULL) >= 0 && avcodec_receive_frame(dec, frame) >= 0)
        ok = frame->width == 8 && frame->height == 8 && frame->data[0][0] == 128;
done:
    av_frame_free(&frame);
    av_packet_free(&pkt);
    avcodec_free_context(&dec);
    avformat_close_input(&fmt);
    return ok;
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

    // Through FFmpeg's I/O, as every network stream goes: a slice linked wrong
    // can fail here, as one did over a GOT relocation (sdk/build.sh).
    // data: can't seek, so its size takes a call through the context's seek callback.
    AVIOContext *io = NULL;
    char text[6] = {0};
    int64_t size = 0;
    if (avio_open2(&io, "data:text/plain;base64,aGVsbG8gd29ybGQ=", AVIO_FLAG_READ, NULL, NULL) < 0 ||
        ((size = avio_size(io)) != 11 && size != AVERROR(ENOSYS)) ||
        avio_read(io, (unsigned char *)text, 5) != 5 || avio_seek(io, 6, SEEK_SET) != 6 ||
        avio_read(io, (unsigned char *)text, 5) != 5 || strcmp(text, "world")) {
        printf("can't read a data: URL\n");
        failed = 1;
    }
    avio_closep(&io);
    if (!decodes_jpegxl()) {
        printf("can't decode a JPEG XL image\n");
        failed = 1;
    }
    printf("%s\n", failed ? "FAILED" : "ok");
    return failed;
}
