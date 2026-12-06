#include "audio_capture.h"
#include "audio_devices.h"
#include "audio_timing.h"
#include <pulse/simple.h>
#include <pulse/error.h>
#include <pulse/pulseaudio.h>
#include <chrono>
#include <map>
#include <charconv>
#include <array>
#include <cmath>
#include <fcntl.h>
#include <unistd.h>
#include <functional>
#include <iostream>
#include <cstring>
#include <thread>
#include <time.h>

namespace fthr {

// Helpers

static int64_t mono_ns() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<int64_t>(ts.tv_sec) * 1'000'000'000LL + ts.tv_nsec;
}

// Chunk size: 10ms worth of frames
static constexpr int kFramesPerChunk = AudioCapture::kSampleRate / 100;

struct MonitorResolver {
    std::string default_sink;
    std::string default_source;
    std::string monitor_source;
    bool server_done{false};
    bool sink_done{false};
};

static void server_info_cb(pa_context*, const pa_server_info* info, void* userdata) {
    auto* state = static_cast<MonitorResolver*>(userdata);
    if (info && info->default_sink_name)
        state->default_sink = info->default_sink_name;
    if (info && info->default_source_name) state->default_source = info->default_source_name;
    state->server_done = true;
}

static void sink_info_cb(pa_context*, const pa_sink_info* info, int eol,
                         void* userdata) {
    auto* state = static_cast<MonitorResolver*>(userdata);
    if (info && info->monitor_source_name)
        state->monitor_source = info->monitor_source_name;
    if (eol != 0) state->sink_done = true;
}

static bool iterate_until(pa_mainloop* loop, pa_context* context,
                          const std::function<bool()>& done,
                          std::chrono::milliseconds timeout) {
    const auto deadline = std::chrono::steady_clock::now() + timeout;
    while (!done() && std::chrono::steady_clock::now() < deadline) {
        int retval = 0;
        if (pa_mainloop_iterate(loop, 0, &retval) < 0) return false;
        const auto state = pa_context_get_state(context);
        if (state == PA_CONTEXT_FAILED || state == PA_CONTEXT_TERMINATED)
            return false;
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    return done();
}

static bool with_pa_context(
    const std::function<void(pa_mainloop*, pa_context*)>& body) {
    pa_mainloop* loop = pa_mainloop_new();
    if (!loop) return false;
    pa_context* context = pa_context_new(pa_mainloop_get_api(loop), "FTHRclips");
    if (!context) {
        pa_mainloop_free(loop);
        return false;
    }
    const bool ready =
        pa_context_connect(context, nullptr, PA_CONTEXT_NOAUTOSPAWN, nullptr) >= 0
        && iterate_until(loop, context, [context] {
            return pa_context_get_state(context) == PA_CONTEXT_READY;
        }, std::chrono::seconds(2));
    if (ready) body(loop, context);
    pa_context_disconnect(context);
    pa_context_unref(context);
    pa_mainloop_free(loop);
    return ready;
}

// Waits for op to finish (done() true) and releases it. False on timeout or
// a failed context.
static bool run_operation(pa_mainloop* loop, pa_context* context,
                          pa_operation* op, const std::function<bool()>& done) {
    if (!op) return false;
    const bool ok = iterate_until(loop, context, done, std::chrono::seconds(2));
    pa_operation_unref(op);
    return ok;
}

// Monitor source of `sink`, or of the default sink when `sink` is empty.
// Empty when the server is unreachable or the sink does not exist;
// `reached` (optional) tells the two apart.
static std::string resolve_sink_monitor(const std::string& sink,
                                        bool* reached = nullptr) {
    std::string result;
    const bool connected = with_pa_context([&](pa_mainloop* loop, pa_context* context) {
        MonitorResolver resolver;
        resolver.default_sink = sink;
        if (sink.empty()) {
            if (!run_operation(loop, context,
                    pa_context_get_server_info(context, server_info_cb, &resolver),
                    [&resolver] { return resolver.server_done; }))
                return;
        }
        if (resolver.default_sink.empty()) return;
        if (run_operation(loop, context,
                pa_context_get_sink_info_by_name(
                    context, resolver.default_sink.c_str(), sink_info_cb, &resolver),
                [&resolver] { return resolver.sink_done; }))
            result = resolver.monitor_source;
    });
    if (reached) *reached = connected;
    return result;
}

static std::string resolve_default_sink_monitor() {
    return resolve_sink_monitor({});
}

struct SinkLister {
    std::vector<AudioEndpoint> sinks;
    bool done{false};
    bool failed{false};
};

static void sink_list_cb(pa_context*, const pa_sink_info* info, int eol,
                         void* userdata) {
    auto* state = static_cast<SinkLister*>(userdata);
    if (eol != 0) {
        // eol < 0 is a server-side error: the list is incomplete.
        state->failed = eol < 0;
        state->done = true;
        return;
    }
    if (!info || !info->name || !info->name[0]) return;
    AudioEndpoint endpoint;
    endpoint.endpoint_id = info->name;
    endpoint.display_name = (info->description && info->description[0])
        ? info->description : info->name;
    state->sinks.push_back(std::move(endpoint));
}

static void source_list_cb(pa_context*, const pa_source_info* info, int eol, void* userdata) {
    auto* state = static_cast<SinkLister*>(userdata);
    if (eol) { state->failed = eol < 0; state->done = true; return; }
    if (!info || !info->name || info->monitor_of_sink != PA_INVALID_INDEX) return;
    state->sinks.push_back({info->name, info->description ? info->description : info->name});
}

static bool enumerate_endpoints(bool microphone, std::vector<AudioEndpoint>* endpoints,
                                std::string* error) {
    bool listed = false;
    SinkLister lister;
    MonitorResolver server;
    const bool connected = with_pa_context([&](pa_mainloop* loop, pa_context* context) {
        // The default sink is informational: a server that does not report
        // one still lists its sinks.
        run_operation(loop, context,
            pa_context_get_server_info(context, server_info_cb, &server),
            [&server] { return server.server_done; });
        listed = run_operation(loop, context,
            microphone ? pa_context_get_source_info_list(context, source_list_cb, &lister)
                       : pa_context_get_sink_info_list(context, sink_list_cb, &lister),
            [&lister] { return lister.done; }) && !lister.failed;
    });
    if (!connected) {
        if (error) *error = "PulseAudio server unreachable";
        return false;
    }
    if (!listed) {
        if (error) *error = "PulseAudio endpoint enumeration failed";
        return false;
    }
    for (auto& sink : lister.sinks)
        sink.is_default = sink.endpoint_id == (microphone ? server.default_source : server.default_sink);
    if (endpoints) *endpoints = std::move(lister.sinks);
    return true;
}

bool EnumeratePlaybackSinks(std::vector<AudioEndpoint>* endpoints, std::string* error) {
    return enumerate_endpoints(false, endpoints, error);
}

bool EnumerateMicrophones(std::vector<AudioEndpoint>* endpoints, std::string* error) {
    return enumerate_endpoints(true, endpoints, error);
}

static std::string resolve_default_source(bool microphone) {
    if (!microphone) return resolve_default_sink_monitor();
    std::vector<AudioEndpoint> sources;
    EnumerateMicrophones(&sources, nullptr);
    for (const auto& source : sources)
        if (source.is_default) return source.endpoint_id;
    return {};
}

// A direct monitor is tied to one sink input and its current sink. Resolve
// local streams only. Flatpak cannot resolve host process IDs via /proc.
struct PlaybackStreamListing {
    std::map<uint32_t, std::string> sinks;
    std::vector<PulsePlaybackStream> streams;
    bool done = false;
    bool ok = false;
};

bool ListPlaybackStreams(std::vector<PulsePlaybackStream>& streams) {
    PlaybackStreamListing listing;
    const bool connected = with_pa_context([&](pa_mainloop* loop, pa_context* context) {
        if (pa_context_is_local(context) != 1) return;
        auto sinks = [](pa_context*, const pa_sink_info* info, int eol, void* data) {
            auto& list = *static_cast<PlaybackStreamListing*>(data);
            if (eol) { list.done = true; list.ok = eol > 0; }
            else if (info && info->name) list.sinks[info->index] = info->name;
        };
        if (!run_operation(loop, context, pa_context_get_sink_info_list(context, sinks, &listing),
                           [&] { return listing.done; }) || !listing.ok) return;
        listing.done = listing.ok = false;
        auto inputs = [](pa_context*, const pa_sink_input_info* info, int eol, void* data) {
            auto& list = *static_cast<PlaybackStreamListing*>(data);
            if (eol) { list.done = true; list.ok = eol > 0; return; }
            if (!info || !info->proplist || !list.sinks.count(info->sink)) return;
            if (pa_proplist_gets(info->proplist, "fthr.capture.owner")) return;
            const char* pid = pa_proplist_gets(info->proplist, PA_PROP_APPLICATION_PROCESS_ID);
            const char* host = pa_proplist_gets(info->proplist, PA_PROP_APPLICATION_PROCESS_HOST);
            char local[256] = {};
            if (host && (gethostname(local, sizeof(local) - 1) || std::strcmp(host, local))) return;
            uint32_t process_id = 0;
            if (pid) {
                const auto end = pid + std::strlen(pid);
                const auto parsed = std::from_chars(pid, end, process_id);
                if (parsed.ec != std::errc() || parsed.ptr != end) process_id = 0;
            }
            const char* binary = pa_proplist_gets(info->proplist, PA_PROP_APPLICATION_PROCESS_BINARY);
            const char* id = pa_proplist_gets(info->proplist, PA_PROP_APPLICATION_ID);
            if (!id) id = pa_proplist_gets(info->proplist, "pipewire.access.portal.app_id");
            const char* program = binary && *binary ? binary : id;
            list.streams.push_back({info->index, process_id, list.sinks[info->sink],
                                    program ? program : "", id ? id : ""});
        };
        if (!run_operation(loop, context, pa_context_get_sink_input_info_list(context, inputs, &listing),
                           [&] { return listing.done; })) listing.ok = false;
    });
    if (!connected || !listing.ok) return false;
    streams = std::move(listing.streams);
    return true;
}

int PreviewMicrophone(const std::string& requested_source, bool listen, unsigned gain_percent) {
    const std::string source = requested_source.empty() ? resolve_default_source(true) : requested_source;
    if (source.empty()) return 1;
    pa_sample_spec spec{PA_SAMPLE_FLOAT32LE, AudioCapture::kSampleRate, AudioCapture::kChannels};
    pa_buffer_attr attr{};
    attr.fragsize = 480 * 2 * sizeof(float);
    attr.maxlength = attr.tlength = attr.prebuf = attr.minreq = UINT32_MAX;
    int error = 0;
    auto* input = pa_simple_new(nullptr, "FTHRClips", PA_STREAM_RECORD, source.c_str(),
                                "Settings microphone", &spec, nullptr, &attr, &error);
    if (!input) return 1;
    pa_simple* output = nullptr;
    if (listen) {
        attr.tlength = attr.fragsize * 4;
        output = pa_simple_new(nullptr, "FTHRClips", PA_STREAM_PLAYBACK, nullptr,
                               "Settings microphone preview", &spec, nullptr, &attr, &error);
        if (!output) { pa_simple_free(input); return 1; }
    }
    int flags = fcntl(STDIN_FILENO, F_GETFL);
    if (flags < 0 || fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK) != 0) {
        if (output) pa_simple_free(output);
        pa_simple_free(input);
        return 1;
    }
    std::array<float, 960> samples{};
    uint32_t blocks = 0;
    while (pa_simple_read(input, samples.data(), sizeof(samples), &error) >= 0) {
        uint8_t gains[64];
        const auto count = read(STDIN_FILENO, gains, sizeof(gains));
        if (count == 0) break; // the Settings process closed
        if (count > 0) gain_percent = std::min<unsigned>(200, gains[count - 1]);
        const float gain = gain_percent * 0.01f;
        float squares = 0;
        for (float& value : samples) {
            value *= gain;
            squares += value * value;
        }
        if (output && pa_simple_write(output, samples.data(), sizeof(samples), &error) < 0) break;
        if (!listen && ++blocks % 5 == 0) std::cout << std::sqrt(squares / samples.size()) << std::endl;
    }
    if (output) pa_simple_free(output);
    pa_simple_free(input);
    return 0;
}

// Start / Stop

static constexpr auto kReopenInterval = std::chrono::seconds(1);
static constexpr auto kDefaultOutputPoll = std::chrono::seconds(2);

// Replay reads 10 ms blocks but does not need interactive device latency.
static pa_buffer_attr CaptureBufferAttributes() {
    pa_buffer_attr attr{};
    attr.maxlength = attr.tlength = attr.prebuf = attr.minreq = UINT32_MAX;
    attr.fragsize = 5 * kFramesPerChunk * AudioCapture::kChannels * sizeof(float);
    return attr;
}

pa_simple* AudioCapture::OpenStream(const std::string& source_name) const {
    pa_sample_spec ss;
    ss.format   = PA_SAMPLE_FLOAT32LE;
    ss.rate     = static_cast<uint32_t>(kSampleRate);
    ss.channels = static_cast<uint8_t>(kChannels);
    const auto buffer_attr = CaptureBufferAttributes();
    int pa_err = 0;
    pa_simple* stream = pa_simple_new(
        nullptr, "FTHRclips", PA_STREAM_RECORD, source_name.c_str(),
        microphone_ ? "microphone" : "desktop-output-loopback", &ss, nullptr, &buffer_attr, &pa_err);
    if (!stream) {
        std::cerr << "[Audio] Could not open output monitor '" << source_name
                  << "': " << pa_strerror(pa_err) << std::endl;
    }
    return stream;
}

bool AudioCapture::Start(const std::string& sink_name, std::shared_ptr<ReplayStorage> storage,
                         uint32_t retention_seconds, MonitorCallback on_chunk, bool microphone,
                         uint32_t gain_percent, bool mono, uint32_t sink_input) {
    Stop();
    microphone_ = microphone;
    gain_ = std::min(gain_percent, 200u) / 100.0f;
    mono_ = mono;
    on_chunk_ = std::move(on_chunk);
    ConfigureHistory(std::move(storage), retention_seconds);

    const std::string source_name = sink_name.empty() ? resolve_default_source(microphone_)
        : microphone_ ? sink_name : resolve_sink_monitor(sink_name);
    if (source_name.empty() && !sink_name.empty()) {
        std::cerr << "[Audio] Playback monitor could not be resolved"
                  << std::endl;
        return false;
    }

    pa_sample_spec ss;
    ss.format   = PA_SAMPLE_FLOAT32LE;
    ss.rate     = static_cast<uint32_t>(kSampleRate);
    ss.channels = static_cast<uint8_t>(kChannels);
    const auto buffer_attr = CaptureBufferAttributes();
    if (sink_name.empty()) {
        source_name_ = source_name;
        if (!source_name.empty()) stream_ = OpenStream(source_name);
    } else {
        selected_loop_ = pa_mainloop_new();
        if (!selected_loop_) return false;
        selected_context_ = pa_context_new(pa_mainloop_get_api(selected_loop_), "FTHRclips");
        if (!selected_context_ || pa_context_connect(selected_context_, nullptr, PA_CONTEXT_NOAUTOSPAWN, nullptr) < 0
                || !iterate_until(selected_loop_, selected_context_, [this] {
                    return pa_context_get_state(selected_context_) == PA_CONTEXT_READY;
                }, std::chrono::seconds(2))) return false;
        selected_stream_ = pa_stream_new(selected_context_, microphone_ ? "selected-microphone" : "selected-output-loopback", &ss, nullptr);
        const auto flags = static_cast<pa_stream_flags_t>(PA_STREAM_DONT_MOVE
            | PA_STREAM_AUTO_TIMING_UPDATE | PA_STREAM_INTERPOLATE_TIMING);
        if (!selected_stream_ || (sink_input != PA_INVALID_INDEX
                && pa_stream_set_monitor_stream(selected_stream_, sink_input) < 0)
                || pa_stream_connect_record(selected_stream_, source_name.c_str(), &buffer_attr, flags) < 0
                || !iterate_until(selected_loop_, selected_context_, [this] {
                    return pa_stream_get_state(selected_stream_) == PA_STREAM_READY;
                }, std::chrono::seconds(2))) return false;
    }

    {
        std::lock_guard<std::mutex> lk(mutex_);
        chunks_.clear();
    }
    stream_open_.store(stream_ || selected_stream_);
    if (stream_open_.load())
        std::cout << (microphone_ ? "[Audio] Capturing microphone: " : "[Audio] Capturing output monitor: ") << source_name << std::endl;
    running_.store(true);
    thread_ = std::thread(&AudioCapture::CaptureLoop, this);
    if (sink_name.empty()) watcher_ = std::thread(&AudioCapture::WatchDefaultOutput, this);
    return true;
}

void AudioCapture::Stop() {
    {
        std::lock_guard<std::mutex> lock(source_mutex_);
        running_.store(false);
    }
    watcher_cv_.notify_all();
    if (watcher_.joinable()) watcher_.join();
    if (thread_.joinable())
        thread_.join();
    if (selected_stream_) {
        pa_stream_unref(selected_stream_);
        selected_stream_ = nullptr;
    }
    if (selected_context_) {
        pa_context_disconnect(selected_context_);
        pa_context_unref(selected_context_);
        selected_context_ = nullptr;
    }
    if (selected_loop_) {
        pa_mainloop_free(selected_loop_);
        selected_loop_ = nullptr;
    }
    selected_data_ = nullptr;
    selected_bytes_ = 0;
    if (stream_) {
        pa_simple_free(stream_);
        stream_ = nullptr;
    }
    std::lock_guard<std::mutex> lock(mutex_);
    chunks_.clear();
    storage_.reset();
    stream_open_.store(false);
    pending_source_.clear();
}

void AudioCapture::WatchDefaultOutput() {
    std::unique_lock<std::mutex> lk(source_mutex_);
    while (running_.load()) {
        watcher_cv_.wait_for(lk, kDefaultOutputPoll,
                             [this] { return !running_.load(); });
        if (!running_.load()) break;
        lk.unlock();
        const std::string resolved = resolve_default_source(microphone_);
        lk.lock();
        if (!resolved.empty() && resolved != source_name_ &&
                resolved != pending_source_) {
            std::cout << "[Audio] Default output changed to " << resolved
                      << std::endl;
            pending_source_ = resolved;
        }
    }
}

bool AudioCapture::ReadSelected(float* output, size_t bytes) {
    auto* destination = reinterpret_cast<uint8_t*>(output);
    while (bytes && running_.load()) {
        if (!selected_bytes_) {
            if (pa_mainloop_prepare(selected_loop_, 10) < 0 || pa_mainloop_poll(selected_loop_) < 0
                    || pa_mainloop_dispatch(selected_loop_) < 0
                    || pa_stream_get_state(selected_stream_) != PA_STREAM_READY) return false;
            const void* data = nullptr;
            if (pa_stream_peek(selected_stream_, &data, &selected_bytes_) < 0) return false;
            selected_data_ = static_cast<const uint8_t*>(data);
            if (!selected_bytes_) continue;
        }
        const size_t count = std::min(bytes, selected_bytes_);
        if (selected_data_) {
            std::memcpy(destination, selected_data_, count);
            selected_data_ += count;
        } else {
            std::memset(destination, 0, count);
        }
        destination += count;
        bytes -= count;
        selected_bytes_ -= count;
        if (!selected_bytes_ && pa_stream_drop(selected_stream_) < 0) return false;
    }
    return bytes == 0;
}

// CaptureLoop — runs on background thread

void AudioCapture::CaptureLoop() {
    int pa_err = 0;
    if (stream_open_.load())
        std::cout << "[Audio] PulseAudio capture started ("
              << kSampleRate << "Hz stereo float32)" << std::endl;

    const int kSamplesPerChunk = kFramesPerChunk * kChannels;
    std::vector<float> buf(static_cast<size_t>(kSamplesPerChunk));

    int64_t previous_chunk_end = 0;
    auto next_reopen = std::chrono::steady_clock::now() + kReopenInterval;
    while (running_.load()) {
        if (!selected_stream_) {
            std::string source;
            {
                std::lock_guard<std::mutex> lock(source_mutex_);
                source.swap(pending_source_);
            }
            if (!stream_ && source.empty() && std::chrono::steady_clock::now() >= next_reopen) {
                source = resolve_default_source(microphone_);
                next_reopen = std::chrono::steady_clock::now() + kReopenInterval;
            }
            if (!source.empty()) {
                if (pa_simple* next = OpenStream(source)) {
                    if (stream_) pa_simple_free(stream_);
                    stream_ = next;
                    stream_open_.store(true);
                    std::lock_guard<std::mutex> lock(source_mutex_);
                    source_name_ = source;
                    std::cout << (microphone_ ? "[Audio] Capturing microphone: " : "[Audio] Capturing output monitor: ") << source << std::endl;
                }
            }
            if (!stream_) {
                std::this_thread::sleep_for(std::chrono::milliseconds(50));
                continue;
            }
        }
        if (selected_stream_ ? !ReadSelected(buf.data(), buf.size() * sizeof(float))
                : pa_simple_read(stream_, buf.data(), buf.size() * sizeof(float), &pa_err) < 0) {
            if (running_.load()) {
                std::cerr << "[Audio] Monitor read failed: " << pa_strerror(
                    selected_context_ ? pa_context_errno(selected_context_) : pa_err) << std::endl;
            }
            if (selected_stream_) break;
            pa_simple_free(stream_);
            stream_ = nullptr;
            stream_open_.store(false);
            next_reopen = std::chrono::steady_clock::now() + kReopenInterval;
            continue;
        }

        int64_t delivery_end_ns = mono_ns();
        pa_usec_t latency_us = 0;
        if (selected_stream_) {
            int negative = 0;
            if (pa_stream_get_latency(selected_stream_, &latency_us, &negative) < 0 || negative)
                latency_us = 0;
        } else latency_us = pa_simple_get_latency(stream_, &pa_err);
        if (latency_us == static_cast<pa_usec_t>(-1))
            latency_us = 0;

        TimedChunk chunk;
        chunk.start_ns  = AudioChunkStartNs(
            delivery_end_ns, static_cast<int64_t>(latency_us),
            buf.size() / kChannels, kSampleRate);
        // Callback scheduling jitter must not create overlapping packet DTS.
        // Preserve real device stalls as gaps on the video clock.
        if (previous_chunk_end && chunk.start_ns < previous_chunk_end + kAudioGapFillThresholdNs)
            chunk.start_ns = previous_chunk_end;
        previous_chunk_end = chunk.start_ns + kFramesPerChunk * 1'000'000'000LL / kSampleRate;
        if (microphone_) {
            for (size_t i = 0; i < buf.size(); i += 2) {
                if (mono_) buf[i] = buf[i + 1] = (buf[i] + buf[i + 1]) * 0.5f;
                buf[i] *= gain_;
                buf[i + 1] *= gain_;
            }
        }
        if (on_chunk_) on_chunk_(buf.data(), kFramesPerChunk, chunk.start_ns);
        if (storage_ && !StoreChunk(buf.data(), kFramesPerChunk, chunk.start_ns)) break;
    }

    stream_open_.store(false);
    running_.store(false);
    std::cout << "[Audio] PulseAudio capture stopped" << std::endl;
}


void AudioCapture::ConfigureHistory(std::shared_ptr<ReplayStorage> storage, uint32_t seconds) {
    storage_ = std::move(storage);
    max_chunks_ = static_cast<size_t>(seconds) * 100;
}

bool AudioCapture::StoreChunk(const float* samples, uint32_t frames, int64_t start_ns) {
    const auto* bytes = reinterpret_cast<const uint8_t*>(samples);
    const size_t size = frames * kChannels * sizeof(float);
    const bool silence = std::all_of(bytes, bytes + size, [](uint8_t byte) { return byte == 0; });
    std::lock_guard<std::mutex> lock(mutex_);
    if (chunks_.size() >= max_chunks_) chunks_.pop_front();
    auto payload = storage_->Push(bytes, size, silence);
    if (!payload) return false;
    chunks_.push_back({std::move(payload), start_ns});
    return true;
}

void AudioCapture::ExpireBefore(int64_t cutoff_ns) {
    std::lock_guard<std::mutex> lock(mutex_);
    while (!chunks_.empty() && chunks_.front().start_ns < cutoff_ns) chunks_.pop_front();
}

ReplayAudioSnapshot AudioCapture::TakeSnapshot(int64_t end_time_ns, uint32_t duration_ms) const {
    std::lock_guard<std::mutex> lk(mutex_);
    if (chunks_.empty())
        return {};

    if (end_time_ns == 0) {
        // Use newest captured sample as endpoint
        const auto& last = chunks_.back();
        int64_t ns_per_sample = 1'000'000'000LL / kSampleRate;
        end_time_ns = last.start_ns +
            static_cast<int64_t>(last.payload->size() / (sizeof(float) * kChannels)) * ns_per_sample;
    }

    int64_t start_time_ns = end_time_ns -
        static_cast<int64_t>(duration_ms) * 1'000'000LL;

    ReplayAudioSnapshot result;
    result.memory = ReplayMemoryReservation(storage_->memory_budget(), ReplayMemoryUse::Save);
    // Each chunk can need one preceding silence slice, plus a trailing pad.
    const size_t max_slices = chunks_.size() * 2 + 1;
    if (!result.memory.Grow(max_slices * sizeof(ReplayAudioSnapshot::Slice)))
        throw std::bad_alloc();
    result.slices.reserve(max_slices);
    constexpr size_t frame_bytes = kChannels * sizeof(float);
    const size_t target_frames = static_cast<uint64_t>(duration_ms) * kSampleRate / 1000;
    for (const auto& chunk : chunks_) {
        if (chunk.start_ns >= end_time_ns || result.frames == target_frames) break;
        const auto slice = PlanAudioSlice(chunk.start_ns - start_time_ns,
            chunk.payload->size() / frame_bytes, kSampleRate, result.frames, target_frames);
        if (!slice.frames) continue;
        if (slice.silence) result.slices.push_back({{}, 0, slice.silence * frame_bytes});
        result.slices.push_back({chunk.payload, slice.skip * frame_bytes, slice.frames * frame_bytes});
        result.frames += slice.silence + slice.frames;
    }
    if (result.frames && result.frames < target_frames) {
        result.slices.push_back({{}, 0, (target_frames - result.frames) * frame_bytes});
        result.frames = target_frames;
    }
    return result;
}


} // namespace fthr
