Christmas Lodge 1.5.1

Build: python tools/build_christmas_plugin.py
After editing artwork in assets/svg/, run python tools/render_christmas_assets.py
before building to refresh the plugin's PNG assets.
Install examples/plugins/fthr-christmas.zip from Settings > Plugins.
Compatible with the original FTHR 2.1.0 API-1 feature-plugin host; no app update
or executable changes are required. Fonts and sounds travel as bounded UTF-8
resource chunks, then decode into the plugin's temporary directory at startup.
The original theme is backed up in ~/.fthr/theme/christmas-baseline.json before
the existing theme storage is updated. Disable/remove the plugin to restore it.
The backup survives an interrupted session; re-enable then disable the plugin
to restore it after a crash. Later user edits to individual theme values are
preserved on restore. Original theme asset files are never deleted.

Choose Outside — snow & candy canes, or Inside — tree & firelight in plugin
settings. The selected mode applies app-wide to the library, cards, editor,
settings, pop-ups, and capture notifications.

Gary sits at the bottom right above the content, except in editors where he
is hidden to keep the timeline clear. Gifts and other decorations remain. Outside has several candy-cane
clusters along the bottom; Inside has a corner tree and scattered presents.
The artwork intentionally overlaps a small amount of content, ignores mouse
input, and consumes no layout space. It stays fixed while clips scroll, also
appearing over settings and editors. Narrow windows use fewer decorations.
Settings show a scene preview. The original Gary image remains unmodified.
Show Christmas decorations and Show Christmas Gary are independent toggles,
both enabled by default. Motion is on by default; an existing explicit off
setting is retained. Enable "Animate falling snow and fireflies" in the plugin
settings if needed. Outside snow falls across the full surface with randomized
sizes, speeds, sideways sway and starting positions. Inside fireflies drift
gently and fade in/out independently, with random pauses and new locations.
These sparse particle overlays cover the full UI but ignore mouse input and
never take keyboard focus. Disable animation for a still scene.

Fraunces headings and Source Sans 3 controls are bundled for offline use.
Your own Jolly recordings replace all notification cues: startup, successful
clip capture, screenshot/upload success, and capture/upload failure. They
follow existing notification mute and volume preferences. Preview clip sound
plays the new clip cue. Files are full-length 44.1 kHz PCM WAV conversions with
1 dB attenuation for headroom; original M4A recordings remain unchanged.

The authored, editable SVG artwork is included separately at
examples/plugins/christmas-editable-artwork.zip for Figma. The plugin runtime
uses the corresponding 2x Qt-rendered PNGs and does not add a host SVG loader.
The supplied Christmas Gary PNG is preserved unmodified; see assets/CREDITS.txt.

OS-owned file pickers, permission prompts and window chrome are controlled
by the OS. Interface Studio's custom layouts remain installed; applying
competing appearance designs while Christmas Lodge is active is not advised.

Performance: cached static overlay artwork and firefly glow; bounded 30 fps particles.
Fireflies repaint only their old/new footprints and the narrow firelight lip.
No library descendant scans during painting. Hidden/minimized windows suspend
animation; decoration/motion toggles no longer rewrite fonts or restart audio.
Preview clip sound uses existing app levels and explains muted/zero-volume
preferences. Your edited settings copy and "Jolly Time!" description are kept.
