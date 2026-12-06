# FTHRClips Stream Deck companion

Install and enable Stream Deck Bridge in FTHRClips. Open its settings and click **Install controller actions**, then add Save Clip, Mark Highlight, Toggle Recording, Save Screenshot, or FTHRClips Status to keys in your controller.

- **Windows** needs Windows 10 or later and Elgato Stream Deck 7.1 or later. The button opens the bundled installer in Elgato Stream Deck. Approve the install there. The companion uses Elgato's managed Node runtime.
- **Linux** needs [StreamController](https://flathub.org/en/apps/com.core447.StreamController) 1.5.0-beta.16 or a newer 1.x release. Launch StreamController once before installing the actions in FTHRClips, then restart StreamController to load them. FTHRClips uses the StreamController profile's data directory, including a custom directory set in StreamController. Existing actions and mappings stay in place when the button is clicked again.

Run FTHRClips and the controller as the same user. The companion discovers the bridge at `~/.fthr/stream-deck-bridge.json`, authenticates to `127.0.0.1` and rereads discovery when sending requests. Keys show connection and capture states. Rapid or overlapping presses are dropped. Commands use the normal FTHRClips safeguards. The controller receives a dispatch acknowledgement and FTHRClips reports the save result.

## Build and test

Run `python tools/build_stream_deck_plugin.py` from the repository root to package the shared FTHRClips plugin from source with both companions. It also generates a standalone StreamController ZIP. For a manual developer installation, extract the `com_fthr_clips` directory into StreamController's `plugins` directory under its data root.

To rebuild the Windows companion, run `npm ci`, `npm run build`, `npm test`, `npm run validate` and `npm run pack` from this directory with Node 20.8.1 or later. The Elgato CLI validates and packages the companion. After reviewing a new release archive, replace the pinned archive under `release/` and its SHA-256 in the FTHRClips plugin installer module.

Tests exercise the packaged Linux Python client against the real Qt bridge, including reconnect and recording transitions. Tests also exercise the Windows SDK bundle against a mock Stream Deck WebSocket. Physical controller hardware remains to be qualified.

Dependency audit: `@elgato/streamdeck@3.0.4` depends on `@elgato/utils@0.6.2` and `zod@3.25.76`. npm flags the high-severity oversized constrained collection advisory [GHSA-mrhx-c7xc-m3w5](https://github.com/advisories/GHSA-mrhx-c7xc-m3w5), fixed in Zod 4.6.6. The SDK requires Zod 3; an incompatible override is not applied. Development-only CLI dependencies also currently include one low-severity advisory. Keep the lockfile and review upstream SDK releases before upgrading.
