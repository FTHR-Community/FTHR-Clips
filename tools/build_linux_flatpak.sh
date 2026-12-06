#!/usr/bin/env bash
# Assemble a Flatpak from the AppDir verified by build_linux.sh.
# Extract the amd64 Ubuntu Noble BlueZ package with dpkg-deb -x before building.
# Usage: bash tools/build_linux_flatpak.sh APPDIR DELIVERY BLUEZ_PACKAGE_ROOT
set -euo pipefail

id=app.fthr.Clips
script_dir="$(cd "$(dirname "$0")" && pwd)"
version="$(python3 -B -c 'import runpy, sys; print(runpy.run_path(sys.argv[1])["__version__"])' \
    "$script_dir/../FTHR_UI/version.py")"
release_date="$(date -u +%F)"
branch="${FTHR_FLATPAK_BRANCH:-test}"
release_type=development
if [[ "$branch" == stable ]]; then
    release_type=stable
fi
runtime=25.08
appdir="$(realpath "${1:?Pass the verified frozen AppDir}")"
output="$(realpath -m "${2:?Pass a delivery directory}")"
bluez="$(realpath "${3:?Pass the extracted BlueZ package root}")"
work="$(realpath -m "${FTHR_FLATPAK_WORK_DIR:-$(mktemp -d -t fthr-flatpak.XXXXXXXX)}")"
mkdir -p "$work"
test -x "$appdir/FTHRClips"
test -x "$appdir/AppRun"
test -x "$appdir/_internal/FTHRclips"
test -f "$appdir/THIRD_PARTY_NOTICES.md"

build="$(mktemp -d "$work/build.XXXXXXXX")"
mkdir -p "$build/stage/files"/{lib/fthr,bin,share/applications,share/icons/hicolor/256x256/apps,share/metainfo}
mkdir "$build/stage/var"
cd "$build"

cat >stage/metadata <<META
[Application]
name=$id
runtime=org.freedesktop.Platform/x86_64/$runtime
sdk=org.freedesktop.Sdk/x86_64/$runtime
META

cp -a "$appdir/." stage/files/lib/fthr/
# Use the Flatpak runtime's fontconfig and readline to match its system tools.
rm -f stage/files/lib/fthr/_internal/libfontconfig.so.1 stage/files/lib/fthr/_internal/libreadline.so.8
install -m755 /usr/bin/xrandr stage/files/bin/xrandr
install -Dm644 /usr/share/doc/x11-xserver-utils/copyright stage/files/share/licenses/xrandr/copyright
install -m755 "$bluez/usr/bin/bluetoothctl" "$bluez/usr/bin/sdptool" stage/files/bin/
install -Dm644 "$bluez/usr/share/doc/bluez/copyright" stage/files/share/licenses/bluez/copyright

cat >stage/files/bin/fthr-clips <<'LAUNCHER'
#!/bin/sh
runtime="${XDG_RUNTIME_DIR:?}/app/${FLATPAK_ID:?}"
if [ -d "$runtime" ] && [ -O "$runtime" ]; then
    export TMPDIR="$runtime"
fi
exec /app/lib/fthr/AppRun "$@"
LAUNCHER
chmod 755 stage/files/bin/fthr-clips

sed "s/^Exec=.*/Exec=fthr-clips/; s/^Icon=.*/Icon=$id/; s/^StartupWMClass=.*/StartupWMClass=FTHRClips/" \
    "$appdir/fthr-clips.desktop" > "stage/files/share/applications/$id.desktop"
ffmpeg -nostdin -loglevel error -i "$appdir/fthr-clips.png" -vf scale=256:256 -frames:v 1 \
    "stage/files/share/icons/hicolor/256x256/apps/$id.png"

cat >"stage/files/share/metainfo/$id.metainfo.xml" <<APPSTREAM
<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>$id</id>
  <name>FTHR Clips</name>
  <summary>Save game replays and manage your clips</summary>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>GPL-3.0-only</project_license>
  <developer id="com.fthrclips">
    <name>FTHR-Software</name>
  </developer>
  <description>
    <p>FTHR Clips records gameplay in a rolling replay buffer. Save the moments you want to keep, then browse and play them in the clip library.</p>
  </description>
  <launchable type="desktop-id">$id.desktop</launchable>
  <url type="homepage">https://fthrclips.com/</url>
  <url type="bugtracker">https://github.com/FTHR-Community/FTHR-Clips/issues</url>
  <releases>
    <release type="$release_type" version="$version" date="$release_date"/>
  </releases>
  <content_rating type="oars-1.1"/>
</component>
APPSTREAM

appstreamcli validate --no-net "stage/files/share/metainfo/$id.metainfo.xml"
catalog="stage/files/share/app-info"
mkdir -p "$catalog/xmls"
for size in 64 128; do
    icon_dir="$catalog/icons/flatpak/${size}x${size}"
    mkdir -p "$icon_dir"
    ffmpeg -nostdin -loglevel error -i "$appdir/fthr-clips.png" \
        -vf "scale=$size:$size" -frames:v 1 "$icon_dir/$id.png"
done
python3 - "$id" "stage/files/share/metainfo/$id.metainfo.xml" "$catalog/xmls/$id.xml.gz" <<'CATALOG'
import gzip
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

app_id, metainfo, destination = sys.argv[1:]
component = ET.parse(metainfo).getroot()
catalog = ET.Element("components", {"version": "1.0", "origin": app_id})
catalog.append(component)
categories = ET.SubElement(component, "categories")
for label in ("AudioVideo", "Video"):
    ET.SubElement(categories, "category").text = label
for size in ("64", "128"):
    icon = ET.SubElement(component, "icon", {"type": "cached", "width": size, "height": size})
    icon.text = f"{app_id}.png"
ET.indent(catalog)
xml = ET.tostring(catalog, encoding="utf-8", xml_declaration=True)
Path(destination).write_bytes(gzip.compress(xml, mtime=0))
CATALOG

# Keep X11 available on Wayland for the input-transparent Gary renderer.
# Qt registers its StatusNotifierItem path using its unique D-Bus name.
discord_ipc=(--filesystem=xdg-run/app/com.discordapp.Discord:ro
             --filesystem=xdg-run/snap.discord:ro)
for index in {0..9}; do
    discord_ipc+=("--filesystem=xdg-run/discord-ipc-$index:ro")
done
flatpak build-finish --command=fthr-clips --share=ipc --share=network \
    --socket=x11 --socket=wayland --socket=pulseaudio --device=dri \
    --persist=.fthr --filesystem=xdg-videos:create \
    --filesystem=xdg-run/gvfs --filesystem=xdg-run/gvfsd --talk-name='org.gtk.vfs.*' \
    "${discord_ipc[@]}" \
    --allow=bluetooth --system-talk-name=org.bluez \
    --talk-name=org.freedesktop.Notifications --talk-name=org.kde.StatusNotifierWatcher stage
flatpak build-export --arch=x86_64 repo stage "$branch"
bundle="FTHRClips-$version-x86_64.flatpak"
flatpak build-bundle --arch=x86_64 \
    --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    repo "$bundle" "$id" "$branch"

ostree --repo=verified init --mode=archive
flatpak build-import-bundle verified "$bundle"
ostree --repo=verified fsck
ref="app/$id/x86_64/$branch"
test "$(ostree --repo=verified rev-parse "$ref")" = "$(ostree --repo=repo rev-parse "$ref")"
ostree --repo=verified cat "$ref" "/export/share/applications/$id.desktop"
ostree --repo=verified ls "$ref" "/export/share/icons/hicolor/256x256/apps/$id.png"
ostree --repo=verified ls "$ref" "/files/share/metainfo/$id.metainfo.xml"
ostree --repo=verified ls "$ref" "/files/share/app-info/xmls/$id.xml.gz"
ostree --repo=verified cat "$ref" /metadata > verified-metadata
cmp stage/metadata verified-metadata
grep -Fx 'features=bluetooth;' verified-metadata
grep -Fx 'org.bluez=talk' verified-metadata
grep -Fx 'org.kde.StatusNotifierWatcher=talk' verified-metadata
grep -Fx 'org.gtk.vfs.*=talk' verified-metadata
filesystems="$(sed -n 's/^filesystems=//p' verified-metadata | tr ';' '\n')"
for path in xdg-run/gvfs xdg-run/gvfsd "${discord_ipc[@]#--filesystem=}"; do
    grep -Fx "$path" <<< "$filesystems"
done
for utility in bluetoothctl sdptool; do
    ostree --repo=verified cat "$ref" "/files/bin/$utility" | cmp "$bluez/usr/bin/$utility"
done
ostree --repo=verified cat "$ref" /files/share/licenses/bluez/copyright \
    | cmp "$bluez/usr/share/doc/bluez/copyright"

cmp "$appdir/FTHRClips" stage/files/lib/fthr/FTHRClips
cmp "$appdir/_internal/base_library.zip" stage/files/lib/fthr/_internal/base_library.zip
cmp "$appdir/_internal/FTHRclips" stage/files/lib/fthr/_internal/FTHRclips
sha256sum "$appdir/FTHRClips" "$appdir/_internal/FTHRclips"

mkdir -p "$output"
install -m644 "$bundle" "$output/$bundle"
(
    cd "$output"
    sha256sum "$bundle" > "$bundle.sha256"
    sha256sum --check "$bundle.sha256"
)
printf 'Build staging: %s\nBundle: %s\n' "$build" "$output/$bundle"
