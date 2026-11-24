from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
AUDIO_CPP = (ROOT / 'FTHRcapture_linux/src/audio_capture.cpp').read_text(encoding='utf-8')
ENGINE_CPP = (ROOT / 'FTHRcapture_linux/src/capture_engine.cpp').read_text(encoding='utf-8')
BACKEND_CPP = (ROOT / 'FTHRcapture_linux/src/capture_backend.cpp').read_text(encoding='utf-8')
X11_CPP = (ROOT / 'FTHRcapture_linux/src/backend_x11.cpp').read_text(encoding='utf-8')
CMAKE = (ROOT / 'FTHRcapture_linux/CMakeLists.txt').read_text(encoding='utf-8')
MAIN_CPP = (ROOT / 'FTHRcapture_linux/src/main.cpp').read_text(encoding='utf-8')
UI_MAIN = (ROOT / 'FTHR_UI/main.py').read_text(encoding='utf-8')
SYSTEM_REPORT = (ROOT / 'tools/linux_system_report.sh').read_text(encoding='utf-8')


def test_auto_desktop_audio_resolves_default_sink_monitor():
    assert 'pa_context_get_server_info' in AUDIO_CPP
    assert 'pa_context_get_sink_info_by_name' in AUDIO_CPP
    assert 'monitor_source_name' in AUDIO_CPP
    assert 'source device (nullptr = default)' not in AUDIO_CPP
    assert 'source = nullptr' not in AUDIO_CPP


def test_audio_open_failure_is_synchronous_and_video_only_diagnostic_exists():
    start = AUDIO_CPP[AUDIO_CPP.index('bool AudioCapture::Start'):]
    assert start.index('stream_ = OpenStream(source_name)') < start.index('std::thread')
    assert 'pa_simple_new' in AUDIO_CPP[:AUDIO_CPP.index('bool AudioCapture::Start')]
    assert 'if (selected_stream_) break;' in AUDIO_CPP
    assert 'next_reopen' in AUDIO_CPP
    assert 'FTHR_STARTUP_WARNING: DESKTOP_AUDIO_UNAVAILABLE' in ENGINE_CPP


def test_audio_history_uses_configured_retention_and_shared_replay_storage():
    assert 'new EncodedRingBuffer(ring_ms, cfg.fps, replay_storage_)' in ENGINE_CPP
    assert ('audio_.Start(cfg.playback_sink, replay_storage_, '
            'effective_buffer_seconds_ + 5, source_callback(false))' in ENGINE_CPP)
    assert 'max_chunks_ = static_cast<size_t>(seconds) * 100' in AUDIO_CPP
    assert 'if (chunks_.size() >= max_chunks_) chunks_.pop_front()' in AUDIO_CPP
    assert 'auto payload = storage_->Push(bytes, size, silence)' in AUDIO_CPP


def test_multiband_request_is_ignored_at_native_boundary():
    assert 'cfg.multiband_enabled = false;' in MAIN_CPP
    assert 'arg_u32(argv, 13, 0) == 1' not in MAIN_CPP


def test_native_x11_is_enabled_but_never_used_as_xwayland_fallback():
    assert 'FTHR_X11_CAPTURE' in CMAKE
    option = CMAKE[CMAKE.index('option(FTHR_X11_CAPTURE'):]
    assert ' ON)' in option[:160]
    assert '#if FTHR_X11_CAPTURE' in BACKEND_CPP
    wayland_failure = BACKEND_CPP.index(
        'refusing XWayland/x11grab fallback')
    assert 'return nullptr;' in BACKEND_CPP[wayland_failure:wayland_failure + 600]
    # x11grab is a candidate only when there is no Wayland display at all;
    # the selection order lives in the policy unit the factory iterates.
    policy = (ROOT / 'FTHRcapture_linux/src/capture_backend_policy.cpp').read_text(encoding='utf-8')
    wayland_branch = policy[policy.index('if (has_wayland)'):
                            policy.index('return {BackendType::X11Grab}')]
    assert 'X11Grab' not in wayland_branch


def test_x11_shutdown_has_callback_and_process_escalation_boundaries():
    assert 'interrupt_callback.callback' in X11_CPP
    assert 'case fthr::CommandType::SHUTDOWN' in MAIN_CPP
    assert 'process.wait(timeout=2.0)' in UI_MAIN
    assert 'process.terminate()' in UI_MAIN
    assert 'process.kill()' in UI_MAIN
    assert 'process.wait(timeout=0.5)' in UI_MAIN


def test_linux_report_describes_native_x11_without_xwayland_claim():
    assert 'then x11grab' not in SYSTEM_REPORT
    assert 'native X11 x11grab' in SYSTEM_REPORT
    assert 'XWayland fallback is refused' in SYSTEM_REPORT


def test_engine_dies_with_its_launcher():
    # A UI killed without sending SHUTDOWN must not leave an orphan engine
    # holding the shared-memory name.
    assert 'prctl(PR_SET_PDEATHSIG, SIGTERM)' in MAIN_CPP
    assert MAIN_CPP.index('signal(SIGTERM, on_signal)') < MAIN_CPP.index('PR_SET_PDEATHSIG')

