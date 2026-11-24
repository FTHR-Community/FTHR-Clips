#pragma once
#include "ring_buffer.h"
#include "audio_capture.h"
#include "shared_memory.h"
#include <string>
#include <vector>
#include <cstdint>

extern "C" {
#include <libavcodec/avcodec.h>
}

namespace fthr {

struct LabeledReplayAudio {
    std::string label;
    ReplayAudioSnapshot snapshot;
};

// Write a clip file to path.
// video_packets: snapshot from EncodedRingBuffer (H.264 annexb/global-header)
// audio_pcm:     interleaved float32 samples at audio_sample_rate/audio_channels
// extradata:     SPS/PPS from avcodec_parameters (AV_CODEC_FLAG_GLOBAL_HEADER)
// shm:           optional, updated with bytes_written progress (may be nullptr)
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
    bool                             separate_audio = false,
    uint32_t                         bitrate_kbps = 16000,
    const std::vector<HighlightMarker>& highlights = {},
    ReplayAudioSnapshot*             audio_snapshot = nullptr,
    const CaptureTimeline&           capture_timeline = {},
    ReplayAudioSnapshot*             microphone_snapshot = nullptr,
    std::vector<LabeledReplayAudio>* device_snapshots = nullptr
);

} // namespace fthr
