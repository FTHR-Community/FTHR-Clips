#pragma once

#include "shared_memory.h"
#include <utility>
#include <windows.h>

namespace fthr {

inline bool ReplayWatchdogSuspended(uint32_t health) noexcept {
    return (health & (CAPTURE_HEALTH_RECOVERING | CAPTURE_HEALTH_PAUSED)) != 0;
}

// Compact replay time is safe only for video-only protected-window capture.
// Audio producers and process-loopback correlation remain on raw QPC so a
// mixed generation never combines compact and uncompact coordinate systems.
constexpr bool ShouldUseCompactReplayPauseClock(
    bool focus_gated, bool audio_enabled, bool separate_audio_enabled) noexcept {
    return focus_gated && !audio_enabled && !separate_audio_enabled;
}

struct CaptureFocusTransition {
    bool paused = false;
    bool resumed = false;
    bool discard_queued_frames = false;
};

class CaptureFocusPolicy {
public:
    CaptureFocusTransition Observe(bool paused) noexcept {
        const CaptureFocusTransition result{paused, was_paused_ && !paused,
                                            paused || was_paused_};
        was_paused_ = paused;
        return result;
    }

private:
    bool was_paused_ = false;
};

// The capture thread owns and pumps this hook. Polling foreground state alone
// can miss a switch away from the game and back between two capture ticks.
class CaptureForegroundWatch {
public:
    explicit CaptureForegroundWatch(HWND target) noexcept : target_(target) {
        if (!target_ || active_) return;
        MSG message{};
        PeekMessageW(&message, nullptr, 0, 0, PM_NOREMOVE);
        active_ = this;
        hook_ = SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
            nullptr, &OnForeground, 0, 0, WINEVENT_OUTOFCONTEXT);
        if (!hook_) active_ = nullptr;
    }

    ~CaptureForegroundWatch() {
        if (hook_) {
            UnhookWinEvent(hook_);
            active_ = nullptr;
        }
    }

    CaptureForegroundWatch(const CaptureForegroundWatch&) = delete;
    CaptureForegroundWatch& operator=(const CaptureForegroundWatch&) = delete;

    bool Ready() const noexcept { return hook_ != nullptr; }

    bool TakeLoss() noexcept {
        if (!hook_) return false;
        MSG message{};
        while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
            DispatchMessageW(&message);
        }
        return std::exchange(focus_lost_, false);
    }

private:
    static void CALLBACK OnForeground(HWINEVENTHOOK hook, DWORD, HWND window,
        LONG, LONG, DWORD, DWORD) noexcept {
        if (active_ && hook == active_->hook_ && window != active_->target_)
            active_->focus_lost_ = true;
    }

    static inline thread_local CaptureForegroundWatch* active_ = nullptr;
    HWND target_ = nullptr;
    HWINEVENTHOOK hook_ = nullptr;
    bool focus_lost_ = false;
};

inline bool IsFreshForegroundImage(int64_t present_qpc, int64_t cutoff_qpc) noexcept {
    return cutoff_qpc > 0 && present_qpc > cutoff_qpc;
}

} // namespace fthr
