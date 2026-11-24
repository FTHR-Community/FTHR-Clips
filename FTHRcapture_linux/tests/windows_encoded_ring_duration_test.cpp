#include "encoded_ring_buffer.h"

#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <string>

namespace {

void PushRegressionSequence(fthr::EncodedRingBuffer& ring) {
    constexpr uint8_t byte = 0x01;
    constexpr int64_t fps = 30;
    for (int64_t frame = 0; frame < 361; ++frame) {
        ring.Push(
            &byte,
            1,
            frame * 7 / 6,
            frame % (fps * 4) == 0,
            frame * 7);
    }
}

void TestExactAudit042Regression() {
    constexpr uint32_t fps = 30;
    constexpr int64_t qpc_frequency = 180;
    fthr::EncodedRingBuffer ring(1000, fps, qpc_frequency);
    fthr::EncodedVideoConfig config;
    config.width = 1920;
    config.height = 1080;
    config.frame_rate = {30, 1};
    config.time_base = {1, 30};
    assert(ring.SetVideoConfig(config));
    PushRegressionSequence(ring);

    // Frame 330 begins at QPC 2310. The save boundary is its nominal end.
    constexpr int64_t save_qpc = 2316;
    assert(ring.WaitUntilPublished(save_qpc, std::chrono::milliseconds(1)));
    const auto snapshot = ring.TakeSnapshotByTime(5, save_qpc);

    assert(snapshot.full_history);
    assert(snapshot.packets.size() == 211);
    assert(snapshot.packets.front().is_keyframe);
    assert(snapshot.packets.front().pts == 140);
    assert(snapshot.packets.back().pts == 385);
    assert(snapshot.presentation_start_pts == 236);
    assert(static_cast<double>(
        snapshot.packets.back().pts - snapshot.presentation_start_pts + 1) / fps
        == 5.0);
    assert(snapshot.packets.front().pts < snapshot.presentation_start_pts);
    assert(snapshot.media_end_qpc_s <= snapshot.presentation_end_qpc_s);

    const auto anchored = ring.TakeSnapshotByTime(5, 2320, nullptr, true);
    // A request submitted later still selects QPC [1420, 2320]. Decoder
    // pre-roll stays hidden and the first presented frame follows QPC 1420.
    assert(anchored.full_history);
    assert(anchored.packets.front().pts == 140);
    assert(anchored.presentation_start_pts == 236);
    assert(anchored.presentation_start_qpc_s >= 1420.0 / qpc_frequency);
    assert(anchored.packets.back().wall_qpc == 2317);
}

void TestInsufficientHistoryAndRecoveryReset() {
    constexpr uint32_t fps = 60;
    constexpr int64_t qpc_frequency = 6000;
    constexpr uint8_t byte = 0x01;
    fthr::EncodedRingBuffer ring(1000, fps, qpc_frequency);

    for (int64_t frame = 0; frame <= 5 * fps; ++frame) {
        ring.Push(&byte, 1, frame, frame % (fps * 2) == 0, frame * 100);
    }
    auto partial = ring.TakeSnapshotByTime(30, 5 * qpc_frequency);
    assert(!partial.full_history);
    assert(!partial.packets.empty());
    assert(partial.presentation_start_pts == partial.packets.front().pts);

    ring.Clear();
    assert(ring.GetCount() == 0);
    for (int64_t frame = 0; frame <= fps; ++frame) {
        ring.Push(&byte, 1, frame, frame == 0, 100 * qpc_frequency + frame * 100);
    }
    const auto recovered = ring.TakeSnapshotByTime(30, 101 * qpc_frequency);
    assert(!recovered.full_history);
    assert(recovered.packets.front().wall_qpc >= 100 * qpc_frequency);
}

void TestPublishedGenerationAndMarkerPosition() {
    constexpr uint32_t fps = 30;
    constexpr int64_t qpc_frequency = 300;
    constexpr uint8_t byte = 0x01;
    const std::string marker_id = "00000000-0000-4000-8000-000000000001";
    fthr::EncodedRingBuffer ring(32, fps, qpc_frequency);
    fthr::EncodedVideoConfig config;
    config.width = 1920;
    config.height = 1080;
    config.frame_rate = {30, 1};
    config.time_base = {1, 30};
    assert(ring.SetVideoConfig(config));
    fthr::PublishedVideoPoint published;
    assert(ring.Push(&byte, 1, 0, true, 100, &published));
    assert(published.pts == 0 && published.generation == ring.GetGeneration());
    assert(ring.Push(&byte, 1, 30, true, 400));
    fthr::CapturedHighlightMark captured;
    assert(ring.MarkHighlight(marker_id, 400, &captured));
    const auto snapshot = ring.TakeSnapshotByTime(5, 400);
    assert(snapshot.highlights.size() == 1);
    assert(snapshot.highlights.front().position_100ns == 10'000'000);

    ring.Clear();
    assert(ring.GetCount() == 0);
    assert(ring.Push(&byte, 1, 1, true, 500));
    assert(ring.TakeSnapshotByTime(1, 500).highlights.empty());
}

void TestRetainedMarkerWindowPrunesAndRejectsInvalidIds() {
    constexpr uint32_t fps = 30;
    constexpr int64_t qpc_frequency = 300;
    constexpr uint8_t byte = 0x01;
    fthr::EncodedRingBuffer ring(8, fps, qpc_frequency);
    fthr::EncodedVideoConfig config;
    config.width = 1920;
    config.height = 1080;
    config.frame_rate = {30, 1};
    config.time_base = {1, 30};
    assert(ring.SetVideoConfig(config));
    auto marker_id = [](uint32_t index) {
        char value[64]{};
        std::snprintf(
            value, sizeof(value), "00000000-0000-4000-8000-%012x", index);
        return std::string(value);
    };
    for (uint32_t frame = 0; frame < 4096; ++frame) {
        const int64_t wall = (static_cast<int64_t>(frame) + 1) * 10;
        assert(ring.Push(&byte, 1, frame, true, wall));
        assert(ring.MarkHighlight(marker_id(frame), wall));
    }
    const int64_t final_wall = 4097 * 10;
    assert(ring.Push(&byte, 1, 4096, true, final_wall));
    assert(ring.MarkHighlight(marker_id(4096), final_wall));
    assert(!ring.MarkHighlight("not-a-uuid", final_wall));
}

} // namespace

int main() {
    TestExactAudit042Regression();
    TestInsufficientHistoryAndRecoveryReset();
    TestPublishedGenerationAndMarkerPosition();
    TestRetainedMarkerWindowPrunesAndRejectsInvalidIds();
    return 0;
}
