#include "ring_buffer.h"
#include "audio_capture.h"
#include "save_clip.h"

#include <algorithm>
#include <array>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>
#include <vector>

extern "C" {
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/imgutils.h>
}

namespace {

constexpr int kFps = 30;
constexpr int kFrameCount = 15 * kFps;
constexpr int64_t kNanosecondsPerSecond = 1'000'000'000LL;
constexpr uint8_t kHighlightUuidUserType[16] = {
    0x9a, 0x68, 0xd1, 0x74, 0x6b, 0xf0, 0x42, 0x77,
    0x9b, 0x6d, 0x8b, 0x04, 0xe3, 0x48, 0x43, 0x2a};

void receive_packets(
    AVCodecContext* encoder,
    AVPacket* packet,
    fthr::EncodedRingBuffer& ring) {
    while (true) {
        const int ret = avcodec_receive_packet(encoder, packet);
        if (ret == AVERROR(EAGAIN) || ret == AVERROR_EOF) return;
        assert(ret >= 0);
        assert(packet->pts != AV_NOPTS_VALUE);

        fthr::EncodedPacket encoded;
        encoded.data.assign(packet->data, packet->data + packet->size);
        encoded.pts = packet->pts;
        encoded.dts = packet->dts;
        encoded.is_keyframe = (packet->flags & AV_PKT_FLAG_KEY) != 0;
        encoded.wall_time_ns = packet->pts * kNanosecondsPerSecond / kFps;
        ring.Push(std::move(encoded));
        av_packet_unref(packet);
    }
}

int64_t probe_video_presentation_duration_ns(
    const std::filesystem::path& path, bool expect_physical_preroll, bool expect_audio) {
    AVFormatContext* input = nullptr;
    assert(avformat_open_input(&input, path.string().c_str(), nullptr, nullptr) >= 0);
    assert(avformat_find_stream_info(input, nullptr) >= 0);

    const int stream_index = av_find_best_stream(
        input, AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0);
    assert(stream_index >= 0);
    const AVStream* stream = input->streams[stream_index];
    if (expect_audio) {
        const int index = av_find_best_stream(input, AVMEDIA_TYPE_AUDIO, -1, -1, nullptr, 0);
        assert(index >= 0);
        const AVStream* audio = input->streams[index];
        assert(audio->codecpar->codec_id == AV_CODEC_ID_AAC);
        assert(std::llabs(av_rescale_q(audio->duration, audio->time_base, {1, 48000}) - 5 * 48000) <= 1024);
    }
    assert(stream->start_time == 0);
    assert(stream->duration != AV_NOPTS_VALUE);
    const int64_t duration_ns = av_rescale_q(
        stream->duration, stream->time_base,
        AVRational{1, static_cast<int>(kNanosecondsPerSecond)});

    AVPacket* packet = av_packet_alloc();
    assert(packet);
    int64_t first_pts = AV_NOPTS_VALUE;
    while (av_read_frame(input, packet) >= 0) {
        if (packet->stream_index == stream_index && first_pts == AV_NOPTS_VALUE)
            first_pts = packet->pts;
        av_packet_unref(packet);
    }
    av_packet_free(&packet);
    avformat_close_input(&input);

    // The mux retains the prior keyframe for decode, but presents from t=0.
    if (expect_physical_preroll) assert(first_pts < 0);
    else assert(first_pts <= 0);
    return duration_ns;
}

bool has_highlight_payload(
    const std::filesystem::path& path, const std::string& expected_payload) {
    std::ifstream file(path, std::ios::binary);
    const std::vector<uint8_t> bytes{
        std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
    auto read_u32 = [&bytes](size_t offset) -> uint64_t {
        return (static_cast<uint64_t>(bytes[offset]) << 24)
            | (static_cast<uint64_t>(bytes[offset + 1]) << 16)
            | (static_cast<uint64_t>(bytes[offset + 2]) << 8)
            | static_cast<uint64_t>(bytes[offset + 3]);
    };
    size_t offset = 0;
    while (offset + 8 <= bytes.size()) {
        const uint64_t declared_size = read_u32(offset);
        const size_t box_size = declared_size == 0
            ? bytes.size() - offset : static_cast<size_t>(declared_size);
        if (box_size < 8 || box_size > bytes.size() - offset) return false;
        if (bytes[offset + 4] == 'u' && bytes[offset + 5] == 'u'
            && bytes[offset + 6] == 'i' && bytes[offset + 7] == 'd') {
            if (box_size < 24) return false;
            if (!std::equal(
                    std::begin(kHighlightUuidUserType),
                    std::end(kHighlightUuidUserType), bytes.begin() + offset + 8)) {
                offset += box_size;
                continue;
            }
            const std::string payload(
                bytes.begin() + offset + 24,
                bytes.begin() + offset + box_size);
            if (payload == expected_payload) return true;
        }
        offset += box_size;
    }
    return false;
}

bool has_bounded_marker(
    const std::filesystem::path& path, const std::string& marker_id) {
    std::ifstream file(path, std::ios::binary);
    const std::vector<uint8_t> bytes{
        std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
    auto read_u32 = [&bytes](size_t offset) -> uint64_t {
        return (static_cast<uint64_t>(bytes[offset]) << 24)
            | (static_cast<uint64_t>(bytes[offset + 1]) << 16)
            | (static_cast<uint64_t>(bytes[offset + 2]) << 8)
            | static_cast<uint64_t>(bytes[offset + 3]);
    };
    const std::string needle = "\"marker_id\":\"" + marker_id + "\"";
    size_t offset = 0;
    while (offset + 8 <= bytes.size()) {
        const uint64_t declared_size = read_u32(offset);
        const size_t box_size = declared_size == 0
            ? bytes.size() - offset : static_cast<size_t>(declared_size);
        if (box_size < 8 || box_size > bytes.size() - offset) return false;
        if (bytes[offset + 4] == 'u' && bytes[offset + 5] == 'u'
            && bytes[offset + 6] == 'i' && bytes[offset + 7] == 'd') {
            if (box_size < 24) return false;
            if (!std::equal(
                    std::begin(kHighlightUuidUserType),
                    std::end(kHighlightUuidUserType), bytes.begin() + offset + 8)) {
                offset += box_size;
                continue;
            }
            const std::string payload(
                bytes.begin() + offset + 24,
                bytes.begin() + offset + box_size);
            if (payload.find(needle) != std::string::npos) return true;
        }
        offset += box_size;
    }
    return false;
}

} // namespace

int main(int argc, char** argv) {
    assert(argc == 2 || argc == 3);
    const std::filesystem::path output = argv[1];
    std::error_code ignored;
    std::filesystem::remove(output, ignored);
    std::filesystem::remove(output.string() + ".partial", ignored);

    const AVCodec* codec = avcodec_find_encoder_by_name("libopenh264");
    if (!codec) {
        // Distribution development FFmpeg builds often omit libopenh264.
        // The release gate still uses the pinned build; MPEG-4 is sufficient
        // here to exercise the codec-neutral ring and transactional MP4 mux.
        codec = avcodec_find_encoder(AV_CODEC_ID_MPEG4);
    }
    assert(codec);
    const bool expect_physical_preroll =
        std::string(codec->name) == "libopenh264";
    AVCodecContext* encoder = avcodec_alloc_context3(codec);
    assert(encoder);
    encoder->width = 160;
    encoder->height = 90;
    encoder->pix_fmt = AV_PIX_FMT_YUV420P;
    encoder->time_base = {1, kFps};
    encoder->framerate = {kFps, 1};
    encoder->gop_size = 4 * kFps;
    encoder->max_b_frames = 0;
    encoder->bit_rate = 300'000;
    encoder->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
    assert(avcodec_open2(encoder, codec, nullptr) >= 0);

    AVFrame* frame = av_frame_alloc();
    AVPacket* packet = av_packet_alloc();
    assert(frame && packet);
    frame->format = encoder->pix_fmt;
    frame->width = encoder->width;
    frame->height = encoder->height;
    assert(av_frame_get_buffer(frame, 32) >= 0);

    std::shared_ptr<fthr::ReplayStorage> storage;
    if (argc == 3) {
        fthr::ReplayStorageConfig config;
        config.mode = std::string_view(argv[2]) == "disk"
            ? fthr::ReplayStorageMode::Disk : fthr::ReplayStorageMode::Memory;
        config.directory = std::filesystem::absolute(output).parent_path();
        std::string error;
        storage = fthr::CreateCaptureReplayStorage(config, 128 * fthr::kReplayMiB,
            15, kFps, 500, 1, error);
        assert(storage && error.empty());
    }
    fthr::EncodedRingBuffer ring(17'000, kFps, storage);
    for (int i = 0; i < kFrameCount; ++i) {
        assert(av_frame_make_writable(frame) >= 0);
        for (int y = 0; y < frame->height; ++y)
            std::fill_n(frame->data[0] + y * frame->linesize[0], frame->width,
                        static_cast<uint8_t>(16 + (i % 200)));
        for (int y = 0; y < frame->height / 2; ++y) {
            std::fill_n(frame->data[1] + y * frame->linesize[1], frame->width / 2, 128);
            std::fill_n(frame->data[2] + y * frame->linesize[2], frame->width / 2, 128);
        }
        frame->pts = i;
        assert(avcodec_send_frame(encoder, frame) >= 0);
        receive_packets(encoder, packet, ring);
    }
    assert(avcodec_send_frame(encoder, nullptr) >= 0);
    receive_packets(encoder, packet, ring);

    const std::string before_marker =
        "00000000-0000-4000-8000-000000000001";
    const std::string marker_id = "00000000-0000-4000-8000-000000000002";
    const std::string after_marker =
        "00000000-0000-4000-8000-000000000003";
    const std::string boundary_marker =
        "00000000-0000-4000-8000-000000000004";
    assert(ring.MarkHighlight(before_marker, 6 * kNanosecondsPerSecond));
    assert(ring.MarkHighlight(marker_id, 9 * kNanosecondsPerSecond));
    assert(ring.MarkHighlight(after_marker, 14 * kNanosecondsPerSecond));
    assert(ring.MarkHighlight(
        boundary_marker, 12 * kNanosecondsPerSecond - 1));

    std::vector<uint8_t> extradata(
        encoder->extradata, encoder->extradata + encoder->extradata_size);
    // Keep the half-open presentation interval ending immediately before the
    // 12-second packet; its exclusive end still resolves to exactly 12s.
    const auto snapshot = ring.TakeSnapshot(
        5'000, 12 * kNanosecondsPerSecond - 1);
    assert(snapshot.full_history);
    assert(!snapshot.packets.empty());
    assert(snapshot.packets.front().is_keyframe);
    if (expect_physical_preroll)
        assert(snapshot.packets.front().pts < snapshot.presentation_start_pts);
    else
        assert(snapshot.packets.front().pts <= snapshot.presentation_start_pts);
    assert(snapshot.presentation_start_pts == 7 * kFps);
    assert(snapshot.highlights.size() == 2);
    assert(snapshot.highlights[0].marker_id == marker_id);
    assert(snapshot.highlights[0].position_100ns == 20'000'000);
    assert(snapshot.highlights[1].marker_id == boundary_marker);
    assert(snapshot.highlights[1].position_100ns == 49'666'666);
    assert(std::llabs(
        (snapshot.presentation_end_ns - snapshot.presentation_start_ns)
            - 5 * kNanosecondsPerSecond) <= 1);

    fthr::ReplayAudioSnapshot audio;
    if (storage) {
        std::array<float, 480 * 2> pcm{};
        for (size_t i = 0; i < pcm.size(); ++i)
            pcm[i] = 0.15f * std::sin(static_cast<float>(i) * 0.03f);
        for (int i = 0; i < 500; ++i) {
            auto payload = storage->Push(reinterpret_cast<const uint8_t*>(pcm.data()), sizeof(pcm));
            assert(payload);
            audio.slices.push_back({std::move(payload), 0, sizeof(pcm)});
            audio.frames += 480;
        }
        assert(snapshot.packets.front().data.empty());
        assert(snapshot.packets.front().storage);
        ring.Clear();
        assert(ring.PacketCount() == 0);
    }
    std::string error;
    const bool saved = fthr::save_clip_to_file(
        output.string(),
        snapshot.packets,
        snapshot.presentation_start_pts,
        {},
        48'000,
        2,
        extradata,
        kFps,
        encoder->width,
        encoder->height,
        encoder->codec_id,
        nullptr,
        &error,
        false,
        16000,
        snapshot.highlights,
        storage ? &audio : nullptr,
        snapshot.capture_timeline);
    if (!saved) std::cerr << error << '\n';
    assert(saved);
    AVFormatContext* tagged = nullptr;
    assert(avformat_open_input(&tagged, output.string().c_str(), nullptr, nullptr) >= 0);
    const auto* provenance = av_dict_get(tagged->metadata, fthr::kCaptureTimelineMetadataTag, nullptr, 0);
    assert(provenance && provenance->value == fthr::SerializeCaptureTimeline(snapshot.capture_timeline));
    avformat_close_input(&tagged);

    av_packet_free(&packet);
    av_frame_free(&frame);
    avcodec_free_context(&encoder);

    const int64_t presentation_duration_ns =
        probe_video_presentation_duration_ns(output, expect_physical_preroll, bool(storage));
    assert(std::llabs(
        presentation_duration_ns - 5 * kNanosecondsPerSecond) <= 1);
    const std::string expected_payload =
        "{\"version\":1,\"markers\":[{\"marker_id\":\""
        + marker_id + "\",\"position_100ns\":20000000,\"label\":\"\"},"
        "{\"marker_id\":\"" + boundary_marker
        + "\",\"position_100ns\":49666666,\"label\":\"\"}]}";
    assert(has_highlight_payload(output, expected_payload));
    assert(has_bounded_marker(output, marker_id));
    assert(has_bounded_marker(output, boundary_marker));
    assert(!has_bounded_marker(output, before_marker));
    assert(!has_bounded_marker(output, after_marker));
    std::cout << "actual MP4 presentation duration ns="
              << presentation_duration_ns
              << ", expected=5000000000ns, physical keyframe pre-roll retained\n";
    return 0;
}
