#include "program_audio_capture.h"
#include "audio_source_handler.h"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <fstream>
#include <sstream>
#include <unistd.h>
#include <sys/stat.h>

namespace fthr {
namespace {
using namespace std::chrono_literals;

int64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

std::string executable_identity(const std::filesystem::path& exe) {
    std::string name;
    for (unsigned char c : exe.filename().string()) {
        if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
        if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
            std::string_view(" ._+()'-").find(c) != std::string_view::npos) {
            if (c != ' ' || (!name.empty() && name.back() != ' ')) name.push_back(c);
        }
    }
    if (name.ends_with(".exe")) name.resize(name.size() - 4);
    if (name.size() > 128) name.resize(128);
    while (!name.empty() && name.back() == ' ') name.pop_back();
    return name;
}

// Follow same-user ancestry for exclusions (e.g. browser helper processes).
// A missing/unreadable local identity is never admitted under an exclusion policy.
std::string admitted_program(uint32_t pid, const std::set<std::string>& exclusions, uint32_t ui_pid) {
    std::string leaf;
    for (int depth = 0; pid > 1 && depth < 128; ++depth) {
        if (pid == ui_pid || pid == static_cast<uint32_t>(getpid())) return {};
        auto proc = std::filesystem::path("/proc") / std::to_string(pid);
        struct stat statbuf{};
        if (stat(proc.c_str(), &statbuf) != 0) return {};
        if (statbuf.st_uid != getuid()) return leaf;
        std::error_code ec;
        const auto identity = executable_identity(std::filesystem::read_symlink(proc / "exe", ec));
        if (ec || identity.empty() || exclusions.count(identity)) return {};
        if (leaf.empty()) leaf = identity;
        if (exclusions.empty() && !ui_pid) return leaf;
        std::ifstream stat_file(proc / "stat");
        std::string record;
        if (!std::getline(stat_file, record)) return {};
        const auto tail = record.rfind(')');
        if (tail == std::string::npos) return {};
        std::istringstream fields(record.substr(tail + 1));
        char state;
        uint32_t parent;
        if (!(fields >> state >> parent) || parent == pid) return {};
        pid = parent;
    }
    return pid <= 1 ? leaf : std::string{};
}
} // namespace

void ProgramAudioCapture::Start(std::shared_ptr<ReplayStorage> storage, uint32_t seconds,
                               std::set<std::string> exclusions, AudioPacketSink writer, uint32_t ui_pid) {
    Stop();
    storage_ = std::move(storage);
    seconds_ = seconds;
    exclusions_ = std::move(exclusions);
    writer_ = std::move(writer);
    ui_pid_ = ui_pid;
    std::cout << "[Audio] Per-program capture enabled" << std::endl;
    if (std::getenv("FLATPAK_ID") && !exclusions_.empty()) {
        std::cerr << "FTHR_STARTUP_WARNING: PROCESS_AUDIO_INIT_FAILED: Flatpak cannot verify "
                     "host program ancestry with audio exclusions enabled. Program tracks are unavailable."
                  << std::endl;
        return;
    }
    running_ = true;
    scanner_ = std::thread([this] {
        while (running_) {
            Scan();
            for (int i = 0; running_ && i < 20; ++i) std::this_thread::sleep_for(10ms);
        }
        inputs_.clear();
    });
    mixer_ = std::thread([this] {
        while (running_) {
            Flush(now_ns() - 120'000'000); // allow independently scheduled clients to arrive
            std::this_thread::sleep_for(10ms);
        }
    });
}

void ProgramAudioCapture::Stop() {
    running_ = false;
    if (scanner_.joinable()) scanner_.join();
    if (mixer_.joinable()) mixer_.join();
    Flush(now_ns());
    std::lock_guard<std::mutex> lock(groups_mutex_);
    groups_.clear();
    storage_.reset();
}

void ProgramAudioCapture::Scan() {
    std::vector<PulsePlaybackStream> current;
    if (!ListPlaybackStreams(current)) {
        inputs_.clear();
        return;
    }
    std::set<uint32_t> seen;
    for (const auto& stream : current) {
        if (!running_) break;
        // Host and sandbox PIDs can collide. Use the audio server's program
        // label inside Flatpak only when no ancestry-based exclusion applies.
        static const char* const flatpak_id = std::getenv("FLATPAK_ID");
        std::string identity;
        if (flatpak_id && *flatpak_id) {
            if (stream.application_id == flatpak_id) continue;
            identity = executable_identity(stream.program);
            if (identity == "fthrclips" || identity == "fthr-clips") continue;
        } else {
            identity = admitted_program(stream.pid, exclusions_, ui_pid_);
        }
        if (identity.empty()) continue;
        seen.insert(stream.index);
        auto existing = inputs_.find(stream.index);
        if (existing != inputs_.end()) {
            const auto& previous = existing->second.descriptor;
            if (existing->second.identity == identity && previous.pid == stream.pid && previous.sink == stream.sink
                    && existing->second.monitor->IsRunning()) continue;
            inputs_.erase(existing);
        }
        // Bound stream resources even if one client opens hundreds of voices.
        if (inputs_.size() >= 64) continue;
        auto monitor = std::make_unique<AudioCapture>();
        if (monitor->Start(stream.sink, nullptr, 0,
                [this, identity](const float* samples, uint32_t frames, int64_t ns) {
                    Mix(identity, samples, frames, ns);
                }, false, 100, false, stream.index)) {
            inputs_.emplace(stream.index, Input{stream, identity, std::move(monitor)});
        }
    }
    std::erase_if(inputs_, [&](const auto& input) { return !seen.count(input.first); });
}

void ProgramAudioCapture::Mix(const std::string& identity, const float* samples,
                             uint32_t frames, int64_t start_ns) {
    std::shared_ptr<Group> group;
    {
        std::lock_guard<std::mutex> lock(groups_mutex_);
        auto it = groups_.find(identity);
        if (it == groups_.end()) {
            if (groups_.size() >= kMaxRetainedAudioSources ||
                std::all_of(samples, samples + frames * 2, [](float x) { return x == 0; })) return;
            group = std::make_shared<Group>();
            std::ifstream uuid("/proc/sys/kernel/random/uuid");
            uuid >> group->source.identity.id.value;
            if (!group->source.identity.id.IsValid()) return;
            group->source.identity.type = AudioSourceType::Application;
            group->source.identity.persistent_identity = identity;
            group->source.identity.display_name = identity;
            group->source.format = {48000, 2, "flt", "pcm_f32le"};
            group->history.ConfigureHistory(storage_, seconds_);
            groups_.emplace(identity, group);
        } else group = it->second;
    }

    int64_t sample = start_ns / 1'000'000'000 * 48000
        + (start_ns % 1'000'000'000 * 48000 + 500'000'000) / 1'000'000'000;
    std::lock_guard<std::mutex> lock(group->mutex);
    while (frames) {
        const int64_t bin = sample / kFrames;
        const uint32_t offset = sample % kFrames;
        const uint32_t take = std::min<uint32_t>(frames, kFrames - offset);
        if (bin > group->flushed && (group->pending.size() < 64 || group->pending.count(bin))) {
            auto& block = group->pending[bin];
            for (uint32_t i = 0; i < take * 2; ++i) block[offset * 2 + i] += samples[i];
        }
        frames -= take;
        sample += take;
        samples += take * 2;
    }
}

std::vector<std::shared_ptr<ProgramAudioCapture::Group>> ProgramAudioCapture::Groups() {
    std::lock_guard<std::mutex> lock(groups_mutex_);
    std::vector<std::shared_ptr<Group>> result;
    result.reserve(groups_.size());
    for (const auto& [identity, group] : groups_) result.push_back(group);
    return result;
}

void ProgramAudioCapture::Flush(int64_t through_ns) {
    constexpr int64_t bin_ns = 10'000'000;
    for (auto& group : Groups()) {
        std::lock_guard<std::mutex> lock(group->mutex);
        auto it = group->pending.begin();
        while (it != group->pending.end() && (it->first + 1) * bin_ns <= through_ns) {
            const int64_t start_ns = it->first * bin_ns;
            group->history.StoreChunk(it->second.data(), kFrames, start_ns);
            writer_(group->source, reinterpret_cast<const uint8_t*>(it->second.data()),
                    kFrames * 2 * sizeof(float), start_ns / 100, kFrames);
            group->flushed = it->first;
            it = group->pending.erase(it);
        }
        group->history.ExpireBefore(through_ns - int64_t(seconds_) * 1'000'000'000);
    }
}

void ProgramAudioCapture::AppendSnapshots(int64_t end_ns, uint32_t duration_ms,
                                         std::vector<LabeledReplayAudio>& output) {
    Flush(end_ns);
    for (auto& group : Groups()) {
        auto snapshot = group->history.TakeSnapshot(end_ns, duration_ms);
        if (snapshot.frames)
            output.push_back({AudioSourceHandler(group->source), std::move(snapshot)});
    }
}

} // namespace fthr
