#include "audio_timing.h"

#include <algorithm>

namespace fthr {

int64_t AudioChunkStartNs(int64_t delivery_end_ns,
                          int64_t latency_us,
                          std::size_t frames,
                          uint32_t sample_rate) {
    if (sample_rate == 0) return delivery_end_ns;
    const int64_t latency_ns = std::max<int64_t>(0, latency_us) * 1'000LL;
    const int64_t block_ns = static_cast<int64_t>(
        (static_cast<uint64_t>(frames) * 1'000'000'000ULL)
        / sample_rate);
    return delivery_end_ns - latency_ns - block_ns;
}

AudioWindowSlice PlanAudioSlice(int64_t offset, size_t frames, uint32_t rate,
                                size_t written, size_t target) {
    if (!rate || written >= target) return {};
    const auto to_frames = [rate](uint64_t ns) {
        return static_cast<size_t>((ns / 1'000'000'000) * rate +
            (ns % 1'000'000'000) * rate / 1'000'000'000);
    };
    const size_t skip = offset < 0 ? std::min(frames, to_frames(-offset)) : 0;
    const size_t ideal = offset > 0 ? std::min(target, to_frames(offset)) : 0;
    const size_t gap = ideal > written ? ideal - written : 0;
    const size_t silence = gap > to_frames(kAudioGapFillThresholdNs) ? gap : 0;
    return {skip, silence, std::min(frames - skip, target - written - silence)};
}

} // namespace fthr

