#pragma once
#include <vector>
#include <deque>
#include <mutex>
#include <cstdint>
#include <cstddef>
#include <atomic>
#include <chrono>
#include <condition_variable>

#include "capture_highlights.h"
#include "capture_timeline.h"
#include "replay_storage.h"

namespace fthr {

struct EncodedPacket {
    std::vector<uint8_t> data;
    int64_t  pts;            // presentation timestamp (time_base units)
    int64_t  dts;
    bool     is_keyframe;
    int64_t  wall_time_ns;  // CLOCK_MONOTONIC nanoseconds when captured
    uint64_t generation = 0;
    uint64_t sequence = 0;
    std::shared_ptr<ReplayStoragePayload> storage;
    size_t byte_size() const { return storage ? storage->size() : data.size(); }
    bool ReadInto(uint8_t* output) const {
        if (storage) return storage->ReadInto(output, storage->size());
        std::memcpy(output, data.data(), data.size());
        return true;
    }
};

struct EncodedRingSnapshot {
    ReplayMemoryReservation memory;
    std::vector<EncodedPacket> packets;
    std::vector<HighlightMarker> highlights;
    CaptureTimeline capture_timeline;
    int64_t presentation_start_pts = 0;
    int64_t presentation_start_ns = 0;
    int64_t presentation_end_ns = 0;
    int64_t media_end_ns = 0;
    bool full_history = false;
};

// Lock-based encoded ring buffer. Packets are pushed from the encode thread
// and snapshots taken from the save-clip thread.
class EncodedRingBuffer {
public:
    explicit EncodedRingBuffer(size_t max_duration_ms, uint32_t fps,
                               std::shared_ptr<ReplayStorage> storage = nullptr)
        : max_duration_ms_(max_duration_ms), fps_(fps), storage_(std::move(storage)) {}

    void Push(EncodedPacket pkt);
    bool MarkHighlight(const std::string& marker_id,
        int64_t out_point_ns = 0, CapturedHighlightMark* captured = nullptr);

    // Returns all packets that fall within the last duration_ms milliseconds.
    // Starts from the nearest keyframe before the window.
    EncodedRingSnapshot TakeSnapshot(
        uint32_t duration_ms, int64_t target_end_ns,
        bool anchor_to_wall_clock = false) const;
    bool WaitUntilPublished(
        int64_t target_end_ns, std::chrono::milliseconds timeout) const;

    size_t PacketCount() const;
    void Clear();
    uint64_t GetGeneration() const;

private:
    mutable std::mutex        mutex_;
    std::deque<EncodedPacket> packets_;
    size_t                    max_duration_ms_;
    uint32_t                  fps_;
    std::shared_ptr<ReplayStorage> storage_;
    std::atomic<int64_t>      latest_wall_time_ns_{0};
    uint64_t                  generation_ = 0;
    std::string capture_generation_id_ = NewCaptureGenerationId();
    uint64_t                  next_sequence_ = 0;
    std::vector<CapturedHighlightMark> highlight_marks_;
    mutable std::condition_variable publication_cv_;
};

} // namespace fthr
