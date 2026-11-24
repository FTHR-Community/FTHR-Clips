---
name: Christmas Lodge
description: An opt-in winter appearance for the native FTHRClips interface.
colors:
  outdoor-bg: "#102331"
  outdoor-surface-1: "#142b3b"
  outdoor-surface-2: "#1c3546"
  outdoor-surface-3: "#254456"
  outdoor-border: "#66899b"
  outdoor-highlight: "#b7dfec"
  outdoor-text: "#f3fbff"
  outdoor-text-dim: "#d0e3ed"
  outdoor-text-muted: "#b6cedc"
  outdoor-accent: "#a8e4ef"
  indoor-bg: "#251d19"
  indoor-surface-1: "#2e241e"
  indoor-surface-2: "#382c24"
  indoor-surface-3: "#44352a"
  indoor-border: "#78624c"
  indoor-highlight: "#d4b38b"
  indoor-text: "#fff5e5"
  indoor-text-dim: "#e2ceb4"
  indoor-text-muted: "#cbb99f"
  indoor-accent: "#f2c17b"
  error: "#ffb0a4"
  warning: "#ffcf84"
  success: "#b5d9b0"
typography:
  display:
    fontFamily: "Fraunces, Georgia, serif"
  body:
    fontFamily: "Source Sans 3, Arial, sans-serif"
---

# Design System: Christmas Lodge

## Overview

**Creative North Star: “The Snowy Library and Hearth.”** Christmas Lodge is an opt-in seasonal skin for FTHRClips' native Qt interface. The user chooses one app-wide scene in plugin settings: Outside brings crisp snow and candy canes; Inside brings a decorated tree with presents, garland, and warm firelight. The selected palette follows the user across the library, clip cards, editor, settings, pop-ups, and capture notifications. Keep existing interface hierarchy and layouts intact.

**The One-Scene Rule.** Outside and Inside are selectable app-wide modes, never automatic per-surface assignments. Every application surface follows the currently selected mode, including detached pop-ups and notification cards.

## Colors

Outside uses deep blue spruce with pale glacial text and cyan ice accents. Inside shifts to espresso and walnut surfaces, cream text, and restrained honey-gold accents. The selected mode also supplies notification colors. Error, warning, and success colors remain semantic signals and distinct from decorative gold.

**The Contrast Rule.** Use each palette's primary text for essential labels; muted text is still readable secondary copy, not a disabled or decorative color. Keep error and success feedback semantic and visible in either climate.

## Typography

Fraunces is the display face for seasonal headings. Source Sans 3 is the body and control face, preserving legibility in dense native application UI. Both are bundled with the plugin under their SIL Open Font License notices in `assets/`.

## Layout

The plugin restyles existing Qt widgets and preserves their host layouts. Do not rearrange controls. Scene artwork is a click-through overlay along the bottom of the content area, including detached editors. Gary occupies the bottom right. Candy-cane clusters span the Outside bottom edge; Inside places a tree in the right corner and gifts across the bottom. The user explicitly accepts partial clip occlusion. No layout space is reserved. A full scene preview is provided in plugin settings. Gary and scene decorations have separate visibility toggles, both on by default.

## Elevation & Depth

Depth comes from stepped tonal surfaces and clear borders. Outside uses a narrow translucent frost lip; Inside uses a subtle lower-perimeter firelight glow. These perimeter accents supplement the sparse full-surface particles requested by the user. Particles may cross controls and video, without blocking input or changing media/export content. Artwork previews use bundled 2x Qt-rendered PNGs. Editable original SVGs ship separately in `examples/plugins/christmas-editable-artwork.zip` for Figma workflows; the runtime uses PNG assets and adds no host SVG loader.

## Shapes

Retain the host application's existing Qt geometry, corner treatments, and component shapes. The plugin's edge overlays are transparent to mouse input and do not alter hit targets.

## Components

- **All application surfaces:** follow the user's single Outside or Inside selection, including library, cards, editor, settings, pop-ups, and capture notifications.
- **Library scene:** draw candy canes in Outside or tree, presents, and garland in Inside; Gary is independently toggleable. Both Gary and decorations default on.
- **Scene placement:** use a cached bottom overlay above content, with Gary at the right and sparse decorations across the width. Reduce decoration count in narrow windows; retain click-through behavior. Show the composition in settings preview.
- **Seasonal settings:** motion defaults on, retaining any existing explicit off setting. A bounded 33ms, elapsed-time particle loop animates full-surface snow Outside and independent fading fireflies Inside. Snow varies in speed, size and lateral sway; fireflies drift gently, fade smoothly, pause and respawn at random locations. Turning animation off freezes the scene. Sleigh-bell cues follow the user's sound settings; no ambient sound starts automatically.

## Do's and Don'ts

- Do keep Christmas Lodge opt-in and reversible; disabling it restores the saved appearance.
- Do treat Outside and Inside as app-wide choices that consistently include notification cards.
- Do keep the user-provided Gary image unchanged and separate from authored decorations.
- Do use the bundled Fraunces and Source Sans 3 fonts and retain their license notices.
- Do preserve strong text contrast and existing layouts.
- Do keep Gary at the bottom right and decorations sparse along the bottom; all artwork must pass mouse input through to underlying controls.
- Don't switch scene automatically based on surface. Partial bottom-edge occlusion is intentional and user-authorized.
- Do retain explicit motion-off preferences. Motion defaults on; never play ambient audio automatically.

## Performance and sound validation (1.3.0)

Static overlay artwork is cached at device pixel ratio. Firefly glow is rasterized once; animation repaints only old/new glow footprints and the bottom firelight strip. Particle counts remain bounded at 30 fps, with timers suspended for hidden/minimized windows. No descendant scans occur in library painting. Decoration and motion toggles skip appearance disk writes and notification restarts.

At 1440 x 900, the offscreen advance + full render benchmark measured approximately 1.05 ms Outside / 0.91 ms Inside before, and 1.03 ms / 0.45 ms after. This is a local paint microbenchmark, not total app CPU or a frame-rate guarantee.

The clip bell cue was too quiet (-46.9 dB mean, -23.9 dB peak). A 21 dB gain brings the peak to -2.9 dB without clipping. Preview respects notification mute, master volume and clip volume. Original-release QSoundEffect reached Ready and isPlaying on the configured default audio output.

Version 1.4.0 replaces the reserved sidebar/footer dock with a bottom content overlay. It is cached until mode, toggles, size or display scale changes, and uses at most four bottom clusters. New gift-red.svg and gift-gold.svg are included in the editable SVG archive.

Version 1.5.0 preserves the user-edited settings copy and Jolly Time! manifest description. Four user-made recordings now cover all six host notification keys. Full-duration WAV conversions use 1 dB attenuation; original M4As are untouched. Third-party bells and fireplace audio are excluded from the build. Preview uses the new clip cue and all mappings restore on disable.
