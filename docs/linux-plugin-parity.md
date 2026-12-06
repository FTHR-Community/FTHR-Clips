# Shared plugin ZIPs for Windows and Linux

Open **Settings → Plugins**, choose **Choose Plugin…** or drop the ZIP into the page, review the plugin and select **Install**. Use the same download on either OS. Installing over an earlier version preserves its enabled or disabled state. The Linux capture adapters require an app build containing the host and engine changes in this checkout.

| Download | Behavior on Linux |
| --- | --- |
| [Border-Free Capture](../examples/plugins/fthr-border-free-capture.zip) | Captures the selected display on supported native X11 engines with the cursor hidden. On Wayland, Settings explains that the compositor controls indicators and ordinary capture continues. Windows uses DXGI with the cursor included. |
| [osu! Capture Compatibility](../examples/plugins/fthr-osu-capture.zip) | Detects native lazer and Wine/Proton game processes visible to FTHR. Requests whole-display capture while the game runs, subject to desktop capture permission. Restores the saved source policy when the game exits. Wayland may display a source chooser. Windows uses WGC. |
| [Christmas Lodge](../examples/plugins/fthr-christmas.zip) | Applies the bundled appearance, artwork and sounds. Disabling restores the previous appearance. |
| [Capture Startup Doctor](../examples/plugins/fthr-capture-startup-doctor.zip) | Observes capture startup and exports a local report. Restart FTHR to trace its initial startup. Recovery retries are optional. |
| [RNNoise](../examples/plugins/fthr-rnnoise.zip) | Uses the app's FFmpeg and the model included in the ZIP. A fresh installation applies noise reduction to isolated microphone tracks in newly opened clips. Explicit bypass and amount settings are honored. Recordings and game audio are preserved. |
| [Send to Phone](../examples/plugins/fthr-send-to-phone.zip) | Looks for Android MTP storage and Bluetooth receivers. For USB, unlock the phone and select File transfer. A Linux desktop needs GVfs MTP/FUSE for USB, or BlueZ (bluetoothctl and sdptool) and a paired FTHR Clips Mobile receiver for Bluetooth. The tester Flatpak bundles both tools. |
| [Stream Deck Bridge](../examples/plugins/fthr-stream-deck.zip) | Includes controller actions for StreamController on Linux and Elgato Stream Deck on Windows. With the controller app installed, choose **Install controller actions** in the plugin. Select the actions you want on the deck. Discovery uses a local file and an authenticated loopback connection. |
| [Gary Mode](../examples/plugins/fthr-gary-mode.zip) | Reacts to the selected microphone. Version 1.1.3 keeps Gary inside the FTHR window on GNOME Wayland to preserve fullscreen game input. Other Wayland desktops use XWayland when available and fall back to the FTHR window. X11 uses a click-through desktop overlay. Windows uses the shared microphone recorder. |
| [Discord Rich Presence](../examples/plugins/fthr-discord-presence.zip) | Discovers the running Discord desktop client through local IPC and reconnects when it restarts. Discord activity sharing controls whether presence is visible. |

## Building and checking a release

From the checkout, use the application's Python environment to run:

```text
python tools/build_shared_plugins.py
python tools/build_shared_plugins.py --verify
```

The builder stages the nine shared ZIPs, exercises installation, updates, enable/disable and removal in a temporary profile, then writes the packages and their [SHA-256 checksums](../examples/plugins/SHA256SUMS.txt). The verification command checks the delivered files without rebuilding them. CI runs it on Windows and Linux.

## Release qualification

The same ZIPs were installed and upgraded over their previous Windows catalog or packaged versions on Windows and Ubuntu under WSL. Feature checks cover Qt plugin lifecycles, layout restoration, microphone-only denoising, capture policy selection and local bridge commands. Hardware sign-off still needs actual Android USB/Bluetooth transfers, Stream Deck key presses, and an osu! fullscreen session. Check Wayland portal interaction and overlay visibility on a real user desktop before advertising compositor-specific behavior.

Native engine checks produced decodable replay and manual-recording MP4s on a 320×240 Xvfb display and a headless Sway output. The X11 capture log confirmed the requested monitor rectangle and hidden cursor. A simultaneous replay save and manual recording on the WSL development build produced about one second of video for a two-second replay with both regular X11 capture and the Border-Free adapter. Sway showed the same duration shortfall. Release-quality audio/video timing for that case remains open.

The Stream Deck companion build retains the existing Elgato SDK's transitive Zod advisory. The companion README records the dependency and verification details. [Stream Deck integration](../integrations/stream-deck/README.md)
