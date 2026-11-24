#include "save_clip.h"
#include "audio_capture.h"
#include "transactional_save.h"
#include <iostream>
#include <cstring>
#include <limits>

extern "C" {
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libavutil/dict.h>
#include <libavutil/mathematics.h>
#include <libavutil/opt.h>
#include <libavutil/channel_layout.h>
#include <libswresample/swresample.h>
}

namespace fthr {

// Helpers

static void set_shm_bytes(SharedMemoryLayout* shm, uint64_t bytes) {
    if (shm) shm->bytes_written = bytes;
}

static void apply_configured_video_metadata(
    AVFormatContext* format_context,
    AVStream* stream, uint32_t fps, uint32_t bitrate_kbps) {
    if (!stream || !stream->codecpar) return;

    stream->avg_frame_rate = AVRational{static_cast<int>(fps), 1};
    stream->r_frame_rate = stream->avg_frame_rate;
    if (bitrate_kbps > 0) {
        stream->codecpar->bit_rate =
            static_cast<int64_t>(bitrate_kbps) * 1000;
    }

    if (!format_context) return;
    const std::string rate = std::to_string(fps) + "/1";
    av_dict_set(&format_context->metadata, "fthr_frame_rate", rate.c_str(), 0);
    av_dict_set_int(
        &format_context->metadata,
        "fthr_video_bitrate_bps",
        static_cast<int64_t>(bitrate_kbps) * 1000,
        0);
}

// One AAC encoder per emitted track. Both input snapshots are aligned to
// the same video presentation interval, including gaps padded by TakeSnapshot.
struct ReplayAacTrack {
    AVStream* stream = nullptr;
    AVCodecContext* codec = nullptr;
    AVFrame* frame = nullptr;
    AVPacket* packet = nullptr;
    ReplayAudioSnapshot* primary = nullptr;
    ReplayAudioSnapshot* mix = nullptr;
    const std::vector<float>* legacy = nullptr;
    std::string label;
    size_t frames = 0;
    size_t offset = 0;
    int channels = 0;
    std::vector<float> samples, second;

    ~ReplayAacTrack() {
        av_packet_free(&packet);
        av_frame_free(&frame);
        avcodec_free_context(&codec);
    }

    bool Open(AVFormatContext* output, int rate, int channel_count, const char* label) {
        channels = channel_count;
        const auto* encoder = avcodec_find_encoder(AV_CODEC_ID_AAC);
        if (!encoder || !(codec = avcodec_alloc_context3(encoder))) return false;
        codec->sample_rate = rate;
        codec->bit_rate = 128000;
        codec->sample_fmt = AV_SAMPLE_FMT_FLTP;
        codec->time_base = {1, rate};
        av_channel_layout_default(&codec->ch_layout, channels);
        if (output->oformat->flags & AVFMT_GLOBALHEADER) codec->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
        if (avcodec_open2(codec, encoder, nullptr) < 0) return false;
        stream = avformat_new_stream(output, nullptr);
        if (!stream || avcodec_parameters_from_context(stream->codecpar, codec) < 0) return false;
        stream->time_base = codec->time_base;
        av_dict_set(&stream->metadata, "handler_name", label, 0);
        packet = av_packet_alloc();
        frame = av_frame_alloc();
        if (!packet || !frame) return false;
        frame->nb_samples = codec->frame_size;
        frame->sample_rate = rate;
        frame->format = codec->sample_fmt;
        if (av_channel_layout_copy(&frame->ch_layout, &codec->ch_layout) < 0 ||
            av_frame_get_buffer(frame, 0) < 0) return false;
        samples.resize(static_cast<size_t>(codec->frame_size) * channels);
        if (mix) second.resize(samples.size());
        return true;
    }

    bool SendBlock() {
        const int count = static_cast<int>(std::min(frames - offset, size_t(codec->frame_size)));
        if (!count) return avcodec_send_frame(codec, nullptr) >= 0;
        if (av_frame_make_writable(frame) < 0) return false;
        const float* input;
        if (primary) {
            if (!primary->ReadFrames(samples.data(), count)) return false;
            input = samples.data();
        } else input = legacy->data() + offset * channels;
        if (mix && !mix->ReadFrames(second.data(), count)) return false;
        for (int channel = 0; channel < channels; ++channel) {
            auto* plane = reinterpret_cast<float*>(frame->extended_data[channel]);
            for (int i = 0; i < count; ++i) {
                const size_t index = static_cast<size_t>(i) * channels + channel;
                plane[i] = mix ? std::clamp(input[index] + second[index], -1.0f, 1.0f) : input[index];
            }
        }
        frame->nb_samples = count;
        frame->pts = static_cast<int64_t>(offset);
        offset += count;
        return avcodec_send_frame(codec, frame) >= 0;
    }
};

// save_clip_to_file

static bool write_clip_to_temporary_file(
    const std::string&               path,
    const std::vector<EncodedPacket>& video_packets,
    int64_t                          presentation_start_pts,
    const std::vector<float>&        audio_pcm,
    int                              audio_sample_rate,
    int                              audio_channels,
    const std::vector<uint8_t>&      extradata,
    uint32_t                         fps,
    uint32_t                         width,
    uint32_t                         height,
    AVCodecID                        video_codec_id,
    SharedMemoryLayout*              shm,
    std::string&                     error_message,
    bool                             separate_audio,
    uint32_t                         bitrate_kbps,
    const std::vector<HighlightMarker>& highlights,
    ReplayAudioSnapshot*             audio_snapshot,
    const CaptureTimeline&           capture_timeline,
    ReplayAudioSnapshot*             microphone_snapshot,
    std::vector<LabeledReplayAudio>* device_snapshots
) {
    if (video_packets.empty()) {
        std::cerr << "[SaveClip] No video packets to write" << std::endl;
        error_message = "Nothing to save: the replay buffer contains no video packets";
        return false;
    }
    if (fps == 0 || fps > static_cast<uint32_t>(std::numeric_limits<int>::max())) {
        error_message = "The configured video frame rate is out of range";
        return false;
    }

    if (audio_channels <= 0 || audio_sample_rate <= 0) {
        error_message = "Invalid replay audio format.";
        return false;
    }
    bool ok = true;
    AVFormatContext* fmt_ctx = nullptr;
    AVStream* vid_stream = nullptr;
    ReplayAacTrack desktop, mic;
    std::vector<ReplayAacTrack> extra(device_snapshots ? device_snapshots->size() : 0);
    std::vector<ReplayAacTrack*> tracks;
    // Single owner-release path for every FFmpeg allocation in this function.
    // Keep it idempotent so a future early-return cannot turn cleanup into a
    // double free while error handling is being extended.
    const auto cleanup = [&]() {
        if (fmt_ctx) {
            if (fmt_ctx->pb && !(fmt_ctx->oformat->flags & AVFMT_NOFILE)) {
                const int close_ret = avio_closep(&fmt_ctx->pb);
                if (close_ret < 0) {
                    if (ok) {
                        char errbuf[128];
                        av_strerror(close_ret, errbuf, sizeof(errbuf));
                        error_message = "Failed to close the temporary clip: "
                            + std::string(errbuf);
                        ok = false;
                    } else {
                        std::cerr << "[SaveClip] Secondary close failure: "
                                  << close_ret << std::endl;
                    }
                }
            }
            avformat_free_context(fmt_ctx);
            fmt_ctx = nullptr;
        }
    };

    if (avformat_alloc_output_context2(&fmt_ctx, nullptr, "mp4", path.c_str()) < 0) {
        std::cerr << "[SaveClip] avformat_alloc_output_context2 failed" << std::endl;
        error_message = "Failed to create the MP4 output container for the temporary clip";
        cleanup();
        return false;
    }
    fmt_ctx->avoid_negative_ts = AVFMT_AVOID_NEG_TS_DISABLED;
    av_dict_set(&fmt_ctx->metadata, "comment",
                separate_audio ? "fthr-audio-mode=separated"
                                : "fthr-audio-mode=combined", 0);

    vid_stream = avformat_new_stream(fmt_ctx, nullptr);
    if (!vid_stream) {
        error_message = "Failed to create the video stream in the temporary clip";
        cleanup();
        return false;
    }
    vid_stream->id = 0;
    vid_stream->time_base = { 1, static_cast<int>(fps) };

    AVCodecParameters* vpar = vid_stream->codecpar;
    vpar->codec_type = AVMEDIA_TYPE_VIDEO;
    vpar->codec_id = video_codec_id;
    vpar->width = static_cast<int>(width);
    vpar->height = static_cast<int>(height);
    vpar->format = AV_PIX_FMT_YUV420P;
    vpar->color_range = AVCOL_RANGE_MPEG;
    vpar->color_primaries = AVCOL_PRI_BT709;
    vpar->color_trc = AVCOL_TRC_BT709;
    vpar->color_space = AVCOL_SPC_BT709;
    vpar->chroma_location = AVCHROMA_LOC_LEFT;
    apply_configured_video_metadata(fmt_ctx, vid_stream, fps, bitrate_kbps);

    if (!extradata.empty()) {
        vpar->extradata = static_cast<uint8_t*>(
            av_malloc(extradata.size() + AV_INPUT_BUFFER_PADDING_SIZE));
        if (vpar->extradata) {
            memcpy(vpar->extradata, extradata.data(), extradata.size());
            memset(vpar->extradata + extradata.size(), 0,
                   AV_INPUT_BUFFER_PADDING_SIZE);
            vpar->extradata_size = static_cast<int>(extradata.size());
        }
    }

    desktop.primary = audio_snapshot;
    desktop.legacy = &audio_pcm;
    desktop.frames = audio_snapshot ? audio_snapshot->frames : audio_pcm.size() / audio_channels;
    mic.primary = microphone_snapshot;
    mic.frames = microphone_snapshot ? microphone_snapshot->frames : 0;
    if (desktop.frames) tracks.push_back(&desktop);
    if (mic.frames) {
        if (!separate_audio && desktop.frames) {
            if (desktop.frames != mic.frames) {
                error_message = "System and microphone snapshots use different intervals.";
                cleanup();
                return false;
            }
            desktop.mix = microphone_snapshot;
        } else tracks.push_back(&mic);
    }
    for (size_t i = 0; i < extra.size(); ++i) {
        auto& input = (*device_snapshots)[i];
        auto& track = extra[i];
        track.label = input.label;
        track.primary = &input.snapshot;
        track.frames = input.snapshot.frames;
        if (track.frames) tracks.push_back(&track);
    }
    for (auto* track : tracks) {
        if (track->frames != tracks.front()->frames) {
            error_message = "Audio tracks use different video presentation intervals.";
            cleanup();
            return false;
        }
        const bool has_programs = std::any_of(extra.begin(), extra.end(), [](const auto& item) {
            return item.label.starts_with("FTHR2|");
        });
        const char* label = !separate_audio ? "Combined Audio" : track == &mic ? "Microphone"
            : has_programs ? "System Audio (backup)" : "System Audio";
        if (!track->Open(fmt_ctx, audio_sample_rate, audio_channels, track->label.empty() ? label : track->label.c_str())) {
            error_message = "Could not initialize the replay AAC audio encoder.";
            cleanup();
            return false;
        }
    }

    if (!(fmt_ctx->oformat->flags & AVFMT_NOFILE)) {
        if (avio_open(&fmt_ctx->pb, path.c_str(), AVIO_FLAG_WRITE) < 0) {
            std::cerr << "[SaveClip] avio_open failed: " << path << std::endl;
            error_message = "Could not open the temporary clip for writing; check free disk "
                "space and folder permissions: " + path;
            ok = false;
            cleanup();
            return false;
        }
    }

    AVDictionary* output_options = nullptr;
    const auto timeline_metadata = SerializeCaptureTimeline(capture_timeline);
    if (!timeline_metadata.empty())
        av_dict_set(&fmt_ctx->metadata, kCaptureTimelineMetadataTag,
                    timeline_metadata.c_str(), 0);
    av_dict_set(&output_options, "movflags", "use_metadata_tags", 0);
    const int header_error = avformat_write_header(fmt_ctx, &output_options);
    av_dict_free(&output_options);
    if (header_error < 0) {
        std::cerr << "[SaveClip] avformat_write_header failed" << std::endl;
        error_message = "Failed to write the MP4 header for the temporary clip: " + path;
        ok = false;
        cleanup();
        return false;
    }

    uint64_t bytes_out = 0;
    const auto write_video = [&](const EncodedPacket& ep) {
        const auto bytes = ep.byte_size();
        if (!bytes) return true;
        if (bytes > static_cast<size_t>(std::numeric_limits<int>::max())) {
            error_message = "A video packet is too large for FFmpeg's packet API.";
            ok = false;
            cleanup();
            return false;
        }
        AVPacket* pkt = av_packet_alloc();
        if (!pkt) {
            error_message = "Out of memory while preparing video packets for the temporary clip.";
            ok = false;
            cleanup();
            return false;
        }
        int64_t rebased_pts = 0;
        int64_t rebased_dts = 0;
        if (!CheckedSignedSubtract(ep.pts, presentation_start_pts, rebased_pts)
            || !CheckedSignedSubtract(ep.dts, presentation_start_pts, rebased_dts)) {
            av_packet_free(&pkt);
            error_message = "A video packet timestamp overflowed the temporary clip range.";
            ok = false;
            cleanup();
            return false;
        }
        if (av_new_packet(pkt, static_cast<int>(bytes)) < 0) {
            av_packet_free(&pkt);
            error_message = "Out of memory while reading video packets for the temporary clip.";
            ok = false;
            cleanup();
            return false;
        }
        if (!ep.ReadInto(pkt->data)) {
            av_packet_free(&pkt);
            error_message = "Could not read video data from replay storage.";
            ok = false;
            cleanup();
            return false;
        }
        pkt->pts = rebased_pts;
        pkt->dts = rebased_dts;
        pkt->duration = 1;
        pkt->stream_index = vid_stream->index;
        if (ep.is_keyframe) pkt->flags |= AV_PKT_FLAG_KEY;

        av_packet_rescale_ts(pkt,
            { 1, static_cast<int>(fps) },
            vid_stream->time_base);

        const int ret = av_write_frame(fmt_ctx, pkt);
        av_packet_free(&pkt);

        if (ret < 0) {
            char errbuf[128];
            av_strerror(ret, errbuf, sizeof(errbuf));
            std::cerr << "[SaveClip] av_write_frame failed: "
                      << errbuf << std::endl;
            error_message = "Failed while writing video packets to the temporary clip: "
                + std::string(errbuf);
            ok = false;
            cleanup();
            return false;
        }
        bytes_out += bytes;
        set_shm_bytes(shm, bytes_out);
        return true;
    };

    // Feed the muxer in DTS order so it never queues an entire track while
    // waiting for the other stream to start. Each callback reads one packet.
    size_t video_index = 0;
    const auto write_audio = [&](ReplayAacTrack& track) {
        auto* aac_pkt = track.packet;
        auto* aud_stream = track.stream;
        while (video_index < video_packets.size()) {
            int64_t video_dts = 0;
            if (CheckedSignedSubtract(video_packets[video_index].dts, presentation_start_pts, video_dts)
                && av_compare_ts(video_dts, AVRational{1, static_cast<int>(fps)},
                                 aac_pkt->dts, AVRational{1, audio_sample_rate}) > 0) break;
            if (!write_video(video_packets[video_index++])) return false;
        }
        aac_pkt->stream_index = aud_stream->index;
        av_packet_rescale_ts(aac_pkt, {1, audio_sample_rate}, aud_stream->time_base);
        const int ret = av_write_frame(fmt_ctx, aac_pkt);
        av_packet_unref(aac_pkt);
        if (ret >= 0) return true;
        char errbuf[128];
        av_strerror(ret, errbuf, sizeof(errbuf));
        error_message = "Failed while writing audio packets to the temporary clip: "
            + std::string(errbuf);
        ok = false;
        cleanup();
        return false;
    };

    if (!tracks.empty()) {
        // Advance tracks together. av_write_frame writes each AAC packet
        // directly instead of buffering a complete second stream in memory.
        bool flushing;
        do {
            flushing = tracks.front()->offset == tracks.front()->frames;
            for (auto* track : tracks) {
                if (!track->SendBlock()) {
                    error_message = "Failed to read or encode replay audio.";
                    cleanup();
                    return false;
                }
                int result;
                while ((result = avcodec_receive_packet(track->codec, track->packet)) >= 0)
                    if (!write_audio(*track)) return false;
                if (result != AVERROR(EAGAIN) && result != AVERROR_EOF) {
                    error_message = "Failed to drain replay audio.";
                    cleanup();
                    return false;
                }
            }
        } while (!flushing);
    }

    while (video_index < video_packets.size()) {
        if (!write_video(video_packets[video_index++])) return false;
    }

    if (ok) {
        const int trailer_ret = av_write_trailer(fmt_ctx);
        if (trailer_ret < 0) {
            char errbuf[128];
            av_strerror(trailer_ret, errbuf, sizeof(errbuf));
            error_message = "Failed to finalize the temporary MP4 container: "
                + std::string(errbuf);
            ok = false;
        }
    }

    if (ok && !highlights.empty()) {
        std::vector<uint8_t> highlight_box;
        if (!BuildHighlightUuidBox(highlights, highlight_box)
            || highlight_box.size() > static_cast<size_t>(std::numeric_limits<int>::max())) {
            error_message = "Failed to append highlight metadata to the temporary MP4";
            ok = false;
        } else {
            avio_write(fmt_ctx->pb, highlight_box.data(),
                static_cast<int>(highlight_box.size()));
            avio_flush(fmt_ctx->pb);
            if (fmt_ctx->pb->error < 0) {
                error_message = "Failed to flush highlight metadata to the temporary MP4";
                ok = false;
            }
        }
    }

    cleanup();
    return ok;
}

bool save_clip_to_file(
    const std::string&               path,
    const std::vector<EncodedPacket>& video_packets,
    int64_t                          presentation_start_pts,
    const std::vector<float>&        audio_pcm,
    int                              audio_sample_rate,
    int                              audio_channels,
    const std::vector<uint8_t>&      extradata,
    uint32_t                         fps,
    uint32_t                         width,
    uint32_t                         height,
    AVCodecID                        video_codec_id,
    SharedMemoryLayout*              shm,
    std::string*                     error_message,
    bool                             separate_audio,
    uint32_t                         bitrate_kbps,
    const std::vector<HighlightMarker>& highlights,
    ReplayAudioSnapshot*             audio_snapshot,
    const CaptureTimeline&           capture_timeline,
    ReplayAudioSnapshot*             microphone_snapshot,
    std::vector<LabeledReplayAudio>* device_snapshots
) {
    const auto result = transactional_save::Run(
        path,
        [&](const std::filesystem::path& temporary_path, std::string& writer_error) {
            return write_clip_to_temporary_file(
                temporary_path.string(),
                video_packets,
                presentation_start_pts,
                audio_pcm,
                audio_sample_rate,
                audio_channels,
                extradata,
                fps,
                width,
                height,
                video_codec_id,
                shm,
                writer_error,
                separate_audio,
                bitrate_kbps,
                highlights,
                audio_snapshot,
                capture_timeline, microphone_snapshot, device_snapshots);
        });

    if (result.cleanup_error) {
        std::cerr << "[SaveClip] Secondary cleanup failure for "
                  << result.temporary_path << ": "
                  << result.cleanup_error.message() << std::endl;
    }
    if (!result.success) {
        if (error_message)
            *error_message = transactional_save::DescribeFailure(result);
        return false;
    }

    std::cout << "[SaveClip] Committed: " << path << std::endl;
    return true;
}

} // namespace fthr
