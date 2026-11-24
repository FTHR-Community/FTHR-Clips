#include "audio_timing.h"

#include <cassert>
#include <cstdint>

int main() {
    constexpr int64_t second = 1'000'000'000LL;

    // A 10 ms block delivered at t=1.050 s from a stream reporting 40 ms
    // source-to-client latency belongs at t=1.000 s, not at read completion.
    const int64_t start = fthr::AudioChunkStartNs(
        1'050'000'000LL, 40'000, 480, 48'000);
    assert(start == second);

    // Negative/unknown latency must not move samples into the future.
    assert(fthr::AudioChunkStartNs(2'000'000'000LL, -1, 480, 48'000)
           == 1'990'000'000LL);

    // 1 kHz, so one frame equals one millisecond.
    auto slice = fthr::PlanAudioSlice(103'000'000, 100, 1000, 100, 300);
    assert(slice.silence == 0 && slice.frames == 100);
    slice = fthr::PlanAudioSlice(400'000'000, 100, 1000, 100, 500);
    assert(slice.silence == 300 && slice.frames == 100);
    slice = fthr::PlanAudioSlice(300'000'000, 200, 1000, 0, 500);
    assert(slice.silence == 300 && slice.frames == 200);
    slice = fthr::PlanAudioSlice(-50'000'000, 200, 1000, 0, 150);
    assert(slice.skip == 50 && slice.frames == 150);
    assert(fthr::PlanAudioSlice(-200'000'000, 100, 1000, 0, 150).frames == 0);
    return 0;
}

