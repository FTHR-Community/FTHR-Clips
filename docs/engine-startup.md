# Native engine startup arguments

`FTHR_UI/main.py` launches the native engine with positional arguments. Keep
the UI's argument order and both native parsers aligned. Don't reuse retired
slots: older callers may still supply them.

The parsers are in `FTHRcapture/FTHRclips/src/main.cpp` and
`FTHRcapture_linux/src/main.cpp`. Positions below are `argv` indices; index 0
is the executable. Defaults apply when an argument is omitted.

| Position | Value | Default / meaning |
|---|---|---|
| 1 | Capture FPS | 60; supported range 1–360 |
| 2 | Replay duration | 30 seconds; supported range 1–900 |
| 3–4 | Output width, height | 0, 0 for native size |
| 5 | Video bitrate | 16,000 kbps; supported range 500–200,000 |
| 6 | Legacy raw-buffer budget | Legacy budget slot, default 2,048 MiB. Linux uses it with an explicit replay storage mode. |
| 7 | Capture mode | 0 desktop, 1 window on both platforms. |
| 8 | Target window | Decimal Windows HWND or native X11 window ID. Linux window mode with ID 0 requests the ScreenCast portal. |
| 9 | Scaling mode | 0 stretch, 1 fit with bars |
| 10 | Capture output | Windows: stable monitor device path. Wayland: output name. X11: UI-resolved `@x11:x,y,width,height`. |
| 11 | Codec preference | 0 auto, 1 H.264, 2 HEVC, 3 AV1. Windows auto resolves to H.264. |
| 12 | Encoder preset | 1–7, default 4; NVENC uses P1–P7 |
| 13 | Retired multiband slot | Ignored; the UI sends 0 |
| 14 | System audio | 1 enabled, 0 disabled |
| 15 | Microphone endpoint | Native Windows endpoint ID or Linux PulseAudio source name. Empty selects the default input. |
| 16 | Microphone input gain | 0–200 percent, default 100. |
| 17 | Encoder preference | 0 auto, 1 NVIDIA, 2 AMD, 3 Intel, 4 software |
| 18 | Crop enabled | Windows: 1 enables positions 19–22, default 0. Linux ignores it. |
| 19–22 | Crop x, y, width, height | Windows: normalized source coordinates, default 0, 0, 1, 1. Linux ignores them. |
| 23 | Audio layout | 0 combined, 1 separate tracks |
| 24 | Playback endpoint | Native Windows endpoint ID or Linux PulseAudio sink name. Empty selects the default output. |
| 25 | Microphone mono | 1 enables downmixing to mono. |
| 26 | Named devices | Up to four playback tracks encoded as `name;id` entries separated by pipes. |
| 27 | Program audio | 1 enables separate tracks for local playing programs. |

Windows resets out-of-range FPS, duration, and bitrate to their defaults;
Linux clamps them to the supported range. Both constrain the preset to 1–7.
Windows also validates output dimensions and crop geometry.

An encoder preference doesn't guarantee availability. Windows public-alpha
startup requires a supported hardware backend on the capture adapter. It
doesn't silently switch to raw replay or another adapter.

On native X11 the UI supplies the verified owner PID, executable and process start time using FTHR_X11_PID, FTHR_X11_EXE and FTHR_X11_START_TIME. The recorder checks the X-Resource PID and process metadata before binding the window’s backing pixmap.

Linux records the selected microphone and output in the native engine. A combined replay is mixed by the native muxer. Manual recordings use the recoverable recording writer and the UI finalizes their selected layout. Program mode accepts the named options --audio-exclusions and --keep-system-audio-backup 0. An exclusion also suppresses the full-system backup.
