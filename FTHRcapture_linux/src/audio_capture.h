#pragma once
#include <string>
#include <condition_variable>
#include <cstring>
#include <functional>
#include <vector>
#include <deque>
#include <mutex>
#include <thread>
#include <atomic>
#include <cstdint>
#include <pulse/simple.h>
#include <pulse/pulseaudio.h>
#include "replay_storage.h"

namespace fthr {

struct ReplayAudioSnapshot {
    struct Slice {
        std::shared_ptr<ReplayStoragePayload> payload;
        size_t offset_bytes;
        size_t size_bytes;
    };
    ReplayMemoryReservation memory;
    std::vector<Slice> slices;
    size_t frames = 0;
    size_t cursor = 0;
    size_t consumed = 0;

    bool ReadFrames(float* output, size_t frames_to_read);
};

// PulseAudio simple API audio loopback capture.
// Records float32 stereo 48kHz from a monitor source (system audio loopback).
// Keeps up to max_seconds of audio in a ring deque, thread-safe.
class AudioCapture {
public:
    static constexpr int kSampleRate  = 48000;
    static constexpr int kChannels    = 2;

    AudioCapture() = default;
    ~AudioCapture() { Stop(); }

    // An empty sink name selects the default playback monitor.
    using MonitorCallback = std::function<void(const float*, uint32_t, int64_t)>;
    bool Start(const std::string& sink_name, std::shared_ptr<ReplayStorage> storage,
               uint32_t retention_seconds, MonitorCallback on_chunk = {},
               bool microphone = false, uint32_t gain_percent = 100, bool mono = false, uint32_t sink_input = PA_INVALID_INDEX);
    void Stop();
    // A mixed program group owns replay history without opening a second device.
    void ConfigureHistory(std::shared_ptr<ReplayStorage> storage, uint32_t seconds);
    bool StoreChunk(const float* samples, uint32_t frames, int64_t start_ns);
    void ExpireBefore(int64_t cutoff_ns);

    bool HasStream() const { return stream_open_.load(); }
    bool IsRunning() const { return running_.load(); }

    // Returns interleaved float32 samples covering the last duration_ms
    // milliseconds ending at end_time_ns (CLOCK_MONOTONIC). If end_time_ns
    // is 0, uses the most recent captured sample as the endpoint.
    ReplayAudioSnapshot TakeSnapshot(int64_t end_time_ns, uint32_t duration_ms) const;

private:
    pa_simple* OpenStream(const std::string& source_name) const;
    void WatchDefaultOutput();
    std::mutex source_mutex_;
    std::condition_variable watcher_cv_;
    std::thread watcher_;
    std::string source_name_;
    std::string pending_source_;
    std::atomic<bool> stream_open_{false};
    bool ReadSelected(float* output, size_t bytes);
    pa_mainloop* selected_loop_ = nullptr;
    pa_context* selected_context_ = nullptr;
    pa_stream* selected_stream_ = nullptr;
    const uint8_t* selected_data_ = nullptr;
    size_t selected_bytes_ = 0;
    void CaptureLoop();
    MonitorCallback on_chunk_;
    bool microphone_ = false;
    float gain_ = 1.0f;
    bool mono_ = false;

    struct TimedChunk {
        std::shared_ptr<ReplayStoragePayload> payload;
        int64_t            start_ns; // CLOCK_MONOTONIC when first sample was captured
    };

    mutable std::mutex        mutex_;
    std::deque<TimedChunk>    chunks_;
    std::shared_ptr<ReplayStorage> storage_;
    size_t max_chunks_ = 0;
    std::thread               thread_;
    std::atomic<bool>         running_{false};
    pa_simple*                stream_{nullptr};
};

inline bool ReplayAudioSnapshot::ReadFrames(float* output, size_t frames_to_read) {
    auto* destination = reinterpret_cast<uint8_t*>(output);
    size_t remaining = frames_to_read * AudioCapture::kChannels * sizeof(float);
    while (remaining && cursor < slices.size()) {
        const auto& slice = slices[cursor];
        const size_t bytes = std::min(remaining, slice.size_bytes - consumed);
        if (!slice.payload) std::memset(destination, 0, bytes);
        else if (!slice.payload->ReadSlice(slice.offset_bytes + consumed, destination, bytes))
            return false;
        remaining -= bytes;
        destination += bytes;
        consumed += bytes;
        if (consumed == slice.size_bytes) {
            ++cursor;
            consumed = 0;
        }
    }
    return remaining == 0;
}

} // namespace fthr
