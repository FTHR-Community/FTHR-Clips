# Set up FTHR Clips 2.1.4 on Linux

## Install and launch

Use the x86-64 AppImage on a graphical Linux desktop with glibc 2.35 or newer. Ubuntu 22.04 is the build baseline. Python, Qt, the recorder, the playback engine, FFmpeg and ffprobe are included.

1. Put `FTHRClips-2.1.4-x86_64.AppImage` and its matching `.sha256` file in the same folder. Open a terminal there.
2. Verify the download, install it in a stable location and launch it as your desktop user.

   ```bash
   sha256sum -c FTHRClips-2.1.4-x86_64.AppImage.sha256 &&
     install -Dm755 FTHRClips-2.1.4-x86_64.AppImage "$HOME/Applications/FTHRClips.AppImage" &&
     "$HOME/Applications/FTHRClips.AppImage"
   ```

   The checksum command should print `OK`. Stop if it reports a mismatch. If FUSE mounting is unavailable, launch the installed copy with `APPIMAGE_EXTRACT_AND_RUN=1 "$HOME/Applications/FTHRClips.AppImage"`.

3. To replace an older build, finish any recordings or exports, then quit FTHR from its power button or tray menu. Repeat the commands above with the new image and matching checksum. Settings live in `~/.fthr/`. New installations use the desktop Videos folder under `FTHR Clips`. Existing libraries keep their configured paths. Check **Settings → Storage** for the actual locations.

## Set up your desktop

| Session or feature | What to have running |
| --- | --- |
| KDE Plasma or GNOME on Wayland | PipeWire, the session D-Bus, `xdg-desktop-portal` and your desktop’s ScreenCast portal backend. Approve the screen or window in the desktop picker. Game detection and the **Manual games** window list read XWayland windows through Xlib, with `xdotool`/`xprop` or `wmctrl` as fallbacks. Native Wayland windows are not enumerated there. |
| Hyprland or another supported Wayland compositor | Direct output capture uses wlr-screencopy or ext-image-copy-capture. Window capture requires a window-capable ScreenCast portal. Direct output screenshots use `grim`. Desktops that provide a Screenshot portal can also offer an interactive picker. |
| Native X11 | `xrandr` for display capture. Local window capture uses the X server’s Composite and X-Resource extensions. A verified window can be used for **Game Profiles** and **Allowed games**. Executable matching is available on native X11. Profiles match the executable path, so games launched by the same Java binary share that identity. |
| Desktop sound and microphone | A running PulseAudio server or PipeWire with its PulseAudio compatibility service, plus permission to use the microphone in the desktop sound settings. |
| Optional features | A mapped controller and the SDL2 runtime for controller shortcuts. Netcat (`nc` with Unix socket support) for command-based shortcuts. A working desktop tray for **Keep running when closed**. |

### Ubuntu 22.04 package names

On an Ubuntu desktop, try the app with the desktop’s existing sound and screen-sharing services first. If you need the FUSE 2 library, the `pactl` sound diagnostic or the `xrandr` display tool, install them with the following command.

```bash
sudo apt install libfuse2 pulseaudio-utils x11-xserver-utils
```

If the Wayland picker is missing, install `xdg-desktop-portal` and the backend for your session (`xdg-desktop-portal-gnome` on GNOME or `xdg-desktop-portal-kde` on Plasma), then log out and back in. For optional features, Ubuntu provides `libsdl2-2.0-0` for controllers, `netcat-openbsd` for command shortcuts, `gvfs-backends` for MTP and `bluez` for Bluetooth. Package names can differ on other distributions.

## Make a recording with microphone audio

1. Open **Source**. For a display choose **Desktop** and your monitor. For a window choose **Window / Game**, then select the running window on X11 or approve it in your desktop’s picker. Select the window again after restarting its application. A native X11 window replay reads the selected window’s backing image, even when another window covers it. This mode omits the desktop pointer. If capture stops after the window is minimized or resized, restore it and reselect it.
2. Open **Settings → Audio**, enable audio capture, and select the **Playback device** where you hear the game. In the microphone selector, choose the microphone you speak into. Set microphone gain and check your desktop’s input meter while speaking. A headset may expose different playback and microphone devices.
3. Under **Record audio**, choose **All in one track** for a single mixed track. Choose **System Audio plus Microphone** to adjust those sources separately in the editor. **Several devices as separate tracks** can keep up to four playback devices separate. The **Each program as its own track** option and backup policy are described below.
4. Return to the library. Play some game audio, click **Record**, speak for several seconds, and wait for some replay history to accumulate. Use **Save clip** while the recording timer is running. Continue speaking, then stop the recording. The replay and the longer manual recording should both appear in the library.
5. Open the recording in the clip editor. Press **Play**, seek to a later point on the timeline, and play again. With separate audio tracks, use the editor’s audio controls to listen to each track. A player that selects only the first MP4 audio stream may initially play only the desktop sound.

### Program audio

Choose **Each program as its own track** to separate supported local PulseAudio playback streams. Play sound in an application while identifying it. With **Keep System Audio Backup** enabled, the file includes a full system mix alongside the individual tracks. Turn it off to omit the mix. Adding an exclusion also suppresses the full-system backup so the excluded program cannot reappear in that track. Use device mode for sources that your sound server cannot attribute to a local program.

## Shortcuts and desktop integration

With FTHR already running, request a replay from a second terminal:

```bash
"$HOME/Applications/FTHRClips.AppImage" --hotkey save_clip
```

`Requested save_clip.` means the running app received the action. The app reports when the clip is saved or why it could not save it. The same command accepts `save_screenshot`, `start_recording` and `stop_recording`.

In the terminal where you launched the app, **Ctrl+C** requests a full exit and lets the recorder finalize active work. **Ctrl+Z** suspends the foreground job, including the interface. Type `fg` in the same shell to resume it. Use **Ctrl+C** after resuming if you want to quit.

The default replay shortcut is **F9**, and the screenshot shortcut is **F12**. Open the **Hotkeys** menu to check or change them. On a desktop with a GlobalShortcuts portal, approve the shortcut registration in the desktop dialog. Hyprland supports generated bindings; reload the compositor configuration after changing them. Other desktops can bind the exact command displayed in the Hotkeys menu to a system shortcut. These actions run under your regular user account.

For controller shortcuts, connect the controller, select the controller binding and press the desired button combination. Under app settings, **Start at login** creates a per-user autostart entry. **Keep running when closed** keeps replay capture active on desktops with a tray. Use the power button or tray menu to quit completely.

## Optional overlays and uploads

The toolbar names the capture source. A desktop portal can withhold the application or monitor name. In that case FTHR uses **Portal screen** or **Portal window**. Install the included Discord Rich Presence 1.5.6 package in **Settings → Plugins** to use the updated labels in Discord.

Size-limited sharing uses decimal megabytes. A 1 MB preset allows up to 1,000,000 bytes for the entire file, including audio. The exporter can reduce resolution or frame rate to stay within the budget.

The keyboard overlay accepts a browser source URL. Enter the visualizer’s HTTPS URL or its supported local HTTP address, apply it, and check the preview. The embedded browser uses the desktop’s Chromium sandbox. A native X11 session also supports selecting a visualizer window.

Use **Settings → Plugins** to install the optional Discord Rich Presence or Send to Phone package from the delivery folder. Discord uses a running desktop client with activity sharing enabled. For USB transfers, unlock the Android phone, enable File transfer, and open its storage in a file manager using GVfs MTP. For Bluetooth, pair the phone in your desktop settings, install the BlueZ tools (`bluetoothctl` and `sdptool`), then enable Bluetooth receiving in the FTHR Clips mobile app under **Settings → Clip transfer**.

Open the upload settings to install and enable the optional uploader and choose a provider. Catbox and SFTP are available. For SFTP, obtain the host’s SHA256 fingerprint from the server administrator, configure the remote directory and public HTTPS folder, and unlock your desktop Secret Service keyring to store the password. Uploads and sharing are optional.

## Troubleshooting

- **Blank or unavailable capture** — Launch from your graphical session. Check `echo "$XDG_SESSION_TYPE"`. On Wayland, use **Source** to choose and approve the target again. A compositor may offer displays only. On X11 check `xrandr --current` and refresh the window list. A changed or closed window needs a new selection. Executable profiles and allowed-game checks require a local X11 window with verifiable ownership.
- **A Wayland game is missing from Game detection or Manual games** — On KDE Plasma or GNOME Wayland, FTHR lists XWayland windows with its bundled Xlib support; install `xdotool` (and `xprop`) or `wmctrl` if the window list is still empty, then refresh it. Native Wayland windows are not exposed to local enumeration; capture them with **Source → Window / Game → Choose window…** and approve the window in the desktop picker. When game detection picks a window on Wayland it opens that picker because the ScreenCast portal owns window selection.
- **Silent microphone or desktop track** — Run `pactl info`, `pactl list short sinks` and `pactl list short sources`. A sink is a playback output, and a source ending in `.monitor` is a copy of playback. Choose a microphone input for your voice, unmute it in the desktop sound panel, refresh devices in FTHR, then make a short new recording. Check the selected track and audio device in the editor.
- **Hardware encoding fails** — Select software H.264 to check capture independently. For VA-API, check `vainfo` and read/write access to the render node. To use another render node, launch with `FTHR_VAAPI_DEVICE=/dev/dri/renderD129 "$HOME/Applications/FTHRClips.AppImage"`. Hardware support depends on the host GPU and driver. Linux capture currently outputs 8-bit SDR.
- **Hotkeys do nothing** — Test the action from the app first. Confirm the desktop registered the binding or run the command shown in the Hotkeys menu. On Hyprland, inspect `hyprctl binds`.
- **Editor has no picture** — Start the AppImage from a terminal and check the Qt multimedia diagnostic. Remove a previously configured `QT_MEDIA_BACKEND=windows` override from the launch environment. Try the same clip with software H.264.
- **More diagnostics** — Application logs live under `~/.fthr/logs/`; capture diagnostics include `~/.fthr/diagnostics/<session>/engine.log`. In a source checkout, `bash tools/linux_system_report.sh` and `bash tools/linux_appimage_report.sh /path/to/FTHRClips.AppImage` produce support reports. Review paths and device names before sharing them.

Recording and simultaneous replay saves were tested on X11 and headless Sway with virtual audio devices. The packaged editor played back the resulting X11 recording. The tests used virtual microphones. Camera and controller hardware, GPU drivers on native Linux (including VA-API), KDE/GNOME permission dialogs, phone transfers and a live Discord client still need testing.
