#include "ring_buffer.h"

#include "replay_interval.h"

#include <algorithm>
#include <iostream>
#include <limits>

namespace {

bool CheckedPtsToNanoseconds(
    int64_t pts_delta, uint32_t fps, int64_t& out) noexcept {
    if (pts_delta < 0 || fps == 0) return false;
    const uint64_t delta = static_cast<uint64_t>(pts_delta);
    constexpr uint64_t scale = 1'000'000'000ULL;
    const uint64_t denominator = fps;
    const uint64_t whole = delta / denominator;
    const uint64_t remainder = delta % denominator;
    if (whole > static_cast<uint64_t>(std::numeric_limits<int64_t>::max()) / scale)
        return false;
    const uint64_t whole_part = whole * scale;
    const uint64_t fractional = (remainder * scale) / denominator;
    if (whole_part > static_cast<uint64_t>(std::numeric_limits<int64_t>::max())
            - fractional) return false;
    out = static_cast<int64_t>(whole_part + fractional);
    return true;
}

bool CheckedDurationNanoseconds(uint32_t duration_ms, int64_t& out) noexcept {
    const uint64_t value = static_cast<uint64_t>(duration_ms) * 1'000'000ULL;
    if (value > static_cast<uint64_t>(std::numeric_limits<int64_t>::max()))
        return false;
    out = static_cast<int64_t>(value);
    return true;
}

} // namespace

namespace fthr {

void EncodedRingBuffer::Push(EncodedPacket packet) {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (packet.wall_time_ns < 0
            || (generation_ == 0 ? packet.generation != 0
                                 : packet.generation != generation_))
            return;
        if (!packets_.empty() && packet.wall_time_ns < packets_.back().wall_time_ns)
            return;
        while (!packets_.empty()) {
            int64_t span_ns = 0;
            if (!CheckedSignedSubtract(
                    packet.wall_time_ns,
                    packets_.front().wall_time_ns, span_ns)) return;
            const int64_t span_ms = span_ns / 1'000'000;
            if (span_ms <= static_cast<int64_t>(max_duration_ms_)) break;
            packets_.pop_front();
        }
        if (storage_) {
            packet.storage = storage_->Push(packet.data.data(), packet.data.size());
            if (!packet.storage) return;
            std::vector<uint8_t>().swap(packet.data);
        }
        packet.sequence = next_sequence_++;
        packets_.push_back(std::move(packet));
        const uint64_t oldest = packets_.front().sequence;
        highlight_marks_.erase(std::remove_if(
            highlight_marks_.begin(), highlight_marks_.end(),
            [oldest, this](const CapturedHighlightMark& mark) {
                return mark.generation != generation_
                    || mark.absolute_position < oldest;
            }), highlight_marks_.end());
        latest_wall_time_ns_.store(
            packets_.back().wall_time_ns, std::memory_order_release);
    }
    publication_cv_.notify_all();
}

EncodedRingSnapshot EncodedRingBuffer::TakeSnapshot(
    uint32_t duration_ms, int64_t target_end_ns, bool anchor_to_wall_clock) const {
    std::lock_guard<std::mutex> lock(mutex_);
    if (packets_.empty() || duration_ms == 0 || fps_ == 0) return {};
    if (target_end_ns <= 0) target_end_ns = packets_.back().wall_time_ns;
    int64_t duration_ns = 0;
    if (!CheckedDurationNanoseconds(duration_ms, duration_ns)) return {};
    int64_t requested_start_ns = 0;
    if (!CheckedSignedSubtract(target_end_ns, duration_ns, requested_start_ns))
        return {};

    const auto budget = storage_ ? storage_->memory_budget() : nullptr;
    ReplayMemoryReservation scratch(budget, ReplayMemoryUse::Save);
    if (!scratch.Grow(packets_.size() * sizeof(replay_interval::Sample)))
        throw std::bad_alloc();
    std::vector<replay_interval::Sample> samples;
    samples.reserve(packets_.size());
    for (const auto& packet : packets_)
        samples.push_back({packet.wall_time_ns, packet.is_keyframe});
    const auto selection = replay_interval::Select(
        samples,
        target_end_ns,
        duration_ns);
    if (!selection.valid) return {};

    EncodedRingSnapshot snapshot;
    snapshot.memory = ReplayMemoryReservation(budget, ReplayMemoryUse::Save);
    if (!snapshot.memory.Grow((selection.end - selection.decode_start + 1) * sizeof(EncodedPacket)))
        throw std::bad_alloc();
    snapshot.packets.assign(
        packets_.begin() + static_cast<ptrdiff_t>(selection.decode_start),
        packets_.begin() + static_cast<ptrdiff_t>(selection.end + 1));
    snapshot.full_history = selection.full_history;
    const uint64_t duration_ticks_u =
        static_cast<uint64_t>(duration_ms) * static_cast<uint64_t>(fps_)
            / 1000ULL;
    if (duration_ticks_u == 0
        || duration_ticks_u > static_cast<uint64_t>(std::numeric_limits<int64_t>::max()))
        return {};
    const int64_t duration_ticks = static_cast<int64_t>(duration_ticks_u);
    if (anchor_to_wall_clock && snapshot.full_history) {
        snapshot.presentation_start_pts = packets_[selection.presentation_start].pts;
    } else if (snapshot.full_history) {
        if (snapshot.packets.back().pts == std::numeric_limits<int64_t>::max()
            || !CheckedSignedSubtract(
                snapshot.packets.back().pts + 1,
                duration_ticks,
                snapshot.presentation_start_pts)) return {};
    } else {
        snapshot.presentation_start_pts = snapshot.packets.front().pts;
    }
    const int64_t nominal_tick_ns = std::max<int64_t>(1, static_cast<int64_t>(
        1'000'000'000ULL / static_cast<uint64_t>(fps_)));
    const int64_t last_wall = snapshot.packets.back().wall_time_ns;
    if (last_wall > std::numeric_limits<int64_t>::max() - nominal_tick_ns)
        return {};
    snapshot.presentation_end_ns = last_wall + nominal_tick_ns;
    snapshot.media_end_ns = snapshot.presentation_end_ns;
    snapshot.presentation_start_ns = snapshot.packets.front().wall_time_ns;
    if (snapshot.full_history) {
        bool mapped = false;
        for (const auto& packet : snapshot.packets) {
            if (packet.pts < snapshot.presentation_start_pts) continue;
            int64_t pts_delta = 0;
            int64_t offset_ns = 0;
            if (CheckedNonNegativeDelta(
                    packet.pts, snapshot.presentation_start_pts, pts_delta)
                && CheckedPtsToNanoseconds(pts_delta, fps_, offset_ns)
                && CheckedSignedSubtract(
                    packet.wall_time_ns, offset_ns,
                    snapshot.presentation_start_ns)) {
                mapped = true;
            }
            break;
        }
        if (!mapped) return {};
    }
    const uint64_t first_sequence = snapshot.packets.front().sequence;
    const uint64_t last_sequence = snapshot.packets.back().sequence;
    const uint64_t snapshot_generation = snapshot.packets.back().generation;
    for (const auto& mark : highlight_marks_) {
        if (mark.generation != snapshot_generation
            || mark.pts < snapshot.presentation_start_pts
            || mark.pts > snapshot.packets.back().pts
            || mark.absolute_position < first_sequence
            || mark.absolute_position > last_sequence) continue;
        int64_t position_100ns = 0;
        int64_t pts_delta = 0;
        if (CheckedNonNegativeDelta(
                mark.pts, snapshot.presentation_start_pts, pts_delta)
            && CheckedPtsTo100ns(
                pts_delta, 1, fps_,
                position_100ns)) {
            snapshot.highlights.push_back({mark.marker_id, position_100ns, {}});
        }
    }
    if (fps_ <= static_cast<uint32_t>(std::numeric_limits<int32_t>::max())) {
        snapshot.capture_timeline = MakeCaptureTimeline(capture_generation_id_,
            snapshot.presentation_start_pts, snapshot.packets.back().pts,
            1, static_cast<int32_t>(fps_));
    }
    return snapshot;
}

bool EncodedRingBuffer::MarkHighlight(
    const std::string& marker_id, int64_t out_point_ns,
    CapturedHighlightMark* captured) {
    if (!IsCanonicalHighlightUuid(marker_id)) return false;
    std::lock_guard<std::mutex> lock(mutex_);
    if (packets_.empty()) return false;
    highlight_marks_.erase(std::remove_if(
        highlight_marks_.begin(), highlight_marks_.end(), [this](const auto& mark) {
            return mark.generation != generation_
                || mark.absolute_position < packets_.front().sequence;
        }), highlight_marks_.end());
    const int64_t requested = out_point_ns > 0
        ? out_point_ns : packets_.back().wall_time_ns;
    for (auto it = packets_.rbegin(); it != packets_.rend(); ++it) {
        if (it->generation != generation_ || it->wall_time_ns > requested) continue;
        CapturedHighlightMark mark;
        mark.marker_id = marker_id;
        mark.pts = it->pts;
        mark.wall_time = it->wall_time_ns;
        mark.absolute_position = it->sequence;
        mark.generation = generation_;
        for (auto& existing : highlight_marks_) {
            if (existing.marker_id == marker_id) {
                existing = mark;
                if (captured) *captured = existing;
                return true;
            }
        }
        if (highlight_marks_.size() >= kMaxHighlightMarkers) {
            std::cerr << "[EncodedRingBuffer] Highlight marker limit reached"
                      << std::endl;
            return false;
        }
        highlight_marks_.push_back(mark);
        if (captured) *captured = mark;
        return true;
    }
    return false;
}

bool EncodedRingBuffer::WaitUntilPublished(
    int64_t target_end_ns, std::chrono::milliseconds timeout) const {
    if (target_end_ns <= 0) return true;
    std::unique_lock<std::mutex> lock(mutex_);
    return publication_cv_.wait_for(lock, timeout, [this, target_end_ns] {
        return latest_wall_time_ns_.load(std::memory_order_acquire)
            >= target_end_ns;
    });
}

size_t EncodedRingBuffer::PacketCount() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return packets_.size();
}

void EncodedRingBuffer::Clear() {
    std::lock_guard<std::mutex> lock(mutex_);
    capture_generation_id_ = NewCaptureGenerationId();
    generation_ = generation_ == std::numeric_limits<uint64_t>::max()
        ? 1 : generation_ + 1;
    next_sequence_ = 0;
    packets_.clear();
    highlight_marks_.clear();
    latest_wall_time_ns_.store(0, std::memory_order_release);
}

uint64_t EncodedRingBuffer::GetGeneration() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return generation_;
}

} // namespace fthr
