#include "ring_buffer.h"

#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <string>

namespace {

fthr::EncodedPacket Packet(
    int64_t pts,
    int64_t wall_time_ns,
    bool keyframe,
    uint64_t generation = 0) {
    return {{0x01}, pts, pts, keyframe, wall_time_ns, generation};
}

void TestFullTimestampWindowUsesPriorKeyframe() {
    constexpr int64_t second = 1'000'000'000LL;
    constexpr int fps = 60;
    fthr::EncodedRingBuffer ring(40'000, fps);

    for (int64_t frame = 0; frame <= 60 * fps; ++frame) {
        ring.Push(Packet(
            frame,
            frame * second / fps,
            frame % (fps * 2) == 0));
    }

    const auto snapshot = ring.TakeSnapshot(30'000, 60 * second);
    assert(snapshot.full_history);
    assert(!snapshot.packets.empty());
    assert(snapshot.packets.front().is_keyframe);
    assert(snapshot.packets.front().wall_time_ns <= 30 * second);
    assert(snapshot.presentation_start_pts == 30 * fps + 1);
    assert(snapshot.packets.back().pts - snapshot.presentation_start_pts + 1
           == 30 * fps);

    const auto anchored = ring.TakeSnapshot(30'000, 59 * second, true);
    assert(anchored.full_history);
    assert(anchored.packets.front().is_keyframe);
    assert(anchored.packets.front().wall_time_ns < 29 * second);
    assert(anchored.presentation_start_pts == 29 * fps);
    assert(anchored.presentation_start_ns == 29 * second);
    assert(anchored.packets.back().wall_time_ns == 59 * second);
}

void TestVariableTimingAndDelayedPublication() {
    constexpr int64_t second = 1'000'000'000LL;
    constexpr int fps = 60;
    fthr::EncodedRingBuffer ring(70'000, fps);
    int64_t wall = 0;
    int64_t pts = 0;
    for (int frame = 0; frame < 3000; ++frame) {
        wall += frame % 13 == 0 ? second / 30 : second / 60;
        pts = wall * fps / second;
        ring.Push(Packet(pts, wall, frame % (fps * 2) == 0));
    }

    const int64_t target = wall - second;
    const auto snapshot = ring.TakeSnapshot(30'000, target);
    assert(snapshot.full_history);
    assert(snapshot.packets.back().wall_time_ns <= target);
    assert(snapshot.presentation_end_ns == snapshot.packets.back().wall_time_ns
           + second / fps);
    assert(snapshot.packets.back().pts - snapshot.presentation_start_pts + 1
           == 30 * fps);
}

void TestRecoveryClearsOldGeneration() {
    constexpr int64_t second = 1'000'000'000LL;
    constexpr int fps = 30;
    fthr::EncodedRingBuffer ring(40'000, fps);
    for (int frame = 0; frame <= 30 * fps; ++frame)
        ring.Push(Packet(frame, frame * second / fps, frame % 60 == 0));

    ring.Clear();
    const uint64_t generation = ring.GetGeneration();
    // A bound generation rejects the legacy zero token rather than treating
    // it as a wildcard; delayed pre-recovery output cannot enter the ring.
    ring.Push(Packet(0, 100 * second, true, 0));
    assert(ring.PacketCount() == 0);
    for (int frame = 0; frame <= 5 * fps; ++frame) {
        ring.Push(Packet(
            frame,
            100 * second + frame * second / fps,
            frame % 60 == 0,
            generation));
    }

    const auto snapshot = ring.TakeSnapshot(30'000, 105 * second);
    assert(!snapshot.full_history);
    assert(snapshot.packets.front().wall_time_ns >= 100 * second);
    assert(snapshot.presentation_start_pts == snapshot.packets.front().pts);
}

void TestMarkerPositionAndGenerationFence() {
    constexpr int64_t second = 1'000'000'000LL;
    constexpr int fps = 30;
    const std::string marker_id = "00000000-0000-4000-8000-000000000001";
    fthr::EncodedRingBuffer ring(40'000, fps);
    for (int frame = 0; frame <= 90; ++frame)
        ring.Push(Packet(frame, frame * second / fps, frame % 30 == 0));
    fthr::CapturedHighlightMark captured;
    assert(ring.MarkHighlight(marker_id, 2 * second, &captured));
    const auto snapshot = ring.TakeSnapshot(10'000, 3 * second);
    assert(snapshot.highlights.size() == 1);
    assert(snapshot.highlights.front().marker_id == marker_id);
    assert(snapshot.highlights.front().position_100ns == 20'000'000);

    ring.Clear();
    const uint64_t generation = ring.GetGeneration();
    ring.Push(Packet(0, 4 * second, true, 0));
    assert(ring.PacketCount() == 0);
    ring.Push(Packet(0, 4 * second, true, generation));
    assert(ring.PacketCount() == 1);
}

void TestRetainedMarkerWindowPrunesAndRejectsInvalidIds() {
    constexpr int fps = 10;
    constexpr int64_t step_ns = 100'000'000LL;
    fthr::EncodedRingBuffer ring(250, fps);
    auto marker_id = [](uint32_t index) {
        char value[64]{};
        std::snprintf(
            value, sizeof(value), "00000000-0000-4000-8000-%012x", index);
        return std::string(value);
    };
    for (uint32_t frame = 0; frame < 4096; ++frame) {
        ring.Push(Packet(frame, (frame + 1) * step_ns, true));
        assert(ring.MarkHighlight(marker_id(frame), (frame + 1) * step_ns));
    }
    ring.Push(Packet(4096, 4097 * step_ns, true));
    assert(ring.MarkHighlight(marker_id(4096), 4097 * step_ns));
    assert(!ring.MarkHighlight("not-a-uuid", 4097 * step_ns));
}

void TestExclusiveEndOverflowRefusesSnapshot() {
    constexpr int fps = 30;
    constexpr int64_t nominal_tick_ns = 1'000'000'000LL / fps;
    constexpr int64_t max_wall = std::numeric_limits<int64_t>::max();

    fthr::EncodedRingBuffer overflowing(5'000, fps);
    overflowing.Push(Packet(
        0, max_wall - nominal_tick_ns + 1, true));
    const auto rejected = overflowing.TakeSnapshot(
        1'000, max_wall - nominal_tick_ns + 1);
    assert(rejected.packets.empty());

    fthr::EncodedRingBuffer adjacent(5'000, fps);
    adjacent.Push(Packet(0, max_wall - nominal_tick_ns, true));
    const auto accepted = adjacent.TakeSnapshot(
        1'000, max_wall - nominal_tick_ns);
    assert(accepted.packets.size() == 1);
    assert(accepted.presentation_end_ns == max_wall);
}

} // namespace

int main() {
    {
        fthr::EncodedRingBuffer ring(10'000, 30);
        for (int64_t frame = 0; frame <= 90; ++frame)
            ring.Push(Packet(frame, 1'000'000'000LL + frame * 1'000'000'000LL / 30, frame % 30 == 0));
        const auto first = ring.TakeSnapshot(1'000, 3'000'000'000LL);
        const auto second = ring.TakeSnapshot(1'000, 3'500'000'000LL);
        assert(fthr::IsValidCaptureTimeline(first.capture_timeline));
        assert(first.capture_timeline.generation_id == second.capture_timeline.generation_id);
        assert(first.capture_timeline.start_tick == 31 && first.capture_timeline.end_tick == 61);
        assert(second.capture_timeline.start_tick == 46 && second.capture_timeline.end_tick == 76);
        const auto old_metadata = fthr::SerializeCaptureTimeline(first.capture_timeline);
        ring.Clear();
        ring.Push(Packet(100, 5'000'000'000LL, true, ring.GetGeneration()));
        const auto recovered = ring.TakeSnapshot(1'000, 5'000'000'000LL);
        assert(fthr::IsValidCaptureTimeline(recovered.capture_timeline));
        assert(recovered.capture_timeline.generation_id != first.capture_timeline.generation_id);
        assert(fthr::SerializeCaptureTimeline(first.capture_timeline) == old_metadata);
        assert(recovered.capture_timeline.time_base_num == 1 && recovered.capture_timeline.time_base_den == 30);
    }
    TestFullTimestampWindowUsesPriorKeyframe();
    TestVariableTimingAndDelayedPublication();
    TestRecoveryClearsOldGeneration();
    TestMarkerPositionAndGenerationFence();
    TestRetainedMarkerWindowPrunesAndRejectsInvalidIds();
    TestExclusiveEndOverflowRefusesSnapshot();
    return 0;
}
