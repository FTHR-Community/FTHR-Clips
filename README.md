<div align="center">

# FTHRClips

**Instant Replay, Recordings and Screenshots with easy sharing and editing tools built in, right on your Windows or Linux PC—local first.**
**FOR LINUX VERSION PULL REQUESTS PLEASE USE THE LINUX BRANCH**

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20experimental-lightgrey)](KNOWN_ISSUES.md)
[![Release](https://img.shields.io/github/v/release/FTHR-Community/FTHR-Clips?include_prereleases&label=latest)](https://github.com/FTHR-Community/FTHR-Clips/releases)
[![CI](https://github.com/FTHR-Community/FTHR-Clips/actions/workflows/ci.yml/badge.svg)](https://github.com/FTHR-Community/FTHR-Clips/actions/workflows/ci.yml)

*A local-first replay recorder: no account, no subscription, no required cloud.*

[Download](#download) · [Linux Setup](#linux-setup) · [Windows Setup](#windows-setup) · [Build from Source](#build-from-source) · [Report a Bug](https://github.com/FTHR-Community/FTHR-Clips/issues/new?template=bug_report.yml)

</div>

---

## What it does

FTHRClips run silently in the background capturing your game and when you press a hotkey it saves the clip. But unlike other applications FTHRClips is built to protect your privacy and doesn't depend on a network connection.

---

## Features

| Category | Feature |
|----------|---------|
| **Capture** | GPU-accelerated recording via NVENC / AMF / QSV (CPU OpenH264 fallback) |
| **Capture** | Crash-resilient manual recordings written directly as fragmented MP4 with live AAC; no stop-time re-encode or whole-file remux |
| **Capture** | Configurable replay history up to 5 minutes and up to 240 FPS; Low, Medium, High, or custom bitrate |
| **Capture** | H.264, HEVC and AV1 selection; Windows uses backend-defined presets |
| **Capture** | Monitor selection and scaling modes |
| **Hotkeys** | Global hotkeys via Hyprland binds (Linux) or system hooks (Windows); Windows supports controller chords |
| **Hotkeys** | Save clip · Start/stop · Dismiss notification |
| **Audio** | System-output and microphone tracks; Windows 11 per-app stems are code-ready but still require hardware qualification (aka we fucked up and it didn't work)|
| **Audio** | Windows replay clips: one playback device, per-program tracks or up to four named playback-device tracks; continuous recordings retain the system mix |
| **Post-processing** | Watermark overlay |
| **Post-processing** | Webcam overlay (picture-in-picture) |
| **Post-processing** | Windows third-party keyboard window overlay with live chroma-key color picking and intensity control |
| **Game detection** | Auto-detects game window, prompts to switch capture focus |
| **Settings** | Presets — save/load/delete full configuration snapshots |
| **Plugins** | Install local ZIP themes, export presets, and optional features such as Gary Mode in Settings; [create a plugin](docs/plugins.md) |
| **Clip browser** | Thumbnail grid, linked-folder protection, trim editor and transactional export |
| **Upload** | Optional, consent-installed Catbox or Lustful uploader; Lustful hardware identity is a second install |
| **Packaging** | Windows installer and experimental Linux AppImage build paths |

---

## Download

you can download a ready installer or app image right on our downloads page
[downloads.fthrclips.com](https://downloads.fthrclips.com)
or compile the code yourself with this repo.


## Linux Setup

```bash
cd FTHR-Clips
bash build_linux.sh
chmod +x build_output/FTHRClips-2.1.4-x86_64.AppImage
./build_output/FTHRClips-2.1.4-x86_64.AppImage
```

The generated AppImage is ignored by Git. A successful WSL2 package build and
extraction check proves artifact structure only; it does not replace capture,
audio, hotkey, or multi-monitor qualification on a native Linux desktop.

On Hyprland, the app generates bindings to its private Unix socket. On desktops
with a GlobalShortcuts portal, the compositor manages the bindings. Other
desktops can use the commands shown in Settings → Hotkeys.

Use **Record** to start a manual recording. The replay shortcut can still save a
clip while the recording is in progress. On desktops with a window-capable
ScreenCast portal, **Source → Window / Game** opens the desktop's window picker.

**Requirements:**
- A Wayland compositor exposing `wlr-screencopy` or
  `ext-image-copy-capture`, or an `org.freedesktop.portal.ScreenCast` backend
  with PipeWire and D-Bus (for KDE/KWin, `xdg-desktop-portal-kde`), or a native
  X11 session
- `nc` (netcat) for socket-based hotkeys
- `grim` for direct Wayland screenshots, or a desktop Screenshot portal
- PulseAudio or PipeWire's PulseAudio compatibility layer; FTHR records the
  selected output sink's monitor source, or the system default
- NVIDIA GPU recommended. AMD/Intel Linux runtime support is not qualified.
- `xdotool` required on KDE/GNOME for game detection — `sudo pacman -S xdotool`
- `xrandr` is required for exact selected-monitor geometry on native X11 —
  install `xorg-xrandr` (Arch) or `x11-xserver-utils` (Debian/Ubuntu)

Native X11 capture is source-integrated but remains experimental until a real
X11 desktop passes the 30/60-second visual, monitor, performance and shutdown
qualification. FTHR resolves the chosen connector through RandR and runs
FFmpeg/XCB only in the already-isolated native engine process; the UI applies a
fixed terminate/kill/reap deadline if an XCB reply ignores the normal interrupt
callback. XWayland is deliberately not used as a fallback for unsupported
Wayland compositors because it can expose a black root window.

On Wayland the engine tries `wlr-screencopy`, then
`ext-image-copy-capture`, then the ScreenCast portal. The portal-controlled
screen picker may appear on the first run; its owner-only restore token is kept
at `~/.fthr/portal_screencast_token` so later launches can reuse the selection.
Declining the picker produces one actionable capture failure instead of a
repeated picker loop. This portal path captures video only: screenshots still
use `grim`, and the picker—not the in-app monitor setting—selects the screen.


---

## Windows Setup

Run a locally qualified `FTHRClips-Setup-<version>-x64.exe` and follow the setup steps. FTHRClips
installs for all users under Program Files and subsequent downloads of the same
product update or repair that installation rather than creating a second entry.
The uninstaller keeps clips, screenshots and exports. It keeps FTHR settings by
default as well; removing settings/cache is an explicit choice. Global hotkeys
work out of the box.

**Requirements:** Windows 10 version 1903+ or Windows 11. Native NVIDIA
H.264/HEVC/AV1 on a same-adapter display is the intended alpha cohort. Stall
mitigations are code-integrated and automated-tested, but the complete physical
qualification must be repeated after those fixes. AMD and Intel paths remain
hardware-unverified; hybrid or cross-adapter capture is not supported.

---

## Build from Source

### Linux

Dependencies: `cmake`, `gcc`, `ffmpeg`, `libpulse`, `wayland-protocols`, `python3 >= 3.11`, `PySide6`

> FTHR uses the FFmpeg bundled next to the capture engine, falling back to
> `ffmpeg` on your `PATH`. It no longer uses `imageio-ffmpeg`, whose bundled
> binary is a GPL build.

```bash
git clone https://github.com/FTHR-Community/FTHR-Clips.git
cd FTHR-Clips
bash build_linux.sh
```

The AppImage lands in `build_output/`.

### Windows

Visual Studio 2022 + Python 3.14. See [`BUILDING.md`](BUILDING.md) for the full walkthrough.

---

## Architecture

```
┌─────────────────────┐     Shared Memory (v4)       ┌────────────────────────┐
│   FTHR_UI (Python)  │ ◄─────────────────────────►  │  Native capture engine │
│   PySide6 frontend  │                              │  Windows: WGC + GPU    │
│   Consent / Queue   │                              │  Linux: Wayland/X11    │
│   Clip browser      │                              │  Platform audio input  │
└─────────────────────┘                              └────────────────────────┘
          │ JSON subprocess IPC
          ▼
┌─────────────────────┐       Lustful only       ┌────────────────────────┐
│ Optional Uploader   │ ───────────────────────► │ Optional Hardware ID   │
│ Catbox / Lustful    │   derived UUID only      │ local machine-ID read  │
└─────────────────────┘                          └────────────────────────┘
```

The native capture engine runs as a separate process and communicates with the
Python UI via shared memory. Windows uses WGC/DXGI capture with the selected
NVENC, AMF, or QSV encoder and WASAPI audio. Linux uses supported Wayland
capture protocols or native X11/RandR with FFmpeg and PulseAudio-compatible
audio. Platform hotkey activation is
forwarded by the UI through the same shared-memory command contract; Linux also
uses an owner-only Unix socket for compositor key bindings.

the uploader is separate from the main app and doesn't work unless deliberately installed.
Even after it installing it only connects when you allow it to.
please note that all clips uploaded to third party services fall under their terms and privacy policy:
`THIRD_PARTY_NOTICES.md`.

---

## Contributing

Issues and PRs are welcome. Please open an issue first for significant changes so we can discuss the approach.

- Run tests: `QT_QPA_PLATFORM=offscreen pytest tests/`
- Code style: standard Python (no formatter enforced yet)
- C++ style: match the existing code

AI-Generated Contributions

The use of generative AI when contributing to this repository is generally permitted with the following exceptions:

any AI-assisted contribution that affect any security-critical systems, privacy, data handling, encryption, authentication, update mechanisms, must be reviewed by a competent human contributor, gary does not count.

All creative work that is part of your contribution, including icons, illustrations, audio, music, and sound effects, must be fully created by human artists.
AI is a tool to assist, not a replacement for human creativity.

---

## License

**FTHRClips' own source code is licensed under the
[GNU General Public License v3](LICENSE) (`GPL-3.0-only`).** You may use,
study, modify, and redistribute it under those terms.

Copyright © 2026 FTHR Software. The program comes without warranty; see the
complete terms in [`LICENSE`](LICENSE).

Downloadable builds contain the GPLv3-licensed FTHR application together with
third-party components that retain their own licences:

| Component | Licence | Effect on the download |
|---|---|---|
| FFmpeg (dynamically linked) | LGPLv3 | Remains under LGPLv3; notices and source availability are required. |
| PySide6 / Shiboken (separate extension modules) | LGPLv3 option selected | Remains under LGPLv3 with replacement and relinking rights. |
| Qt 6 (separate shared libraries) | LGPLv3 option selected | Remains under LGPLv3 with replacement and relinking rights. |

The build uses PySide6 6.11.1 as its sole Qt binding and includes the LGPL text,
notices, exact source locations, and separately replaceable libraries. Bundled
media is either deterministically generated by the project under MIT or is the
hash-verified Oswald 4.103 font under OFL-1.1; the asset allowlist is
`tools/release_asset_manifest.json`.

Full details and every bundled component: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
Licence texts: [`licenses/`](licenses/), also installed alongside the app.

---

## Documentation

| Document | What it is for |
|---|---|
| [`BUILDING.md`](BUILDING.md) | Building the app and both engines, on Windows and Linux |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Tree layout, entry points, the shared-memory contract, conventions |
| [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) | What is broken, unverified or missing — read before filing a bug |
| [Recording reliability changes](docs/recording-reliability-2026-09-16.md) | Manual recording, faster finalization, focus recovery, and validation results |
| [`SECURITY.md`](SECURITY.md) | Reporting a security issue |
| [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) | Every bundled component and its licence |


## Transparency
Note about AI usage

AI tools were used to review and edit parts of the code. (also the comments cuz I'm lazy)

NONE of the assets used on both app and website were created with AI.

All changes made by AI were reviewed/corrected by human contributors.
