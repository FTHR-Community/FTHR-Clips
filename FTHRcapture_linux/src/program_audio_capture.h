#pragma once
#include "audio_capture.h"
#include "audio_devices.h"
#include "audio_source_model.h"
#include "save_clip.h"

#include <array>
#include <map>
#include <set>

namespace fthr {

// Passive per-sink-input monitoring. Each program has a bounded clocked
// stereo mix shared by the manual writer and the budgeted replay history.
class ProgramAudioCapture {
public:
    ~ProgramAudioCapture() { Stop(); }
    void Start(std::shared_ptr<ReplayStorage> storage, uint32_t seconds,
               std::set<std::string> exclusions, AudioPacketSink writer, uint32_t ui_pid);
    void Stop();
    void AppendSnapshots(int64_t end_ns, uint32_t duration_ms,
                         std::vector<LabeledReplayAudio>& output);
    void Flush(int64_t through_ns);

private:
    static constexpr int kFrames = 480;
    using Block = std::array<float, 2 * kFrames>;
    struct Group {
        AudioSourceMetadata source;
        AudioCapture history;
        std::mutex mutex;
        std::map<int64_t, Block> pending; // 10 ms monotonic-clock bins
        int64_t flushed = -1;
    };
    struct Input {
        PulsePlaybackStream descriptor;
        std::string identity;
        std::unique_ptr<AudioCapture> monitor;
    };
    void Scan();
    void Mix(const std::string& identity, const float* samples, uint32_t frames, int64_t start_ns);
    std::vector<std::shared_ptr<Group>> Groups();
    std::shared_ptr<ReplayStorage> storage_;
    uint32_t seconds_ = 0;
    uint32_t ui_pid_ = 0;
    std::set<std::string> exclusions_;
    AudioPacketSink writer_;
    std::mutex groups_mutex_;
    std::map<std::string, std::shared_ptr<Group>> groups_;
    std::map<uint32_t, Input> inputs_; // only the scan thread owns monitors
    std::atomic<bool> running_{false};
    std::thread scanner_, mixer_;
};

} // namespace fthr
