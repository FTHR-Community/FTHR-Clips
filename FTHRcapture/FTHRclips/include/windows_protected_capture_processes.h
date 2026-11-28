#pragma once

#include <windows.h>

namespace fthr {

inline bool CaptureExecutableMatches(const wchar_t* exe, const wchar_t* name) noexcept {
    return CompareStringOrdinal(exe, -1, name, -1, TRUE) == CSTR_EQUAL;
}

inline bool IsAntiCheatProtected(const wchar_t* exe) noexcept {
    constexpr const wchar_t* protected_executables[] = {
        L"valorant.exe",
        L"valorant-win64-shipping.exe",
        L"r5apex.exe",
        L"fortniteclient-win64-shipping.exe",
        L"rainbowsix.exe",
        L"rainbowsix_be.exe",
        L"escapefromtarkov.exe",
        L"destiny2.exe",
        L"tslgame.exe",
        L"thefinals.exe",
        L"deltaforceclient-win64-shipping.exe",
    };
    for (const auto* name : protected_executables) {
        if (CaptureExecutableMatches(exe, name)) return true;
    }
    return false;
}

inline bool IsObsGameCaptureExecutableEligible(const wchar_t* exe) noexcept {
    if (!exe || !*exe || IsAntiCheatProtected(exe)) return false;
    // CS2 Trusted Mode and the executable-specific GameCapture.Blocked entries
    // in the pinned OBS 32.1.2 compatibility.json. Destiny 2 is covered above.
    constexpr const wchar_t* excluded[] = {
        L"cs2.exe", L"gta-sa.exe", L"LeagueClientUx.exe",
        L"samp.exe", L"RobloxPlayerBeta.exe",
    };
    for (const auto* name : excluded) {
        if (CaptureExecutableMatches(exe, name)) return false;
    }
    return true;
}

inline bool IsObsGameCaptureClassEligible(const wchar_t* name) noexcept {
    if (!name || !*name) return false;
    // OBS matches window classes exactly, independently of the executable.
    return wcscmp(name, L"Chrome_WidgetWin_0") != 0
        && wcscmp(name, L"Chrome_WidgetWin_1") != 0
        && wcscmp(name, L"GAMINGSERVICESUI_HOSTING_WINDOW_CLASS") != 0;
}

inline bool IsObsGameCaptureWindowEligible(HWND window, const wchar_t* exe) noexcept {
    wchar_t name[256]{};
    return IsObsGameCaptureExecutableEligible(exe)
        && window && GetClassNameW(window, name, 256) > 0
        && IsObsGameCaptureClassEligible(name);
}

} // namespace fthr
