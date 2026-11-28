"""Owned companion files for an editable recording, relative to its primary."""

from pathlib import Path

from core.audio_manifest import manifest_path_for
from core.library_ownership import media_file_identity


def overlay_members(source):
    """Read the explicit manifest. Never claim an arbitrary adjacent file."""
    source = Path(source)
    manifest = Path(str(source) + ".overlay-layout.json")
    try:
        before = media_file_identity(manifest)
    except FileNotFoundError:
        return {}
    from core.editable_overlays import load_editable_layout, overlay_asset_path
    layout = load_editable_layout(source)
    if layout is None:
        raise OSError("Editable layout is missing or invalid")
    suffixes = [layer["suffix"] for layer in layout["layers"]]
    if layout["save_preview"]:
        suffixes.append(".overlay-preview.mp4")
    paths = (overlay_asset_path(source, suffix) for suffix in suffixes)
    members = {str(path): media_file_identity(path) for path in paths}
    if before != media_file_identity(manifest):
        raise OSError("Editable layout changed while reading")
    members[str(manifest)] = before
    return members


def source_bundle_revision(source):
    source = str(source)
    members = {source: media_file_identity(source), **overlay_members(source)}
    audio = str(manifest_path_for(source))
    try:
        members[audio] = media_file_identity(audio)
    except FileNotFoundError:
        # Some editable overlay bundles have no separate audio member.
        pass
    return members
