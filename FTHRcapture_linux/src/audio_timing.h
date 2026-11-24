#pragma once

#include <cstddef>
#include <cstdint>

namespace fthr {

int64_t AudioChunkStartNs(int64_t delivery_end_ns,
                          int64_t latency_us,
                          std::size_t frames,
                          uint32_t sample_rate);

inline constexpr int64_t kAudioGapFillThresholdNs = 50'000'000;
struct AudioWindowSlice {
    size_t skip, silence, frames;
};
AudioWindowSlice PlanAudioSlice(int64_t start_offset_ns, size_t frames,
    uint32_t sample_rate, size_t written, size_t target);

} // namespace fthr
