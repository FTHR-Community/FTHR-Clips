#include "capture_engine.h"
#include "capture_backend.h"
#include "recovery_policy.h"
#include "save_clip.h"
#include "encoded_video_config_ffmpeg.h"
#include <chrono>
#include <fstream>
#include <iostream>
#include <cstring>
#include <cstdio>
#include <thread>
#include <mutex>
#include <algorithm>
#include <limits>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
#include <cerrno>

namespace fthr {

static uint64_t available_memory_bytes() {
    // MemAvailable includes cache the kernel can reclaim for the replay buffer.
    std::ifstream meminfo("/proc/meminfo");
    std::string key;
    while (meminfo >> key) {
        if (key == "MemAvailable:") {
            uint64_t kib = 0;
            std::string unit;
            if (meminfo >> kib >> unit && unit == "kB" &&
                    kib <= std::numeric_limits<uint64_t>::max() / 1024)
                return kib * 1024;
            break;
        }
        meminfo.ignore(std::numeric_limits<std::streamsize>::max(), '\n');
    }
    const long pages = sysconf(_SC_AVPHYS_PAGES);
    const long page_size = sysconf(_SC_PAGESIZE);
    return pages > 0 && page_size > 0 ? static_cast<uint64_t>(pages) * page_size : 0;
}

// CaptureEngine constructor/destructor — defined here so ICaptureBackend is complete

CaptureEngine::CaptureEngine() = default;
CaptureEngine::~CaptureEngine() { Shutdown(); }

// CaptureEngine::Initialize

bool CaptureEngine::Initialize(const CaptureConfig& cfg) {
    cfg_ = cfg;
    const auto& replay = cfg.replay_storage;
    if (replay.mode != ReplayStorageMode::Legacy && cfg.multiband_enabled) {
        std::cerr << "FTHR_STARTUP_ERROR: Replay storage requires PulseAudio monitor capture." << std::endl;
        return false;
    }
    // The old Linux positional budget was reserved and ignored. Legacy
    // callers keep automatic admission based on their capture settings.
    const uint32_t mb = replay.memory_mb ? replay.memory_mb : cfg.max_buffer_mb;
    uint64_t memory_ceiling_bytes = replay.mode == ReplayStorageMode::Legacy || replay.automatic_budget
        ? std::numeric_limits<uint64_t>::max() : static_cast<uint64_t>(mb) * kReplayMiB;
    const uint64_t available = available_memory_bytes();
    if (available)
        memory_ceiling_bytes = std::min(memory_ceiling_bytes, ReplayAvailableMemoryBudget(available));
    else if (replay.automatic_budget)
        memory_ceiling_bytes = 0;
    else if (replay.mode == ReplayStorageMode::Legacy)
        memory_ceiling_bytes = static_cast<uint64_t>(cfg.max_buffer_mb) * kReplayMiB;
    std::string error;
    const uint32_t audio_tracks = cfg.audio_enabled
        ? 1 + (cfg.program_audio ? kMaxRetainedAudioSources + int(cfg.capture_system_mix())
                                 : std::max<size_t>(1, cfg.device_tracks.size())) : 0;
    effective_buffer_seconds_ = EffectiveAutomaticReplaySeconds(replay, memory_ceiling_bytes,
        cfg.buffer_seconds, cfg.fps, cfg.bitrate_kbps, audio_tracks);
    if (replay.automatic_budget && memory_ceiling_bytes == 0) {
        error = "Could not query available memory for replay admission. Restart capture.";
    } else {
        replay_storage_ = CreateCaptureReplayStorage(replay, memory_ceiling_bytes,
            effective_buffer_seconds_, cfg.fps, cfg.bitrate_kbps, audio_tracks, error);
    }
    if (!replay_storage_) {
        std::cerr << "FTHR_STARTUP_ERROR: " << error << std::endl;
        SetCaptureFailureReason(error);
        capture_health_flags_.store(CAPTURE_HEALTH_BACKEND_FAILED);
        return false;
    }
    if (replay.automatic_budget)
        std::cout << DescribeAutomaticReplayBudget(*replay_storage_) << std::endl;
    if (effective_buffer_seconds_ < cfg.buffer_seconds) {
        std::cout << "FTHR_STARTUP_WARNING: REPLAY_DURATION_REDUCED: "
                  << "Replay history temporarily reduced from " << cfg.buffer_seconds
                  << "s to " << effective_buffer_seconds_ << "s to fit available memory."
                  << std::endl;
    }
    std::cout << R"(FTHR_DIAGNOSTIC_EVENT {"subsystem":"replay_memory","event":"duration_confirmed","requested_seconds":)"
              << cfg.buffer_seconds << R"(,"effective_seconds":)" << effective_buffer_seconds_
              << '}' << std::endl;

    // Allocate ring buffer (buffer_seconds + small margin)
    size_t ring_ms = (static_cast<size_t>(effective_buffer_seconds_) + 5) * 1000;
    ring_ = new EncodedRingBuffer(ring_ms, cfg.fps, replay_storage_);

    // Start audio capture (loopback via PulseAudio monitor)
    if (cfg.audio_enabled) {
        if (cfg.multiband_enabled && !cfg.audio_categories.empty()) {
            multi_audio_.Start(cfg.audio_categories);
        } else {
            auto source_callback = [this](bool mic, const std::string& device_label = "") {
                AudioSourceMetadata source;
                std::ifstream uuid("/proc/sys/kernel/random/uuid");
                uuid >> source.identity.id.value;
                source.identity.type = mic ? AudioSourceType::Microphone : AudioSourceType::System;
                source.identity.persistent_identity = mic ? "microphone" : device_label.empty() ? "default-mix" : "device";
                source.identity.display_name = mic ? "Microphone" : device_label.empty() ? "Default Mix" : device_label;
                source.format = {48000, 2, "flt", "pcm_f32le"};
                return [this, source](const float* samples, uint32_t frames, int64_t start_ns) {
                    if (auto writer = std::atomic_load(&manual_writer_))
                        writer->PushSourceAudio(source, reinterpret_cast<const uint8_t*>(samples),
                            frames * AudioCapture::kChannels * sizeof(float), start_ns / 100, frames);
                };
            };
            if (cfg.microphone_gain > 0 && (!microphone_.Start(cfg.microphone_source, replay_storage_, effective_buffer_seconds_ + 5,
                                   source_callback(true), true, cfg.microphone_gain, cfg.microphone_mono)
                    || !microphone_.HasStream())) {
                std::cerr << "FTHR_STARTUP_WARNING: MICROPHONE_UNAVAILABLE: "
                             "Microphone could not be opened. Other capture sources remain available."
                          << std::endl;
            }
            if (cfg.program_audio) {
                programs_.Start(replay_storage_, effective_buffer_seconds_ + 5, cfg.excluded_programs,
                    [this](const AudioSourceMetadata& source, const uint8_t* data, uint32_t bytes,
                           int64_t start_100ns, int64_t frames) {
                        if (auto writer = std::atomic_load(&manual_writer_))
                            writer->PushSourceAudio(source, data, bytes, start_100ns, frames);
                    }, cfg.ui_pid);
            }
            if (!cfg.device_tracks.empty()) {
                for (const auto& device : cfg.device_tracks) {
                    auto capture = std::make_unique<AudioCapture>();
                    if (!capture->Start(device.endpoint_id, replay_storage_, effective_buffer_seconds_ + 5,
                                        source_callback(false, device.name))) {
                        std::cerr << "FTHR_STARTUP_WARNING: AUDIO_DEVICE_UNAVAILABLE: "
                                  << device.name << " could not be opened." << std::endl;
                        continue;
                    }
                    devices_.push_back({device.name, std::move(capture)});
                }
            } else if (cfg.capture_system_mix()) {
                if (!audio_.Start(cfg.playback_sink, replay_storage_, effective_buffer_seconds_ + 5, source_callback(false))) {
                    if (!cfg.playback_sink.empty() && !cfg.program_audio) {
                        std::cerr << "FTHR_STARTUP_ERROR: Selected playback device is unavailable. Choose an available output or System default." << std::endl;
                        return false;
                    }
                }
                if (!audio_.HasStream()) {
                    std::cerr << "FTHR_STARTUP_WARNING: DESKTOP_AUDIO_UNAVAILABLE: "
                              << "Playback monitor could not be opened. Other capture sources remain available." << std::endl;
                }
            }
        }
    }

    running_.store(true);
    cap_thread_ = std::thread(&CaptureEngine::CaptureLoop, this);

    return true;
}

// CaptureEngine::Shutdown

void CaptureEngine::Shutdown() {
    running_.store(false);
    if (cap_thread_.joinable())
        cap_thread_.join();
    if (cfg_.audio_enabled) {
        programs_.Stop();
        devices_.clear();
        microphone_.Stop();
        audio_.Stop();
        multi_audio_.Stop();
    }
    if (auto writer = std::atomic_exchange(&manual_writer_, std::shared_ptr<ContinuousRecordingWriter>{})) writer->Stop();
    encoder_.Close();
    delete ring_;
    ring_ = nullptr;
    replay_storage_.reset();
}

// CaptureEngine::CaptureLoop — backend-agnostic main loop

void CaptureEngine::CaptureLoop() {
    have_last_good_backend_ = false;
    strict_recovery_output_ = false;
    CaptureRecoveryPolicy recovery(static_cast<uint64_t>(cfg_.fps) * 10);

    while (running_.load()) {
        const uint64_t frames_before = frame_count_.load();
        if (recovery.Attempts() > 0)
            capture_health_flags_.store(CAPTURE_HEALTH_RECOVERING);

        bool transient = false;
        const GenerationEnd end = RunCaptureGeneration(transient);
        if (end == GenerationEnd::Stopped) break;
        if (!running_.load()) break;

        content_suspicious_streak_.store(0);
        const auto decision = recovery.OnGenerationFailed(
            frame_count_.load() - frames_before, transient);
        if (decision.exhausted || end == GenerationEnd::FailedForGood) {
            if (decision.exhausted)
                std::cerr << "[Capture] Recovery exhausted after 3 attempts" << std::endl;
            else
                std::cerr << "[Capture] Not retrying: " << GetCaptureFailureReason()
                          << std::endl;
            // The reason is already stored; the flag is what the UI acts on.
            capture_health_flags_.store(CAPTURE_HEALTH_BACKEND_FAILED);
            // AUDIT-023: capture-thread state must become false on terminal
            // backend failure.  The command loop stays alive to publish the
            // typed failure and reject stale replay data.
            running_.store(false);
            break;
        }

        capture_health_flags_.store(CAPTURE_HEALTH_RECOVERING);
        const auto backoff = decision.backoff;
        if (transient)
            std::cerr << "[Capture] " << GetCaptureFailureReason()
                      << "; retrying in " << backoff.count() << " ms" << std::endl;
        else
            std::cerr << "[Capture] Recovery attempt " << decision.attempt << "/3 in "
                      << backoff.count() << " ms" << std::endl;
        const bool continue_recovery = WaitForRecoveryBackoff(
            backoff,
            [this] { return running_.load(); },
            [](std::chrono::milliseconds slice) {
                std::this_thread::sleep_for(slice);
            });
        if (!continue_recovery) break;
    }

    {
        std::lock_guard<std::mutex> lock(codec_mutex_);
        stream_generation_ = 0;
        encoder_.Close();
        nvenc_active_.store(false);
    }
    if (capture_health_flags_.load() != CAPTURE_HEALTH_BACKEND_FAILED)
        capture_health_flags_.store(CAPTURE_HEALTH_NONE);
}

void CaptureEngine::SetCaptureFailureReason(const std::string& reason) {
    std::lock_guard<std::mutex> lk(codec_mutex_);
    capture_failure_reason_ = reason;
}

CaptureEngine::GenerationEnd CaptureEngine::RunCaptureGeneration(
        bool& transient_out) {
    transient_out = false;
    BackendFailure failure;
    if (have_last_good_backend_) {
        // Never re-run first-time selection here: the reference incident was
        // a stalled compositor whose recovery fell through to the portal and
        // ended capture on an unanswered dialog.
        backend_ = CreateBackend(RecoveryCandidate(last_good_backend_), cfg_,
                                 &running_, &failure, strict_recovery_output_);
    } else {
        backend_ = CreateBestBackend(cfg_, &running_, &failure);
    }
    if (!backend_) {
        if (!running_.load()) return GenerationEnd::Stopped;
        switch (failure.kind) {
        case BackendFailureKind::CompositorUnreachable:
            transient_out = true;
            SetCaptureFailureReason("Waiting for the compositor");
            return GenerationEnd::Failed;
        case BackendFailureKind::OutputAbsent:
            transient_out = true;
            SetCaptureFailureReason(
                "Waiting for output " + cfg_.target_output + " to return");
            return GenerationEnd::Failed;
        default:
            break;
        }
        std::string reason = failure.reason;
        if (reason.empty()) {
            reason = have_last_good_backend_
                ? std::string(BackendTypeName(last_good_backend_))
                      + " could not restart after capture was interrupted"
                : "No capture backend is available";
        }
        std::cerr << "[Capture] " << reason
                  << (failure.retry_pointless ? "; not retrying" : "; will retry")
                  << std::endl;
        SetCaptureFailureReason(reason);
        return failure.retry_pointless ? GenerationEnd::FailedForGood
                                       : GenerationEnd::Failed;
    }

    // Remember the backend as soon as it initialised, not after the first
    // encoded frame: a failure before any frame (screen locked at start) must
    // not re-run first-time selection and reach the portal dialog either.
    have_last_good_backend_ = true;
    last_good_backend_ = backend_->Type();
    strict_recovery_output_ = !cfg_.target_output.empty()
        && backend_->SelectedOutput() == cfg_.target_output;

    uint32_t native_w = backend_->NativeWidth();
    uint32_t native_h = backend_->NativeHeight();

    // Determine encode dimensions
    uint32_t enc_w = (cfg_.target_width  == 0) ? native_w : cfg_.target_width;
    uint32_t enc_h = (cfg_.target_height == 0) ? native_h : cfg_.target_height;

    enc_w &= ~1u;
    enc_h &= ~1u;

    EncoderConfig enc_cfg;
    enc_cfg.fit = cfg_.scaling_mode == 1;
    enc_cfg.src_width    = native_w;
    enc_cfg.src_height   = native_h;
    enc_cfg.enc_width    = enc_w;
    enc_cfg.enc_height   = enc_h;
    enc_cfg.fps          = cfg_.fps;
    enc_cfg.bitrate_kbps = cfg_.bitrate_kbps;
    enc_cfg.codec_pref   = cfg_.codec_pref;
    enc_cfg.encoder_pref = cfg_.encoder_pref;
    enc_cfg.preset       = cfg_.preset;

    std::string codec_used;
    const bool reuse = encoder_.IsOpen() && enc_w == encoder_.GetWidth() && enc_h == encoder_.GetHeight();
    if (!reuse) {
        {
            std::lock_guard<std::mutex> lock(codec_mutex_);
            stream_generation_ = 0;
        }
        encoder_.Close();
    }
    if (!reuse && !encoder_.Open(enc_cfg, codec_used)) {
        std::cerr << "[Capture] Encoder open failed" << std::endl;
        SetCaptureFailureReason("No video encoder could be opened");
        backend_->Shutdown();
        backend_.reset();
        return GenerationEnd::Failed;
    }
    if (reuse) codec_used = GetActiveCodec();
    SetCaptureFailureReason("");
    nvenc_active_.store(codec_used.find("nvenc") != std::string::npos);
    capture_generation_.fetch_add(1);
    if (!reuse && ring_) ring_->Clear();
    content_suspicious_streak_.store(0);
    const uint64_t generation_token = ring_ ? ring_->GetGeneration() : 0;

    encoder_.SetGeneration(generation_token);
    if (!reuse) {
        std::lock_guard<std::mutex> lock(codec_mutex_);
        active_codec_ = codec_used;
        stream_generation_ = generation_token;
        stream_config_ = {};
        stream_config_.codec_extradata = encoder_.GetExtradata();
        stream_config_.width = enc_w;
        stream_config_.height = enc_h;
        stream_config_.bitrate_kbps = cfg_.bitrate_kbps;
        stream_config_.frame_rate = {static_cast<int32_t>(cfg_.fps), 1};
        stream_config_.time_base = {1, static_cast<int32_t>(cfg_.fps)};
        switch (encoder_.GetCodecID()) {
        case AV_CODEC_ID_HEVC:
            stream_config_.codec = VideoCodec::HEVC;
            stream_config_.packet_format = EncodedPacketFormat::AnnexBNalUnits;
            break;
        case AV_CODEC_ID_AV1:
            stream_config_.codec = VideoCodec::AV1;
            stream_config_.packet_format = EncodedPacketFormat::LowOverheadObu;
            break;
        default:
            stream_config_.codec = VideoCodec::H264;
            stream_config_.packet_format = !stream_config_.codec_extradata.empty()
                && stream_config_.codec_extradata.front() == 1
                ? EncodedPacketFormat::LengthPrefixedNalUnits
                : EncodedPacketFormat::AnnexBNalUnits;
        }
    }
    capture_health_flags_.store(CAPTURE_HEALTH_ACTIVE);
    const uint32_t safe_fps = std::max<uint32_t>(cfg_.fps, 1);
    int64_t frame_ns       = 1'000'000'000LL / safe_fps;
    int64_t next_encode_ns = 0;
    bool encoder_failed = false;
    EncodeFailurePolicy encode_failures(cfg_.fps);

    std::cout << "[Capture] Loop started: "
              << enc_w << "x" << enc_h
              << " @ " << cfg_.fps << "fps  codec=" << codec_used << std::endl;

    while (running_.load()) {
        if (cfg_.audio_enabled && !cfg_.program_audio && cfg_.capture_system_mix() && !cfg_.playback_sink.empty() && !audio_.IsRunning()) {
            const std::string reason = "The selected playback device disconnected. Choose an available output or System default.";
            std::cerr << "[Capture] " << reason << std::endl;
            SetCaptureFailureReason(reason);
            capture_health_flags_.store(CAPTURE_HEALTH_BACKEND_FAILED);
            running_.store(false);
            break;
        }
        if (!replay_storage_->healthy()) {
            SetCaptureFailureReason(replay_storage_->failure());
            capture_health_flags_.store(CAPTURE_HEALTH_BACKEND_FAILED);
            running_.store(false);
            break;
        }
        if (paused_.load()) {
            capture_health_flags_.store(
                CAPTURE_HEALTH_ACTIVE | CAPTURE_HEALTH_PAUSED);
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
            continue;
        }
        capture_health_flags_.store(
            CAPTURE_HEALTH_ACTIVE |
            (capture_health_flags_.load() & CAPTURE_HEALTH_CONTENT_SUSPECT));

        RawFrame raw;
        if (!backend_->CaptureFrame(raw)) {
            if (running_.load()) {
                std::cerr << "[Capture] CaptureFrame failed — exiting loop" << std::endl;
                SetCaptureFailureReason("The capture backend stopped delivering frames");
            }
            break;
        }

        // Frame rate throttling
        if (next_encode_ns == 0) next_encode_ns = raw.timestamp_ns;
        next_encode_ns = NextEncodeDeadline(next_encode_ns, frame_ns, raw.timestamp_ns);
        if (raw.timestamp_ns < next_encode_ns) continue;
        next_encode_ns += frame_ns;

        const uint64_t produced = frame_count_.load() + 1;
        SampleContent(raw, produced);
        const bool encoded = encoder_.EncodeFrame(raw.data, raw.stride, raw.width, raw.height, raw.timestamp_ns,
            [this](EncodedPacket pkt) {
                if (auto writer = std::atomic_load(&manual_writer_))
                    writer->PushVideo(pkt.data.data(), pkt.data.size(), pkt.pts,
                        pkt.is_keyframe, pkt.generation, pkt.wall_time_ns / 100);
                ring_->Push(std::move(pkt));
            });

        if (encode_failures.OnEncodeResult(encoded)) {
            encoder_failed = true;
            SetCaptureFailureReason("The video encoder stopped accepting frames.");
            break;
        }
        if (encoded) frame_count_.fetch_add(1);
    }

    backend_->Shutdown();
    backend_.reset();
    if (encoder_failed || !running_.load() || cfg_.portal_window || cfg_.target_xid) {
        std::lock_guard<std::mutex> lock(codec_mutex_);
        stream_generation_ = 0;
        encoder_.Close();
        nvenc_active_.store(false);
    }
    if (running_.load() && (cfg_.portal_window || cfg_.target_xid)) return GenerationEnd::FailedForGood;
    std::cout << "[Capture] Loop exited. Frames: " << frame_count_.load() << std::endl;
    return running_.load() ? GenerationEnd::Failed : GenerationEnd::Stopped;
}

bool CaptureEngine::MarkHighlight(
    const std::string& marker_id, int64_t out_point_ns) {
    if (!ring_ || !running_.load(std::memory_order_acquire)) return false;
    CapturedHighlightMark mark;
    if (!ring_->MarkHighlight(marker_id, out_point_ns, &mark)) return false;
    if (auto writer = std::atomic_load(&manual_writer_))
        writer->PushHighlight(marker_id, mark.pts, mark.generation);
    return true;
}

bool CaptureEngine::StartManualRecording(const std::string& path, std::string& error) {
    std::lock_guard<std::mutex> lock(codec_mutex_);
    if (std::atomic_load(&manual_writer_)) {
        error = "A recording is already running.";
        return false;
    }
    if (!(capture_health_flags_.load() & CAPTURE_HEALTH_ACTIVE) || !stream_generation_ || stream_config_.codec_extradata.empty() || paused_.load()) {
        error = "The capture stream is not ready for recording.";
        return false;
    }
    const int fd = open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0) {
        error = std::string("Could not create recording: ") + std::strerror(errno);
        return false;
    }
    close(fd);
    ContinuousRecordingAudioConfig audio;
    if (audio_.HasStream())
        audio = {AudioCapture::kSampleRate, AudioCapture::kChannels, {}, "pcm_f32le"};
    auto writer = std::make_shared<ContinuousRecordingWriter>();
    if (!writer->Start(path, stream_config_, audio, stream_generation_, cfg_.audio_enabled)) {
        error = writer->LastError();
        unlink(path.c_str()); // Start failed before accepting media.
        return false;
    }
    manual_generation_ = stream_generation_;
    std::atomic_store(&manual_writer_, std::move(writer));
    encoder_.RequestKeyframe();
    return true;
}

bool CaptureEngine::StopManualRecording(std::string& error) {
    if (cfg_.program_audio)
        programs_.Flush(std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
    auto writer = std::atomic_exchange(&manual_writer_, std::shared_ptr<ContinuousRecordingWriter>{});
    if (!writer) {
        error = "No recording is running.";
        return false;
    }
    const bool ok = writer->Stop();
    if (!ok) {
        error = writer->LastError();
        if (error.empty()) error = "The recording ended before its first keyframe.";
    }
    return ok;
}

bool CaptureEngine::PollManualRecordingFailure(std::string& error) {
    auto writer = std::atomic_load(&manual_writer_);
    if (!writer) return false;
    {
        std::lock_guard<std::mutex> lock(codec_mutex_);
        if (stream_generation_ == manual_generation_ && !writer->HasFailed())
            return false;
    }
    StopManualRecording(error);
    if (error.empty()) error = GetCaptureFailureReason();
    if (error.empty()) error = "The capture stream changed. Completed recording fragments remain on disk.";
    return true;
}

void CaptureEngine::SampleContent(const RawFrame& frame, uint64_t produced_frame) {
    // 16x9 sparse samples once per configured second: 144 pixels, no retained
    // image, no logging and no full-frame scan. Repeated normal imagery is
    // allowed; only sustained black-like/uniform samples become suspect.
    if (!frame.data || frame.width == 0 || frame.height == 0 ||
            frame.stride < frame.width * 4)
        return;
    const uint64_t cadence = std::max<uint32_t>(1, cfg_.fps);
    if (produced_frame % cadence != 0) return;

    constexpr uint32_t kColumns = 16;
    constexpr uint32_t kRows = 9;
    constexpr uint32_t kCount = kColumns * kRows;
    uint64_t sum = 0;
    uint64_t sum_sq = 0;
    for (uint32_t row = 0; row < kRows; ++row) {
        const uint32_t y = std::min(
            frame.height - 1, ((2 * row + 1) * frame.height) / (2 * kRows));
        for (uint32_t column = 0; column < kColumns; ++column) {
            const uint32_t x = std::min(
                frame.width - 1, ((2 * column + 1) * frame.width) / (2 * kColumns));
            const uint8_t* pixel = frame.data +
                static_cast<size_t>(y) * frame.stride + x * 4;
            const uint32_t luma =
                (19u * pixel[0] + 183u * pixel[1] + 54u * pixel[2]) >> 8;
            sum += luma;
            sum_sq += luma * luma;
        }
    }
    const float mean = static_cast<float>(sum) / kCount;
    const float variance = std::max(
        0.0f, static_cast<float>(sum_sq) / kCount - mean * mean);
    const bool suspicious_sample =
        (mean <= 8.0f && variance <= 6.0f) || variance <= 2.0f;
    const uint32_t streak = suspicious_sample
        ? content_suspicious_streak_.fetch_add(1) + 1
        : 0;
    if (!suspicious_sample) content_suspicious_streak_.store(0);

    content_luma_mean_.store(mean);
    content_luma_variance_.store(variance);
    content_sample_sequence_.fetch_add(1);
    uint32_t flags = capture_health_flags_.load();
    if (streak >= 12) flags |= CAPTURE_HEALTH_CONTENT_SUSPECT;
    else flags &= ~CAPTURE_HEALTH_CONTENT_SUSPECT;
    capture_health_flags_.store(flags);
}

// write_pcm_wav — writes IEEE float32 WAV file

static void write_pcm_wav(const std::string& path,
                            const std::vector<float>& pcm,
                            int sample_rate, int channels) {
    FILE* f = fopen(path.c_str(), "wb");
    if (!f) return;

    uint32_t data_bytes  = (uint32_t)(pcm.size() * sizeof(float));
    uint32_t file_size   = 36 + data_bytes;

    // RIFF header
    fwrite("RIFF", 1, 4, f);
    fwrite(&file_size,  4, 1, f);
    fwrite("WAVE", 1, 4, f);

    // fmt chunk — IEEE float PCM (format tag 3)
    fwrite("fmt ", 1, 4, f);
    uint32_t fmt_size    = 16;
    uint16_t audio_fmt   = 3;
    uint16_t ch          = (uint16_t)channels;
    uint32_t sr          = (uint32_t)sample_rate;
    uint32_t byte_rate   = sr * ch * 4;
    uint16_t block_align = (uint16_t)(ch * 4);
    uint16_t bits        = 32;
    fwrite(&fmt_size,    4, 1, f);
    fwrite(&audio_fmt,   2, 1, f);
    fwrite(&ch,          2, 1, f);
    fwrite(&sr,          4, 1, f);
    fwrite(&byte_rate,   4, 1, f);
    fwrite(&block_align, 2, 1, f);
    fwrite(&bits,        2, 1, f);

    // data chunk
    fwrite("data", 1, 4, f);
    fwrite(&data_bytes, 4, 1, f);
    fwrite(pcm.data(), sizeof(float), pcm.size(), f);
    fclose(f);
}

// CaptureEngine::SaveClip

bool CaptureEngine::SaveClip(const std::string& path, uint32_t duration_sec,
                               SharedMemoryLayout* shm,
                               std::string* error_message,
                               uint64_t end_monotonic_ns) try {
    if (replay_storage_ && !replay_storage_->healthy()) {
        if (error_message) *error_message = replay_storage_->failure();
        return false;
    }
    const uint32_t health = capture_health_flags_.load();
    if (!ring_ || !running_.load() || paused_.load() ||
            (health & (CAPTURE_HEALTH_BACKEND_FAILED |
                       CAPTURE_HEALTH_RECOVERING |
                       CAPTURE_HEALTH_PAUSED))) {
        std::cerr << "[SaveClip] Refused because capture is not producing frames"
                  << std::endl;
        if (error_message)
            *error_message = "Capture is not receiving new frames; restart capture before saving";
        return false;
    }

    auto save_lease = replay_storage_->BeginSave();
    if (!save_lease) {
        if (error_message) *error_message = "Another replay clip is being saved. Wait for it to finish before saving again.";
        return false;
    }
    if (duration_sec > std::numeric_limits<uint32_t>::max() / 1000u) {
        if (error_message) *error_message = "Requested save duration is too large";
        return false;
    }
    const bool anchored = end_monotonic_ns != 0;
    if (anchored && (duration_sec == 0 || duration_sec > effective_buffer_seconds_)) {
        if (error_message)
            *error_message = "The replay buffer cannot retain the requested clip length "
                             "plus additional seconds. Choose a shorter clip.";
        return false;
    }
    if (effective_buffer_seconds_ < cfg_.buffer_seconds)
        duration_sec = std::min(duration_sec, effective_buffer_seconds_);
    const uint32_t duration_ms = duration_sec * 1000;
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        if (error_message) *error_message = "Capture clock is unavailable";
        return false;
    }
    if (ts.tv_sec < 0
        || static_cast<uint64_t>(ts.tv_sec)
            > static_cast<uint64_t>(std::numeric_limits<int64_t>::max()) / 1'000'000'000ULL) {
        if (error_message) *error_message = "Capture clock value is out of range";
        return false;
    }
    const int64_t now_ns =
        static_cast<int64_t>(ts.tv_sec) * 1'000'000'000LL + ts.tv_nsec;
    if (anchored && end_monotonic_ns > static_cast<uint64_t>(now_ns)) {
        if (error_message) *error_message = "The requested clip time is invalid.";
        return false;
    }
    const int64_t save_end_ns = anchored ? static_cast<int64_t>(end_monotonic_ns) : now_ns;
    const auto publish_timeout = std::chrono::milliseconds(
        std::max<uint32_t>(100, 3000 / std::max<uint32_t>(cfg_.fps, 1)));
    if (!ring_->WaitUntilPublished(save_end_ns, publish_timeout) && anchored) {
        if (error_message)
            *error_message = "Capture did not reach the requested end of the additional seconds.";
        return false;
    }
    auto video_snapshot = ring_->TakeSnapshot(duration_ms, save_end_ns, anchored);
    const auto& video_packets = video_snapshot.packets;

    if (video_packets.empty()) {
        std::cerr << "[SaveClip] No video packets in buffer" << std::endl;
        if (error_message)
            *error_message = "Nothing to save: the replay buffer contains no video packets";
        return false;
    }
    if (anchored) {
        const int64_t boundary_tolerance_ns = std::max<int64_t>(
            250'000'000, 2'000'000'000LL / std::max<uint32_t>(cfg_.fps, 1));
        const int64_t start_ns = save_end_ns - static_cast<int64_t>(duration_ms) * 1'000'000;
        if (!video_snapshot.full_history
            || video_snapshot.presentation_start_ns > start_ns + boundary_tolerance_ns
            || video_snapshot.presentation_end_ns < save_end_ns - boundary_tolerance_ns) {
            if (error_message)
                *error_message = "The full requested time range is no longer available. "
                                 "Wait for the replay buffer to fill or choose a shorter clip.";
            return false;
        }
    }

    EncodedVideoConfig config;
    {
        std::lock_guard<std::mutex> lock(codec_mutex_);
        if (!stream_generation_ || stream_generation_ != video_packets.front().generation) {
            if (error_message) *error_message = "The capture stream changed while saving the replay.";
            return false;
        }
        config = stream_config_;
    }

    // Get audio segment
    int64_t presentation_span_ns = 0;
    if (!CheckedSignedSubtract(
            video_snapshot.presentation_end_ns,
            video_snapshot.presentation_start_ns,
            presentation_span_ns)
        || presentation_span_ns < 0
        || presentation_span_ns > std::numeric_limits<int64_t>::max() - 999'999) {
        if (error_message) *error_message = "Video presentation interval is invalid";
        return false;
    }
    const uint64_t audio_duration_ms_u = static_cast<uint64_t>(
        std::max<int64_t>(1, (presentation_span_ns + 999'999) / 1'000'000));
    if (audio_duration_ms_u > std::numeric_limits<uint32_t>::max()) {
        if (error_message) *error_message = "Video presentation interval is too long";
        return false;
    }
    const uint32_t audio_duration_ms = static_cast<uint32_t>(audio_duration_ms_u);
    auto audio_snapshot = audio_.TakeSnapshot(
        video_snapshot.presentation_end_ns, audio_duration_ms);
    auto mic_snapshot = microphone_.TakeSnapshot(video_snapshot.presentation_end_ns, audio_duration_ms);
    std::vector<LabeledReplayAudio> device_snapshots;
    for (const auto& device : devices_) {
        auto snapshot = device.capture->TakeSnapshot(video_snapshot.presentation_end_ns, audio_duration_ms);
        if (snapshot.frames) device_snapshots.push_back({device.label, std::move(snapshot)});
    }
    if (cfg_.program_audio)
        programs_.AppendSnapshots(video_snapshot.presentation_end_ns, audio_duration_ms, device_snapshots);
    size_t largest_packet = 0;
    for (const auto& packet : video_packets)
        largest_packet = std::max(largest_packet, packet.byte_size());
    ReplayMemoryReservation mux_memory(replay_storage_->memory_budget(), ReplayMemoryUse::Save);
    // One video payload and possible format conversion, plus AAC workspace.
    if (!mux_memory.Grow(2 * largest_packet + kReplayMiB * (1 + device_snapshots.size()))) throw std::bad_alloc();

    // Write per-category WAVs when multiband is active.
    // Python reads these, mixes with preset volumes, and deletes them.
    if (cfg_.multiband_enabled) {
        for (const auto& cat_cfg : cfg_.audio_categories) {
            std::vector<float> pcm = multi_audio_.ExtractSegment(
                cat_cfg.name,
                video_snapshot.presentation_end_ns,
                audio_duration_ms);
            if (pcm.empty()) continue;
            // Derive WAV path: strip extension, append _<sinkname>.wav
            // cat_cfg.sink_name already starts with "fthr_" (e.g. "fthr_game"),
            // so the result is "<base>_fthr_game.wav" — matching what the Python
            // mixer looks for in _multiband_mux_worker.
            std::string wav_path = path;
            size_t dot = wav_path.rfind('.');
            if (dot != std::string::npos) wav_path = wav_path.substr(0, dot);
            wav_path += "_" + cat_cfg.sink_name + ".wav";
            write_pcm_wav(wav_path, pcm,
                          AudioMultiCapture::kSampleRate,
                          AudioMultiCapture::kChannels);
        }
    }

    return save_clip_to_file(
        path,
        video_packets,
        video_snapshot.presentation_start_pts,
        {},
        AudioCapture::kSampleRate,
        AudioCapture::kChannels,
        config.codec_extradata,
        cfg_.fps,
        config.width,
        config.height,
        ToAvCodecId(config.codec),
        shm,
        error_message,
        cfg_.separate_audio_enabled,
        cfg_.bitrate_kbps,
        video_snapshot.highlights,
        &audio_snapshot,
        video_snapshot.capture_timeline,
        &mic_snapshot, &device_snapshots
    );
} catch (const std::bad_alloc&) {
    if (error_message) *error_message = "The replay RAM budget cannot accommodate this save.";
    return false;
}

// CaptureEngine::Reconfigure — hot-swap codec/preset without full reinit

void CaptureEngine::Reconfigure(uint32_t codec_pref, int preset) {
    Shutdown();   // stops thread, deletes ring_, stops audio
    cfg_.codec_pref = static_cast<CodecPref>(codec_pref);
    cfg_.preset     = preset;
    if (cfg_.preset < 1) cfg_.preset = 1;
    if (cfg_.preset > 7) cfg_.preset = 7;
    nvenc_active_.store(false);
    { std::lock_guard<std::mutex> lk(codec_mutex_); active_codec_.clear(); }
    const auto config = cfg_;
    Initialize(config);
}

// CaptureEngine::GetAudioMappingsJson

static std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 4);
    for (unsigned char c : s) {
        if      (c == '"')  out += "\\\"";
        else if (c == '\\') out += "\\\\";
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c == '\t') out += "\\t";
        else if (c < 0x20)  { char buf[8]; snprintf(buf, sizeof(buf), "\\u%04x", c); out += buf; }
        else                out += c;
    }
    return out;
}

std::string CaptureEngine::GetAudioMappingsJson() const {
    if (!cfg_.multiband_enabled) return "{}";
    auto maps = multi_audio_.GetCurrentMappings();
    std::string json = "{";
    bool first = true;
    for (auto& [app, cat] : maps) {
        if (!first) json += ",";
        json += "\"" + json_escape(app) + "\":\"" + json_escape(cat) + "\"";
        first = false;
    }
    json += "}";
    return json;
}

} // namespace fthr
