#include "capture_engine.h"
#include "audio_devices.h"
#include "capture_config_limits.h"
#include "shared_memory.h"
#include <algorithm>
#include <sstream>
#include <charconv>
#include <chrono>
#include <iostream>
#include <cstdlib>
#include <cstring>
#include <csignal>
#include <unistd.h>
#include <sys/prctl.h>

#if FTHR_X11_CAPTURE
extern "C" {
#include <libavdevice/avdevice.h>
#include <libavformat/avformat.h>
}
#endif

// Signal handling for clean shutdown

static volatile sig_atomic_t g_quit = false;
static void on_signal(int) { g_quit = true; }

static void publish_manual_result(fthr::SharedMemoryLayout* layout, fthr::ResponseType response,
                                  const std::string& detail) {
    fthr::set_engine_string(layout, detail);
    layout->engine_response = static_cast<uint32_t>(response);
}

// Argv parsing helpers

static uint32_t arg_u32(char** argv, int idx, uint32_t def) {
    if (!argv[idx] || argv[idx][0] == '\0') return def;
    long v = strtol(argv[idx], nullptr, 10);
    return (v < 0) ? def : static_cast<uint32_t>(v);
}


int main(int argc, char* argv[]) {
    // Keep positional arguments aligned with the UI and Windows engine.
    // See docs/engine-startup.md for platform differences and reserved slots.

    if (argc == 5 && std::strcmp(argv[1], "--preview-microphone") == 0) {
        const bool listen = std::strcmp(argv[3], "listen") == 0;
        if (!listen && std::strcmp(argv[3], "meter") != 0) return 1;
        return fthr::PreviewMicrophone(argv[2], listen, std::min(200u, arg_u32(argv, 4, 100)));
    }
    if (argc == 3 && std::strcmp(argv[1], "--probe-encoder") == 0) {
        if (std::strcmp(argv[2], "--audio-exclusions-capability") == 0)
            std::cout << "FTHR_AUDIO_EXCLUSIONS_CAPABILITY_V1" << std::endl;
        else if (std::strcmp(argv[2], "--audio-backup-capability") == 0)
            std::cout << "FTHR_AUDIO_BACKUP_CAPABILITY_V1" << std::endl;
#if FTHR_X11_CAPTURE
        else if (std::strcmp(argv[2], "--x11-display-capture-capability") == 0) {
            avdevice_register_all();
            if (!av_find_input_format("x11grab")) return 1;
            std::cout << "FTHR_X11_DISPLAY_CAPTURE_CAPABILITY_V1" << std::endl;
        }
#endif
        else return 1;
        return 0;
    }
    if (argc == 2 && (std::strcmp(argv[1], "--list-playback-devices") == 0
                      || std::strcmp(argv[1], "--list-microphones") == 0)) {
        std::vector<fthr::AudioEndpoint> endpoints;
        std::string error;
        const bool ok = std::strcmp(argv[1], "--list-microphones") == 0
            ? fthr::EnumerateMicrophones(&endpoints, &error)
            : fthr::EnumeratePlaybackSinks(&endpoints, &error);
        std::cout << (ok ? fthr::FormatEndpointListJson(endpoints)
                         : fthr::FormatEndpointListError(error)) << std::endl;
        return ok ? 0 : 1;
    }
    const pid_t launcher = getppid();
    const char* supervisor = std::getenv("FTHR_SUPERVISOR_PID");
    // The GUI finalizes active recordings before requesting engine shutdown.
    const bool supervised = supervisor && std::to_string(launcher) == supervisor;
    signal(SIGINT, supervised ? SIG_IGN : on_signal);
    signal(SIGTERM, on_signal);
    if (prctl(PR_SET_PDEATHSIG, SIGTERM) == 0 && getppid() != launcher) return 0;

    fthr::CaptureConfig cfg{};
    for (int i = 1; i < argc; ++i) {
        if (std::strcmp(argv[i], "--audio-exclusions") == 0) {
            if (++i >= argc || !argv[i][0]) return 1;
            std::istringstream names(argv[i]);
            std::string name;
            while (std::getline(names, name, '|')) {
                if (name.empty() || name.size() > 128 || cfg.excluded_programs.size() >= 64 ||
                    name.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789 ._+()'-") != std::string::npos)
                    return 1;
                cfg.excluded_programs.insert(name);
            }
            --i;
        } else if (std::strcmp(argv[i], "--keep-system-audio-backup") == 0) {
            if (i + 1 >= argc || std::strcmp(argv[i + 1], "0") != 0) return 1;
            cfg.keep_audio_backup = false;
        } else if (std::strcmp(argv[i], "--capture-cursor") == 0) {
            if (i + 1 >= argc || (std::strcmp(argv[i + 1], "0") != 0
                                && std::strcmp(argv[i + 1], "1") != 0)) {
                std::cerr << "FTHR_STARTUP_ERROR: --capture-cursor requires 0 or 1"
                          << std::endl;
                return 1;
            }
            cfg.capture_cursor = std::strcmp(argv[i + 1], "1") == 0;
        } else continue;
        // Remove named capture arguments before the replay parser consumes its
        // named tail and the legacy positional arguments are interpreted.
        for (int j = i; j + 2 < argc; ++j) argv[j] = argv[j + 2];
        argc -= 2;
        argv[argc] = nullptr;
        --i;
    }
    std::string replay_storage_error;
    if (!fthr::ParseReplayStorageArgs(argc, argv, cfg.replay_storage, replay_storage_error)) {
        std::cerr << "FTHR_STARTUP_ERROR: " << replay_storage_error << std::endl;
        return 1;
    }
    cfg.fps            = (argc > 1) ? arg_u32(argv, 1, 60)     : 60;
    cfg.buffer_seconds = (argc > 2) ? arg_u32(argv, 2, 30)     : 30;
    cfg.target_width   = (argc > 3) ? arg_u32(argv, 3, 0)      : 0;
    cfg.target_height  = (argc > 4) ? arg_u32(argv, 4, 0)      : 0;
    cfg.bitrate_kbps   = (argc > 5) ? arg_u32(argv, 5, 16000)  : 16000;
    // argv[6] = legacy reserved budget slot (ignored unless a mode is selected).
    if (cfg.replay_storage.mode != fthr::ReplayStorageMode::Legacy && argc > 6)
        cfg.max_buffer_mb = std::clamp(arg_u32(argv, 6, 2048), 64u, 16384u);
    if (argc > 7 && std::strcmp(argv[7], "0") != 0) {
        if (std::strcmp(argv[7], "1") != 0) {
            std::cerr << "FTHR_STARTUP_ERROR: Window capture requires selection in the desktop portal." << std::endl;
            return 1;
        }
        if (argc > 8 && std::strcmp(argv[8], "0") != 0) {
            const char* end = argv[8] + std::strlen(argv[8]);
            const auto xid = std::from_chars(argv[8], end, cfg.target_xid);
            const char* session = std::getenv("XDG_SESSION_TYPE");
            if (xid.ec != std::errc{} || xid.ptr != end || !cfg.target_xid ||
                std::getenv("WAYLAND_DISPLAY") || (session && std::strcmp(session, "wayland") == 0)) {
                std::cerr << "FTHR_STARTUP_ERROR: Select this window through the desktop portal." << std::endl;
                return 1;
            }
        } else {
            cfg.portal_window = true;
        }
    }
    cfg.scaling_mode   = (argc > 9) ? arg_u32(argv, 9, 0)      : 0;
    cfg.target_output  = (argc > 10 && argv[10] && argv[10][0]) ? argv[10] : "";
    cfg.codec_pref = static_cast<fthr::CodecPref>(
        (argc > 11) ? arg_u32(argv, 11, 0) : 0);
    cfg.preset     = (argc > 12) ? static_cast<int>(arg_u32(argv, 12, 4)) : 4;
    if (cfg.preset < 1) cfg.preset = 1;
    if (cfg.preset > 7) cfg.preset = 7;
    cfg.multiband_enabled = false;
    cfg.separate_audio_enabled = (argc > 23) && (arg_u32(argv, 23, 0) != 0);
    cfg.audio_enabled = !((argc > 14) && (arg_u32(argv, 14, 1) == 0));
    cfg.microphone_source = argc > 15 && std::strcmp(argv[15], "0") != 0 ? argv[15] : "";
    cfg.microphone_gain = argc > 16 ? std::min(200u, arg_u32(argv, 16, 100)) : 100;
    cfg.microphone_mono = argc > 25 && arg_u32(argv, 25, 0);
    cfg.playback_sink = argc > 24 && argv[24] ? argv[24] : "";
    if (argc > 26 && cfg.separate_audio_enabled) cfg.device_tracks = fthr::ParseAudioDeviceTracks(argv[26]);
    cfg.program_audio = argc > 27 && std::strcmp(argv[27], "1") == 0;
    if ((!cfg.keep_audio_backup || !cfg.excluded_programs.empty()) && !cfg.program_audio) return 1;
    if (cfg.program_audio) {
        cfg.separate_audio_enabled = true;
        cfg.device_tracks.clear();
    }
    if (const char* ui_pid = std::getenv("FTHR_AUDIO_UI_PID"))
        cfg.ui_pid = static_cast<uint32_t>(std::strtoul(ui_pid, nullptr, 10));
    cfg.encoder_pref = static_cast<fthr::EncoderPref>(
        (argc > 17) ? std::min<uint32_t>(arg_u32(argv, 17, 0), 4) : 0);

    if (cfg.fps            < 1)     cfg.fps            = 1;
    if (cfg.fps            > 360)   cfg.fps            = 360;
    if (cfg.buffer_seconds < 1)     cfg.buffer_seconds = 1;
    if (cfg.buffer_seconds > 900)   cfg.buffer_seconds = 900;
    cfg.bitrate_kbps = std::clamp(cfg.bitrate_kbps, fthr::capture_config_limits::kMinBitrateKbps,
                                  fthr::capture_config_limits::kMaxBitrateKbps);

    std::cout << "[FTHR] Linux capture engine starting" << std::endl;
    std::cout << "[FTHR] Capture cursor: " << (cfg.capture_cursor ? "on" : "off") << std::endl;
    std::cout << "[FTHR] fps=" << cfg.fps
              << " buffer=" << cfg.buffer_seconds << "s"
              << " enc=" << cfg.target_width << "x" << cfg.target_height
              << " bitrate=" << cfg.bitrate_kbps << "kbps"
              << " scaling=" << cfg.scaling_mode << std::endl;

    // Shared memory
    fthr::SharedMemory shm;
    if (!shm.Initialize("FTHR_SharedMemory_v4")) {
        std::cerr << "[FTHR] Shared memory init failed — exiting" << std::endl;
        return 1;
    }
    fthr::SharedMemoryLayout* layout = shm.GetLayout();

    // Capture engine
    fthr::CaptureEngine engine;
    if (!engine.Initialize(cfg)) {
        std::cerr << "[FTHR] CaptureEngine init failed — exiting" << std::endl;
        return 1;
    }

    // Signal the UI that we are ready
    layout->is_initialized  = true;
    layout->is_recording     = false;
    layout->cfg_bitrate_kbps = cfg.bitrate_kbps;
    layout->cfg_target_width = cfg.target_width;
    layout->cfg_target_height= cfg.target_height;
    layout->nvenc_active     = engine.IsNvencActive();
    memset(layout->active_codec, 0, sizeof(layout->active_codec));
    layout->multiband_enabled = false;
    memset(layout->active_audio_mappings, 0, sizeof(layout->active_audio_mappings));
    layout->cfg_codec_pref = static_cast<uint32_t>(cfg.codec_pref);
    layout->cfg_preset     = static_cast<uint32_t>(cfg.preset);
    layout->capture_health_flags = engine.GetCaptureHealthFlags()
        | fthr::CAPTURE_HEALTH_HIGHLIGHTS | fthr::CAPTURE_HEALTH_CLIP_BOUNDARY
        | fthr::CAPTURE_HEALTH_MANUAL_RECORDING;
    layout->capture_generation = engine.GetCaptureGeneration();
    layout->content_sample_sequence = 0;
    layout->content_suspicious_streak = 0;
    layout->content_luma_mean = 0.0f;
    layout->content_luma_variance = 0.0f;

    std::cout << "[FTHR] Ready. Waiting for commands..." << std::endl;

    // After a terminal capture failure the process lingers briefly so the
    // UI's status poll can observe BACKEND_FAILED and its reason before the
    // exit path reports a stopped engine instead.
    constexpr auto kFailurePublishGrace = std::chrono::milliseconds(2000);
    std::chrono::steady_clock::time_point capture_stopped_at{};
    bool failure_reason_published = false;
    std::string published_recovery_reason;
    bool manual_reply = false;

    // Command poll loop — same 20ms cadence as Windows version
    while (!g_quit) {
        auto cmd = static_cast<fthr::CommandType>(layout->ui_command);

        const auto pending = static_cast<fthr::ResponseType>(layout->engine_response);
        const bool owned_reply = pending == fthr::ResponseType::CLIP_SAVED
            || pending == fthr::ResponseType::ERROR_OCCURRED
            || (manual_reply && (pending == fthr::ResponseType::RECORDING_STARTED
                || pending == fthr::ResponseType::RECORDING_STOPPED))
            || pending == fthr::ResponseType::MANUAL_RECORDING_ERROR;
        if (cmd != fthr::CommandType::NONE && (!owned_reply
                || cmd == fthr::CommandType::MARK_HIGHLIGHT || cmd == fthr::CommandType::SHUTDOWN)) {
            // Copy payload before clearing the command slot. The UI may reuse
            // ui_string immediately after seeing NONE.
            char cmd_string[1024] = {};
            std::strncpy(cmd_string, layout->ui_string, sizeof(cmd_string) - 1);
            uint32_t cmd_param1 = layout->ui_param1;
            const uint64_t cmd_end_monotonic_ns =
                (static_cast<uint64_t>(layout->ui_param3) << 32) | layout->ui_param2;
            // RECONFIGURE_ENCODER also consumes configuration written by the
            // UI alongside the command. Copy both fields before clearing the
            // shared slot so the UI can immediately reuse it safely.
            uint32_t cmd_codec_pref = layout->cfg_codec_pref;
            uint32_t cmd_preset = layout->cfg_preset;
            layout->ui_command = static_cast<uint32_t>(fthr::CommandType::NONE);

            switch (cmd) {
            case fthr::CommandType::SAVE_CLIP:
            case fthr::CommandType::SAVE_CLIP_AT: {
                // Clear the previous save detail before queueing this request so a later
                // success cannot carry stale error text.
                fthr::set_engine_string(layout, "");

                // Acknowledge queueing immediately. SAVE_STARTED has no payload, and
                // engine_string was cleared before submission.
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::SAVE_STARTED);

                std::string out_path(cmd_string);
                uint32_t duration_sec = cmd_param1;
                if (duration_sec == 0) duration_sec = cfg.buffer_seconds;

                std::cout << "[FTHR] SAVE_CLIP -> " << out_path
                          << " (" << duration_sec << "s)" << std::endl;

                std::string save_error;
                const bool has_boundary = cmd == fthr::CommandType::SAVE_CLIP_AT;
                bool ok = false;
                if (has_boundary && cmd_end_monotonic_ns == 0) {
                    save_error = "The requested clip time is invalid.";
                } else {
                    ok = engine.SaveClip(out_path, duration_sec, layout, &save_error,
                                         has_boundary ? cmd_end_monotonic_ns : 0);
                }

                // Write the error detail before publishing ERROR_OCCURRED.
                if (!ok)
                    fthr::set_engine_string(
                        layout, save_error.empty()
                            ? "SaveClip failed: " + out_path
                            : save_error);
                layout->engine_response = ok
                    ? static_cast<uint32_t>(fthr::ResponseType::CLIP_SAVED)
                    : static_cast<uint32_t>(fthr::ResponseType::ERROR_OCCURRED);
                break;
            }

            case fthr::CommandType::GET_STATUS:
                // Write engine_param1 before publishing its response.
                layout->engine_param1 = engine.IsNvencActive() ? 1 : 0;
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::STATUS_UPDATE);
                break;

            case fthr::CommandType::MARK_HIGHLIGHT:
                if (!engine.MarkHighlight(std::string(cmd_string)))
                    std::cerr << "[FTHR] MARK_HIGHLIGHT rejected" << std::endl;
                // Fire-and-forget: preserve any existing response payload.
                break;

            case fthr::CommandType::RECONFIGURE_ENCODER: {
                uint32_t new_codec_pref = cmd_codec_pref;
                int      new_preset     = static_cast<int>(cmd_preset);
                if (new_preset < 1) new_preset = 1;
                if (new_preset > 7) new_preset = 7;

                std::cout << "[FTHR] RECONFIGURE_ENCODER  codec_pref="
                          << new_codec_pref << "  preset=" << new_preset << std::endl;

                engine.Reconfigure(new_codec_pref, new_preset);

                memset(layout->active_codec, 0, sizeof(layout->active_codec));
                layout->nvenc_active    = engine.IsNvencActive();
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::STATUS_UPDATE);
                break;
            }

            case fthr::CommandType::SET_RESOLUTION:
                layout->cfg_target_width  = layout->ui_param1;
                layout->cfg_target_height = layout->ui_param2;
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::STATUS_UPDATE);
                break;

            case fthr::CommandType::SET_QUALITY:
                layout->cfg_bitrate_kbps = layout->ui_param1;
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::STATUS_UPDATE);
                break;

            case fthr::CommandType::START_MANUAL_RECORDING:
            case fthr::CommandType::STOP_MANUAL_RECORDING: {
                std::string error;
                manual_reply = true;
                const bool start = cmd == fthr::CommandType::START_MANUAL_RECORDING;
                const bool ok = start ? engine.StartManualRecording(cmd_string, error)
                                      : engine.StopManualRecording(error);
                layout->is_recording = engine.IsManualRecording();
                publish_manual_result(layout, !ok
                    ? fthr::ResponseType::MANUAL_RECORDING_ERROR
                    : start ? fthr::ResponseType::RECORDING_STARTED
                            : fthr::ResponseType::RECORDING_STOPPED, error);
                break;
            }

            case fthr::CommandType::STOP_RECORDING:
                manual_reply = false;
                engine.SetPaused(true);
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::RECORDING_STOPPED);
                break;

            case fthr::CommandType::START_RECORDING:
                manual_reply = false;
                engine.SetPaused(false);
                layout->engine_response =
                    static_cast<uint32_t>(fthr::ResponseType::RECORDING_STARTED);
                break;

            case fthr::CommandType::SHUTDOWN:
                // Normal X11 shutdown first uses AVIOInterruptCB through
                // CaptureEngine::Shutdown(). If an XCB reply ignores that
                // callback, the UI's existing fixed process deadline still
                // terminates, kills and reaps this isolated engine process.
                std::cout << "[FTHR] SHUTDOWN requested" << std::endl;
                g_quit = 1;
                break;

            default:
                break;
            }
        }

        layout->frames_captured = engine.GetFrameCount();
        layout->nvenc_active    = engine.IsNvencActive();
        uint32_t health_flags = engine.GetCaptureHealthFlags();
        if ((health_flags & fthr::CAPTURE_HEALTH_BACKEND_FAILED) &&
                !failure_reason_published) {
            // Payload first: the UI reads engine_string as soon as it sees
            // the BACKEND_FAILED flag. engine_string is shared with save and
            // recording results, so wait until the UI has consumed any
            // pending response and hold the flag back until then.
            if (layout->engine_response ==
                    static_cast<uint32_t>(fthr::ResponseType::NONE)) {
                fthr::set_engine_string(layout, engine.GetCaptureFailureReason());
                failure_reason_published = true;
            } else {
                health_flags &= ~fthr::CAPTURE_HEALTH_BACKEND_FAILED;
            }
        } else if (!(health_flags & fthr::CAPTURE_HEALTH_BACKEND_FAILED)) {
            // A RECONFIGURE_ENCODER restart may fail again later.
            failure_reason_published = false;
            const std::string reason = (health_flags & fthr::CAPTURE_HEALTH_RECOVERING)
                ? engine.GetCaptureFailureReason() : std::string();
            if (reason != published_recovery_reason && layout->engine_response ==
                    static_cast<uint32_t>(fthr::ResponseType::NONE)) {
                fthr::set_engine_string(layout, reason);
                published_recovery_reason = reason;
            }
        }
        layout->capture_health_flags = health_flags
            | fthr::CAPTURE_HEALTH_HIGHLIGHTS | fthr::CAPTURE_HEALTH_CLIP_BOUNDARY
        | fthr::CAPTURE_HEALTH_MANUAL_RECORDING;
        layout->capture_generation = engine.GetCaptureGeneration();
        layout->content_sample_sequence = engine.GetContentSampleSequence();
        layout->content_suspicious_streak = engine.GetContentSuspiciousStreak();
        layout->content_luma_mean = engine.GetContentLumaMean();
        layout->content_luma_variance = engine.GetContentLumaVariance();
        if (!engine.IsCapturing()) {
            const auto now = std::chrono::steady_clock::now();
            if (capture_stopped_at == std::chrono::steady_clock::time_point{})
                capture_stopped_at = now;
            if (now - capture_stopped_at >= kFailurePublishGrace) {
                std::cerr << "[FTHR] Capture backend stopped; exiting engine"
                          << std::endl;
                break;
            }
        } else {
            capture_stopped_at = {};
        }
        // Keep active_codec in shared memory up to date
        const std::string& ac = engine.GetActiveCodec();
        if (!ac.empty()) {
            strncpy(layout->active_codec, ac.c_str(),
                    sizeof(layout->active_codec) - 1);
            layout->active_codec[sizeof(layout->active_codec) - 1] = '\0';
        }
        std::string recording_error;
        if (layout->engine_response == static_cast<uint32_t>(fthr::ResponseType::NONE)
                && engine.PollManualRecordingFailure(recording_error)) {
            layout->is_recording = false;
            publish_manual_result(layout, fthr::ResponseType::MANUAL_RECORDING_ERROR, recording_error);
        }
        layout->is_recording = engine.IsManualRecording();

        usleep(20000);  // 20ms poll, identical to Windows
    }

    std::cout << "[FTHR] Shutting down..." << std::endl;
    layout->is_initialized = false;
    engine.Shutdown();

    return 0;
}
